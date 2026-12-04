"""Pick the memories that may shape one answer (SearchRelevantMemoriesQuery).

Only approved, active, unexpired memories the asker may see are considered, and
only the relevant ones are used, never everything:

* personal response preferences (length, tone, format) apply to every answer of
  their owner, so they are always included;
* other personal context and workspace knowledge are included only when they
  share meaningful words with the question (or its key names the topic);
* answers posted where others can read them (``public_only``, e.g. Slack
  channels) never use personal memories, and only knowledge visible to the whole
  workspace.

The relational database is the source of truth; there is no vector index to keep
in sync, so a forgotten memory can't linger anywhere. Selection is bounded by
item and token budgets.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import utcnow
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.learning.recall import MemoryContext, RecalledMemory
from documind.domain.learning.text import tokens
from documind.domain.processing.tokens import estimate_tokens
from documind.infrastructure.database.models import Memory
from documind.infrastructure.database.repositories.learning import LearningRepository

#: Personal categories that describe how to answer, not what about.
ALWAYS_APPLY = frozenset({"communication_preference", "user_preference", "workflow_preference"})
AUTHORITY_WEIGHT = {
    "official_policy": 0.4,
    "approved_decision": 0.3,
    "approved_rule": 0.3,
    "observed_practice": 0.1,
}
#: Words too common in questions to signal relevance on their own.
WEAK = frozenset(
    [
        "document",
        "documents",
        "file",
        "files",
        "answer",
        "question",
        "tell",
        "know",
        "need",
        "use",
        "used",
        "using",
        "work",
    ]
)


def _recalled(m: Memory) -> RecalledMemory:
    return RecalledMemory(m.id, m.scope, m.category, m.content, m.authority_level, m.approved_at)


def _overlap(question: set[str], memory: Memory) -> int:
    words = tokens(memory.content) | tokens(memory.memory_key.replace("-", " ").replace(":", " "))
    return len((question - WEAK) & words)


class MemoryRetriever:
    def __init__(self, session: AsyncSession, *, max_items: int = 8, max_tokens: int = 600) -> None:
        self._repo = LearningRepository(session)
        self._max_items = max_items
        self._max_tokens = max_tokens

    async def recall(self, ctx: WorkspaceContext, question: str) -> MemoryContext:
        if not ctx.can(Permission.CONVERSATIONS_USE):
            return MemoryContext()
        now = utcnow()
        asked = tokens(question)

        def usable(m: Memory) -> bool:
            return m.status == "active" and (m.expires_at is None or m.expires_at > now)

        scored: list[tuple[float, Memory]] = []
        if not ctx.public_only:
            for m in await self._repo.personal(ctx.workspace_id, ctx.user_id, statuses=("active",)):
                if not usable(m):
                    continue
                hits = _overlap(asked, m)
                if m.category in ALWAYS_APPLY:
                    scored.append((2.0 + hits, m))
                elif hits:
                    scored.append((1.0 + hits, m))
        visibilities: tuple[str, ...] = ("workspace",)
        if ctx.can(Permission.KNOWLEDGE_APPROVE) and not ctx.public_only:
            visibilities = ("workspace", "admins")
        for m in await self._repo.workspace_knowledge(
            ctx.workspace_id, visibilities=visibilities, statuses=("active",)
        ):
            if not usable(m):
                continue
            hits = _overlap(asked, m)
            if hits:
                scored.append((1.0 + hits + AUTHORITY_WEIGHT.get(m.authority_level or "", 0), m))

        scored.sort(key=lambda pair: (-pair[0], -(pair[1].updated_at.timestamp())))
        personal: list[RecalledMemory] = []
        workspace: list[RecalledMemory] = []
        used = 0
        for _, m in scored:
            cost = estimate_tokens(m.content) + 12
            if len(personal) + len(workspace) >= self._max_items or used + cost > self._max_tokens:
                break
            used += cost
            (personal if m.scope == "personal" else workspace).append(_recalled(m))
        context = MemoryContext(tuple(personal), tuple(workspace))
        await self._repo.mark_used(context.ids, now)
        return context
