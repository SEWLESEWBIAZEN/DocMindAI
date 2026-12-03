"""Agreements on the sender's side (design §4.1, §5, §15).

Who sees what (R11): owners and admins see every agreement in the workspace; everyone else
sees the agreements they created or are a recipient of. Every query is filtered by the
workspace and that rule, so another workspace's or another member's agreement is simply
"not found".
"""

from __future__ import annotations

import asyncio
import builtins
import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, delete, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.billing.service import period_bounds
from documind.application.identity.common import (
    AuditRecorder,
    RequestMeta,
    audit_repository,
    utcnow,
)
from documind.application.ports import ObjectNotFoundError, ObjectStorageProvider, RateLimiter
from documind.application.signing import evidence, notifications, workflow
from documind.application.signing.common import (
    SigningDispatch,
    discard,
    file_key,
    get_bytes,
    mint_token,
    put_bytes,
    recipients_of,
    revoke_tokens,
)
from documind.core.config import Settings
from documind.domain.billing.plans import Entitlements
from documind.domain.documents.files import DocumentFormat
from documind.domain.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    QuotaExceededError,
    UnsupportedMediaTypeError,
    ValidationFailedError,
)
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext, ensure_recent_mfa
from documind.domain.signing.fields import (
    SIGNATURE_TYPES,
    FieldBox,
    FieldType,
    PageGeometry,
    validate_box,
)
from documind.domain.signing.routing import Routing, normalise_orders
from documind.domain.signing.states import (
    SIGNABLE,
    AgreementEvent,
    AgreementStatus,
    RecipientEvent,
    RecipientStatus,
    next_agreement_status,
)
from documind.infrastructure.database.models import (
    Agreement,
    AgreementField,
    AgreementFile,
    AgreementRecipient,
    CollectionMember,
    Document,
    DocumentCollection,
    DocumentVersion,
    User,
    WorkspaceMember,
)
from documind.infrastructure.database.models import (
    AgreementEvent as AgreementEventRow,
)
from documind.infrastructure.database.repositories.visibility import (
    document_visible,
    viewer_of,
)
from documind.infrastructure.signing import fonts
from documind.infrastructure.signing.snapshot import SnapshotPage, build_snapshot
from documind.infrastructure.signing.stamp import font_size_for

NOT_FOUND = "Agreement not found."
TABS = (
    "all",
    "drafts",
    "waiting_for_me",
    "waiting_for_others",
    "completed",
    "declined",
    "voided",
    "expired",
)
_OPEN = ("invited", "viewed", "consented")
_IN_FLIGHT = ("sent", "partially_signed", "finalizing", "finalization_failed")


@dataclass(frozen=True, slots=True)
class RecipientInput:
    name: str
    email: str
    role: str = "signer"
    order: int = 1


@dataclass(frozen=True, slots=True)
class FieldInput:
    recipient_id: uuid.UUID
    type: str
    page_index: int
    x: float
    y: float
    width: float
    height: float
    required: bool = True
    label: str | None = None


@dataclass(slots=True)
class AgreementView:
    agreement: Agreement
    recipients: list[AgreementRecipient]
    fields: list[AgreementField] = field(default_factory=list)
    files: list[AgreementFile] = field(default_factory=list)
    pages: list[dict[str, Any]] = field(default_factory=list)
    source_title: str | None = None
    can_edit: bool = False
    can_void: bool = False
    can_view_events: bool = False
    #: The caller's own recipient row, when they are one (C3 in-app signing).
    me: AgreementRecipient | None = None


@dataclass(frozen=True, slots=True)
class FileCheck:
    kind: str
    file_id: uuid.UUID
    expected: str
    actual: str | None
    ok: bool


@dataclass(frozen=True, slots=True)
class Verification:
    ok: bool
    files: list[FileCheck]
    chain: evidence.ChainCheck


def sees_all(ctx: WorkspaceContext) -> bool:
    return ctx.can(Permission.AGREEMENTS_AUDIT_ANY)


def scope(ctx: WorkspaceContext) -> ColumnElement[bool]:
    """R11: admins see everything; others what they created or were asked to sign."""
    if sees_all(ctx):
        return true()
    return or_(
        Agreement.created_by_user_id == ctx.user_id,
        exists().where(
            AgreementRecipient.agreement_id == Agreement.id,
            AgreementRecipient.workspace_id == Agreement.workspace_id,
            AgreementRecipient.user_id == ctx.user_id,
        ),
    )


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def collection_name(title: str, agreement_id: uuid.UUID) -> str:
    """Unique per workspace and within the 100-character limit."""
    return f"Agreement: {title.strip()[:76]} · {agreement_id.hex[:8]}"


class AgreementService:
    def __init__(
        self,
        data: AsyncSession,
        control: AsyncSession,
        *,
        settings: Settings,
        storage: ObjectStorageProvider,
        entitlements: Entitlements,
        processing_mode: str,
        dispatch: SigningDispatch,
        limiter: RateLimiter,
        meta: RequestMeta | None = None,
    ) -> None:
        self._s = data
        self._c = control
        self._settings = settings
        self._storage = storage
        self._ents = entitlements
        self._mode = processing_mode
        self._dispatch = dispatch
        self._limiter = limiter
        self._meta = meta or RequestMeta()
        self._audit = AuditRecorder(audit_repository(data), self._meta)

    # ------------------------------------------------------------------ guards

    def _require_sign(self) -> None:
        if not self._ents.signing:
            raise PermissionDeniedError(
                "Electronic signatures are included from the Pro plan.",
                code="signing_plan_required",
            )
        if self._mode == "customer":
            raise ConflictError(
                "Electronic signatures aren't available while this organization processes "
                "documents on its own workers.",
                code="sign_requires_documind_processing",
            )

    def _actor(self, ctx: WorkspaceContext) -> evidence.Actor:
        return evidence.Actor.user(ctx.user_id, self._meta)

    @staticmethod
    def _ensure_owner(ctx: WorkspaceContext, a: Agreement) -> None:
        ctx.require(Permission.AGREEMENTS_CREATE)
        if a.created_by_user_id != ctx.user_id:
            raise PermissionDeniedError("Only the sender can change this agreement.")

    @staticmethod
    def _ensure_draft(a: Agreement, lock_version: int | None = None) -> None:
        if a.status != AgreementStatus.DRAFT.value:
            raise ConflictError(
                "This agreement has been sent and can't be changed.", code="agreement_not_draft"
            )
        if lock_version is not None and lock_version != a.lock_version:
            raise ConflictError(
                "This agreement was changed elsewhere. Reload it and try again.",
                code="stale_agreement",
            )

    async def _get(
        self, ctx: WorkspaceContext, agreement_id: uuid.UUID, *, lock: bool = False
    ) -> Agreement:
        ctx.require(Permission.AGREEMENTS_READ)
        stmt = select(Agreement).where(
            Agreement.id == agreement_id, Agreement.workspace_id == ctx.workspace_id, scope(ctx)
        )
        if lock:
            stmt = stmt.with_for_update(of=Agreement)
        a = (await self._s.execute(stmt)).scalar_one_or_none()
        if a is None:
            raise NotFoundError(NOT_FOUND)
        return a

    async def _snapshot_file(self, a: Agreement) -> AgreementFile:
        row = (
            await self._s.execute(
                select(AgreementFile).where(
                    AgreementFile.agreement_id == a.id,
                    AgreementFile.workspace_id == a.workspace_id,
                    AgreementFile.kind == "snapshot",
                )
            )
        ).scalar_one_or_none()
        if row is None:  # pragma: no cover - created with the agreement
            raise NotFoundError("This agreement has no document.")
        return row

    @staticmethod
    def _pages(snapshot: AgreementFile) -> list[PageGeometry]:
        return [SnapshotPage.from_json(p).geometry for p in snapshot.page_geometry or []]

    async def _fields(self, a: Agreement) -> list[AgreementField]:
        rows = await self._s.execute(
            select(AgreementField)
            .where(
                AgreementField.agreement_id == a.id,
                AgreementField.workspace_id == a.workspace_id,
            )
            .order_by(AgreementField.page_index, AgreementField.y, AgreementField.x)
        )
        return list(rows.scalars())

    async def _sender_email(self, a: Agreement) -> str | None:
        if a.created_by_user_id is None:
            return None
        user = await self._c.get(User, a.created_by_user_id)
        return user.email if user else None

    # ------------------------------------------------------------------ create

    async def agreement_collection(self, ctx: WorkspaceContext, title: str) -> uuid.UUID:
        """A restricted collection for a source uploaded through Sign (C4), sender only."""
        ctx.require(Permission.AGREEMENTS_CREATE)
        self._require_sign()
        collection_id = uuid.uuid4()
        self._s.add(
            DocumentCollection(
                id=collection_id,
                workspace_id=ctx.workspace_id,
                name=collection_name(title, collection_id),
                description="Created by DocuMind Sign for one agreement's participants.",
                restricted=True,
                kind="agreement",
                created_by_user_id=ctx.user_id,
            )
        )
        await self._s.flush()
        self._s.add(
            CollectionMember(
                collection_id=collection_id, user_id=ctx.user_id, workspace_id=ctx.workspace_id
            )
        )
        await self._s.commit()
        return collection_id

    async def create(
        self,
        ctx: WorkspaceContext,
        *,
        title: str,
        document_id: uuid.UUID,
        message: str | None = None,
        routing: str = "sequential",
        expires_at: datetime | None = None,
        confirm_invalidates_signatures: bool = False,
        collection_id: uuid.UUID | None = None,
    ) -> AgreementView:
        ctx.require(Permission.AGREEMENTS_CREATE)
        self._require_sign()
        title = title.strip()
        if not title:
            raise ValidationFailedError("Give the agreement a title.", code="invalid_title")
        self._check_expiry(expires_at)
        doc = (
            await self._s.execute(
                select(Document).where(
                    Document.id == document_id,
                    Document.workspace_id == ctx.workspace_id,
                    Document.archived_at.is_(None),
                    document_visible(Document.id, viewer_of(ctx)),
                )
            )
        ).scalar_one_or_none()
        if doc is None or doc.current_version_id is None:
            raise NotFoundError("Document not found.")
        version = (
            await self._s.execute(
                select(DocumentVersion).where(
                    DocumentVersion.id == doc.current_version_id,
                    DocumentVersion.workspace_id == ctx.workspace_id,
                )
            )
        ).scalar_one()
        if version.format != DocumentFormat.PDF.value:
            raise UnsupportedMediaTypeError(
                "Only PDF documents can be sent for signature.", code="pdf_required"
            )
        if version.size_bytes > self._settings.signing_max_pdf_bytes:
            raise PayloadTooLargeError("This PDF is too large to send for signature.")
        try:
            source = await get_bytes(self._storage, version.storage_key)
        except ObjectNotFoundError:
            raise NotFoundError("The document's file is missing.") from None
        if hashlib.sha256(source).hexdigest() != version.checksum_sha256:
            raise ConflictError(
                "The stored document doesn't match its recorded fingerprint.",
                code="source_integrity",
            )
        snapshot = await asyncio.to_thread(
            build_snapshot,
            source,
            confirm_invalidates_signatures=confirm_invalidates_signatures,
            max_pages=self._settings.signing_max_pages,
        )
        agreement_id = uuid.uuid4()
        key = file_key(ctx.workspace_id, agreement_id, "snapshot.pdf")
        await put_bytes(self._storage, key, snapshot.data, "application/pdf", snapshot.sha256)
        try:
            a = Agreement(
                id=agreement_id,
                workspace_id=ctx.workspace_id,
                title=title,
                message=(message or "").strip() or None,
                status=AgreementStatus.DRAFT.value,
                routing=Routing(routing).value,
                created_by_user_id=ctx.user_id,
                source_document_id=doc.id,
                source_version_id=version.id,
                source_sha256=version.checksum_sha256,
                collection_id=collection_id,
                expires_at=expires_at,
            )
            self._s.add(a)
            await self._s.flush()
            self._s.add(
                AgreementFile(
                    agreement_id=agreement_id,
                    workspace_id=ctx.workspace_id,
                    kind="snapshot",
                    storage_key=key,
                    sha256=snapshot.sha256,
                    size_bytes=len(snapshot.data),
                    media_type="application/pdf",
                    page_geometry=[p.as_json() for p in snapshot.pages],
                )
            )
            actor = self._actor(ctx)
            await evidence.append(
                self._s,
                a,
                "agreement.created",
                actor,
                {
                    "title": title,
                    "source_document_id": str(doc.id),
                    "source_version_id": str(version.id),
                    "source_sha256": version.checksum_sha256,
                },
            )
            await evidence.append(
                self._s,
                a,
                "snapshot.created",
                actor,
                {
                    "sha256": snapshot.sha256,
                    "pages": len(snapshot.pages),
                    "existing_signatures_invalidated": snapshot.had_signatures,
                    "removed": snapshot.removed,
                },
            )
            self._audit.record(
                "agreement.created",
                actor_user_id=ctx.user_id,
                workspace_id=ctx.workspace_id,
                target_type="agreement",
                target_id=agreement_id,
                details={"title": title, "source_document_id": str(doc.id)},
            )
            await self._s.commit()
        except BaseException:
            await self._s.rollback()
            await discard(self._storage, key)
            raise
        return await self.detail(ctx, agreement_id)

    def _check_expiry(self, expires_at: datetime | None) -> None:
        if expires_at is None:
            return
        now = utcnow()
        if expires_at.tzinfo is None:
            raise ValidationFailedError("Give the expiry date with a time zone.")
        if not now + timedelta(hours=1) <= expires_at <= now + timedelta(days=365):
            raise ValidationFailedError(
                "Choose an expiry between one hour and one year from now.", code="invalid_expiry"
            )

    # ------------------------------------------------------------------ read

    async def list(
        self,
        ctx: WorkspaceContext,
        *,
        tab: str = "all",
        q: str | None = None,
        sort: str = "updated",
        offset: int = 0,
        limit: int = 25,
    ) -> tuple[list[AgreementView], int]:
        ctx.require(Permission.AGREEMENTS_READ)
        if tab not in TABS:
            raise ValidationFailedError("Unknown tab.", code="invalid_tab")
        where: list[ColumnElement[bool]] = [Agreement.workspace_id == ctx.workspace_id, scope(ctx)]
        mine = exists().where(
            AgreementRecipient.agreement_id == Agreement.id,
            AgreementRecipient.workspace_id == Agreement.workspace_id,
            AgreementRecipient.user_id == ctx.user_id,
            AgreementRecipient.status.in_(_OPEN),
        )
        if tab == "drafts":
            where.append(Agreement.status == "draft")
        elif tab == "waiting_for_me":
            where += [Agreement.status.in_(("sent", "partially_signed")), mine]
        elif tab == "waiting_for_others":
            where += [Agreement.status.in_(_IN_FLIGHT), ~mine]
        elif tab != "all":
            where.append(Agreement.status == tab)
        if q and q.strip():
            where.append(Agreement.title.ilike(_like(q.strip()), escape="\\"))
        order = {
            "updated": Agreement.updated_at.desc(),
            "created": Agreement.created_at.desc(),
            "title": func.lower(Agreement.title).asc(),
        }.get(sort)
        if order is None:
            raise ValidationFailedError("Unknown sort order.", code="invalid_sort")
        total = (
            await self._s.execute(select(func.count()).select_from(Agreement).where(*where))
        ).scalar_one()
        rows = list(
            (
                await self._s.execute(
                    select(Agreement)
                    .where(*where)
                    .order_by(order, Agreement.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).scalars()
        )
        people: dict[uuid.UUID, list[AgreementRecipient]] = {a.id: [] for a in rows}
        if rows:
            for r in (
                await self._s.execute(
                    select(AgreementRecipient)
                    .where(
                        AgreementRecipient.workspace_id == ctx.workspace_id,
                        AgreementRecipient.agreement_id.in_(list(people)),
                    )
                    .order_by(AgreementRecipient.group_order, AgreementRecipient.created_at)
                )
            ).scalars():
                people[r.agreement_id].append(r)
        views = [
            AgreementView(
                a,
                people[a.id],
                me=next((r for r in people[a.id] if r.user_id == ctx.user_id), None),
            )
            for a in rows
        ]
        return views, int(total)

    async def detail(self, ctx: WorkspaceContext, agreement_id: uuid.UUID) -> AgreementView:
        a = await self._get(ctx, agreement_id)
        recipients = await recipients_of(self._s, a)
        files = list(
            (
                await self._s.execute(
                    select(AgreementFile)
                    .where(
                        AgreementFile.agreement_id == a.id,
                        AgreementFile.workspace_id == a.workspace_id,
                        AgreementFile.kind != "signature",
                    )
                    .order_by(AgreementFile.created_at)
                )
            ).scalars()
        )
        snapshot = next((f for f in files if f.kind == "snapshot"), None)
        source_title = None
        if a.source_document_id:
            source_title = (
                await self._s.execute(
                    select(Document.title).where(
                        Document.id == a.source_document_id,
                        Document.workspace_id == a.workspace_id,
                        document_visible(Document.id, viewer_of(ctx)),
                    )
                )
            ).scalar_one_or_none()
        own = a.created_by_user_id == ctx.user_id
        return AgreementView(
            agreement=a,
            recipients=recipients,
            fields=await self._fields(a),
            files=files,
            pages=list(snapshot.page_geometry or []) if snapshot else [],
            source_title=source_title,
            can_edit=own and a.status == "draft" and ctx.can(Permission.AGREEMENTS_CREATE),
            can_void=a.status in SIGNABLE
            and (
                ctx.can(Permission.AGREEMENTS_VOID_ANY)
                or (own and ctx.can(Permission.AGREEMENTS_VOID_OWN))
            ),
            can_view_events=ctx.can(Permission.AGREEMENTS_AUDIT_ANY)
            or (own and ctx.can(Permission.AGREEMENTS_AUDIT_OWN)),
            me=next((r for r in recipients if r.user_id == ctx.user_id), None),
        )

    async def snapshot(self, ctx: WorkspaceContext, agreement_id: uuid.UUID) -> bytes:
        a = await self._get(ctx, agreement_id)
        try:
            return await get_bytes(self._storage, (await self._snapshot_file(a)).storage_key)
        except ObjectNotFoundError:
            raise NotFoundError("The agreement's document is missing.") from None

    # ------------------------------------------------------------------ draft edits

    async def update(
        self,
        ctx: WorkspaceContext,
        agreement_id: uuid.UUID,
        *,
        lock_version: int,
        changes: dict[str, Any],
    ) -> AgreementView:
        a = await self._get(ctx, agreement_id, lock=True)
        self._ensure_owner(ctx, a)
        self._ensure_draft(a, lock_version)
        if "title" in changes:
            title = (changes["title"] or "").strip()
            if not title:
                raise ValidationFailedError("Give the agreement a title.", code="invalid_title")
            a.title = title
        if "message" in changes:
            a.message = (changes["message"] or "").strip() or None
        if "expires_at" in changes:
            self._check_expiry(changes["expires_at"])
            a.expires_at = changes["expires_at"]
        if "routing" in changes and changes["routing"] != a.routing:
            a.routing = Routing(changes["routing"]).value
            recipients = await recipients_of(self._s, a)
            orders = normalise_orders(Routing(a.routing), [r.group_order for r in recipients])
            for r, order in zip(recipients, orders, strict=True):
                r.group_order = order
        a.lock_version += 1
        await self._s.commit()
        return await self.detail(ctx, agreement_id)

    async def delete(self, ctx: WorkspaceContext, agreement_id: uuid.UUID) -> None:
        a = await self._get(ctx, agreement_id, lock=True)
        if a.created_by_user_id != ctx.user_id:
            ctx.require(Permission.AGREEMENTS_VOID_ANY)
        self._ensure_draft(a)
        keys = list(
            (
                await self._s.execute(
                    select(AgreementFile.storage_key).where(
                        AgreementFile.agreement_id == a.id,
                        AgreementFile.workspace_id == a.workspace_id,
                    )
                )
            ).scalars()
        )
        await self._s.delete(a)
        self._audit.record(
            "agreement.deleted",
            actor_user_id=ctx.user_id,
            workspace_id=ctx.workspace_id,
            target_type="agreement",
            target_id=agreement_id,
            details={"title": a.title},
        )
        await self._s.commit()
        for key in keys:
            await discard(self._storage, key)

    def _recipient_limit(self) -> int:
        plan = self._ents.recipients_per_agreement
        hard = self._settings.signing_max_recipients
        return hard if plan is None else min(plan, hard)

    async def set_recipients(
        self,
        ctx: WorkspaceContext,
        agreement_id: uuid.UUID,
        *,
        lock_version: int,
        recipients: Sequence[RecipientInput],
    ) -> AgreementView:
        a = await self._get(ctx, agreement_id, lock=True)
        self._ensure_owner(ctx, a)
        self._ensure_draft(a, lock_version)
        limit = self._recipient_limit()
        if len(recipients) > limit:
            raise QuotaExceededError(
                f"This plan allows up to {limit} recipients per agreement.",
                metric="recipients_per_agreement",
                limit=limit,
                used=len(recipients),
                resets_at=None,
            )
        cleaned: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        for r in recipients:
            name, email = r.name.strip(), r.email.strip().lower()
            if not name:
                raise ValidationFailedError(
                    "Every recipient needs a name.", code="invalid_recipient"
                )
            fonts.check_drawable(name)  # names are drawn on the PDF and the certificate
            if email in seen:
                raise ValidationFailedError(
                    "Each recipient needs a different email address.", code="duplicate_recipient"
                )
            if r.role not in ("signer", "approver"):
                raise ValidationFailedError("Unknown recipient role.", code="invalid_recipient")
            seen.add(email)
            cleaned.append((name, email, r.role))
        orders = normalise_orders(Routing(a.routing), [r.order for r in recipients])
        existing = {r.email: r for r in await recipients_of(self._s, a)}
        for (name, email, role), order in zip(cleaned, orders, strict=True):
            row = existing.pop(email, None)
            if row is None:
                self._s.add(
                    AgreementRecipient(
                        agreement_id=a.id,
                        workspace_id=a.workspace_id,
                        name=name,
                        email=email,
                        role=role,
                        group_order=order,
                    )
                )
            else:
                row.name, row.role, row.group_order = name, role, order
        for gone in existing.values():  # their fields go with them
            await self._s.delete(gone)
        a.lock_version += 1
        await self._s.commit()
        return await self.detail(ctx, agreement_id)

    async def set_fields(
        self,
        ctx: WorkspaceContext,
        agreement_id: uuid.UUID,
        *,
        lock_version: int,
        fields: Sequence[FieldInput],
    ) -> AgreementView:
        a = await self._get(ctx, agreement_id, lock=True)
        self._ensure_owner(ctx, a)
        self._ensure_draft(a, lock_version)
        if len(fields) > self._settings.signing_max_fields:
            raise ValidationFailedError("Too many fields.", code="too_many_fields")
        pages = self._pages(await self._snapshot_file(a))
        people = {r.id: r for r in await recipients_of(self._s, a)}
        rows: list[AgreementField] = []
        for f in fields:
            recipient = people.get(f.recipient_id)
            if recipient is None:
                raise ValidationFailedError(
                    "A field is assigned to someone who isn't a recipient.", code="invalid_field"
                )
            try:
                kind = FieldType(f.type)
            except ValueError:
                raise ValidationFailedError("Unknown field type.", code="invalid_field") from None
            if kind in SIGNATURE_TYPES and recipient.role == "approver":
                raise ValidationFailedError(
                    "Approvers approve the document; they don't get signature fields.",
                    code="invalid_field",
                )
            box = FieldBox(f.page_index, f.x, f.y, f.width, f.height)
            validate_box(box, pages)
            page = pages[f.page_index]
            width, height = page.display_size
            rows.append(
                AgreementField(
                    agreement_id=a.id,
                    workspace_id=a.workspace_id,
                    recipient_id=recipient.id,
                    type=kind.value,
                    page_index=f.page_index,
                    x=f.x,
                    y=f.y,
                    width=f.width,
                    height=f.height,
                    page_width=width,
                    page_height=height,
                    page_rotation=page.rotate,
                    required=f.required or kind in SIGNATURE_TYPES,
                    label=(f.label or "").strip()[:200] or None,
                )
            )
        await self._s.execute(
            delete(AgreementField).where(
                AgreementField.agreement_id == a.id,
                AgreementField.workspace_id == a.workspace_id,
            )
        )
        self._s.add_all(rows)
        a.lock_version += 1
        await self._s.commit()
        return await self.detail(ctx, agreement_id)

    # ------------------------------------------------------------------ send

    async def _sent_with(self, a: Agreement, key: str) -> bool:
        found = (
            await self._s.execute(
                select(AgreementEventRow.id).where(
                    AgreementEventRow.agreement_id == a.id,
                    AgreementEventRow.workspace_id == a.workspace_id,
                    AgreementEventRow.type == "agreement.sent",
                    AgreementEventRow.details["idempotency_key"].astext == key,
                )
            )
        ).first()
        return found is not None

    async def _check_monthly(self, ctx: WorkspaceContext) -> None:
        limit = self._ents.agreements_per_month
        if limit is None:
            return
        start, end = period_bounds(utcnow())
        used = (
            await self._s.execute(
                select(func.count()).where(
                    Agreement.workspace_id == ctx.workspace_id, Agreement.sent_at >= start
                )
            )
        ).scalar_one()
        if used >= limit:
            raise QuotaExceededError(
                f"This workspace has sent its {limit} agreements for this month. "
                f"It resets on {end:%B} 1; an owner can also upgrade the plan.",
                metric="agreements_per_month",
                limit=limit,
                used=int(used),
                resets_at=end.isoformat(),
            )

    async def _internal_users(
        self, workspace_id: uuid.UUID, emails: builtins.list[str]
    ) -> dict[str, uuid.UUID]:
        """C3: recipients whose email is the verified email of a current member."""
        rows = await self._c.execute(
            select(User.email, User.id)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                User.email.in_(emails),
                User.email_verified_at.is_not(None),
            )
        )
        return {row.email: row.id for row in rows}

    async def send(
        self, ctx: WorkspaceContext, agreement_id: uuid.UUID, *, idempotency_key: str | None
    ) -> AgreementView:
        a = await self._get(ctx, agreement_id, lock=True)
        if a.status != AgreementStatus.DRAFT.value:
            if idempotency_key and await self._sent_with(a, idempotency_key):
                await self._s.rollback()
                return await self.detail(ctx, agreement_id)  # a retried request
            raise ConflictError("This agreement has already been sent.", code="already_sent")
        self._ensure_owner(ctx, a)
        self._require_sign()
        recipients = await recipients_of(self._s, a)
        fields = await self._fields(a)
        signers = [r for r in recipients if r.role == "signer"]
        if not signers:
            raise ValidationFailedError("Add at least one signer.", code="no_signers")
        signed_by = {f.recipient_id for f in fields if f.type == FieldType.SIGNATURE.value}
        missing = [r.name for r in signers if r.id not in signed_by]
        if missing:
            raise ValidationFailedError(
                "Every signer needs a signature field: " + ", ".join(missing) + ".",
                code="signature_field_missing",
            )
        # Names and dates are filled in when each recipient finishes: they must fit now.
        names = {r.id: r.name for r in recipients}
        for f in fields:
            sample = {
                FieldType.FULL_NAME.value: names.get(f.recipient_id, ""),
                FieldType.DATE_SIGNED.value: "2026-12-31",
            }.get(f.type)
            if sample and font_size_for(sample, f.width, f.height) is None:
                raise ValidationFailedError(
                    f"The {f.type.replace('_', ' ')} field on page {f.page_index + 1} is too "
                    "small for its text. Make it wider.",
                    code="field_too_small",
                )
        if len(recipients) > self._recipient_limit():
            raise QuotaExceededError(
                f"This plan allows up to {self._recipient_limit()} recipients per agreement.",
                metric="recipients_per_agreement",
                limit=self._recipient_limit(),
                used=len(recipients),
                resets_at=None,
            )
        now = utcnow()
        if a.expires_at is not None and a.expires_at <= now:
            raise ValidationFailedError(
                "The expiry date has passed. Choose a new one.", code="invalid_expiry"
            )
        await self._check_monthly(ctx)
        internal = await self._internal_users(a.workspace_id, [r.email for r in recipients])
        for r in recipients:
            r.user_id = internal.get(r.email)
        a.status = next_agreement_status(AgreementStatus.DRAFT, AgreementEvent.SEND).value
        a.sent_at = now
        a.expires_at = a.expires_at or now + timedelta(
            days=self._settings.signing_default_expiry_days
        )
        a.lock_version += 1
        await evidence.append(
            self._s,
            a,
            "agreement.sent",
            self._actor(ctx),
            {
                "idempotency_key": idempotency_key,
                "routing": a.routing,
                "recipients": [
                    {"id": str(r.id), "role": r.role, "group": r.group_order} for r in recipients
                ],
                "fields": len(fields),
                "expires_at": a.expires_at.isoformat(),
                "internal_recipients": len(internal),
            },
        )
        await workflow.activate_next_group(self._s, a, recipients)
        self._audit.record(
            "agreement.sent",
            actor_user_id=ctx.user_id,
            workspace_id=ctx.workspace_id,
            target_type="agreement",
            target_id=a.id,
            details={"recipients": len(recipients)},
        )
        await self._s.commit()
        await self._dispatch.notify(ctx.workspace_id)
        return await self.detail(ctx, agreement_id)

    # ------------------------------------------------------------------ after sending

    async def void(
        self, ctx: WorkspaceContext, agreement_id: uuid.UUID, *, reason: str
    ) -> AgreementView:
        a = await self._get(ctx, agreement_id, lock=True)
        if a.created_by_user_id == ctx.user_id:
            if not ctx.can(Permission.AGREEMENTS_VOID_OWN):
                ctx.require(Permission.AGREEMENTS_VOID_ANY)
        else:
            ctx.require(Permission.AGREEMENTS_VOID_ANY)
        reason = reason.strip()
        if not reason:
            raise ValidationFailedError("Say why you're cancelling.", code="reason_required")
        a.status = next_agreement_status(AgreementStatus(a.status), AgreementEvent.VOID).value
        a.voided_at, a.void_reason = utcnow(), reason
        a.lock_version += 1
        recipients = await recipients_of(self._s, a)
        await workflow.close_recipients(self._s, a, recipients, RecipientEvent.CANCEL)
        sender = None if a.created_by_user_id == ctx.user_id else await self._sender_email(a)
        await workflow.notify_participants(
            self._s, a, recipients, notifications.VOIDED, sender_email=sender
        )
        await evidence.append(self._s, a, "agreement.voided", self._actor(ctx), {"reason": reason})
        self._audit.record(
            "agreement.voided",
            actor_user_id=ctx.user_id,
            workspace_id=ctx.workspace_id,
            target_type="agreement",
            target_id=a.id,
        )
        await self._s.commit()
        await revoke_tokens(self._c, a.id)
        await self._c.commit()
        await self._dispatch.notify(ctx.workspace_id)
        return await self.detail(ctx, agreement_id)

    async def resend(
        self, ctx: WorkspaceContext, agreement_id: uuid.UUID, recipient_id: uuid.UUID
    ) -> None:
        a = await self._get(ctx, agreement_id, lock=True)
        if a.created_by_user_id != ctx.user_id:
            ctx.require(Permission.AGREEMENTS_VOID_ANY)
        if a.status not in SIGNABLE:
            raise ConflictError("This agreement isn't waiting for anyone.", code="not_in_progress")
        recipient = next((r for r in await recipients_of(self._s, a) if r.id == recipient_id), None)
        if recipient is None:
            raise NotFoundError("Recipient not found.")
        if recipient.status not in _OPEN:
            raise ConflictError(
                "This recipient isn't waiting to sign right now.", code="not_waiting"
            )
        await self._limiter.hit(
            "signing_resend",
            str(recipient.id),
            self._settings.rate_limit_signing_resend_per_recipient,
            self._settings.rate_limit_signing_resend_window_seconds,
        )
        await notifications.queue(
            self._s,
            a,
            notifications.INVITATION,
            to_email=recipient.email,
            recipient_id=recipient.id,
            seq=await notifications.next_seq(self._s, a, recipient.id, notifications.INVITATION),
        )
        await evidence.append(
            self._s, a, "invitation.resent", self._actor(ctx), {}, recipient_id=recipient.id
        )
        await self._s.commit()
        await self._dispatch.notify(ctx.workspace_id)

    async def events(
        self, ctx: WorkspaceContext, agreement_id: uuid.UUID
    ) -> builtins.list[AgreementEventRow]:
        a = await self._get(ctx, agreement_id)
        if not (
            ctx.can(Permission.AGREEMENTS_AUDIT_ANY)
            or (a.created_by_user_id == ctx.user_id and ctx.can(Permission.AGREEMENTS_AUDIT_OWN))
        ):
            raise PermissionDeniedError(
                "You don't have permission to see this agreement's history."
            )
        return await evidence.events(self._s, a)

    async def download_url(self, ctx: WorkspaceContext, agreement_id: uuid.UUID, kind: str) -> str:
        if kind not in ("final", "certificate"):
            raise NotFoundError("File not found.")
        a = await self._get(ctx, agreement_id, lock=True)
        if a.status != AgreementStatus.COMPLETED.value:
            raise ConflictError("The agreement isn't complete yet.", code="not_completed")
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
        await evidence.append(self._s, a, "file.downloaded", self._actor(ctx), {"kind": kind})
        await self._s.commit()
        suffix = "signed" if kind == "final" else "certificate"
        safe = "".join(ch for ch in a.title if ch.isalnum() or ch in " -_.,()")[:80].strip()
        return self._storage.generate_signed_url(
            row.storage_key,
            expires_in=60,
            download_filename=f"{safe or 'agreement'} ({suffix}).pdf",
            content_type="application/pdf",
        )

    async def verify(self, ctx: WorkspaceContext, agreement_id: uuid.UUID) -> Verification:
        a = await self._get(ctx, agreement_id)
        files = list(
            (
                await self._s.execute(
                    select(AgreementFile)
                    .where(
                        AgreementFile.agreement_id == a.id,
                        AgreementFile.workspace_id == a.workspace_id,
                    )
                    .order_by(AgreementFile.created_at)
                )
            ).scalars()
        )
        checks: list[FileCheck] = []
        for f in files:
            try:
                actual: str | None = hashlib.sha256(
                    await get_bytes(self._storage, f.storage_key)
                ).hexdigest()
            except ObjectNotFoundError:
                actual = None
            checks.append(FileCheck(f.kind, f.id, f.sha256, actual, actual == f.sha256))
        chain = evidence.verify_chain(await evidence.events(self._s, a))
        result = Verification(ok=chain.ok and all(c.ok for c in checks), files=checks, chain=chain)
        locked = await self._get(ctx, agreement_id, lock=True)
        await evidence.append(
            self._s,
            locked,
            "verification.run",
            self._actor(ctx),
            {
                "ok": result.ok,
                "files_checked": len(checks),
                "files_ok": sum(c.ok for c in checks),
                "chain_ok": chain.ok,
            },
        )
        await self._s.commit()
        return result

    async def retry_finalize(self, ctx: WorkspaceContext, agreement_id: uuid.UUID) -> AgreementView:
        ctx.require(Permission.AGREEMENTS_VOID_ANY)
        a = await self._get(ctx, agreement_id, lock=True)
        a.status = next_agreement_status(
            AgreementStatus(a.status), AgreementEvent.RETRY_FINALIZE
        ).value
        a.finalize_attempts, a.finalize_error, a.finalize_lease_until = 0, None, None
        await evidence.append(self._s, a, "finalization.requeued", self._actor(ctx), {})
        await self._s.commit()
        await self._dispatch.finalize(a.id, a.workspace_id)
        return await self.detail(ctx, agreement_id)

    async def signing_session(
        self, ctx: WorkspaceContext, agreement_id: uuid.UUID
    ) -> tuple[str, datetime]:
        """C3: a portal session for a recipient who is signed in to DocuMind."""
        a = await self._get(ctx, agreement_id)
        recipient = (
            await self._s.execute(
                select(AgreementRecipient).where(
                    AgreementRecipient.agreement_id == a.id,
                    AgreementRecipient.workspace_id == a.workspace_id,
                    AgreementRecipient.user_id == ctx.user_id,
                )
            )
        ).scalar_one_or_none()
        if recipient is None:
            raise NotFoundError("You aren't a recipient of this agreement.")
        if a.status not in SIGNABLE and a.status != AgreementStatus.COMPLETED.value:
            raise ConflictError("This agreement can't be signed now.", code="not_in_progress")
        if ctx.mfa_required:
            ensure_recent_mfa(ctx, utcnow(), self._settings.mfa_step_up_ttl_seconds)
        expires = utcnow() + timedelta(minutes=self._settings.signing_session_minutes)
        raw = await mint_token(
            self._c,
            kind="session",
            workspace_id=a.workspace_id,
            agreement_id=a.id,
            recipient_id=recipient.id,
            expires_at=expires,
            via="documind_session",
        )
        await self._c.commit()
        return raw, expires


def recipient_progress(recipients: Sequence[AgreementRecipient]) -> tuple[int, int]:
    done = sum(
        r.status in (RecipientStatus.SIGNED.value, RecipientStatus.APPROVED.value)
        for r in recipients
    )
    return done, len(recipients)
