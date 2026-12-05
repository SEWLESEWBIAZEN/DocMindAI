"""The answer pipeline's view of platform knowledge (ADR 0044).

DocuMind's own product guide and plan catalog live in the control plane and
belong to no workspace. The orchestrator only knows this port; the
implementation is ``application.platform_knowledge.retrieval``.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from documind.domain.identity.policies import WorkspaceContext
from documind.domain.rag.models import RetrievedChunk

#: hybrid: vector + keyword; keyword: the asker's embedding model differs from the
#: index's (vectors aren't comparable), or no query vector; unavailable: the search
#: failed and the answer goes on without platform knowledge.
PlatformMode = Literal["hybrid", "keyword", "unavailable"]


@dataclass(frozen=True, slots=True)
class PlatformRetrieval:
    chunks: tuple[RetrievedChunk, ...]
    mode: PlatformMode


class PlatformKnowledgeSource(Protocol):
    async def retrieve(
        self,
        ctx: WorkspaceContext,
        query: str,
        *,
        query_vector: Sequence[float] | None,
        embedding_model: str | None,
        plan_catalog: bool,
    ) -> PlatformRetrieval: ...

    async def active_chunks(self, chunk_ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]:
        """Which of these guide passages are still part of the active guide."""
        ...
