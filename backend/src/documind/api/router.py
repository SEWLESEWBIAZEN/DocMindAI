"""Top-level API router (versioned)."""

from fastapi import APIRouter

from documind.api.routes import (
    agreements,
    ai_providers,
    auth,
    billing,
    connectors,
    conversations,
    documents,
    extraction,
    google,
    health,
    infrastructure,
    integrations,
    learning,
    me,
    metrics,
    onboarding,
    public_ask,
    rag,
    sign,
    sso,
    usage,
    voice,
    web_search,
    worker_api,
    workspaces,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(workspaces.organizations_router)
api_router.include_router(workspaces.router)
api_router.include_router(workspaces.invitations_router)
api_router.include_router(documents.router)
api_router.include_router(onboarding.router)
api_router.include_router(extraction.router)
api_router.include_router(connectors.router)
api_router.include_router(connectors.public_router)
api_router.include_router(sso.auth_router)
api_router.include_router(google.router)
api_router.include_router(sso.router)
api_router.include_router(sso.scim_router)
api_router.include_router(rag.router)
api_router.include_router(public_ask.router)
api_router.include_router(integrations.router)
api_router.include_router(integrations.slack_router)
api_router.include_router(conversations.router)
api_router.include_router(conversations.quality_router)
api_router.include_router(learning.router)
api_router.include_router(agreements.router)
api_router.include_router(sign.router)
api_router.include_router(usage.router)
api_router.include_router(billing.public_router)
api_router.include_router(billing.router)
api_router.include_router(voice.router)
api_router.include_router(web_search.router)
api_router.include_router(ai_providers.router)
api_router.include_router(infrastructure.router)
api_router.include_router(worker_api.router)
api_router.include_router(metrics.router)
