"""Helpers shared by the agreement, portal, notification and finalization services."""

from __future__ import annotations

import io
import uuid
from datetime import datetime
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import utcnow
from documind.application.ports import ObjectNotFoundError, ObjectStorageProvider
from documind.domain.errors import ServiceUnavailableError
from documind.domain.identity.tokens import generate_token, hash_token
from documind.domain.signing.routing import RoutedRecipient
from documind.domain.signing.states import RecipientStatus
from documind.infrastructure.database.models import Agreement, AgreementRecipient, SigningToken

#: Every signing link and session token starts with this, so logs can redact it.
TOKEN_PREFIX = "dms_"  # noqa: S105 - a prefix, not a secret
#: The disclosure recipients accept before signing (design 03 §3; wording to be reviewed
#: by counsel, it makes no claim about legal effect). Bump the version on any change.
CONSENT_VERSION = "2026-11-28"
CONSENT_TEXT = (
    "By continuing, you agree to receive and sign this document electronically, and you intend "
    "your electronic signature to be your signature on it. You can download the document before "
    "and after signing. If you would rather sign on paper, don't continue and contact the sender."
)


class SigningDispatch(Protocol):
    """Hands Sign work to the worker queue. Best effort: sweeps pick up anything missed."""

    async def notify(self, workspace_id: uuid.UUID) -> bool: ...

    async def finalize(self, agreement_id: uuid.UUID, workspace_id: uuid.UUID) -> bool: ...


class NoDispatch:
    async def notify(self, workspace_id: uuid.UUID) -> bool:
        return True

    async def finalize(self, agreement_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
        return True


# --------------------------------------------------------------------------- storage


def file_key(workspace_id: uuid.UUID, agreement_id: uuid.UUID, name: str) -> str:
    """Storage keys are built from server-generated ids only (design §7.1)."""
    return f"workspaces/{workspace_id}/agreements/{agreement_id}/{name}"


async def put_bytes(
    storage: ObjectStorageProvider, key: str, data: bytes, media_type: str, sha256: str
) -> None:
    await storage.upload(
        key, io.BytesIO(data), content_type=media_type, metadata={"sha256": sha256}
    )


async def get_bytes(storage: ObjectStorageProvider, key: str) -> bytes:
    buf = io.BytesIO()
    try:
        await storage.download_to(key, buf)
    except ObjectNotFoundError:
        raise
    except Exception as exc:
        raise ServiceUnavailableError(
            "The document storage can't be reached right now. Try again shortly.",
            code="storage_unavailable",
        ) from exc
    return buf.getvalue()


async def discard(storage: ObjectStorageProvider, key: str) -> None:
    try:
        await storage.delete(key)
    except Exception:  # the orphan reconciler removes anything left behind
        import logging

        logging.getLogger(__name__).warning("could not delete a signing object", exc_info=True)


# --------------------------------------------------------------------------- tokens


async def mint_token(
    control: AsyncSession,
    *,
    kind: str,
    workspace_id: uuid.UUID,
    agreement_id: uuid.UUID,
    recipient_id: uuid.UUID,
    expires_at: datetime,
    via: str = "link",
) -> str:
    """A new link or session token; only its hash is stored. Not committed."""
    raw = TOKEN_PREFIX + generate_token()
    control.add(
        SigningToken(
            token_hash=hash_token(raw),
            kind=kind,
            workspace_id=workspace_id,
            agreement_id=agreement_id,
            recipient_id=recipient_id,
            via=via,
            expires_at=expires_at,
        )
    )
    await control.flush()
    return raw


async def revoke_tokens(
    control: AsyncSession,
    agreement_id: uuid.UUID,
    *,
    recipient_id: uuid.UUID | None = None,
    kind: str | None = None,
) -> None:
    """Revoke live tokens for an agreement (optionally one recipient or kind). Not committed."""
    stmt = update(SigningToken).where(
        SigningToken.agreement_id == agreement_id, SigningToken.revoked_at.is_(None)
    )
    if recipient_id is not None:
        stmt = stmt.where(SigningToken.recipient_id == recipient_id)
    if kind is not None:
        stmt = stmt.where(SigningToken.kind == kind)
    await control.execute(stmt.values(revoked_at=utcnow()))


def token_hash(raw: str) -> str | None:
    """The stored hash of a presented token, or ``None`` if it can't be one of ours."""
    raw = raw.strip()
    if not raw.startswith(TOKEN_PREFIX) or not 20 <= len(raw) <= 100:
        return None
    return hash_token(raw)


# --------------------------------------------------------------------------- rows


async def lock_agreement(
    session: AsyncSession, workspace_id: uuid.UUID, agreement_id: uuid.UUID
) -> Agreement | None:
    """The agreement row, locked until commit: every state change goes through here."""
    return (
        await session.execute(
            select(Agreement)
            .where(Agreement.id == agreement_id, Agreement.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()


async def recipients_of(session: AsyncSession, agreement: Agreement) -> list[AgreementRecipient]:
    rows = await session.execute(
        select(AgreementRecipient)
        .where(
            AgreementRecipient.agreement_id == agreement.id,
            AgreementRecipient.workspace_id == agreement.workspace_id,
        )
        .order_by(AgreementRecipient.group_order, AgreementRecipient.created_at)
    )
    return list(rows.scalars())


def routed(recipients: list[AgreementRecipient]) -> list[RoutedRecipient]:
    return [
        RoutedRecipient(id=r.id, group_order=r.group_order, status=RecipientStatus(r.status))
        for r in recipients
    ]
