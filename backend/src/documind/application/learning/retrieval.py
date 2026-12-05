"""Pick the memories that may shape one answer (SearchRelevantMemoriesQuery).

Memories are part of what the assistant knows, and are found the way documents
are: **by meaning**. Each memory is embedded with the workspace's own embedding
model (the one documents use, so BYOK and metering apply), and the question is
matched against them by cosine similarity. "How many sign-offs does buying a
laptop need?" recalls "The organization's procurement process requires two
approvals for purchases above 10,000 euros." with no word in common.

Only approved, active, unexpired memories the asker may see are considered, and
only the relevant ones are used, never everything:

* personal answer preferences (length, tone, format) apply to every answer of
  their owner, so they are always included;
* other personal facts and workspace knowledge are included when they are close
  in meaning to the question (``min_similarity``); workspace knowledge is weighted
  by its authority;
* answers posted where others can read them (``public_only``, e.g. Slack
  channels) never use personal memories, and only knowledge visible to the whole
  workspace.

Memories without a vector from the current model (new, or the model changed) are
embedded on the way, a bounded batch at a time. If embedding is unavailable, those
memories fall back to word overlap, so recall degrades instead of failing.

The relational database is the source of truth: the vector is a column of the
memory itself, so a forgotten memory can't linger in a separate index.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict

from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.ai.metering import usage_source
from documind.application.identity.common import utcnow
from documind.application.ports import EmbeddingProvider
from documind.domain.errors import DomainError
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.learning.recall import MemoryContext, RecalledMemory
from documind.domain.learning.text import tokens
from documind.domain.processing.errors import ProcessingError
from documind.domain.processing.tokens import estimate_tokens
from documind.infrastructure.database.models import Memory
from documind.infrastructure.database.repositories.learning import LearningRepository

logger = logging.getLogger(__name__)

#: Personal categories that describe how to answer, not what about.
ALWAYS_APPLY = ("communication_preference", "user_preference", "workflow_preference")
AUTHORITY_WEIGHT = {
    "official_policy": 0.08,
    "approved_decision": 0.06,
    "approved_rule": 0.06,
    "observed_practice": 0.02,
}
#: Words too common in questions to signal relevance on their own (fallback only).
WEAK = frozenset(
    (
        *("document", "documents", "file", "files", "answer", "question", "tell", "know"),
        *("need", "use", "used", "using", "work"),
    )
)


#: Most memories matched by words when the question couldn't be embedded
#: (the per-member and per-workspace limits together).
FALLBACK_LIMIT = 700


class _ScopeArgs(TypedDict):
    owner: uuid.UUID | None
    visibilities: tuple[str, ...]
    now: datetime


@dataclass(frozen=True, slots=True)
class _Scope:
    """Which memories this asker may have recalled."""

    owner: uuid.UUID | None
    visibilities: tuple[str, ...]
    now: datetime

    def kwargs(self) -> _ScopeArgs:
        return {"owner": self.owner, "visibilities": self.visibilities, "now": self.now}


@dataclass(frozen=True, slots=True)
class QueryVector:
    """The question's embedding, when retrieval already computed it."""

    vector: Sequence[float]
    model: str


def _recalled(m: Memory) -> RecalledMemory:
    return RecalledMemory(m.id, m.scope, m.category, m.content, m.authority_level, m.approved_at)


def _overlap(question: set[str], memory: Memory) -> int:
    words = tokens(memory.content) | tokens(memory.memory_key.replace("-", " ").replace(":", " "))
    return len((question - WEAK) & words)


class MemoryRetriever:
    def __init__(
        self,
        session: AsyncSession,
        embedder: EmbeddingProvider | None = None,
        *,
        max_items: int = 8,
        max_tokens: int = 600,
        min_similarity: float = 0.3,
        candidates: int = 24,
        embed_batch: int = 32,
    ) -> None:
        self._repo = LearningRepository(session)
        self._embedder = embedder
        self._max_items = max_items
        self._max_tokens = max_tokens
        self._min_similarity = min_similarity
        self._candidates = candidates
        self._embed_batch = embed_batch

    async def recall(
        self, ctx: WorkspaceContext, question: str, *, query: QueryVector | None = None
    ) -> MemoryContext:
        if not ctx.can(Permission.CONVERSATIONS_USE):
            return MemoryContext()
        now = utcnow()
        owner = None if ctx.public_only else ctx.user_id
        visibilities: tuple[str, ...] = ("workspace",)
        if ctx.can(Permission.KNOWLEDGE_APPROVE) and not ctx.public_only:
            visibilities = ("workspace", "admins")
        scope = _Scope(owner, visibilities, now)

        scored: dict[uuid.UUID, tuple[float, Memory]] = {}

        def consider(score: float, m: Memory) -> None:
            if m.id not in scored or scored[m.id][0] < score:
                scored[m.id] = (score, m)

        # Answer preferences always apply to their owner's answers.
        if owner is not None:
            for m in await self._repo.recallable_by_category(
                ctx.workspace_id, owner, ALWAYS_APPLY, now=now
            ):
                consider(2.0, m)

        # Everything else by meaning.
        unembedded: list[Memory] = []
        vector = await self._question_vector(question, query)
        if vector is not None and self._embedder is not None:
            model = self._embedder.model
            unembedded = await self._embed_pending(ctx, model, scope)
            for m, similarity in await self._repo.nearest_memories(
                ctx.workspace_id, vector, model=model, limit=self._candidates, **scope.kwargs()
            ):
                if similarity < self._min_similarity:
                    continue
                consider(similarity + AUTHORITY_WEIGHT.get(m.authority_level or "", 0.0), m)
        else:
            # No question vector: every recallable memory is matched by words.
            unembedded = await self._repo.memories_to_embed(
                ctx.workspace_id, model="", limit=FALLBACK_LIMIT, **scope.kwargs()
            )

        # Fallback for memories that still have no vector: shared words.
        asked = tokens(question)
        for m in unembedded:
            hits = _overlap(asked, m)
            if hits:
                consider(min(0.99, self._min_similarity + 0.1 * hits), m)

        ranked = sorted(scored.values(), key=lambda p: (-p[0], -p[1].updated_at.timestamp()))
        personal: list[RecalledMemory] = []
        workspace: list[RecalledMemory] = []
        used = 0
        for _, m in ranked:
            cost = estimate_tokens(m.content) + 12
            if len(personal) + len(workspace) >= self._max_items or used + cost > self._max_tokens:
                break
            used += cost
            (personal if m.scope == "personal" else workspace).append(_recalled(m))
        context = MemoryContext(tuple(personal), tuple(workspace))
        await self._repo.mark_used(context.ids, now)
        return context

    # ----------------------------------------------------------------- embedding

    async def _question_vector(
        self, question: str, query: QueryVector | None
    ) -> Sequence[float] | None:
        if self._embedder is None:
            return None
        if query is not None and query.model == self._embedder.model:
            return query.vector  # retrieval already embedded this question
        try:  # attributed to whatever the answer is attributed to
            return (await self._embedder.embed([question])).vectors[0]
        except (ProcessingError, DomainError):
            logger.warning("embedding the question for memory recall failed; using words")
            return None

    async def _embed_pending(
        self, ctx: WorkspaceContext, model: str, scope: _Scope
    ) -> list[Memory]:
        """Embed recallable memories that have no vector from ``model``, a batch at a
        time. Returns the ones still without one (beyond this batch, or embedding
        failed), so they can be matched by words meanwhile."""
        pending = await self._repo.memories_to_embed(
            ctx.workspace_id, model=model, limit=FALLBACK_LIMIT, **scope.kwargs()
        )
        if not pending:
            return []
        batch = pending[: self._embed_batch]
        embedded = await embed_memories(self._repo, self._embedder, batch)
        return [m for m in pending if m.id not in embedded]


async def embed_memories(
    repo: LearningRepository, embedder: EmbeddingProvider | None, memories: Sequence[Memory]
) -> set[uuid.UUID]:
    """Embed ``memories`` (their agent-facing ``content``) in one call and store the
    vectors. Never raises: a memory left without a vector is embedded on a later
    recall, and meanwhile matched by words. Returns the ids that were embedded."""
    if embedder is None or not memories:
        return set()
    try:
        with usage_source("memory_index", memories[0].workspace_id):
            batch = await embedder.embed([m.content for m in memories])
    except (ProcessingError, DomainError):
        logger.warning("embedding %d memories failed; will retry on a later recall", len(memories))
        return set()
    for memory, vector in zip(memories, batch.vectors, strict=True):
        await repo.set_embedding(memory, vector, embedder.model)
    return {m.id for m in memories}
