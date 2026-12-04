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
from dataclasses import dataclass, field
from typing import Literal

from documind.application.ports import (
    ChatMessage,
    LLMDelta,
    LLMProvider,
    LLMUsage,
    WebSearchProvider,
)
from documind.application.rag.condense import QueryCondenser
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
from documind.domain.rag.citations import resolve_citations, split_insufficient, strip_markers
from documind.domain.rag.context import build_context
from documind.domain.rag.coverage import wants_document_coverage
from documind.domain.rag.models import BuiltContext, Citation, ContextSource, Turn
from documind.domain.rag.prompts import (
    INSUFFICIENT_CONTEXT_ANSWER,
    INSUFFICIENT_CONTEXT_SENTINEL,
)
from documind.infrastructure.database.repositories.visibility import viewer_of

logger = logging.getLogger(__name__)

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


RecallMemories = Callable[[str, Sequence[float] | None, str], Awaitable[MemoryContext | None]]


@dataclass(frozen=True, slots=True)
class AnswerRequest:
    question: str
    document_ids: Sequence[uuid.UUID] | None = None
    collection_ids: Sequence[uuid.UUID] | None = None
    top_k: int | None = None
    history: Sequence[Turn] = ()
    allow_web_search: bool = False
    #: Saved knowledge and memories chosen for this answer (ADR 0042), if any.
    memory: MemoryContext | None = None
    #: Recalls memories by meaning once the search query is known: called with the
    #: (condensed) query, its embedding when retrieval made one, and the embedding
    #: model. Its result replaces ``memory``.
    recall: RecallMemories | None = None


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
    ) -> None:
        self._retrieval = retrieval
        self._llm = llm
        self._options = options
        self._prompts = prompts or PromptManager()
        self._condenser = condenser or QueryCondenser(
            llm, enabled=True, temperature=options.temperature
        )
        self._web = web_search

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
        retrieval = await self._retrieval.retrieve(
            ctx,
            query,
            top_k=request.top_k,
            document_ids=request.document_ids,
            collection_ids=request.collection_ids,
            cover_all_documents=cover,
        )
        memory = request.memory
        if request.recall is not None:
            # The same query and vector as the document search: memories are part
            # of what the assistant knows, found by meaning like passages are.
            memory = await request.recall(query, retrieval.query_vector, retrieval.embedding_model)
        cover_ids = [d.id for d in retrieval.scoped_documents] or None
        context = build_context(
            retrieval.chunks,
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
            allow_web_search=request.allow_web_search,
            memory=memory,
        )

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
        resolved = resolve_citations(body, prep.context.sources, prep.question)
        if insufficient:
            # No citations on a "not in the documents" answer, so no markers either: the
            # real model sometimes still writes [1] after the sentinel.
            text = strip_markers(resolved.text) or INSUFFICIENT_CONTEXT_ANSWER
            citations: tuple[Citation, ...] = ()
            status: AnswerStatus = "insufficient_context"
        elif prep.used_web_search:
            text, citations = resolved.text, resolved.citations
            status = "web_grounded"
        else:
            text, citations = resolved.text, resolved.citations
            status = "grounded"
        return RagAnswer(
            answer=text,
            status=status,
            citations=citations,
            sources=prep.context.sources,
            warnings=tuple(prep.retrieval.warnings),
            model=model,
            prompt_version=(
                self._prompts.web_version
                if prep.used_web_search
                else self._prompts.version_for(prep.memory)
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
        )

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
        )

    def _can_web_fallback(self, prep: PreparedAnswer) -> bool:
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
        return self._finish(prep, result.text, model=result.model, usage=result.usage)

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
