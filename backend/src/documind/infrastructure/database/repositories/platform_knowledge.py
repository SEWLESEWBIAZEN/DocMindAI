"""Reads and writes the platform knowledge index (ADR 0044). Control plane only."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from documind.domain.platform_knowledge.guide import IndexedDocument
from documind.infrastructure.database.models.platform_knowledge import (
    PlatformKnowledgeChunk,
    PlatformKnowledgeDocument,
    PlatformKnowledgeRun,
)

#: Advisory lock held for a whole ingestion run, so two runs never interleave.
INGESTION_LOCK_KEY = 0x0D0C_0044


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
