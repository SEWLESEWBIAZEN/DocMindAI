"""DocuMind Sign background sweeps, run by beat across every data plane (design §14, §17).

- **notifications**: send due outbox emails (new, retried after a failure, or missed when
  the API couldn't reach the queue);
- **finalization**: re-dispatch agreements that are FINALIZING without a live lease (the
  worker died, the message was lost, or a failed attempt's back-off has passed);
- **expiry**: agreements past their expiry date stop being signable; links stop working.

Each data plane is swept on its own: one unreachable customer database never stops the
others. Customer-processed planes have no agreements (Sign is unavailable there).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from documind.application.identity.common import utcnow
from documind.application.ports import EmailSender
from documind.application.signing import evidence, workflow
from documind.application.signing.common import lock_agreement, recipients_of, revoke_tokens
from documind.application.signing.notifications import NotificationSender
from documind.core.config import Settings
from documind.domain.signing.states import (
    SIGNABLE,
    AgreementEvent,
    AgreementStatus,
    RecipientEvent,
    next_agreement_status,
)
from documind.infrastructure.database.models import Agreement

logger = logging.getLogger(__name__)

FinalizeDispatch = Callable[[uuid.UUID, uuid.UUID], Awaitable[bool]]


@dataclass(slots=True)
class SweepReport:
    emails: int = 0
    finalizations: int = 0
    expired: int = 0


async def recover_finalizations(
    data: async_sessionmaker[AsyncSession], dispatch: FinalizeDispatch, *, limit: int = 100
) -> int:
    now = utcnow()
    async with data() as s:
        rows = (
            await s.execute(
                select(Agreement.id, Agreement.workspace_id)
                .where(
                    Agreement.status == AgreementStatus.FINALIZING.value,
                    (Agreement.finalize_lease_until.is_(None))
                    | (Agreement.finalize_lease_until <= now),
                )
                .order_by(Agreement.updated_at)
                .limit(limit)
            )
        ).all()
    for agreement_id, workspace_id in rows:
        await dispatch(agreement_id, workspace_id)
    return len(rows)


async def expire_agreements(
    data: async_sessionmaker[AsyncSession],
    control: async_sessionmaker[AsyncSession],
    *,
    limit: int = 100,
) -> int:
    now = utcnow()
    async with data() as s:
        due = (
            await s.execute(
                select(Agreement.id, Agreement.workspace_id)
                .where(
                    Agreement.status.in_([status.value for status in SIGNABLE]),
                    Agreement.expires_at.is_not(None),
                    Agreement.expires_at <= now,
                )
                .limit(limit)
            )
        ).all()
    expired = 0
    for agreement_id, workspace_id in due:
        async with data() as s:
            a = await lock_agreement(s, workspace_id, agreement_id)
            if a is None or AgreementStatus(a.status) not in SIGNABLE:
                continue
            if a.expires_at is None or a.expires_at > utcnow():
                continue
            a.status = next_agreement_status(AgreementStatus(a.status), AgreementEvent.EXPIRE).value
            a.lock_version += 1
            await workflow.close_recipients(s, a, await recipients_of(s, a), RecipientEvent.EXPIRE)
            await evidence.append(
                s,
                a,
                "agreement.expired",
                evidence.Actor.system(),
                {"expires_at": a.expires_at.isoformat()},
            )
            await s.commit()
        async with control() as c:
            await revoke_tokens(c, agreement_id)
            await c.commit()
        expired += 1
    return expired


async def sweep_plane(
    data: async_sessionmaker[AsyncSession],
    control: async_sessionmaker[AsyncSession],
    email: EmailSender,
    settings: Settings,
    dispatch_finalize: FinalizeDispatch,
) -> SweepReport:
    report = SweepReport()
    report.expired = await expire_agreements(data, control)
    report.finalizations = await recover_finalizations(data, dispatch_finalize)
    report.emails = await NotificationSender(data, control, email, settings).deliver()
    return report
