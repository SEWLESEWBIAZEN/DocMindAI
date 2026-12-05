"""Retrieval-augmented answers: (condense) -> retrieve -> build context -> generate -> verify.

Two-step API so callers can do work between retrieval and generation (the
conversation service persists messages there):

- ``prepare()`` authorizes, condenses follow-ups, retrieves and builds the
  context. Errors here are ordinary exceptions raised before anything streams.
- ``generate()`` / ``stream_prepared()`` call the model and verify citations.

``answer()`` and ``stream()`` combine the two for one-shot questions.

When the workspace allows it and a provider is configured, an answer that would
otherwise be ``insufficient_context`` (no passages, or the model sentinel) is
retried once from public web search and marked ``web_grounded`` on success.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any, Literal

from documind.application.ports import (
    ChatMessage,
    LLMDelta,
    LLMProvider,
    LLMUsage,
    WebSearchProvider,
)
from documind.application.rag.condense import QueryCondenser
from documind.application.rag.platform import PlatformKnowledgeSource, PlatformRetrieval
from documind.application.rag.prompting import PromptManager, select_history
from documind.application.rag.retrieval import (
    RetrievalMode,
    RetrievalResult,
    RetrievalService,
    ScopedDocument,
    SearchWarning,
)
from documind.application.rag.web_context import build_web_context
from documind.domain.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationFailedError,
)
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.learning.recall import MemoryContext
from documind.domain.processing.errors import (
    PermanentProcessingError,
    ProcessingError,
    ProviderAccessError,
    TransientProcessingError,
)
from documind.domain.processing.tokens import estimate_tokens
from documind.domain.rag.assembly import (
    AssembledContext,
    AssemblyInput,
    SectionShares,
    assemble_context,
)
from documind.domain.rag.citations import (
    markers_in,
    resolve_citations,
    split_insufficient,
    strip_markers,
    verify_support,
)
from documind.domain.rag.context import build_context
from documind.domain.rag.coverage import wants_document_coverage
from documind.domain.rag.intent import (
    Audience,
    QueryPlan,
    analyze_query,
    user_statements,
    visitor_plan,
)
from documind.domain.rag.models import (
    BuiltContext,
    Citation,
    ContextSource,
    KnowledgeDomain,
    RetrievedChunk,
    SourceKind,
    Turn,
)
from documind.domain.rag.prompts import (
    INSUFFICIENT_CONTEXT_ANSWER,
    INSUFFICIENT_CONTEXT_SENTINEL,
    PLATFORM_NOT_COVERED_ANSWER,
    PROFILE_MISSING_ANSWER,
    VISITOR_NOT_COVERED_ANSWER,
)
from documind.infrastructure.database.repositories.visibility import viewer_of

logger = logging.getLogger(__name__)
#: Structured per-answer trace (ADR 0042): ids, scores and decisions, never document text
#: (unless RAG_TRACE_DEBUG, refused in production).
trace_logger = logging.getLogger("documind.rag.trace")

#: ADR 0044: a cited guide passage left the active guide while the answer was written.
PLATFORM_CHANGED_WARNING = "platform_knowledge_changed"

AnswerStatus = Literal["grounded", "insufficient_context", "web_grounded"]


@dataclass(frozen=True, slots=True)
class AnswerUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    embedding_tokens: int = 0


@dataclass(frozen=True, slots=True)
class RagAnswer:
    answer: str
    status: AnswerStatus
    citations: tuple[Citation, ...]
    sources: tuple[ContextSource, ...]
    warnings: tuple[SearchWarning, ...]
    model: str | None  # None when no model was called
    prompt_version: str
    retrieval_mode: RetrievalMode
    usage: AnswerUsage
    retrieval_query: str = ""
    invalid_citations: int = 0
    latency_ms: int = 0
    #: ADR 0042: the detected intent and which knowledge sections fed the answer.
    intent: str = "document_content_qa"
    #: Citations removed because the cited passage shares nothing with the claim.
    unsupported_citations: int = 0
    #: ADR 0044: the knowledge domains this question was routed to.
    domains: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AnswerDelta:
    text: str


@dataclass(frozen=True, slots=True)
class AnswerCompleted:
    """Final, verified answer. Its text replaces the streamed deltas, which
    can still contain citation markers that verification removed."""

    result: RagAnswer


AnswerEvent = AnswerDelta | AnswerCompleted


@dataclass(frozen=True, slots=True)
class GenerationOptions:
    max_output_tokens: int
    temperature: float | None
    context_max_tokens: int
    history_max_turns: int = 6
    history_max_tokens: int = 2000
    web_search_max_results: int = 5
    profile_share: float = 0.35
    reference_share: float = 0.45
    trace_debug: bool = False


RecallMemories = Callable[[str, Sequence[float] | None, str], Awaitable[MemoryContext | None]]


@dataclass(frozen=True, slots=True)
class AnswerRequest:
    question: str
    document_ids: Sequence[uuid.UUID] | None = None
    collection_ids: Sequence[uuid.UUID] | None = None
    top_k: int | None = None
    history: Sequence[Turn] = ()
    allow_web_search: bool = False
    #: Saved knowledge and memories chosen for this answer (ADR 0043), if any.
    memory: MemoryContext | None = None
    #: Recalls memories by meaning once the search query is known: called with the
    #: (condensed) query, its embedding when retrieval made one, and the embedding
    #: model. Its result replaces ``memory``.
    recall: RecallMemories | None = None
    #: ADR 0044: a website ``visitor`` (no account) is answered from DocuMind's own
    #: guide and plan catalog only, in the visitor presentation.
    audience: Audience = "member"


@dataclass(slots=True)
class PreparedAnswer:
    question: str
    retrieval_query: str
    retrieval: RetrievalResult
    context: BuiltContext
    history: list[Turn]
    condense_usage: LLMUsage = field(default_factory=LLMUsage)
    started: float = field(default_factory=time.monotonic)
    scope_documents: tuple[ScopedDocument, ...] = ()
    allow_web_search: bool = False
    used_web_search: bool = False
    memory: MemoryContext | None = None
    plan: QueryPlan | None = None
    assembled: AssembledContext | None = None
    workspace_id: uuid.UUID | None = None
    #: ADR 0044: how platform knowledge was searched, when it was.
    platform: PlatformRetrieval | None = None
    #: Source numbers of guide passages no longer in the active guide when the answer
    #: finished (the page was re-indexed or retired meanwhile): not citable.
    withdrawn: frozenset[int] = frozenset()
    audience: Audience = "member"


def _without_sentinel(text: str) -> str:
    """Drop a leading sentinel but keep trailing whitespace (more deltas follow)."""
    head = text.lstrip()
    if head.startswith(INSUFFICIENT_CONTEXT_SENTINEL):
        return head[len(INSUFFICIENT_CONTEXT_SENTINEL) :].lstrip()
    return text


def _llm_unavailable(exc: ProcessingError) -> ServiceUnavailableError:
    if isinstance(exc, ProviderAccessError):
        return ServiceUnavailableError(exc.message, code=exc.code)
    return ServiceUnavailableError(
        "The answer service is temporarily unavailable. Please try again.",
        code=getattr(exc, "code", "llm_unavailable"),
    )


def _today() -> date:
    return datetime.now(UTC).date()


def has_context(prep: PreparedAnswer) -> bool:
    """Something for the model to answer from: passages, or (for questions about the
    documents themselves, which match no passage) the list of documents, or saved
    workspace knowledge relevant to the question. Personal memories alone are not:
    they shape how to answer, not what."""
    if prep.context.sources:
        return True
    if prep.used_web_search:
        return False
    return bool(prep.retrieval.library) or bool(prep.memory and prep.memory.workspace)


class RAGOrchestrator:
    def __init__(
        self,
        retrieval: RetrievalService,
        llm: LLMProvider,
        options: GenerationOptions,
        prompts: PromptManager | None = None,
        condenser: QueryCondenser | None = None,
        web_search: WebSearchProvider | None = None,
        platform: PlatformKnowledgeSource | None = None,
    ) -> None:
        self._retrieval = retrieval
        self._llm = llm
        self._options = options
        self._prompts = prompts or PromptManager()
        self._condenser = condenser or QueryCondenser(
            llm, enabled=True, temperature=options.temperature
        )
        self._web = web_search
        self._platform = platform

    @property
    def prompt_version(self) -> str:
        return self._prompts.version

    async def prepare(self, ctx: WorkspaceContext, request: AnswerRequest) -> PreparedAnswer:
        ctx.require(Permission.CONVERSATIONS_USE)
        started = time.monotonic()
        question = " ".join(request.question.split())
        history = select_history(
            request.history,
            max_turns=self._options.history_max_turns,
            max_tokens=self._options.history_max_tokens,
        )
        condensed = await self._condenser.condense(history, question) if question else None
        query = condensed.query if condensed else question
        cover = wants_document_coverage(question)
        plan = analyze_query(question, history)
        visitor = request.audience == "visitor"
        if visitor:
            # Nothing of any customer exists for a visitor: DocuMind's own knowledge only.
            plan = visitor_plan(question, plan)
        # ADR 0044: the plan decides which knowledge domains are searched, before any
        # search runs. A question about DocuMind itself never searches the customer's
        # documents (they are not evidence about the product), and a question about
        # the customer's documents never searches DocuMind's guide.
        if plan.searches(KnowledgeDomain.USER_DOCUMENTS):
            retrieval = await self._retrieval.retrieve(
                ctx,
                query,
                top_k=request.top_k,
                document_ids=request.document_ids,
                collection_ids=request.collection_ids,
                cover_all_documents=cover,
                plan=plan,
            )
        else:
            retrieval = await self._retrieval.embed_query(query)
        platform: PlatformRetrieval | None = None
        if plan.platform:
            platform = await self._search_platform(ctx, query, retrieval, plan)
        memory = None if visitor else request.memory
        wants_memory = plan.searches(KnowledgeDomain.ORGANIZATION_KNOWLEDGE) or plan.searches(
            KnowledgeDomain.PERSONAL_MEMORY
        )
        if not wants_memory:
            memory = None
        elif request.recall is not None and not visitor:
            # The same query and vector as the document search: memories are part
            # of what the assistant knows, found by meaning like passages are.
            memory = await request.recall(query, retrieval.query_vector, retrieval.embedding_model)
        if memory is not None and not plan.searches(KnowledgeDomain.PERSONAL_MEMORY):
            memory = replace(memory, personal=())
        platform_chunks = list(platform.chunks) if platform else []
        assembled: AssembledContext | None = None
        if retrieval.lanes is not None:
            lanes = retrieval.lanes
            assembled = assemble_context(
                AssemblyInput(
                    profile=lanes.profile_chunks,
                    reference=lanes.reference_chunks,
                    other=(*lanes.other_chunks, *platform_chunks),
                    statements=user_statements(question, history),
                    profile_status=lanes.profile.status,
                    profile_titles=lanes.profile.titles,
                    notes=lanes.profile.notes,
                ),
                max_tokens=self._options.context_max_tokens,
                today=_today(),
                shares=SectionShares(
                    profile=self._options.profile_share,
                    reference=self._options.reference_share,
                    other=max(
                        0.0, 1.0 - self._options.profile_share - self._options.reference_share
                    ),
                ),
            )
            context = assembled.context
        else:
            cover_ids = [d.id for d in retrieval.scoped_documents] or None
            # Mixed questions keep the customer's passages first; their order (and
            # any coverage of every document) is unchanged by the guide's.
            chunks: list[RetrievedChunk] = [*retrieval.chunks, *platform_chunks]
            context = build_context(
                chunks,
                max_tokens=self._options.context_max_tokens,
                cover_document_ids=cover_ids,
            )
        return PreparedAnswer(
            question=question,
            retrieval_query=query,
            retrieval=retrieval,
            context=context,
            history=history,
            condense_usage=condensed.usage if condensed else LLMUsage(),
            started=started,
            scope_documents=retrieval.scoped_documents,
            allow_web_search=request.allow_web_search and not visitor,
            memory=memory,
            plan=plan,
            assembled=assembled,
            workspace_id=ctx.workspace_id,
            platform=platform,
            audience=request.audience,
        )

    async def _search_platform(
        self,
        ctx: WorkspaceContext,
        query: str,
        retrieval: RetrievalResult,
        plan: QueryPlan,
    ) -> PlatformRetrieval:
        if self._platform is None:
            retrieval.warnings.append(
                SearchWarning(
                    "platform_knowledge_unavailable",
                    "DocuMind's product guide isn't available here.",
                )
            )
            return PlatformRetrieval((), "unavailable")
        found = await self._platform.retrieve(
            ctx,
            query,
            query_vector=retrieval.query_vector,
            embedding_model=retrieval.embedding_model,
            plan_catalog=plan.plan_catalog,
        )
        if found.mode == "unavailable":
            retrieval.warnings.append(
                SearchWarning(
                    "platform_knowledge_unavailable",
                    "DocuMind's product guide couldn't be searched just now.",
                )
            )
        return found

    def _finish(
        self,
        prep: PreparedAnswer,
        raw: str,
        *,
        model: str | None,
        usage: LLMUsage | None,
    ) -> RagAnswer:
        insufficient, body = split_insufficient(raw)
        if model is None:  # nothing retrieved; the model was never called
            insufficient, body = True, ""
        # A marker for a withdrawn source counts as invalid and is removed.
        citable = tuple(s for s in prep.context.sources if s.number not in prep.withdrawn)
        supported = verify_support(body, citable)
        resolved = resolve_citations(supported.text, citable, prep.question)
        warnings = list(prep.retrieval.warnings)
        declined = False
        # ADR 0044: a guide passage cited by the model left the active guide before the
        # answer finished. A platform-only answer with nothing citable left is declined
        # rather than shown as a grounded fact about DocuMind.
        cited_withdrawn = bool(prep.withdrawn) and any(
            n in prep.withdrawn for n in markers_in(body)
        )
        if cited_withdrawn:
            warnings.append(
                SearchWarning(
                    PLATFORM_CHANGED_WARNING,
                    "DocuMind's product guide was updated while this answer was written; "
                    "a passage it cited is no longer current. Ask again for the latest guide.",
                )
            )
            if prep.plan is not None and prep.plan.platform_only and not resolved.citations:
                insufficient = declined = True
        if insufficient:
            # No citations on a "not in the documents" answer, so no markers either: the
            # real model sometimes still writes [1] after the sentinel.
            fallback = INSUFFICIENT_CONTEXT_ANSWER
            if prep.audience == "visitor":
                fallback = VISITOR_NOT_COVERED_ANSWER
            elif prep.plan is not None and prep.plan.platform_only:
                fallback = PLATFORM_NOT_COVERED_ANSWER
            elif model is None and prep.plan is not None and prep.plan.personal:
                fallback = PROFILE_MISSING_ANSWER
            text = fallback if declined else (strip_markers(resolved.text) or fallback)
            citations: tuple[Citation, ...] = ()
            status: AnswerStatus = "insufficient_context"
        elif prep.used_web_search:
            text, citations = resolved.text, resolved.citations
            status = "web_grounded"
        else:
            text, citations = resolved.text, resolved.citations
            status = "grounded"
        result = RagAnswer(
            answer=text,
            status=status,
            citations=citations,
            sources=prep.context.sources,
            warnings=tuple(warnings),
            model=model,
            prompt_version=(
                self._prompts.web_version
                if prep.used_web_search
                else self._prompts.version_for(prep.memory, prep.context, prep.audience)
            ),
            retrieval_mode=prep.retrieval.mode,
            usage=AnswerUsage(
                input_tokens=(usage.input_tokens if usage else 0)
                + prep.condense_usage.input_tokens,
                output_tokens=(usage.output_tokens if usage else 0)
                + prep.condense_usage.output_tokens,
                embedding_tokens=prep.retrieval.query_tokens,
            ),
            retrieval_query=prep.retrieval_query,
            invalid_citations=resolved.invalid_markers,
            latency_ms=round((time.monotonic() - prep.started) * 1000),
            intent=prep.plan.intent.value if prep.plan else "document_content_qa",
            unsupported_citations=supported.removed,
            domains=tuple(sorted(d.value for d in prep.plan.domains)) if prep.plan else (),
        )
        self._trace(prep, result)
        return result

    def _trace(self, prep: PreparedAnswer, result: RagAnswer) -> None:
        """One structured log line per answer: decisions, ids and scores, no text."""
        if not trace_logger.isEnabledFor(logging.INFO):
            return
        lanes = prep.retrieval.lanes
        sections = prep.assembled.sections if prep.assembled else {}
        number_of = {s.number: s.chunk for s in prep.context.sources}
        data: dict[str, Any] = {
            "workspace_id": str(prep.workspace_id) if prep.workspace_id else None,
            "intent": result.intent,
            "needs": sorted(n.value for n in prep.plan.needs) if prep.plan else [],
            "follow_up": bool(prep.plan and prep.plan.follow_up),
            "domains": list(result.domains),
            "plan_catalog": bool(prep.plan and prep.plan.plan_catalog),
            "platform_mode": prep.platform.mode if prep.platform else None,
            # ADR 0044 decision 1: a world-knowledge question the documents didn't
            # answer. Recorded only; it was declined or sent to web search as before.
            "general_knowledge": bool(
                prep.plan and prep.plan.general_knowledge and result.status != "grounded"
            ),
            "profile_status": lanes.profile.status if lanes else None,
            "profile_documents": [str(d) for d in lanes.profile.document_ids] if lanes else [],
            "sources": [
                {
                    "n": s.number,
                    "domain": s.chunk.domain.value,
                    "source_ref": s.chunk.source_ref,
                    "document_id": str(s.chunk.document_id),
                    "chunk_id": str(s.chunk.chunk_id),
                    "score": round(s.chunk.score, 4),
                    "section": next((k for k, v in sections.items() if s.number in v), "ranked"),
                }
                for s in prep.context.sources
            ],
            "context_tokens": prep.context.token_count,
            "withdrawn_sources": sorted(prep.withdrawn),
            "facts": [
                {"field": f.field, "status": f.status.value, "source": f.source_number}
                for f in (prep.assembled.facts if prep.assembled else ())
            ],
            "conflicts": [c.field for c in (prep.assembled.conflicts if prep.assembled else ())],
            "prompt_version": result.prompt_version,
            "model": result.model,
            "status": result.status,
            "citations": [c.number for c in result.citations],
            "invalid_citations": result.invalid_citations,
            "unsupported_citations": result.unsupported_citations,
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "latency_ms": result.latency_ms,
        }
        if self._options.trace_debug:  # synthetic data only; refused in production
            data["signals"] = list(prep.plan.signals) if prep.plan else []
            data["excerpts"] = {n: " ".join(c.text.split())[:160] for n, c in number_of.items()}
        trace_logger.info("rag answer", extra={"rag": data})

    def _messages(self, prep: PreparedAnswer) -> list[ChatMessage]:
        if prep.used_web_search:
            return self._prompts.web_answer_messages(prep.question, prep.context, prep.history)
        return self._prompts.answer_messages(
            prep.question,
            prep.context,
            prep.history,
            scope_titles=tuple(d.title for d in prep.scope_documents),
            library=prep.retrieval.library,
            library_total=prep.retrieval.library_total,
            memory=prep.memory,
            audience=prep.audience,
        )

    def _can_web_fallback(self, prep: PreparedAnswer) -> bool:
        # Never for a question about DocuMind itself: web pages about "DocuMind" may
        # be about something else, and product facts come only from the guide.
        if prep.plan is not None and prep.plan.platform_only:
            return False
        return prep.allow_web_search and not prep.used_web_search and self._web is not None

    async def _apply_web_fallback(self, prep: PreparedAnswer) -> bool:
        """Replace document context with public web hits when the workspace allows it."""
        if not self._can_web_fallback(prep):
            return False
        web = self._web
        if web is None:  # pragma: no cover - guarded by _can_web_fallback
            return False
        query = prep.retrieval_query or prep.question
        try:
            hits = await web.search(query, limit=self._options.web_search_max_results)
        except PermanentProcessingError as exc:
            prep.retrieval.warnings.append(
                SearchWarning(
                    "web_search_empty",
                    getattr(exc, "message", None) or str(exc) or "Web search returned no results.",
                )
            )
            return False
        except (TransientProcessingError, ProcessingError) as exc:
            logger.warning("Web search fallback failed: %s", exc)
            prep.retrieval.warnings.append(
                SearchWarning(
                    "web_search_unavailable",
                    "Web search is temporarily unavailable; answering from documents only.",
                )
            )
            return False
        if not hits:
            prep.retrieval.warnings.append(
                SearchWarning("web_search_empty", "Web search returned no results.")
            )
            return False
        prep.context = build_web_context(hits, max_tokens=self._options.context_max_tokens)
        if not prep.context.sources:
            return False
        prep.used_web_search = True
        prep.retrieval.warnings.append(
            SearchWarning(
                "web_search_used",
                "Documents did not answer this; the reply draws on public web results.",
            )
        )
        return True

    async def generate(self, prep: PreparedAnswer) -> RagAnswer:
        if not has_context(prep):
            if await self._apply_web_fallback(prep):
                return await self._generate_once(prep)
            return self._finish(prep, "", model=None, usage=None)
        result = await self._generate_once(prep)
        if result.status == "insufficient_context" and await self._apply_web_fallback(prep):
            return await self._generate_once(prep)
        return result

    async def _generate_once(self, prep: PreparedAnswer) -> RagAnswer:
        if not has_context(prep):
            return self._finish(prep, "", model=None, usage=None)
        try:
            result = await self._llm.generate(
                self._messages(prep),
                max_output_tokens=self._options.max_output_tokens,
                temperature=self._options.temperature,
            )
        except ProcessingError as exc:
            raise _llm_unavailable(exc) from exc
        await self._check_guide_versions(prep)
        return self._finish(prep, result.text, model=result.model, usage=result.usage)

    async def _check_guide_versions(self, prep: PreparedAnswer) -> None:
        """ADR 0044: a guide citation is accepted only if its passage is still part of
        the active guide. Customer documents and the catalog aren't affected."""
        if self._platform is None:
            return
        guide = {
            s.number: s.chunk.chunk_id
            for s in prep.context.sources
            if s.chunk.kind is SourceKind.PRODUCT_GUIDE
        }
        if not guide:
            return
        active = await self._platform.active_chunks(list(guide.values()))
        prep.withdrawn = frozenset(n for n, cid in guide.items() if cid not in active)

    async def stream_prepared(self, prep: PreparedAnswer) -> AsyncIterator[AnswerEvent]:
        """Stream answer text, then one ``AnswerCompleted`` with the verified result.

        The beginning of the output is buffered until it can no longer be the
        insufficient-context sentinel, so the sentinel itself is never shown.
        Model failures raise ``ServiceUnavailableError`` from the iterator.

        If the model hits the output-token limit mid-answer (``finish_reason=length``),
        we request one continuation so answers are less likely to stop mid-sentence.

        If web search is allowed and the documents are insufficient, the first
        attempt is held (not shown). As soon as the insufficient-context sentinel
        is confirmed, generation stops and we retry once from the web — we do not
        wait for the rest of the unused document answer.
        """
        if not has_context(prep) and not await self._apply_web_fallback(prep):
            final = self._finish(prep, "", model=None, usage=None)
            yield AnswerDelta(final.answer)
            yield AnswerCompleted(final)
            return

        hold_for_web = self._can_web_fallback(prep)
        async for event in self._stream_model(prep, hold_insufficient=hold_for_web):
            if isinstance(event, AnswerCompleted):
                final = event.result
                if final.status == "insufficient_context" and await self._apply_web_fallback(prep):
                    async for web_event in self._stream_model(prep, hold_insufficient=False):
                        yield web_event
                    return
                if not hold_for_web or final.status != "insufficient_context":
                    # Grounded (or web) path already streamed deltas inside _stream_model
                    # when hold_insufficient was false, or when the answer wasn't the sentinel.
                    yield event
                    return
                # Held insufficient text: emit the verified insufficient answer once.
                yield AnswerDelta(final.answer)
                yield event
                return
            yield event

    async def _stream_model(
        self, prep: PreparedAnswer, *, hold_insufficient: bool
    ) -> AsyncIterator[AnswerEvent]:
        if not has_context(prep):
            final = self._finish(prep, "", model=None, usage=None)
            yield AnswerDelta(final.answer)
            yield AnswerCompleted(final)
            return
        raw: list[str] = []
        pending = ""
        decided = False
        emitted = False
        insufficient_prefix = False
        usage: LLMUsage | None = None
        model = self._llm.model
        finish_reason: str | None = None
        try:
            async for event in self._llm.stream(
                self._messages(prep),
                max_output_tokens=self._options.max_output_tokens,
                temperature=self._options.temperature,
            ):
                if not isinstance(event, LLMDelta):
                    usage, model = event.usage, event.model
                    finish_reason = event.finish_reason
                    continue
                raw.append(event.text)
                if decided:
                    if event.text and not (hold_insufficient and insufficient_prefix):
                        emitted = True
                        yield AnswerDelta(event.text)
                    continue
                pending += event.text
                head = pending.lstrip()
                if len(head) < len(INSUFFICIENT_CONTEXT_SENTINEL) and (
                    INSUFFICIENT_CONTEXT_SENTINEL.startswith(head)
                ):
                    continue  # could still become the sentinel
                decided = True
                if head.startswith(INSUFFICIENT_CONTEXT_SENTINEL):
                    insufficient_prefix = True
                    if hold_insufficient:
                        # Stop the unused document answer immediately and let the
                        # caller fall through to web search.
                        break
                visible = _without_sentinel(pending)
                if visible and not (hold_insufficient and insufficient_prefix):
                    emitted = True
                    yield AnswerDelta(visible)
            # One continuation when the first pass ran out of output tokens.
            text_so_far = _without_sentinel("".join(raw))
            if (
                finish_reason == "length"
                and decided
                and text_so_far
                and not text_so_far.lstrip().startswith(INSUFFICIENT_CONTEXT_SENTINEL)
            ):
                cont_messages = [
                    *self._messages(prep),
                    ChatMessage(role="assistant", content=text_so_far),
                    ChatMessage(
                        role="user",
                        content=(
                            "Continue the answer exactly where you left off. "
                            "Do not repeat earlier text. Keep the same citation style."
                        ),
                    ),
                ]
                async for event in self._llm.stream(
                    cont_messages,
                    max_output_tokens=self._options.max_output_tokens,
                    temperature=self._options.temperature,
                ):
                    if not isinstance(event, LLMDelta):
                        if usage is None:
                            usage = event.usage
                        else:
                            usage = LLMUsage(
                                input_tokens=usage.input_tokens + event.usage.input_tokens,
                                output_tokens=usage.output_tokens + event.usage.output_tokens,
                            )
                        model = event.model or model
                        continue
                    if not event.text:
                        continue
                    raw.append(event.text)
                    emitted = True
                    yield AnswerDelta(event.text)
        except ProcessingError as exc:
            raise _llm_unavailable(exc) from exc
        text = "".join(raw)
        if usage is None:
            usage = LLMUsage(output_tokens=estimate_tokens(text))
        await self._check_guide_versions(prep)
        final = self._finish(prep, text, model=model, usage=usage)
        if not emitted and not (hold_insufficient and final.status == "insufficient_context"):
            yield AnswerDelta(final.answer)
        yield AnswerCompleted(final)

    async def summarize(
        self,
        ctx: WorkspaceContext,
        document_id: uuid.UUID,
        *,
        page_start: int | None = None,
        page_end: int | None = None,
    ) -> RagAnswer:
        """Summarize a document (or a page range) for reading mode, with citations.

        The context is the requested passages in reading order rather than
        search results, so the summary covers exactly what the reader is on.
        """
        ctx.require(Permission.CONVERSATIONS_USE)
        ctx.require(Permission.DOCUMENTS_READ)
        started = time.monotonic()
        if page_start is not None and page_end is not None and page_end < page_start:
            raise ValidationFailedError("The last page must not be before the first page.")
        repo = self._retrieval.repository
        found = await repo.documents(ctx.workspace_id, {document_id}, viewer=viewer_of(ctx))
        doc = found.get(document_id)
        if doc is None:
            raise NotFoundError("Document not found.")
        if doc.archived or doc.status != "ready":
            raise ConflictError(
                "Only ready, non-archived documents can be summarized.", code="document_not_ready"
            )
        chunks = await repo.document_chunks(
            ctx.workspace_id,
            document_id,
            page_start=page_start,
            page_end=page_end,
            limit=200,
            viewer=viewer_of(ctx),
        )
        context = build_context(chunks, max_tokens=self._options.context_max_tokens)
        if page_start is None:
            scope = "this document"
        elif page_end is None or page_end == page_start:
            scope = f"page {page_start}"
        else:
            scope = f"pages {page_start} to {page_end}"
        question = f"Summarize the key points of {scope}."
        warnings: list[SearchWarning] = []
        if context.dropped:
            warnings.append(
                SearchWarning(
                    "summary_partial",
                    "This part is long; the summary covers its beginning. Choose fewer pages.",
                    document_id,
                )
            )
        prep = PreparedAnswer(
            question=question,
            retrieval_query=question,
            retrieval=RetrievalResult(chunks, warnings, "vector", "", 0),
            context=context,
            history=[],
            started=started,
        )
        return await self.generate(prep)

    async def answer(
        self,
        ctx: WorkspaceContext,
        question: str,
        *,
        document_ids: Sequence[uuid.UUID] | None = None,
        collection_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> RagAnswer:
        request = AnswerRequest(
            question,
            document_ids,
            collection_ids,
            top_k,
            allow_web_search=ctx.web_search_enabled,
        )
        return await self.generate(await self.prepare(ctx, request))

    async def stream(
        self,
        ctx: WorkspaceContext,
        question: str,
        *,
        document_ids: Sequence[uuid.UUID] | None = None,
        collection_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> AsyncIterator[AnswerEvent]:
        """Authorize and retrieve now; return the event stream for generation."""
        request = AnswerRequest(
            question,
            document_ids,
            collection_ids,
            top_k,
            allow_web_search=ctx.web_search_enabled,
        )
        return self.stream_prepared(await self.prepare(ctx, request))
