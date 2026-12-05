"""Reads and writes the platform knowledge index (ADR 0044). Control plane only."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, Text, case, cast, delete, func, select, text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from documind.domain.platform_knowledge.guide import IndexedDocument
from documind.domain.rag.models import KnowledgeDomain, RetrievedChunk, SourceKind
from documind.infrastructure.database.models.platform_knowledge import (
    PlatformKnowledgeChunk,
    PlatformKnowledgeDocument,
    PlatformKnowledgeRun,
)

#: Advisory lock held for a whole ingestion run, so two runs never interleave.
INGESTION_LOCK_KEY = 0x0D0C_0044

#: How a guide passage is titled in an answer's sources.
GUIDE_TITLE_PREFIX = "DocuMind product guide"


@dataclass(frozen=True, slots=True)
class NewChunk:
    chunk_index: int
    heading_path: tuple[str, ...]
    text: str
    token_count: int
    capability_status: str | None
    search_text: str
    embedding: Sequence[float] | None
    embedding_model: str | None


class PlatformKnowledgeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # ------------------------------------------------------------------ locking

    async def try_lock(self) -> bool:
        return bool(
            await self._s.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": INGESTION_LOCK_KEY})
        )

    async def unlock(self) -> None:
        await self._s.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": INGESTION_LOCK_KEY})

    # ---------------------------------------------------------------- documents

    async def documents(self) -> list[PlatformKnowledgeDocument]:
        rows = await self._s.scalars(
            select(PlatformKnowledgeDocument).order_by(PlatformKnowledgeDocument.source_path)
        )
        return list(rows)

    async def indexed(self) -> dict[str, IndexedDocument]:
        return {
            d.source_path: IndexedDocument(
                d.source_path, d.content_hash, d.embedding_model, d.status == "active"
            )
            for d in await self.documents()
        }

    async def replace_document(
        self,
        *,
        source_path: str,
        title: str,
        content_hash: str,
        embedding_model: str | None,
        chunks: Sequence[NewChunk],
        now: datetime,
    ) -> PlatformKnowledgeDocument:
        """Make ``chunks`` the only chunks of the page (one transaction, the caller's)."""
        doc = await self._s.scalar(
            select(PlatformKnowledgeDocument)
            .where(PlatformKnowledgeDocument.source_path == source_path)
            .with_for_update()
        )
        if doc is None:
            doc = PlatformKnowledgeDocument(id=uuid.uuid4(), source_path=source_path)
            self._s.add(doc)
        else:
            await self._s.execute(
                delete(PlatformKnowledgeChunk).where(PlatformKnowledgeChunk.document_id == doc.id)
            )
        doc.title = title[:255]
        doc.content_hash = content_hash
        doc.status = "active"
        doc.embedding_model = embedding_model
        doc.chunk_count = len(chunks)
        doc.ingested_at = now
        doc.retired_at = None
        await self._s.flush()
        self._s.add_all(
            PlatformKnowledgeChunk(
                id=uuid.uuid4(),
                document_id=doc.id,
                chunk_index=c.chunk_index,
                heading_path=list(c.heading_path),
                text=c.text,
                token_count=c.token_count,
                capability_status=c.capability_status,
                content_hash=content_hash,
                search_text=c.search_text,
                embedding=list(c.embedding) if c.embedding is not None else None,
                embedding_model=c.embedding_model,
            )
            for c in chunks
        )
        await self._s.flush()
        return doc

    async def retire(self, source_path: str, now: datetime) -> bool:
        """Stop serving a page: delete its chunks and mark it retired."""
        doc = await self._s.scalar(
            select(PlatformKnowledgeDocument)
            .where(PlatformKnowledgeDocument.source_path == source_path)
            .with_for_update()
        )
        if doc is None or doc.status == "retired":
            return False
        await self._s.execute(
            delete(PlatformKnowledgeChunk).where(PlatformKnowledgeChunk.document_id == doc.id)
        )
        doc.status = "retired"
        doc.retired_at = now
        doc.chunk_count = 0
        await self._s.flush()
        return True

    async def chunk_counts(self) -> dict[uuid.UUID, int]:
        rows = await self._s.execute(
            select(PlatformKnowledgeChunk.document_id, func.count()).group_by(
                PlatformKnowledgeChunk.document_id
            )
        )
        return dict(rows.tuples().all())

    # ------------------------------------------------------------------- search

    def _base(self, *extra: Any) -> Select[Any]:
        return (
            select(
                PlatformKnowledgeChunk,
                PlatformKnowledgeDocument.title,
                PlatformKnowledgeDocument.source_path,
                PlatformKnowledgeDocument.content_hash,
                *extra,
            )
            .join(
                PlatformKnowledgeDocument,
                PlatformKnowledgeDocument.id == PlatformKnowledgeChunk.document_id,
            )
            # Retired pages have no chunks; the filter keeps that true even mid-run.
            .where(PlatformKnowledgeDocument.status == "active")
        )

    async def active_chunk_ids(self, chunk_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """The given passages that belong to an active page's current version (a
        re-indexed page gets new chunk ids; a retired page has none)."""
        if not chunk_ids:
            return set()
        rows = await self._s.scalars(
            self._base()
            .with_only_columns(PlatformKnowledgeChunk.id)
            .where(PlatformKnowledgeChunk.id.in_(list(chunk_ids)))
        )
        return set(rows)

    async def has_embeddings(self, embedding_model: str) -> bool:
        """Whether the index holds vectors from ``embedding_model``."""
        stmt = select(
            select(PlatformKnowledgeChunk.id)
            .where(PlatformKnowledgeChunk.embedding_model == embedding_model)
            .exists()
        )
        return bool(await self._s.scalar(stmt))

    async def vector_search(
        self,
        vector: Sequence[float],
        *,
        embedding_model: str,
        limit: int,
        min_similarity: float,
    ) -> list[RetrievedChunk]:
        """Nearest guide passages embedded with ``embedding_model`` (others are not
        comparable), best first."""
        distance = PlatformKnowledgeChunk.embedding.cosine_distance(list(vector)).label("d")
        stmt = (
            self._base(distance)
            .where(
                PlatformKnowledgeChunk.embedding.is_not(None),
                PlatformKnowledgeChunk.embedding_model == embedding_model,
            )
            .order_by(distance)
            .limit(limit)
        )
        hits: list[RetrievedChunk] = []
        for chunk, title, path, digest, dist in (await self._s.execute(stmt)).all():
            similarity = 1.0 - float(dist)
            if similarity >= min_similarity:
                hits.append(
                    _to_chunk(chunk, title, path, digest, score=similarity, similarity=similarity)
                )
        return hits

    async def keyword_search(self, query: str, *, limit: int) -> list[RetrievedChunk]:
        """Full-text matches (title, headings and text), best first. Terms are OR-ed,
        as in document search, unless the query excludes a term."""
        parsed = cast(func.websearch_to_tsquery("english", query), Text)
        relaxed = case(
            (func.strpos(parsed, "!") > 0, parsed),
            else_=func.replace(parsed, " & ", " | "),
        )
        tsquery = cast(relaxed, TSQUERY)
        rank = func.ts_rank_cd(PlatformKnowledgeChunk.search_tsv, tsquery).label("rank")
        stmt = (
            self._base(rank)
            .where(PlatformKnowledgeChunk.search_tsv.op("@@")(tsquery))
            .order_by(rank.desc(), PlatformKnowledgeChunk.id)
            .limit(limit)
        )
        return [
            _to_chunk(chunk, title, path, digest, score=float(r), keyword_rank=float(r))
            for chunk, title, path, digest, r in (await self._s.execute(stmt)).all()
        ]

    # --------------------------------------------------------------------- runs

    async def start_run(self, embedding_model: str | None) -> PlatformKnowledgeRun:
        run = PlatformKnowledgeRun(
            id=uuid.uuid4(),
            outcome="running",
            embedding_model=embedding_model,
            added=0,
            updated=0,
            unchanged=0,
            retired=0,
            failed=0,
            embedding_tokens=0,
            errors=[],
        )
        self._s.add(run)
        await self._s.flush()
        return run

    async def runs(self, limit: int = 10) -> list[PlatformKnowledgeRun]:
        rows = await self._s.scalars(
            select(PlatformKnowledgeRun)
            .order_by(PlatformKnowledgeRun.started_at.desc(), PlatformKnowledgeRun.id)
            .limit(limit)
        )
        return list(rows)

    async def run(self, run_id: uuid.UUID) -> PlatformKnowledgeRun | None:
        return await self._s.get(PlatformKnowledgeRun, run_id)


def _to_chunk(
    chunk: PlatformKnowledgeChunk,
    title: str,
    source_path: str,
    content_hash: str,
    *,
    score: float,
    similarity: float | None = None,
    keyword_rank: float | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        document_title=f"{GUIDE_TITLE_PREFIX}: {title}",
        chunk_index=chunk.chunk_index,
        text=chunk.text,
        page_start=None,
        page_end=None,
        heading_path=tuple(chunk.heading_path or ()),
        score=score,
        vector_similarity=similarity,
        keyword_rank=keyword_rank,
        domain=KnowledgeDomain.PLATFORM_KNOWLEDGE,
        capability_status=chunk.capability_status,
        source_ref=f"{source_path}@{content_hash[:12]}",
        kind=SourceKind.PRODUCT_GUIDE,
    )
