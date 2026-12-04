"""State changes shared by the sender's and the recipients' sides (design §5).

Every function here runs inside a transaction that already holds the agreement row lock
(:func:`documind.application.signing.common.lock_agreement`).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import utcnow
from documind.application.signing import evidence, notifications
from documind.application.signing.common import routed
from documind.domain.signing.routing import active_group
from documind.domain.signing.states import (
    RECIPIENT_FINAL,
    RecipientEvent,
    RecipientRole,
    RecipientStatus,
    next_recipient_status,
)
from documind.infrastructure.database.models import Agreement, AgreementRecipient


async def activate_next_group(
    session: AsyncSession, agreement: Agreement, recipients: list[AgreementRecipient]
) -> list[AgreementRecipient]:
    """Invite everyone in the active group who is still pending. Returns who was invited."""
    group = active_group(routed(recipients))
    invited: list[AgreementRecipient] = []
    now = utcnow()
    for r in recipients:
        if r.group_order != group or r.status != RecipientStatus.PENDING.value:
            continue
        r.status = next_recipient_status(
            RecipientStatus.PENDING, RecipientEvent.ACTIVATE, RecipientRole(r.role)
        ).value
        r.invited_at = now
        await notifications.queue(
            session,
            agreement,
            notifications.INVITATION,
            to_email=r.email,
            recipient_id=r.id,
            seq=await notifications.next_seq(session, agreement, r.id, notifications.INVITATION),
        )
        await evidence.append(
            session,
            agreement,
            "recipient.invited",
            evidence.Actor.system(),
            {"group": r.group_order, "role": r.role},
            recipient_id=r.id,
        )
        invited.append(r)
    return invited


async def close_recipients(
    session: AsyncSession,
    agreement: Agreement,
    recipients: list[AgreementRecipient],
    event: RecipientEvent,
) -> None:
    """Cancel (void, decline) or expire everyone who hasn't finished."""
    for r in recipients:
        status = RecipientStatus(r.status)
        if status in RECIPIENT_FINAL:
            continue
        r.status = next_recipient_status(status, event, RecipientRole(r.role)).value


async def notify_participants(
    session: AsyncSession,
    agreement: Agreement,
    recipients: list[AgreementRecipient],
    kind: str,
    *,
    sender_email: str | None,
    skip: AgreementRecipient | None = None,
) -> None:
    """Tell everyone who has heard of the agreement (was invited), and the sender."""
    for r in recipients:
        if r.invited_at is None or (skip is not None and r.id == skip.id):
            continue
        await notifications.queue(session, agreement, kind, to_email=r.email, recipient_id=r.id)
    if sender_email:
        await notifications.queue(session, agreement, kind, to_email=sender_email)
