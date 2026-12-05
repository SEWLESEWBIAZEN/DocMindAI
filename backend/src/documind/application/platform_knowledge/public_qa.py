"""Ask DocuMind from the public website, before signing up (ADR 0044).

A visitor has no account, workspace, documents or memories. Their questions go
through the same answering pipeline as members' questions, restricted to the
only knowledge that exists for them: DocuMind's product guide and plan catalog.

* **Nothing of any customer is reachable.** The document search is replaced by a
  query embedder that holds no documents; the plan is forced to platform knowledge
  only; memory, web search and the workspace's own plan are never used.
* **DocuMind pays, so it is bounded.** Per-IP limits (short window and per day) and
  a global daily cap; these scopes fail closed when the shared counter is down.
  Questions and answers are not stored, and nothing about the visitor is logged
  beyond what the answer trace already records (ids and scores, no text).
* **Same honesty.** The platform rules (keep status words, no upgrades, prices only
  from the catalog, no legal claims, decline when not covered) apply unchanged; the
  visitor rules only change how the answer is written.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from documind.application.ports import EmbeddingProvider, RateLimiter
from documind.application.rag.orchestrator import AnswerRequest, RagAnswer, RAGOrchestrator
from documind.application.rag.retrieval import RetrievalResult
from documind.core.config import Settings
from documind.domain.errors import NotFoundError, ValidationFailedError
from documind.domain.identity.permissions import Permission, RoleKey
from documind.domain.identity.policies import WorkspaceContext, WorkspaceKind
from documind.domain.processing.errors import ProcessingError
from documind.domain.rag.models import Turn

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 500
MAX_HISTORY_TURNS = 3
MAX_HISTORY_ANSWER_CHARS = 1500

#: Rate-limit scopes; also in the limiter's fail-closed set (they cost money).
SCOPE_IP = "public_qa:ip"
SCOPE_IP_DAY = "public_qa:ip_day"
SCOPE_ALL = "public_qa:all"
DAY_SECONDS = 86_400

#: Nobody: no workspace, user or member. Only asking is permitted, and ``public_only``
#: keeps any workspace-specific source (the workspace's plan) out.
_NOBODY = uuid.UUID(int=0)


def visitor_context() -> WorkspaceContext:
    return WorkspaceContext(
        workspace_id=_NOBODY,
        workspace_kind=WorkspaceKind.PERSONAL,
        user_id=_NOBODY,
        member_id=_NOBODY,
        role=RoleKey.VIEWER,
        permissions=frozenset({Permission.CONVERSATIONS_USE}),
        public_only=True,
    )


def public_qa_enabled(settings: Settings) -> bool:
    """On only while its limits apply: with rate limiting switched off, nothing would bound
    what anonymous visitors cost, so asking is off too."""
    return settings.public_product_qa_enabled and settings.rate_limit_enabled


class VisitorQueryEmbedder:
    """Stands in for document search: a visitor has no documents. It only embeds the
    question with DocuMind's own embedder, so the guide can be searched by meaning."""

    def __init__(self, embedder: EmbeddingProvider) -> None:
        self._embedder = embedder

    async def embed_query(self, query: str) -> RetrievalResult:
        query = " ".join(query.split())
        try:
            batch = await self._embedder.embed([query])
        except ProcessingError as exc:
            logger.warning("visitor query embedding failed; keyword search only: %s", exc.code)
            return RetrievalResult([], [], "hybrid", self._embedder.model, 0)
        return RetrievalResult(
            [],
            [],
            "hybrid",
            self._embedder.model,
            batch.input_tokens,
            query_vector=tuple(batch.vectors[0]),
        )

    async def retrieve(self, ctx: WorkspaceContext, query: str, **_: object) -> RetrievalResult:
        # Never routed here (the visitor plan has no document domain); empty if it were.
        return await self.embed_query(query)


@dataclass(frozen=True, slots=True)
class VisitorTurn:
    question: str
    answer: str


class PublicProductAssistant:
    def __init__(self, rag: RAGOrchestrator, limiter: RateLimiter, settings: Settings) -> None:
        self._rag = rag
        self._limiter = limiter
        self._settings = settings

    @property
    def enabled(self) -> bool:
        return public_qa_enabled(self._settings)

    async def ask(self, question: str, history: Sequence[VisitorTurn], *, client: str) -> RagAnswer:
        if not self.enabled:
            raise NotFoundError("Asking about DocuMind isn't available here.", code="not_available")
        text = " ".join(question.split())
        if len(text) < 3:
            raise ValidationFailedError("Ask a question about DocuMind.", code="empty_question")
        if len(text) > MAX_QUESTION_CHARS:
            raise ValidationFailedError(
                f"Questions are limited to {MAX_QUESTION_CHARS} characters.",
                code="question_too_long",
            )
        turns = [
            Turn(
                " ".join(t.question.split())[:MAX_QUESTION_CHARS],
                t.answer[:MAX_HISTORY_ANSWER_CHARS],
            )
            for t in list(history)[-MAX_HISTORY_TURNS:]
            if t.question.strip()
        ]
        s = self._settings
        await self._limiter.hit(
            SCOPE_IP, client, s.public_product_qa_per_ip, s.public_product_qa_window_seconds
        )
        await self._limiter.hit(SCOPE_IP_DAY, client, s.public_product_qa_per_ip_daily, DAY_SECONDS)
        await self._limiter.hit(SCOPE_ALL, "all", s.public_product_qa_daily_limit, DAY_SECONDS)
        ctx = visitor_context()
        prep = await self._rag.prepare(
            ctx, AnswerRequest(text, history=tuple(turns), audience="visitor")
        )
        return await self._rag.generate(prep)
