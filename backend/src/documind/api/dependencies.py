"""FastAPI dependency providers. Routes depend on these, never on globals."""

import dataclasses
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Annotated, cast

from fastapi import BackgroundTasks, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.ai.resolver import UnavailableEmbeddings, WorkspaceAI
from documind.application.billing.service import BillingService
from documind.application.billing.subscriptions import SubscriptionService
from documind.application.conversations.feedback import AnswerQualityService
from documind.application.conversations.finalizer import ReplyFinalizer
from documind.application.conversations.service import ConversationService
from documind.application.conversations.streaming import ReplyRunner, StreamOptions
from documind.application.documents.collection_service import CollectionService
from documind.application.documents.document_service import DocumentService
from documind.application.extraction.service import DeadlineService, ExtractionService
from documind.application.health_service import HealthService
from documind.application.identity.account_service import AccountService
from documind.application.identity.auth_service import AuthService
from documind.application.identity.common import Principal, RequestMeta
from documind.application.identity.data_export import DataExportService
from documind.application.identity.deletion import AccountDeletionService
from documind.application.identity.invitation_service import InvitationService
from documind.application.identity.mfa_service import MfaService
from documind.application.identity.workspace_service import WorkspaceService
from documind.application.infrastructure.resolver import ResolvedInfrastructure
from documind.application.learning.capture import LearningCapture
from documind.application.learning.extraction import StatementRefiner
from documind.application.learning.feedback import FeedbackService
from documind.application.learning.retrieval import MemoryRetriever
from documind.application.learning.service import MemoryService
from documind.application.platform_knowledge.public_qa import PublicProductAssistant
from documind.application.ports import EmailMessage, EmailSender, JobDispatcher
from documind.application.processing.queries import ProcessingQueries
from documind.application.processing.reindex import IndexFreshness
from documind.application.rag import factory as rag_factory
from documind.application.rag.orchestrator import RAGOrchestrator
from documind.application.rag.retrieval import RetrievalService
from documind.application.signing.agreement_service import AgreementService
from documind.application.signing.common import NoDispatch, SigningDispatch
from documind.container import Container, plan_changed
from documind.core.config import Settings
from documind.core.logging import get_request_id
from documind.domain.billing.plans import Capability, Entitlements
from documind.domain.errors import (
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.integrations.api_keys import TOKEN_PREFIX as API_KEY_PREFIX
from documind.domain.integrations.api_keys import permissions_for, route_allowed
from documind.domain.learning.models import SourceDeletionPolicy
from documind.infrastructure.database.dataplane_runtime import relay_outbox
from documind.infrastructure.database.models import User


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


def get_settings_dep(container: Annotated[Container, Depends(get_container)]) -> Settings:
    return container.settings


def get_health_service(container: Annotated[Container, Depends(get_container)]) -> HealthService:
    return container.health_service


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
HealthServiceDep = Annotated[HealthService, Depends(get_health_service)]


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #


_email_logger = logging.getLogger("documind.email")
_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")

CSRF_HEADER = "X-CSRF-Protection"


async def get_session(
    container: Annotated[Container, Depends(get_container)],
) -> AsyncIterator[AsyncSession]:
    async with container.session_factory() as session:
        yield session


def get_request_meta(request: Request) -> RequestMeta:
    return RequestMeta(
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=get_request_id(),
    )


class BackgroundEmailSender:
    """Sends email after the response is returned.

    Keeps SMTP latency off the request (and out of timing side channels such
    as "does this account exist?"), and only runs for committed work because
    services send after commit.
    """

    def __init__(self, tasks: BackgroundTasks, delegate: EmailSender) -> None:
        self._tasks = tasks
        self._delegate = delegate

    async def send(self, message: EmailMessage) -> None:
        self._tasks.add_task(self._deliver, message)

    async def _deliver(self, message: EmailMessage) -> None:
        try:
            await self._delegate.send(message)
        except Exception:
            _email_logger.exception("Email delivery failed", extra={"subject": message.subject})


SessionDep = Annotated[AsyncSession, Depends(get_session)]
MetaDep = Annotated[RequestMeta, Depends(get_request_meta)]
ContainerDep = Annotated[Container, Depends(get_container)]


def get_email_sender(tasks: BackgroundTasks, container: ContainerDep) -> EmailSender:
    return BackgroundEmailSender(tasks, container.email_sender)


EmailDep = Annotated[EmailSender, Depends(get_email_sender)]


def get_auth_service(
    session: SessionDep, container: ContainerDep, email: EmailDep, meta: MetaDep
) -> AuthService:
    return AuthService(
        session,
        container.settings,
        container.password_hasher,
        container.access_tokens,
        email,
        container.rate_limiter,
        meta,
    )


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def get_workspace_service(
    session: SessionDep, meta: MetaDep, container: ContainerDep
) -> WorkspaceService:
    settings = container.settings
    return WorkspaceService(
        session,
        meta,
        mfa_grace_days=settings.mfa_enforcement_grace_days,
        mfa_step_up_seconds=settings.mfa_step_up_ttl_seconds,
    )


def get_invitation_service(
    session: SessionDep, container: ContainerDep, email: EmailDep, meta: MetaDep
) -> InvitationService:
    return InvitationService(session, container.settings, email, meta)


def get_account_service(
    session: SessionDep,
    container: ContainerDep,
    email: EmailDep,
    meta: MetaDep,
    auth: AuthServiceDep,
) -> AccountService:
    return AccountService(
        session,
        container.settings,
        container.password_hasher,
        email,
        container.rate_limiter,
        auth,
        meta,
    )


def _invalidator(container: Container) -> Callable[[uuid.UUID], None]:
    def invalidate(workspace_id: uuid.UUID) -> None:
        if container.entitlements is not None:
            container.entitlements.invalidate(workspace_id)

    return invalidate


def get_account_deletion_service(
    session: SessionDep, container: ContainerDep, meta: MetaDep
) -> AccountDeletionService:
    return AccountDeletionService(
        session,
        container.settings,
        container.password_hasher,
        container.rate_limiter,
        container.infrastructure(),
        container.billing_gateway,
        meta,
        invalidate=_invalidator(container),
    )


AccountDeletionServiceDep = Annotated[AccountDeletionService, Depends(get_account_deletion_service)]


def get_data_export_service(session: SessionDep, container: ContainerDep) -> DataExportService:
    return DataExportService(
        session, container.rate_limiter, container.storage, container.export_dispatch
    )


DataExportServiceDep = Annotated[DataExportService, Depends(get_data_export_service)]


def get_mfa_service(
    session: SessionDep, container: ContainerDep, email: EmailDep, meta: MetaDep
) -> MfaService:
    return MfaService(
        session,
        container.settings,
        container.password_hasher,
        container.secret_box,
        email,
        container.rate_limiter,
        meta,
    )


MfaServiceDep = Annotated[MfaService, Depends(get_mfa_service)]
WorkspaceServiceDep = Annotated[WorkspaceService, Depends(get_workspace_service)]
InvitationServiceDep = Annotated[InvitationService, Depends(get_invitation_service)]
AccountServiceDep = Annotated[AccountService, Depends(get_account_service)]


async def get_principal(
    auth: AuthServiceDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """A signed-in person. API keys are refused here: they reach workspace routes only."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Sign in to continue.", code="not_authenticated")
    if credentials.credentials.startswith(API_KEY_PREFIX):
        raise PermissionDeniedError(
            "API keys can't be used here, only with a workspace's documents, search and answers.",
            code="api_key_not_allowed",
        )
    return await auth.authenticate(credentials.credentials)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def get_caller(
    auth: AuthServiceDep,
    session: SessionDep,
    container: ContainerDep,
    meta: MetaDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """A signed-in person or a workspace API key (ADR 0037)."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Sign in to continue.", code="not_authenticated")
    token = credentials.credentials
    if not token.startswith(API_KEY_PREFIX):
        return await auth.authenticate(token)
    from documind.application.integrations.api_keys import ApiKeyService

    principal = await ApiKeyService(session, container.settings, meta).authenticate(token)
    key_id = principal.api_key.key_id if principal.api_key else None
    s = container.settings
    await container.rate_limiter.hit(
        "api:key",
        str(key_id),
        s.rate_limit_api_key_per_minute,
        60,
    )
    return principal


CallerDep = Annotated[Principal, Depends(get_caller)]


def get_current_user(principal: CurrentPrincipal) -> User:
    return principal.user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_workspace_context(
    workspace_id: uuid.UUID,
    request: Request,
    principal: CallerDep,
    workspaces: WorkspaceServiceDep,
) -> WorkspaceContext:
    """Authorize the caller for the workspace in the path (404 for non-members).

    An API key reaches only its own workspace, only the routes keys may call,
    and never more than both its scopes and its creator's role allow.
    """
    key = principal.api_key
    if key is not None:
        if key.workspace_id != workspace_id:
            raise NotFoundError("Workspace not found.")
        route = request.scope.get("route")
        if not route_allowed(getattr(route, "path", "")):
            raise PermissionDeniedError(
                "API keys can't be used for this. Sign in to the app instead.",
                code="api_key_not_allowed",
            )
    ctx = await workspaces.resolve_context(
        principal.user,
        workspace_id,
        mfa_verified_at=principal.mfa_verified_at,
        mfa_method=principal.mfa_method,
        sso_workspace_id=principal.sso_workspace_id,
    )
    if key is not None:
        ctx = dataclasses.replace(ctx, permissions=ctx.permissions & permissions_for(key.scopes))
    return ctx


WorkspaceCtx = Annotated[WorkspaceContext, Depends(get_workspace_context)]


async def get_workspace_context_without_mfa_policy(
    workspace_id: uuid.UUID, principal: CurrentPrincipal, workspaces: WorkspaceServiceDep
) -> WorkspaceContext:
    """Like ``WorkspaceCtx``, but also for members locked out by required 2FA (ADR 0026).

    Only for reading the workspace itself and for leaving it.
    """
    return await workspaces.resolve_context(
        principal.user,
        workspace_id,
        mfa_verified_at=principal.mfa_verified_at,
        mfa_method=principal.mfa_method,
        sso_workspace_id=principal.sso_workspace_id,
        enforce_mfa=False,
    )


WorkspaceCtxWithoutMfaPolicy = Annotated[
    WorkspaceContext, Depends(get_workspace_context_without_mfa_policy)
]


def require_csrf_header(
    x_csrf_protection: Annotated[str | None, Header(alias=CSRF_HEADER)] = None,
) -> None:
    """Cookie-authenticated endpoints require a custom header.

    Browsers cannot attach custom headers to cross-site requests without a CORS
    preflight, which this API never approves for this header. Combined with the
    SameSite=Strict cookie, this blocks cross-site request forgery.
    """
    if x_csrf_protection != "1":
        raise PermissionDeniedError("Missing CSRF protection header.", code="csrf_header_missing")


# --------------------------------------------------------------------------- #
# Data planes (ADR 0021)
# --------------------------------------------------------------------------- #


async def get_infrastructure(ctx: WorkspaceCtx, container: ContainerDep) -> ResolvedInfrastructure:
    """Where this workspace's data lives. Resolved only from the authorized workspace."""
    return await container.infrastructure().resolve(ctx.workspace_id)


InfrastructureDep = Annotated[ResolvedInfrastructure, Depends(get_infrastructure)]


async def get_data_session(
    infra: InfrastructureDep, session: SessionDep, container: ContainerDep
) -> AsyncIterator[AsyncSession]:
    """The workspace's data-plane session.

    Shared data plane: the request's own session (one transaction with audit
    entries, exactly as before). Dedicated or external: a session on that
    database; audit entries go to its outbox and are relayed afterwards.
    """
    if not infra.isolated:
        yield session
        return
    async with infra.data_plane.sessions() as data:
        try:
            # Connect now, so an unreachable customer database is a clear 503 for
            # this organization instead of an error halfway through a request.
            await data.connection()
        except (OSError, TimeoutError, DBAPIError) as exc:
            logging.getLogger(__name__).warning(
                "data plane unreachable",
                extra={"workspace_id": str(infra.workspace_id), "error": type(exc).__name__},
            )
            raise ServiceUnavailableError(
                "This organization's database can't be reached right now. Try again shortly; "
                "if it persists, ask an owner to check the infrastructure settings.",
                code="data_plane_unavailable",
            ) from exc
        yield data
    try:
        await relay_outbox(infra.data_plane.sessions, container.session_factory)
    except Exception:  # the beat sweep relays anything left behind
        logging.getLogger(__name__).exception("audit outbox relay failed")


DataSessionDep = Annotated[AsyncSession, Depends(get_data_session)]


class _CustomerProcessing:
    """Customer-hosted processing (MI-7): jobs stay queued in the customer's database
    for their workers to claim; DocuMind's workers never receive them."""

    async def dispatch(
        self,
        job_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID | None = None,
        countdown_seconds: int | None = None,
    ) -> bool:
        return True


def dispatcher_for(infra: ResolvedInfrastructure, dispatcher: JobDispatcher) -> JobDispatcher:
    return _CustomerProcessing() if infra.config.processing.mode == "customer" else dispatcher


# --------------------------------------------------------------------------- #
# AI providers, plans and quotas (ADR 0019, 0020)
# --------------------------------------------------------------------------- #


async def get_workspace_ai(ctx: WorkspaceCtx, container: ContainerDep) -> WorkspaceAI:
    """The workspace's AI adapters (its own key or the platform's), metered."""
    return await container.ai_resolver().resolve(ctx.workspace_id, user_id=ctx.user_id)


WorkspaceAIDep = Annotated[WorkspaceAI, Depends(get_workspace_ai)]


def get_billing_service(session: SessionDep, data: DataSessionDep, meta: MetaDep) -> BillingService:
    return BillingService(session, meta, data_session=data)


BillingServiceDep = Annotated[BillingService, Depends(get_billing_service)]


def get_subscription_service(
    session: SessionDep, container: ContainerDep, meta: MetaDep
) -> SubscriptionService:
    return SubscriptionService(
        session,
        container.settings,
        container.billing_gateway,
        meta,
        email=container.email_sender,
        on_plan_change=plan_changed(container),
    )


SubscriptionServiceDep = Annotated[SubscriptionService, Depends(get_subscription_service)]


class Quotas:
    """Admission checks against the workspace's plan. Only platform-billed AI counts."""

    def __init__(self, ctx: WorkspaceContext, ai: WorkspaceAI, billing: BillingService) -> None:
        self._ctx = ctx
        self._ai = ai
        self._billing = billing

    async def answers(self) -> None:
        if self._ai.uses_platform(Capability.CHAT):
            await self._billing.check_ai(
                self._ctx.workspace_id, "chat_tokens", self._ai.entitlements
            )

    async def speech(self) -> None:
        if self._ai.uses_platform(Capability.SPEECH_TO_TEXT) or self._ai.uses_platform(
            Capability.TEXT_TO_SPEECH
        ):
            await self._billing.check_ai(
                self._ctx.workspace_id, "audio_seconds", self._ai.entitlements
            )

    async def upload(self, size: int | None) -> None:
        await self._billing.check_upload(
            self._ctx.workspace_id, self._ai.entitlements, size=size or 0
        )
        if self._ai.uses_platform(Capability.EMBEDDING):
            await self._billing.check_ai(
                self._ctx.workspace_id, "embedding_tokens", self._ai.entitlements
            )

    async def members(self) -> None:
        await self._billing.check_members(self._ctx.workspace_id, self._ai.entitlements)


def get_quotas(ctx: WorkspaceCtx, ai: WorkspaceAIDep, billing: BillingServiceDep) -> Quotas:
    return Quotas(ctx, ai, billing)


QuotasDep = Annotated[Quotas, Depends(get_quotas)]


async def admit_answer(quotas: QuotasDep) -> None:
    await quotas.answers()


async def admit_speech(quotas: QuotasDep) -> None:
    await quotas.speech()


async def admit_member(quotas: QuotasDep) -> None:
    await quotas.members()


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #


def get_document_service(
    session: DataSessionDep, container: ContainerDep, meta: MetaDep, infra: InfrastructureDep
) -> DocumentService:
    return DocumentService(
        session,
        container.settings,
        infra.storage,
        container.malware_scanner,
        meta,
        dispatcher_for(infra, container.job_dispatcher),
    )


def get_collection_service(session: DataSessionDep, meta: MetaDep) -> CollectionService:
    return CollectionService(session, meta)


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]
CollectionServiceDep = Annotated[CollectionService, Depends(get_collection_service)]


def get_processing_queries(session: DataSessionDep) -> ProcessingQueries:
    return ProcessingQueries(session)


ProcessingQueriesDep = Annotated[ProcessingQueries, Depends(get_processing_queries)]


async def get_index_freshness(
    ctx: WorkspaceCtx, session: DataSessionDep, container: ContainerDep
) -> IndexFreshness:
    """Document views flag stale indexes; a broken AI setup must not break those views."""
    try:
        ai = await container.ai_resolver().resolve(ctx.workspace_id)
    except Exception:
        logging.getLogger(__name__).warning("could not resolve the embedding model", exc_info=True)
        return IndexFreshness(session, None)
    if isinstance(ai.embeddings, UnavailableEmbeddings):
        return IndexFreshness(session, None)
    return IndexFreshness(session, ai.embeddings.model)


IndexFreshnessDep = Annotated[IndexFreshness, Depends(get_index_freshness)]


def get_extraction_service(
    session: DataSessionDep, container: ContainerDep, meta: MetaDep
) -> ExtractionService:
    return ExtractionService(session, container.settings, container.extraction(), meta)


ExtractionServiceDep = Annotated[ExtractionService, Depends(get_extraction_service)]


def get_deadline_service(
    data: DataSessionDep, session: SessionDep, meta: MetaDep
) -> DeadlineService:
    return DeadlineService(data, session, meta)


DeadlineServiceDep = Annotated[DeadlineService, Depends(get_deadline_service)]


# --------------------------------------------------------------------------- #
# Search and answers (RAG)
# --------------------------------------------------------------------------- #


def get_retrieval_service(
    session: DataSessionDep, container: ContainerDep, ai: WorkspaceAIDep
) -> RetrievalService:
    return rag_factory.retrieval_service(session, container.settings, ai)


RetrievalServiceDep = Annotated[RetrievalService, Depends(get_retrieval_service)]


def get_rag_orchestrator(
    retrieval: RetrievalServiceDep, container: ContainerDep, ai: WorkspaceAIDep
) -> RAGOrchestrator:
    return rag_factory.rag_orchestrator(
        retrieval, container.settings, ai, container.session_factory
    )


RAGOrchestratorDep = Annotated[RAGOrchestrator, Depends(get_rag_orchestrator)]


def get_public_product_assistant(container: ContainerDep) -> PublicProductAssistant:
    """Public "Ask DocuMind" (ADR 0044): DocuMind's own AI providers, guide and catalog
    only. Built per request; it holds no state of its own."""
    s = container.settings
    rag = rag_factory.visitor_orchestrator(
        s, container.llm_provider, container.embedding_provider, container.session_factory
    )
    return PublicProductAssistant(rag, container.rate_limiter, s)


PublicProductAssistantDep = Annotated[PublicProductAssistant, Depends(get_public_product_assistant)]


async def limit_ai_requests(ctx: WorkspaceCtx, container: ContainerDep) -> None:
    """Per-user budget for embedding/LLM-backed requests (search and answers)."""
    s = container.settings
    await container.rate_limiter.hit(
        "ai:user", str(ctx.user_id), s.rate_limit_ai_per_user, s.rate_limit_ai_window_seconds
    )


async def limit_outbound_checks(ctx: WorkspaceCtx, container: ContainerDep) -> None:
    """Key and infrastructure validation connect to customer-chosen hosts: cap them."""
    s = container.settings
    await container.rate_limiter.hit(
        "outbound:workspace",
        str(ctx.workspace_id),
        s.rate_limit_outbound_checks_per_workspace,
        s.rate_limit_outbound_checks_window_seconds,
    )


# --------------------------------------------------------------------------- #
# Conversations
# --------------------------------------------------------------------------- #


def get_answer_quality_service(session: DataSessionDep) -> AnswerQualityService:
    return AnswerQualityService(session)


AnswerQualityServiceDep = Annotated[AnswerQualityService, Depends(get_answer_quality_service)]


# --------------------------------------------------------------------------- #
# Conversational memory (ADR 0043)
# --------------------------------------------------------------------------- #


def get_memory_service(
    session: DataSessionDep, container: ContainerDep, meta: MetaDep
) -> MemoryService:
    policy = SourceDeletionPolicy(container.settings.learning_source_deletion_policy)
    return MemoryService(session, meta, source_deletion_policy=policy)


def get_feedback_service(session: DataSessionDep, meta: MetaDep) -> FeedbackService:
    return FeedbackService(session, meta)


MemoryServiceDep = Annotated[MemoryService, Depends(get_memory_service)]
FeedbackServiceDep = Annotated[FeedbackService, Depends(get_feedback_service)]


def get_conversation_service(
    session: DataSessionDep,
    container: ContainerDep,
    meta: MetaDep,
    orchestrator: RAGOrchestratorDep,
    infra: InfrastructureDep,
    ai: WorkspaceAIDep,
    memories: MemoryServiceDep,
) -> ConversationService:
    s = container.settings
    capture = recall = None
    if s.learning_enabled:
        capture = LearningCapture(
            session,
            enabled=True,
            refiner=StatementRefiner(ai.llm) if s.learning_model_refinement else None,
            session_factory=infra.data_plane.sessions,
        )
        recall = MemoryRetriever(
            session,
            ai.embeddings,
            max_items=s.memory_context_max_items,
            max_tokens=s.memory_context_max_tokens,
            min_similarity=s.memory_min_similarity,
        )
    runner = ReplyRunner(
        orchestrator,
        ReplyFinalizer(infra.data_plane.sessions),
        container.cancellation,
        StreamOptions(
            heartbeat_seconds=s.chat_stream_heartbeat_seconds,
            cancel_poll_seconds=s.chat_cancel_poll_seconds,
            touch_seconds=max(5.0, s.chat_stream_stale_seconds / 6),
            idle_timeout_seconds=s.chat_stream_idle_seconds,
        ),
    )
    return ConversationService(
        session,
        meta,
        orchestrator=orchestrator,
        runner=runner,
        cancellation=container.cancellation,
        stale_after_seconds=s.chat_stream_stale_seconds,
        capture=capture,
        recall=recall,
        memories=memories,
    )


ConversationServiceDep = Annotated[ConversationService, Depends(get_conversation_service)]


# --------------------------------------------------------------------------- #
# DocuMind Sign (ADR 0041)
# --------------------------------------------------------------------------- #


async def entitlements_for(
    container: Container, session: AsyncSession, workspace_id: uuid.UUID
) -> Entitlements:
    if container.entitlements is not None:
        return await container.entitlements.entitlements(workspace_id)
    return await BillingService(session).entitlements(workspace_id)


def signing_dispatch(container: Container) -> SigningDispatch:
    return cast(SigningDispatch, container.signing_dispatch) or NoDispatch()


async def get_agreement_service(
    ctx: WorkspaceCtx,
    data: DataSessionDep,
    control: SessionDep,
    container: ContainerDep,
    infra: InfrastructureDep,
    meta: MetaDep,
) -> AgreementService:
    return AgreementService(
        data,
        control,
        settings=container.settings,
        storage=infra.storage,
        entitlements=await entitlements_for(container, control, ctx.workspace_id),
        processing_mode=infra.config.processing.mode,
        dispatch=signing_dispatch(container),
        limiter=container.rate_limiter,
        meta=meta,
    )


AgreementServiceDep = Annotated[AgreementService, Depends(get_agreement_service)]
