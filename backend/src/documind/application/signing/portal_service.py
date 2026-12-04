"""The recipient's side of DocuMind Sign (design §4.2, §5.2, §13; C3).

A recipient reaches the portal in one of two ways:

- **email link** (external and internal recipients): ``POST /sign/session`` exchanges the
  invite token from the link for a short-lived session token, held in an HttpOnly cookie;
- **in the app** (C3, internal recipients only): ``AgreementService.signing_session`` mints
  the session token for the signed-in member.

Either way, every call resolves the session token to ``(workspace, agreement, recipient)``
in the control plane, and every query here filters by all three. A token for one recipient
can never read or change another recipient's fields, another agreement or another
workspace. Errors about links are deliberately generic, so a guessed or stolen token
learns nothing about which agreements exist.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import RequestMeta, utcnow
from documind.application.ports import ObjectNotFoundError, ObjectStorageProvider, RateLimiter
from documind.application.signing import evidence, notifications, workflow
from documind.application.signing.common import (
    CONSENT_TEXT,
    CONSENT_VERSION,
    SigningDispatch,
    discard,
    file_key,
    get_bytes,
    lock_agreement,
    mint_token,
    put_bytes,
    recipients_of,
    revoke_tokens,
    routed,
    token_hash,
)
from documind.core.config import Settings
from documind.domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from documind.domain.signing.fields import MAX_TEXT, SERVER_FILLED, SIGNATURE_TYPES, FieldType
from documind.domain.signing.routing import all_done, may_act
from documind.domain.signing.states import (
    RECIPIENT_DONE,
    SIGNABLE,
    AgreementEvent,
    AgreementStatus,
    RecipientEvent,
    RecipientRole,
    RecipientStatus,
    next_agreement_status,
    next_recipient_status,
)
from documind.infrastructure.database.models import (
    Agreement,
    AgreementField,
    AgreementFile,
    AgreementRecipient,
    AgreementSignature,
    SigningToken,
    User,
    Workspace,
)
from documind.infrastructure.signing import fonts
from documind.infrastructure.signing.images import (
    SignatureImage,
    clean_signature_image,
    render_typed_signature,
)
from documind.infrastructure.signing.stamp import font_size_for

INVALID_LINK = (
    "This signing link isn't valid any more. If you still need to sign, ask the sender for a "
    "new link."
)
_OPEN = frozenset({RecipientStatus.INVITED, RecipientStatus.VIEWED, RecipientStatus.CONSENTED})
#: Agreement states in which a recipient may still look at the document.
_VIEWABLE = frozenset({*SIGNABLE, AgreementStatus.FINALIZING, AgreementStatus.COMPLETED})
TYPED_FONT = "GreatVibes"
DATE_FORMAT = "%Y-%m-%d"


def invalid_link() -> PermissionDeniedError:
    return PermissionDeniedError(INVALID_LINK, code="invalid_or_expired_link")


@dataclass(frozen=True, slots=True)
class PortalAccess:
    """Who a session token belongs to. Every portal query filters by all three ids."""

    workspace_id: uuid.UUID
    agreement_id: uuid.UUID
    recipient_id: uuid.UUID
    via: str  # link or documind_session (C3)


@dataclass(frozen=True, slots=True)
class StartedSession:
    token: str
    expires_at: datetime
    access: PortalAccess


@dataclass(slots=True)
class PortalView:
    agreement: Agreement
    recipient: AgreementRecipient
    fields: list[AgreementField]
    signed_field_ids: set[uuid.UUID]
    participants: list[AgreementRecipient]
    pages: list[dict[str, Any]]
    sender_name: str
    workspace_name: str
    your_turn: bool
    can_download: bool
    consent_text: str = CONSENT_TEXT
    consent_version: str = CONSENT_VERSION
    extra: dict[str, Any] = field(default_factory=dict)


async def _valid_token(control: AsyncSession, raw: str | None, kind: str) -> SigningToken | None:
    hashed = token_hash(raw or "")
    if hashed is None:
        return None
    row = await control.get(SigningToken, hashed)
    if row is None or row.kind != kind or row.revoked_at is not None:
        return None
    if row.expires_at <= utcnow():
        return None
    return row


async def session_access(control: AsyncSession, raw: str | None) -> PortalAccess:
    """The recipient a session cookie belongs to, or a generic 'link not valid' error."""
    row = await _valid_token(control, raw, "session")
    if row is None:
        raise invalid_link()
    return PortalAccess(row.workspace_id, row.agreement_id, row.recipient_id, row.via)


async def end_portal_session(control: AsyncSession, raw: str | None) -> None:
    """Revoke a portal session token, if it is one. Leaving twice, or with no cookie, is fine."""
    row = await _valid_token(control, raw, "session")
    if row is not None:
        row.revoked_at = utcnow()
        await control.commit()


async def limit_exchange(
    limiter: RateLimiter, settings: Settings, meta: RequestMeta, raw: str
) -> None:
    """Brute-force guard for link exchange: per client address and per presented token."""
    window = settings.rate_limit_signing_window_seconds
    await limiter.hit(
        "signing_session_ip", meta.client_key, settings.rate_limit_signing_per_ip, window
    )
    hashed = token_hash(raw) or hashlib.sha256(raw.encode()).hexdigest()
    await limiter.hit(
        "signing_session_token", hashed, settings.rate_limit_signing_per_token, window
    )


async def invite_access(control: AsyncSession, raw: str) -> tuple[SigningToken, PortalAccess]:
    row = await _valid_token(control, raw, "invite")
    if row is None:
        raise invalid_link()
    return row, PortalAccess(row.workspace_id, row.agreement_id, row.recipient_id, row.via)


class PortalService:
    def __init__(
        self,
        data: AsyncSession,
        control: AsyncSession,
        access: PortalAccess,
        *,
        settings: Settings,
        storage: ObjectStorageProvider,
        dispatch: SigningDispatch,
        meta: RequestMeta | None = None,
    ) -> None:
        self._s = data
        self._c = control
        self._access = access
        self._settings = settings
        self._storage = storage
        self._dispatch = dispatch
        self._meta = meta or RequestMeta()

    # ------------------------------------------------------------------ loading

    async def _load(self, *, lock: bool) -> tuple[Agreement, AgreementRecipient]:
        acc = self._access
        if lock:
            agreement = await lock_agreement(self._s, acc.workspace_id, acc.agreement_id)
        else:
            agreement = (
                await self._s.execute(
                    select(Agreement).where(
                        Agreement.id == acc.agreement_id,
                        Agreement.workspace_id == acc.workspace_id,
                    )
                )
            ).scalar_one_or_none()
        if agreement is None:
            raise invalid_link()
        recipient = (
            await self._s.execute(
                select(AgreementRecipient).where(
                    AgreementRecipient.id == acc.recipient_id,
                    AgreementRecipient.agreement_id == agreement.id,
                    AgreementRecipient.workspace_id == agreement.workspace_id,
                )
            )
        ).scalar_one_or_none()
        if recipient is None:
            raise invalid_link()
        return agreement, recipient

    async def _my_fields(self, a: Agreement, r: AgreementRecipient) -> list[AgreementField]:
        rows = await self._s.execute(
            select(AgreementField)
            .where(
                AgreementField.agreement_id == a.id,
                AgreementField.workspace_id == a.workspace_id,
                AgreementField.recipient_id == r.id,
            )
            .order_by(AgreementField.page_index, AgreementField.y, AgreementField.x)
        )
        return list(rows.scalars())

    async def _signatures(self, a: Agreement, r: AgreementRecipient) -> list[AgreementSignature]:
        rows = await self._s.execute(
            select(AgreementSignature).where(
                AgreementSignature.agreement_id == a.id,
                AgreementSignature.workspace_id == a.workspace_id,
                AgreementSignature.recipient_id == r.id,
            )
        )
        return list(rows.scalars())

    def _actor(self, r: AgreementRecipient) -> evidence.Actor:
        return evidence.Actor.recipient(r.id, self._meta, user_id=r.user_id)

    @staticmethod
    def _viewable(a: Agreement, r: AgreementRecipient) -> bool:
        status = RecipientStatus(r.status)
        return AgreementStatus(a.status) in _VIEWABLE and (
            status in _OPEN or status in RECIPIENT_DONE
        )

    async def _acting(self) -> tuple[Agreement, AgreementRecipient, list[AgreementRecipient]]:
        """Locked rows for a change; only while it is this recipient's turn."""
        a, r = await self._load(lock=True)
        if AgreementStatus(a.status) not in SIGNABLE:
            raise ConflictError(
                "This agreement can't be signed any more.", code="agreement_not_signable"
            )
        status = RecipientStatus(r.status)
        if status in RECIPIENT_DONE:
            raise ConflictError("You've already finished this document.", code="already_completed")
        if status not in _OPEN:
            raise ConflictError("This step isn't available.", code="invalid_recipient_state")
        everyone = await recipients_of(self._s, a)
        me = next(x for x in routed(everyone) if x.id == r.id)
        if not may_act(me, routed(everyone)):
            raise ConflictError(
                "It isn't your turn to sign yet. You'll get an email when it is.",
                code="not_your_turn",
            )
        return a, r, everyone

    # ------------------------------------------------------------------ session

    @staticmethod
    async def start(
        data: AsyncSession,
        control: AsyncSession,
        invite: SigningToken,
        access: PortalAccess,
        settings: Settings,
    ) -> StartedSession:
        """Exchange an emailed link for a portal session (design §4.2)."""
        agreement = (
            await data.execute(
                select(Agreement).where(
                    Agreement.id == access.agreement_id,
                    Agreement.workspace_id == access.workspace_id,
                )
            )
        ).scalar_one_or_none()
        recipient = (
            await data.execute(
                select(AgreementRecipient).where(
                    AgreementRecipient.id == access.recipient_id,
                    AgreementRecipient.agreement_id == access.agreement_id,
                    AgreementRecipient.workspace_id == access.workspace_id,
                )
            )
        ).scalar_one_or_none()
        if (
            agreement is None
            or recipient is None
            or not PortalService._viewable(agreement, recipient)
        ):
            raise invalid_link()
        now = utcnow()
        if invite.used_at is None:
            invite.used_at = now
        expires = min(now + timedelta(minutes=settings.signing_session_minutes), invite.expires_at)
        raw = await mint_token(
            control,
            kind="session",
            workspace_id=access.workspace_id,
            agreement_id=access.agreement_id,
            recipient_id=access.recipient_id,
            expires_at=expires,
            via="link",
        )
        await control.commit()
        return StartedSession(raw, expires, PortalAccess(*_ids(access), "link"))

    # ------------------------------------------------------------------ read

    async def view(self) -> PortalView:
        a, r = await self._load(lock=False)
        if not self._viewable(a, r):
            raise invalid_link()
        if r.status == RecipientStatus.INVITED.value and AgreementStatus(a.status) in SIGNABLE:
            a, r = await self._load(lock=True)
            if r.status == RecipientStatus.INVITED.value:
                r.status = next_recipient_status(
                    RecipientStatus.INVITED, RecipientEvent.OPEN, RecipientRole(r.role)
                ).value
                r.viewed_at = utcnow()
                await evidence.append(
                    self._s, a, "recipient.viewed", self._actor(r), {"via": self._access.via}
                )
            await self._s.commit()
            a, r = await self._load(lock=False)
        everyone = await recipients_of(self._s, a)
        me = next(x for x in routed(everyone) if x.id == r.id)
        snapshot = (
            await self._s.execute(
                select(AgreementFile).where(
                    AgreementFile.agreement_id == a.id,
                    AgreementFile.workspace_id == a.workspace_id,
                    AgreementFile.kind == "snapshot",
                )
            )
        ).scalar_one_or_none()
        sender_name, workspace_name = await self._names(a)
        return PortalView(
            agreement=a,
            recipient=r,
            fields=await self._my_fields(a, r),
            signed_field_ids={s.field_id for s in await self._signatures(a, r)},
            participants=everyone,
            pages=list(snapshot.page_geometry or []) if snapshot else [],
            sender_name=sender_name,
            workspace_name=workspace_name,
            your_turn=AgreementStatus(a.status) in SIGNABLE
            and RecipientStatus(r.status) in _OPEN
            and may_act(me, routed(everyone)),
            can_download=a.status == AgreementStatus.COMPLETED.value
            and RecipientStatus(r.status) in RECIPIENT_DONE,
        )

    async def _names(self, a: Agreement) -> tuple[str, str]:
        workspace = await self._c.get(Workspace, a.workspace_id)
        sender = await self._c.get(User, a.created_by_user_id) if a.created_by_user_id else None
        ws_name = workspace.name if workspace else "DocuMind"
        return (sender.display_name if sender else ws_name), ws_name

    async def document(self) -> bytes:
        """The snapshot PDF the recipient is asked to sign (streamed for PDF.js)."""
        a, r = await self._load(lock=False)
        if not self._viewable(a, r):
            raise invalid_link()
        row = (
            await self._s.execute(
                select(AgreementFile).where(
                    AgreementFile.agreement_id == a.id,
                    AgreementFile.workspace_id == a.workspace_id,
                    AgreementFile.kind == "snapshot",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("The document is missing.")
        try:
            return await get_bytes(self._storage, row.storage_key)
        except ObjectNotFoundError:
            raise NotFoundError("The document is missing.") from None

    # ------------------------------------------------------------------ act

    async def consent(self) -> PortalView:
        a, r, _ = await self._acting()
        role = RecipientRole(r.role)
        status = RecipientStatus(r.status)
        if status is RecipientStatus.CONSENTED:
            await self._s.rollback()
            return await self.view()
        if status is RecipientStatus.INVITED:
            status = next_recipient_status(status, RecipientEvent.OPEN, role)
            r.viewed_at = r.viewed_at or utcnow()
        r.status = next_recipient_status(status, RecipientEvent.CONSENT, role).value
        r.consented_at = utcnow()
        r.consent_version = CONSENT_VERSION
        await evidence.append(
            self._s,
            a,
            "recipient.consented",
            self._actor(r),
            {
                "consent_version": CONSENT_VERSION,
                "consent_sha256": hashlib.sha256(CONSENT_TEXT.encode()).hexdigest(),
                "via": self._access.via,
            },
        )
        await self._s.commit()
        return await self.view()

    async def _my_field(
        self, a: Agreement, r: AgreementRecipient, field_id: uuid.UUID
    ) -> AgreementField:
        row = (
            await self._s.execute(
                select(AgreementField).where(
                    AgreementField.id == field_id,
                    AgreementField.agreement_id == a.id,
                    AgreementField.workspace_id == a.workspace_id,
                    AgreementField.recipient_id == r.id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("Field not found.")
        if row.completed_at is not None:
            raise ConflictError("This field is already final.", code="field_completed")
        return row

    @staticmethod
    def _require_consent(r: AgreementRecipient) -> None:
        if r.status != RecipientStatus.CONSENTED.value:
            raise ConflictError(
                "Accept the electronic signature disclosure first.", code="consent_required"
            )

    async def set_field(self, field_id: uuid.UUID, value: str | bool | None) -> AgreementField:
        a, r, _ = await self._acting()
        self._require_consent(r)
        f = await self._my_field(a, r, field_id)
        kind = FieldType(f.type)
        if kind in SIGNATURE_TYPES:
            raise ValidationFailedError(
                "Add a signature to this field instead.", code="signature_field"
            )
        if kind in SERVER_FILLED:
            raise ValidationFailedError(
                "DocuMind fills this field in when you finish.", code="server_filled_field"
            )
        if kind is FieldType.CHECKBOX:
            f.value = "true" if value in (True, "true") else None
        else:
            text = (str(value) if value is not None else "").strip()
            if len(text) > MAX_TEXT:
                raise ValidationFailedError(
                    f"Keep it under {MAX_TEXT} characters.", code="field_too_long"
                )
            if text:
                fonts.check_drawable(text)
                if font_size_for(text, f.width, f.height) is None:
                    raise ValidationFailedError(
                        "That's too long to fit in this field. Shorten it.", code="field_overflow"
                    )
            f.value = text or None
        await self._s.commit()
        return f

    async def add_signature(
        self,
        field_id: uuid.UUID,
        *,
        method: str,
        image: bytes | None = None,
        text: str | None = None,
    ) -> AgreementSignature:
        """Attach a drawn or typed signature to one signature or initials field.

        Until the recipient finishes, a field's signature can be redone: the earlier image is
        removed and the evidence records the replacement. After they finish, never.
        """
        a, r, _ = await self._acting()
        self._require_consent(r)
        f = await self._my_field(a, r, field_id)
        if FieldType(f.type) not in SIGNATURE_TYPES:
            raise ValidationFailedError("This isn't a signature field.", code="not_signature_field")
        clean: SignatureImage
        typed: str | None = None
        if method == "drawn":
            if not image:
                raise ValidationFailedError("Draw your signature first.", code="signature_empty")
            clean = await asyncio.to_thread(clean_signature_image, image)
        elif method == "typed":
            typed = (text or "").strip()
            if not typed:
                raise ValidationFailedError("Type your name first.", code="signature_empty")
            fonts.check_drawable(typed, fonts.SCRIPT)
            clean = await asyncio.to_thread(render_typed_signature, typed)
        else:
            raise ValidationFailedError("Unknown signature method.", code="invalid_method")
        key = file_key(a.workspace_id, a.id, f"signature-{uuid.uuid4()}.png")
        await put_bytes(self._storage, key, clean.png, "image/png", clean.sha256)
        old_keys: list[str] = []
        try:
            previous = (
                await self._s.execute(
                    select(AgreementSignature).where(
                        AgreementSignature.field_id == f.id,
                        AgreementSignature.agreement_id == a.id,
                        AgreementSignature.workspace_id == a.workspace_id,
                    )
                )
            ).scalar_one_or_none()
            if previous is not None:
                old_file = (
                    await self._s.execute(
                        select(AgreementFile).where(
                            AgreementFile.id == previous.file_id,
                            AgreementFile.workspace_id == a.workspace_id,
                        )
                    )
                ).scalar_one_or_none()
                await self._s.delete(previous)
                if old_file is not None:
                    old_keys.append(old_file.storage_key)
                    await self._s.delete(old_file)
                await self._s.flush()
            file_row = AgreementFile(
                id=uuid.uuid4(),
                agreement_id=a.id,
                workspace_id=a.workspace_id,
                kind="signature",
                storage_key=key,
                sha256=clean.sha256,
                size_bytes=len(clean.png),
                media_type="image/png",
            )
            self._s.add(file_row)
            await self._s.flush()
            sig = AgreementSignature(
                id=uuid.uuid4(),
                agreement_id=a.id,
                workspace_id=a.workspace_id,
                recipient_id=r.id,
                field_id=f.id,
                method=method,
                file_id=file_row.id,
                typed_text=typed,
                font=TYPED_FONT if typed else None,
            )
            self._s.add(sig)
            await evidence.append(
                self._s,
                a,
                "signature.replaced" if previous is not None else "signature.added",
                self._actor(r),
                {"field_id": str(f.id), "method": method, "sha256": clean.sha256},
            )
            await self._s.commit()
        except BaseException:
            await self._s.rollback()
            await discard(self._storage, key)
            raise
        for old in old_keys:
            await discard(self._storage, old)
        return sig

    async def complete(self, *, idempotency_key: str | None = None) -> PortalView:
        """Finish: every required field filled; then advance routing or start finalizing."""
        a, r = await self._load(lock=True)
        if RecipientStatus(r.status) in RECIPIENT_DONE:
            await self._s.rollback()
            return await self.view()  # a retried request
        a, r, everyone = await self._acting()
        self._require_consent(r)
        fields = await self._my_fields(a, r)
        signatures = {s.field_id: s for s in await self._signatures(a, r)}
        now = utcnow()
        missing: list[str] = []
        summary: list[dict[str, Any]] = []
        for f in fields:
            kind = FieldType(f.type)
            if kind is FieldType.FULL_NAME:
                f.value = r.name
            elif kind is FieldType.DATE_SIGNED:
                f.value = now.strftime(DATE_FORMAT)
            if kind in SIGNATURE_TYPES:
                sig = signatures.get(f.id)
                if sig is None:
                    missing.append(f.label or kind.value.replace("_", " "))
                    continue
                summary.append(
                    {"field_id": str(f.id), "type": kind.value, "signature": str(sig.id)}
                )
            else:
                if f.required and not f.value:
                    missing.append(f.label or kind.value.replace("_", " "))
                    continue
                digest = hashlib.sha256((f.value or "").encode()).hexdigest() if f.value else None
                summary.append({"field_id": str(f.id), "type": kind.value, "value_sha256": digest})
        if missing:
            raise ValidationFailedError(
                "Fill in every required field first: " + ", ".join(sorted(set(missing))) + ".",
                code="fields_incomplete",
            )
        for f in fields:
            f.completed_at = now
        role = RecipientRole(r.role)
        r.status = next_recipient_status(
            RecipientStatus.CONSENTED, RecipientEvent.COMPLETE, role
        ).value
        r.completed_at = now
        await evidence.append(
            self._s,
            a,
            "recipient.signed" if role is RecipientRole.SIGNER else "recipient.approved",
            self._actor(r),
            {
                "auth_method": self._access.via,
                "consent_version": r.consent_version,
                "fields": summary,
                "idempotency_key": idempotency_key,
            },
        )
        finalize = all_done(routed(everyone))
        if finalize:
            a.status = next_agreement_status(
                AgreementStatus(a.status), AgreementEvent.ALL_COMPLETED
            ).value
            a.finalize_lease_until = None
            await evidence.append(self._s, a, "agreement.all_completed", evidence.Actor.system())
        else:
            a.status = next_agreement_status(
                AgreementStatus(a.status), AgreementEvent.RECIPIENT_COMPLETED
            ).value
            await workflow.activate_next_group(self._s, a, everyone)
        a.lock_version += 1
        await self._s.commit()
        if finalize:
            await self._dispatch.finalize(a.id, a.workspace_id)
        else:
            await self._dispatch.notify(a.workspace_id)
        return await self.view()

    async def decline(self, reason: str) -> PortalView:
        reason = (reason or "").strip()
        if not reason:
            raise ValidationFailedError(
                "Tell the sender why you're declining.", code="reason_required"
            )
        if len(reason) > 2000:
            raise ValidationFailedError("Keep the reason under 2,000 characters.")
        a, r, everyone = await self._acting()
        now = utcnow()
        r.status = next_recipient_status(
            RecipientStatus(r.status), RecipientEvent.DECLINE, RecipientRole(r.role)
        ).value
        r.declined_at, r.decline_reason = now, reason
        a.status = next_agreement_status(AgreementStatus(a.status), AgreementEvent.DECLINE).value
        a.declined_at = now
        a.lock_version += 1
        await workflow.close_recipients(self._s, a, everyone, RecipientEvent.CANCEL)
        sender = await self._sender_email(a)
        await workflow.notify_participants(
            self._s, a, everyone, notifications.DECLINED, sender_email=sender, skip=r
        )
        await evidence.append(self._s, a, "recipient.declined", self._actor(r), {"reason": reason})
        await self._s.commit()
        await revoke_tokens(self._c, a.id)
        await self._c.commit()
        await self._dispatch.notify(a.workspace_id)
        return await self.view_after_close(a, r)

    async def view_after_close(self, a: Agreement, r: AgreementRecipient) -> PortalView:
        """The view to return once the agreement can no longer be signed (no more reads)."""
        sender_name, workspace_name = await self._names(a)
        return PortalView(
            agreement=a,
            recipient=r,
            fields=[],
            signed_field_ids=set(),
            participants=await recipients_of(self._s, a),
            pages=[],
            sender_name=sender_name,
            workspace_name=workspace_name,
            your_turn=False,
            can_download=False,
        )

    async def _sender_email(self, a: Agreement) -> str | None:
        if a.created_by_user_id is None:
            return None
        user = await self._c.get(User, a.created_by_user_id)
        return user.email if user else None

    async def download_url(self, kind: str) -> str:
        if kind not in ("final", "certificate"):
            raise NotFoundError("File not found.")
        a, r = await self._load(lock=True)
        if a.status != AgreementStatus.COMPLETED.value or RecipientStatus(r.status) not in (
            RECIPIENT_DONE
        ):
            raise ConflictError("The signed copy isn't ready.", code="not_completed")
        row = (
            await self._s.execute(
                select(AgreementFile).where(
                    AgreementFile.agreement_id == a.id,
                    AgreementFile.workspace_id == a.workspace_id,
                    AgreementFile.kind == kind,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("File not found.")
        await evidence.append(self._s, a, "file.downloaded", self._actor(r), {"kind": kind})
        await self._s.commit()
        suffix = "signed" if kind == "final" else "certificate"
        safe = "".join(ch for ch in a.title if ch.isalnum() or ch in " -_.,()")[:80].strip()
        return self._storage.generate_signed_url(
            row.storage_key,
            expires_in=60,
            download_filename=f"{safe or 'agreement'} ({suffix}).pdf",
            content_type="application/pdf",
        )


def _ids(access: PortalAccess) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    return access.workspace_id, access.agreement_id, access.recipient_id
