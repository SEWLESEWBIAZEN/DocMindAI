"""What a person leaves behind in a workspace when their membership ends.

Removing a member, leaving, and SCIM deprovisioning all end here, so access
granted through the person doesn't outlive the membership (audit finding P-8):

- **API keys** they created in the workspace are revoked. Requests were already
  refused while they weren't a member, but re-adding them would otherwise
  bring the old keys back.
- **Drive connections** they set up stop syncing (``owner_left``, which the app
  shows as "connect it again"), and their stored Google token is destroyed.
  Imported documents stay in the workspace.
- **Slack account links** to the workspace's Slack app are removed.

Everything runs in the caller's transaction and is audited, attributed to the
actor who ended the membership (None for SCIM).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.credentials.vault import CredentialVault
from documind.application.identity.common import AuditRecorder, utcnow
from documind.infrastructure.database.models import (
    ApiKey,
    ConnectorConnection,
    Credential,
    SlackInstallation,
    SlackUserLink,
)


@dataclass(frozen=True, slots=True)
class ReleasedAccess:
    api_keys: int = 0
    connections: int = 0
    slack_links: int = 0


async def release_member_access(
    session: AsyncSession,
    audit: AuditRecorder,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    reason: str,
) -> ReleasedAccess:
    """Revoke what ``user_id`` granted in ``workspace_id``. Doesn't commit."""
    now = utcnow()
    keys = (
        (
            await session.execute(
                select(ApiKey)
                .where(
                    ApiKey.workspace_id == workspace_id,
                    ApiKey.created_by_user_id == user_id,
                    ApiKey.revoked_at.is_(None),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for key in keys:
        key.revoked_at = now
        audit.record(
            "api_key.revoked",
            actor_user_id=actor_user_id,
            workspace_id=workspace_id,
            target_type="api_key",
            target_id=key.id,
            details={"name": key.name, "reason": reason},
        )

    connections = (
        (
            await session.execute(
                select(ConnectorConnection)
                .where(
                    ConnectorConnection.workspace_id == workspace_id,
                    ConnectorConnection.created_by_user_id == user_id,
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    released = 0
    for connection in connections:
        changed = connection.status != "error" or connection.last_error != "owner_left"
        connection.status, connection.last_error = "error", "owner_left"
        if connection.credential_id is not None:
            credential = await session.get(Credential, connection.credential_id)
            if (
                credential is not None
                and credential.workspace_id == workspace_id
                and credential.status != "revoked"
            ):
                CredentialVault.revoke(credential)
                changed = True
        if changed:
            released += 1
            audit.record(
                "connector.owner_left",
                actor_user_id=actor_user_id,
                workspace_id=workspace_id,
                target_type="connector",
                target_id=connection.id,
                details={"provider": connection.provider, "reason": reason},
            )

    installations = select(SlackInstallation.id).where(
        SlackInstallation.workspace_id == workspace_id
    )
    unlinked = (
        (
            await session.execute(
                delete(SlackUserLink)
                .where(
                    SlackUserLink.user_id == user_id,
                    SlackUserLink.installation_id.in_(installations),
                )
                .returning(SlackUserLink.slack_user_id)
            )
        )
        .scalars()
        .all()
    )
    if unlinked:
        audit.record(
            "slack.user_unlinked",
            actor_user_id=actor_user_id,
            workspace_id=workspace_id,
            target_type="user",
            target_id=user_id,
            details={"links": len(unlinked), "reason": reason},
        )
    return ReleasedAccess(len(keys), released, len(unlinked))
