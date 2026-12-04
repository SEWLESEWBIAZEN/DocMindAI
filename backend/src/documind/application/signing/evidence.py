"""Agreement events: the append-only evidence log (design §9.1).

Each event's ``hash`` is ``SHA-256(prev_hash ‖ canonical JSON of the event)``, so changing,
removing or reordering an event breaks every hash after it. This makes tampering
*evident*; it doesn't make it impossible (someone with database access could rewrite the
whole chain). A database trigger also refuses ``UPDATE`` on the table.

Callers append while holding the agreement row lock (``SELECT … FOR UPDATE``), which
serialises ``seq`` per agreement.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import RequestMeta, utcnow
from documind.infrastructure.database.models import Agreement, AgreementEvent


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def canonical(event: AgreementEvent) -> str:
    """The exact bytes the hash covers. Stable across a JSONB round trip."""
    payload = {
        "agreement_id": str(event.agreement_id),
        "workspace_id": str(event.workspace_id),
        "seq": event.seq,
        "type": event.type,
        "actor_type": event.actor_type,
        "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
        "recipient_id": str(event.recipient_id) if event.recipient_id else None,
        "occurred_at": _iso(event.occurred_at),
        "request_id": event.request_id,
        "ip_address": event.ip_address,
        "user_agent": event.user_agent,
        "details": event.details or {},
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def event_hash(prev_hash: str | None, event: AgreementEvent) -> str:
    return hashlib.sha256(((prev_hash or "") + canonical(event)).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Actor:
    type: str  # user, recipient or system
    user_id: uuid.UUID | None = None
    recipient_id: uuid.UUID | None = None
    meta: RequestMeta | None = None

    @classmethod
    def system(cls) -> Actor:
        return cls("system")

    @classmethod
    def user(cls, user_id: uuid.UUID, meta: RequestMeta | None) -> Actor:
        return cls("user", user_id=user_id, meta=meta)

    @classmethod
    def recipient(
        cls, recipient_id: uuid.UUID, meta: RequestMeta | None, user_id: uuid.UUID | None = None
    ) -> Actor:
        return cls("recipient", user_id=user_id, recipient_id=recipient_id, meta=meta)


async def append(
    session: AsyncSession,
    agreement: Agreement,
    type_: str,
    actor: Actor,
    details: dict[str, Any] | None = None,
    *,
    recipient_id: uuid.UUID | None = None,
) -> AgreementEvent:
    """Add the next event to the chain (flushed; committed with the caller's change)."""
    last = (
        await session.execute(
            select(AgreementEvent.seq, AgreementEvent.hash)
            .where(
                AgreementEvent.agreement_id == agreement.id,
                AgreementEvent.workspace_id == agreement.workspace_id,
            )
            .order_by(AgreementEvent.seq.desc())
            .limit(1)
        )
    ).first()
    meta = actor.meta or RequestMeta()
    system = actor.type == "system"
    event = AgreementEvent(
        id=uuid.uuid4(),
        agreement_id=agreement.id,
        workspace_id=agreement.workspace_id,
        seq=(last.seq + 1) if last else 1,
        type=type_,
        actor_type=actor.type,
        actor_user_id=actor.user_id,
        recipient_id=recipient_id or actor.recipient_id,
        occurred_at=utcnow(),  # microseconds, which Postgres keeps exactly
        request_id=meta.request_id,
        ip_address=None if system else meta.ip_address,
        user_agent=None if system else ((meta.user_agent or "")[:255] or None),
        details=details or {},
        prev_hash=last.hash if last else None,
    )
    event.hash = event_hash(event.prev_hash, event)
    session.add(event)
    await session.flush()
    return event


async def events(session: AsyncSession, agreement: Agreement) -> list[AgreementEvent]:
    rows = await session.execute(
        select(AgreementEvent)
        .where(
            AgreementEvent.agreement_id == agreement.id,
            AgreementEvent.workspace_id == agreement.workspace_id,
        )
        .order_by(AgreementEvent.seq)
    )
    return list(rows.scalars())


@dataclass(frozen=True, slots=True)
class ChainCheck:
    ok: bool
    events: int
    head: str | None
    #: The first event whose hash or link doesn't match, if any.
    broken_at_seq: int | None = None


def verify_chain(chain: Sequence[AgreementEvent]) -> ChainCheck:
    prev: str | None = None
    for expected_seq, event in enumerate(chain, start=1):
        if (
            event.seq != expected_seq
            or event.prev_hash != prev
            or event.hash != event_hash(prev, event)
        ):
            return ChainCheck(False, len(chain), prev, broken_at_seq=event.seq)
        prev = event.hash
    return ChainCheck(True, len(chain), prev)
