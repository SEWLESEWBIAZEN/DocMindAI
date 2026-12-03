"""Workspace policy: allow AI web search when documents lack an answer."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from documind.api.dependencies import ContainerDep, MetaDep, SessionDep, WorkspaceCtx
from documind.application.rag import factory as rag_factory
from documind.application.websearch.service import WebSearchSettings, WebSearchSettingsService

router = APIRouter(prefix="/workspaces/{workspace_id}/web-search", tags=["web-search"])


class WebSearchSettingsResponse(BaseModel):
    enabled: bool = Field(
        description=(
            "When true, Ask may search the public web if the workspace documents "
            "do not contain enough information."
        )
    )
    provider_configured: bool = Field(
        description="Whether this deployment has a web search provider configured."
    )


class WebSearchEnabledRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def get_web_search_settings_service(
    session: SessionDep, container: ContainerDep, meta: MetaDep
) -> WebSearchSettingsService:
    return WebSearchSettingsService(
        session,
        meta,
        provider_configured=rag_factory.web_search_provider(container.settings) is not None,
    )


WebSearchSettingsServiceDep = Annotated[
    WebSearchSettingsService, Depends(get_web_search_settings_service)
]


def _settings(v: WebSearchSettings) -> WebSearchSettingsResponse:
    return WebSearchSettingsResponse(enabled=v.enabled, provider_configured=v.provider_configured)


@router.get(
    "",
    response_model=WebSearchSettingsResponse,
    summary="Web search settings for this workspace",
)
async def get_web_search(
    ctx: WorkspaceCtx, service: WebSearchSettingsServiceDep
) -> WebSearchSettingsResponse:
    return _settings(await service.settings(ctx))


@router.put(
    "",
    response_model=WebSearchSettingsResponse,
    summary="Allow or disallow AI web search when documents lack an answer (admins)",
)
async def set_web_search(
    body: WebSearchEnabledRequest, ctx: WorkspaceCtx, service: WebSearchSettingsServiceDep
) -> WebSearchSettingsResponse:
    return _settings(await service.set_enabled(ctx, body.enabled))
