"""Workspace policy for AI web search when documents lack an answer."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import AuditRecorder, RequestMeta
from documind.domain.errors import NotFoundError, ValidationFailedError
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.infrastructure.database.models import Workspace
from documind.infrastructure.database.repositories.identity import AuditLogRepository


@dataclass(frozen=True, slots=True)
class WebSearchSettings:
    enabled: bool
    #: Whether this deployment can actually search the public web right now.
    provider_configured: bool


class WebSearchSettingsService:
    def __init__(
        self, session: AsyncSession, meta: RequestMeta, *, provider_configured: bool
    ) -> None:
        self._session = session
        self._audit = AuditRecorder(AuditLogRepository(session), meta)
        self._provider_configured = provider_configured

    async def _workspace(self, ctx: WorkspaceContext) -> Workspace:
        workspace = await self._session.get(Workspace, ctx.workspace_id)
        if workspace is None:  # pragma: no cover
            raise NotFoundError("Workspace not found.")
        return workspace

    def _settings(self, enabled: bool) -> WebSearchSettings:
        return WebSearchSettings(enabled=enabled, provider_configured=self._provider_configured)

    async def settings(self, ctx: WorkspaceContext) -> WebSearchSettings:
        ctx.require(Permission.WORKSPACE_READ)
        workspace = await self._workspace(ctx)
        return self._settings(workspace.web_search_enabled)

    async def set_enabled(self, ctx: WorkspaceContext, enabled: bool) -> WebSearchSettings:
        ctx.require(Permission.WORKSPACE_UPDATE)
        if not isinstance(enabled, bool):
            raise ValidationFailedError("enabled must be true or false.")
        workspace = await self._workspace(ctx)
        previous = workspace.web_search_enabled
        if previous != enabled:
            workspace.web_search_enabled = enabled
            self._audit.record(
                "workspace.web_search_changed",
                actor_user_id=ctx.user_id,
                workspace_id=ctx.workspace_id,
                target_type="workspace",
                target_id=ctx.workspace_id,
                details={"from": previous, "to": enabled},
            )
            await self._session.commit()
        return self._settings(enabled)
