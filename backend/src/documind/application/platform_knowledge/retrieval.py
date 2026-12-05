"""Finds DocuMind platform knowledge for an answer (ADR 0044).

Reads only the control-plane platform knowledge index and the plan catalog. It
never touches a workspace's documents, and nothing it returns is a workspace's
document: passages carry ``KnowledgeDomain.PLATFORM_KNOWLEDGE`` and are cited
without a document id.

Each search opens its own short, read-only control-plane session: the answer
path's data-plane session may be a customer's own database, which doesn't hold
these tables.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from documind.application.billing.service import BillingService
from documind.application.platform_knowledge.plan_catalog import (
    PLAN_CATALOG_REF,
    PLAN_CATALOG_TITLE,
    WORKSPACE_PLAN_REF,
    WORKSPACE_PLAN_TITLE,
    catalog_chunk,
    render_catalog,
    render_workspace_plan,
)
from documind.application.rag.platform import PlatformMode, PlatformRetrieval
from documind.application.rag.retrieval import fuse
from documind.core.config import Settings
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.rag.models import RetrievedChunk
from documind.infrastructure.database.repositories.platform_knowledge import (
    PlatformKnowledgeRepository,
)

logger = logging.getLogger(__name__)

#: Every guide passage is about DocuMind, so its name matches everything and drowns
#: the words that matter ("Does DocuMind support SAML?" -> "support SAML").
_PRODUCT_NAME = re.compile(r"\bdocu\s?mind(\s?ai)?\b", re.IGNORECASE)
_WORDS = re.compile(r"\w{3,}")
_FILLER = frozenset({"does", "what", "which", "how", "can", "the", "and", "are", "you", "this"})


def keyword_query(query: str) -> str:
    """The query for full-text search over the guide: without the product's name,
    unless nothing else is left ("What is DocuMind?")."""
    stripped = " ".join(_PRODUCT_NAME.sub(" ", query).split())
    words = {w.lower() for w in _WORDS.findall(stripped)} - _FILLER
    return stripped if words else query


class PlatformKnowledgeRetriever:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        top_k: int = 5,
        candidates: int = 20,
        min_similarity: float = 0.0,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._top_k = max(1, top_k)
        self._candidates = max(self._top_k, candidates)
        self._min_similarity = min_similarity

    async def retrieve(
        self,
        ctx: WorkspaceContext,
        query: str,
        *,
        query_vector: Sequence[float] | None,
        embedding_model: str | None,
        plan_catalog: bool,
    ) -> PlatformRetrieval:
        # Any member who may ask questions may read DocuMind's own documentation; it
        # contains no customer data. Nothing here can write it.
        ctx.require(Permission.CONVERSATIONS_USE)
        chunks: list[RetrievedChunk] = []
        mode: PlatformMode = "keyword"
        try:
            async with self._sessions() as session:
                await session.execute(text("SET TRANSACTION READ ONLY"))
                if plan_catalog:
                    chunks.extend(await self._plan_chunks(ctx, session))
                guide, mode = await self._search(
                    PlatformKnowledgeRepository(session), query, query_vector, embedding_model
                )
                chunks.extend(guide)
        except SQLAlchemyError:
            logger.warning("platform knowledge search failed", exc_info=True)
            # The catalog doesn't need the database; keep it if it was already built.
            return PlatformRetrieval(
                tuple(c for c in chunks if c.source_ref == PLAN_CATALOG_REF), "unavailable"
            )
        return PlatformRetrieval(tuple(chunks), mode)

    async def active_chunks(self, chunk_ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]:
        if not chunk_ids:
            return frozenset()
        try:
            async with self._sessions() as session:
                await session.execute(text("SET TRANSACTION READ ONLY"))
                return frozenset(
                    await PlatformKnowledgeRepository(session).active_chunk_ids(chunk_ids)
                )
        except SQLAlchemyError:
            # Can't tell: keep the citations (they carry the version they were made from).
            logger.warning("platform knowledge version check failed", exc_info=True)
            return frozenset(chunk_ids)

    async def _search(
        self,
        repo: PlatformKnowledgeRepository,
        query: str,
        vector: Sequence[float] | None,
        model: str | None,
    ) -> tuple[list[RetrievedChunk], PlatformMode]:
        vector_hits: list[RetrievedChunk] = []
        mode: PlatformMode = "keyword"
        # Vectors are only comparable within one embedding model: a workspace using
        # another model gets keyword search over the guide (ADR 0044 fact 7).
        if vector is not None and model and await repo.has_embeddings(model):
            vector_hits = await repo.vector_search(
                vector,
                embedding_model=model,
                limit=self._candidates,
                min_similarity=self._min_similarity,
            )
            mode = "hybrid"
        keyword_hits = await repo.keyword_search(keyword_query(query), limit=self._candidates)
        return fuse(vector_hits, keyword_hits, top_k=self._top_k), mode

    async def _plan_chunks(
        self, ctx: WorkspaceContext, session: AsyncSession
    ) -> list[RetrievedChunk]:
        out = [
            catalog_chunk(
                render_catalog(self._settings), title=PLAN_CATALOG_TITLE, ref=PLAN_CATALOG_REF
            )
        ]
        # The workspace's own plan only for an asker with the permission that shows it
        # in the app, and never in an answer posted where others read it (ADR 0037).
        if ctx.can(Permission.USAGE_READ) and not ctx.public_only:
            plan, ents, adjusted = await BillingService(session).plan(ctx.workspace_id)
            out.append(
                catalog_chunk(
                    render_workspace_plan(plan, ents, adjusted),
                    title=WORKSPACE_PLAN_TITLE,
                    ref=WORKSPACE_PLAN_REF,
                )
            )
        return out
