"""The email outbox for DocuMind Sign (design §10).

A service queues a row in the same transaction as the state change that causes it; the
row's unique ``idempotency_key`` makes queuing the same email twice a no-op. Delivery runs
in the worker (and in a sweep):

- rows are claimed with ``FOR UPDATE SKIP LOCKED`` and leased, so two workers never send
  the same row;
- invitation and completion emails get a **fresh link token at send time**: the raw token
  exists only in the email, never in a table, and a resent invitation revokes the old link;
- failures back off and are retried; after the last attempt the row is marked failed and a
  ``notification.failed`` event is recorded.

"Sent" means the mail server accepted the message. Inbox delivery is not claimed.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from documind.application.identity.common import utcnow
from documind.application.ports import EmailMessage, EmailSender
from documind.application.signing import emails, evidence
from documind.application.signing.common import lock_agreement, mint_token, revoke_tokens
from documind.core.config import Settings
from documind.domain.signing.states import SIGNABLE, AgreementStatus, RecipientStatus
from documind.infrastructure.database.models import (
    Agreement,
    AgreementNotification,
    AgreementRecipient,
    User,
    Workspace,
)

logger = logging.getLogger(__name__)

INVITATION = "invitation"
COMPLETED = "completed"
DECLINED = "declined"
VOIDED = "voided"
KINDS = (INVITATION, COMPLETED, DECLINED, VOIDED)
_LEASE = timedelta(minutes=5)
_OPEN = {RecipientStatus.INVITED, RecipientStatus.VIEWED, RecipientStatus.CONSENTED}


def idempotency_key(agreement_id: uuid.UUID, target: str, kind: str, seq: int) -> str:
    return hashlib.sha256(f"{agreement_id}:{target}:{kind}:{seq}".encode()).hexdigest()


async def queue(
    session: AsyncSession,
    agreement: Agreement,
    kind: str,
    *,
    to_email: str,
    recipient_id: uuid.UUID | None = None,
    seq: int = 1,
) -> None:
    """Queue one email with the caller's transaction; a repeat with the same seq is ignored."""
    target = str(recipient_id) if recipient_id else to_email
    await session.execute(
        insert(AgreementNotification)
        .values(
            id=uuid.uuid4(),
            agreement_id=agreement.id,
            workspace_id=agreement.workspace_id,
            recipient_id=recipient_id,
            kind=kind,
            idempotency_key=idempotency_key(agreement.id, target, kind, seq),
            to_email=to_email,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
    )


async def next_seq(
    session: AsyncSession, agreement: Agreement, recipient_id: uuid.UUID, kind: str
) -> int:
    count = (
        await session.execute(
            select(func.count()).where(
                AgreementNotification.agreement_id == agreement.id,
                AgreementNotification.workspace_id == agreement.workspace_id,
                AgreementNotification.recipient_id == recipient_id,
                AgreementNotification.kind == kind,
            )
        )
    ).scalar_one()
    return int(count) + 1


async def _claim(
    sessions: async_sessionmaker[AsyncSession], workspace_id: uuid.UUID | None, limit: int
) -> list[uuid.UUID]:
    now = utcnow()
    async with sessions() as s:
        stmt = (
            select(AgreementNotification)
            .where(
                AgreementNotification.status == "pending",
                AgreementNotification.next_attempt_at <= now,
            )
            .order_by(AgreementNotification.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        if workspace_id is not None:
            stmt = stmt.where(AgreementNotification.workspace_id == workspace_id)
        rows = list((await s.execute(stmt)).scalars())
        for row in rows:
            row.attempts += 1
            row.next_attempt_at = now + _LEASE  # leased: other workers skip it
        await s.commit()
        return [r.id for r in rows]


class NotificationSender:
    def __init__(
        self,
        data: async_sessionmaker[AsyncSession],
        control: async_sessionmaker[AsyncSession],
        email: EmailSender,
        settings: Settings,
    ) -> None:
        self._data = data
        self._control = control
        self._email = email
        self._settings = settings

    async def deliver(self, workspace_id: uuid.UUID | None = None, *, limit: int = 50) -> int:
        """Send due emails on this data plane. Returns how many the mail server accepted."""
        sent = 0
        for row_id in await _claim(self._data, workspace_id, limit):
            try:
                sent += await self._deliver_one(row_id)
            except Exception:
                logger.exception("signing notification failed", extra={"id": str(row_id)})
        return sent

    async def _people(self, agreement: Agreement) -> tuple[str, str, str | None]:
        async with self._control() as c:
            workspace = await c.get(Workspace, agreement.workspace_id)
            sender = (
                await c.get(User, agreement.created_by_user_id)
                if agreement.created_by_user_id
                else None
            )
        ws_name = workspace.name if workspace else "DocuMind"
        if sender is None:
            return ws_name, ws_name, None
        return sender.display_name, ws_name, sender.email

    async def _link(self, agreement: Agreement, recipient: AgreementRecipient, kind: str) -> str:
        now = utcnow()
        ttl = now + timedelta(days=self._settings.signing_link_ttl_days)
        expires = (
            min(ttl, agreement.expires_at) if kind == INVITATION and agreement.expires_at else ttl
        )
        async with self._control() as c:
            # A new invitation replaces the previous link (resend, or a retried send).
            await revoke_tokens(c, agreement.id, recipient_id=recipient.id, kind="invite")
            raw = await mint_token(
                c,
                kind="invite",
                workspace_id=agreement.workspace_id,
                agreement_id=agreement.id,
                recipient_id=recipient.id,
                expires_at=expires,
            )
            await c.commit()
        return emails.sign_url(self._settings.public_app_url, raw)

    async def _message(
        self, row: AgreementNotification, agreement: Agreement, recipient: AgreementRecipient | None
    ) -> EmailMessage | None:
        """The email to send, or ``None`` if it's no longer relevant."""
        sender_name, ws_name, _ = await self._people(agreement)
        name = recipient.name if recipient else sender_name
        status = AgreementStatus(agreement.status)
        if row.kind == INVITATION:
            if recipient is None or status not in SIGNABLE:
                return None
            if RecipientStatus(recipient.status) not in _OPEN:
                return None
            return emails.invitation(
                to=row.to_email,
                recipient_name=recipient.name,
                sender_name=sender_name,
                workspace_name=ws_name,
                title=agreement.title,
                message=agreement.message,
                url=await self._link(agreement, recipient, INVITATION),
                expires_at=agreement.expires_at,
                approver=recipient.role == "approver",
            )
        if row.kind == COMPLETED:
            if status is not AgreementStatus.COMPLETED:
                return None
            # Recipients download through a fresh portal link; the sender uses the app.
            url = (
                await self._link(agreement, recipient, COMPLETED)
                if recipient
                else (
                    f"{self._settings.public_app_url.rstrip('/')}"
                    f"/w/{agreement.workspace_id}/signatures/{agreement.id}"
                )
            )
            return emails.completed(to=row.to_email, name=name, title=agreement.title, url=url)
        if row.kind == DECLINED:
            by = await self._decliner(agreement)
            return emails.declined(
                to=row.to_email,
                name=name,
                title=agreement.title,
                by=by.name if by else "A recipient",
                reason=(by.decline_reason if by else None) or "No reason given.",
            )
        if row.kind == VOIDED:
            return emails.voided(
                to=row.to_email,
                name=name,
                title=agreement.title,
                reason=agreement.void_reason or "No reason given.",
            )
        return None

    async def _decliner(self, agreement: Agreement) -> AgreementRecipient | None:
        async with self._data() as s:
            return (
                await s.execute(
                    select(AgreementRecipient).where(
                        AgreementRecipient.agreement_id == agreement.id,
                        AgreementRecipient.workspace_id == agreement.workspace_id,
                        AgreementRecipient.status == RecipientStatus.DECLINED.value,
                    )
                )
            ).scalar_one_or_none()

    async def _deliver_one(self, row_id: uuid.UUID) -> int:
        async with self._data() as s:
            row = await s.get(AgreementNotification, row_id)
            if row is None or row.status != "pending":
                return 0
            agreement = await s.get(Agreement, row.agreement_id)
            recipient = (
                await s.get(AgreementRecipient, row.recipient_id) if row.recipient_id else None
            )
            if agreement is None or agreement.workspace_id != row.workspace_id:
                return 0
            if recipient is not None and (
                recipient.agreement_id != agreement.id
                or recipient.workspace_id != agreement.workspace_id
            ):
                return 0
        message = await self._message(row, agreement, recipient)
        error: str | None = None
        if message is not None:
            try:
                await self._email.send(message)
            except Exception as exc:
                error = type(exc).__name__
                logger.warning(
                    "signing email not accepted", extra={"id": str(row_id), "error": error}
                )
        async with self._data() as s:
            locked = await lock_agreement(s, row.workspace_id, row.agreement_id)
            row = await s.get(AgreementNotification, row_id, with_for_update=True)
            if locked is None or row is None:
                return 0
            now = utcnow()
            if message is None:
                row.status, row.last_error = "failed", "no_longer_needed"
            elif error is None:
                row.status, row.sent_at, row.last_error = "sent", now, None
                await evidence.append(
                    s,
                    locked,
                    "notification.submitted",
                    evidence.Actor.system(),
                    {"kind": row.kind},
                    recipient_id=row.recipient_id,
                )
            elif row.attempts >= self._settings.signing_notification_max_attempts:
                row.status, row.last_error = "failed", error
                await evidence.append(
                    s,
                    locked,
                    "notification.failed",
                    evidence.Actor.system(),
                    {"kind": row.kind, "attempts": row.attempts},
                    recipient_id=row.recipient_id,
                )
            else:
                row.last_error = error
                row.next_attempt_at = now + timedelta(seconds=60 * 2**row.attempts)
            await s.commit()
        return 1 if message is not None and error is None else 0
