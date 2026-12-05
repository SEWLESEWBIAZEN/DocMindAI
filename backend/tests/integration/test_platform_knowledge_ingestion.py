"""Platform knowledge ingestion (ADR 0044) against a real PostgreSQL with pgvector.

Uses the local hashing embedder: no AI provider, no network, no cost.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from documind.application.platform_knowledge.ingestion import (
    PlatformKnowledgeIngestor,
    index_status,
)
from documind.application.ports import EmbeddingBatch
from documind.domain.processing.chunking import ChunkingOptions
from documind.domain.processing.errors import TransientProcessingError
from documind.domain.processing.vectors import VECTOR_DIMENSIONS
from documind.infrastructure.database.models.platform_knowledge import (
    PlatformKnowledgeChunk,
    PlatformKnowledgeDocument,
    PlatformKnowledgeRun,
)
from documind.infrastructure.database.repositories.platform_knowledge import (
    INGESTION_LOCK_KEY,
)
from documind.infrastructure.embeddings.local_provider import LocalHashingEmbeddingProvider

BACKEND_DIR = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration

PK_TABLES = "platform_knowledge_chunks, platform_knowledge_documents, platform_knowledge_runs"

SIGNING = """# Document signing

How signing works.

## Signing a PDF

Status: Not fully verified; Configuration-dependent

Owners send a PDF for signature. Each signer gets a link by email.

## Reminders

Status: Planned

Automatic reminders aren't available yet.
"""

FAQ = """# Frequently asked questions

## Does DocuMind support SAML single sign-on?

Status: Available with limitations

Yes, for organization workspaces whose plan includes it.
"""


class CountingEmbedder:
    """The local embedder, counting calls; can be told to fail."""

    def __init__(self, model: str = "local-hashing-v1") -> None:
        self._inner = LocalHashingEmbeddingProvider(VECTOR_DIMENSIONS)
        self.model = model
        self.calls = 0
        self.texts: list[str] = []
        self.fail = False

    @property
    def dimensions(self) -> int:
        return VECTOR_DIMENSIONS

    async def embed(self, texts: list[str]) -> EmbeddingBatch:
        self.calls += 1
        if self.fail:
            raise TransientProcessingError("The embedding provider timed out.")
        self.texts.extend(texts)
        return await self._inner.embed(texts)


@pytest.fixture
async def sessions(migrated_test_db: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_test_db)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {PK_TABLES} CASCADE"))
    yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {PK_TABLES} CASCADE"))
    await engine.dispose()


@pytest.fixture
def guide(tmp_path: Path) -> Path:
    d = tmp_path / "guide"
    d.mkdir()
    (d / "document-signing.md").write_text(SIGNING)
    (d / "faq.md").write_text(FAQ)
    (d / "README.md").write_text("# Maintainers only\n\nNot indexed.\n")
    write_manifest(d, "document-signing.md", "faq.md")
    return d


def write_manifest(d: Path, *paths: str) -> None:
    (d / "manifest.json").write_text(
        json.dumps({"version": 1, "documents": [{"path": p} for p in paths]})
    )


def make(
    sessions: async_sessionmaker[AsyncSession], guide: Path, embedder: CountingEmbedder
) -> PlatformKnowledgeIngestor:
    return PlatformKnowledgeIngestor(
        sessions,
        embedder,
        guide,
        chunking=ChunkingOptions(max_tokens=60, overlap_tokens=0, respect_pages=False),
        batch_size=2,
    )


async def chunk_ids(sessions: async_sessionmaker[AsyncSession], path: str) -> set[uuid.UUID]:
    async with sessions() as s:
        rows = await s.scalars(
            select(PlatformKnowledgeChunk.id)
            .join(PlatformKnowledgeDocument)
            .where(PlatformKnowledgeDocument.source_path == path)
        )
        return set(rows)


async def document(
    sessions: async_sessionmaker[AsyncSession], path: str
) -> PlatformKnowledgeDocument | None:
    async with sessions() as s:
        return await s.scalar(
            select(PlatformKnowledgeDocument).where(PlatformKnowledgeDocument.source_path == path)
        )


async def run_count(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as s:
        return int(await s.scalar(select(func.count()).select_from(PlatformKnowledgeRun)) or 0)


# ------------------------------------------------------------------ first run


async def test_first_run_indexes_the_listed_pages(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    embedder = CountingEmbedder()
    report = await make(sessions, guide, embedder).ingest()

    assert report.outcome == "succeeded"
    assert report.exit_code == 0
    assert sorted(report.added) == ["document-signing.md", "faq.md"]
    assert report.errors == []
    assert report.embedding_tokens > 0

    async with sessions() as s:
        docs = list(await s.scalars(select(PlatformKnowledgeDocument)))
        chunks = list(await s.scalars(select(PlatformKnowledgeChunk)))
        run = await s.scalar(select(PlatformKnowledgeRun))
    # README.md isn't in the manifest, so it isn't indexed.
    assert {d.source_path for d in docs} == {"document-signing.md", "faq.md"}
    assert all(d.status == "active" and d.embedding_model == "local-hashing-v1" for d in docs)
    assert all(len(d.content_hash) == 64 for d in docs)
    assert sum(d.chunk_count for d in docs) == len(chunks) > 0
    assert all(c.embedding is not None and len(c.embedding) == VECTOR_DIMENSIONS for c in chunks)
    assert not any("Maintainers only" in c.text for c in chunks)

    # Every chunk carries its section and that section's status words.
    statuses = {tuple(c.heading_path): c.capability_status for c in chunks}
    assert statuses[("Document signing", "Signing a PDF")] == (
        "Not fully verified; Configuration-dependent"
    )
    assert statuses[("Document signing", "Reminders")] == "Planned"
    # The source label is part of what was embedded, so the vector knows its origin.
    assert all(t.startswith("DocuMind product guide: ") for t in embedder.texts)

    assert run is not None
    assert run.outcome == "succeeded"
    assert (run.added, run.updated, run.retired, run.failed) == (2, 0, 0, 0)
    assert run.finished_at is not None


async def test_keyword_search_finds_a_question_in_a_heading(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    async with sessions() as s:
        hits = list(
            await s.scalars(
                select(PlatformKnowledgeChunk.text).where(
                    PlatformKnowledgeChunk.search_tsv.op("@@")(
                        func.websearch_to_tsquery("english", "SAML sign-on")
                    )
                )
            )
        )
    assert hits
    assert all("organization workspaces" in h for h in hits)


# ---------------------------------------------------------------- idempotency


async def test_a_second_run_changes_nothing_and_embeds_nothing(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    before = await chunk_ids(sessions, "faq.md")
    first = await document(sessions, "faq.md")

    embedder = CountingEmbedder()
    report = await make(sessions, guide, embedder).ingest()

    assert report.outcome == "unchanged"
    assert report.exit_code == 0
    assert sorted(report.unchanged) == ["document-signing.md", "faq.md"]
    assert report.added == report.updated == report.retired == []
    assert embedder.calls == 0
    assert await chunk_ids(sessions, "faq.md") == before
    again = await document(sessions, "faq.md")
    assert first is not None
    assert again is not None
    assert again.ingested_at == first.ingested_at
    assert await run_count(sessions) == 2  # the no-op run is still recorded


async def test_an_edited_page_replaces_its_chunks(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    old_ids = await chunk_ids(sessions, "faq.md")
    old = await document(sessions, "faq.md")

    (guide / "faq.md").write_text(FAQ.replace("Yes, for", "Yes. Only for"))
    report = await make(sessions, guide, CountingEmbedder()).ingest()

    assert report.updated == ["faq.md"]
    assert report.unchanged == ["document-signing.md"]
    new_ids = await chunk_ids(sessions, "faq.md")
    assert new_ids
    assert not new_ids & old_ids
    new = await document(sessions, "faq.md")
    assert old is not None
    assert new is not None
    assert new.content_hash != old.content_hash
    assert new.id == old.id
    async with sessions() as s:
        texts = list(
            await s.scalars(
                select(PlatformKnowledgeChunk.text).where(
                    PlatformKnowledgeChunk.document_id == new.id
                )
            )
        )
    assert any("Only for" in t for t in texts)
    assert not any("Yes, for" in t for t in texts)


async def test_a_page_removed_from_the_manifest_is_retired(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    write_manifest(guide, "faq.md")

    report = await make(sessions, guide, CountingEmbedder()).ingest()

    assert report.retired == ["document-signing.md"]
    assert report.outcome == "succeeded"
    doc = await document(sessions, "document-signing.md")
    assert doc is not None
    assert doc.status == "retired"
    assert doc.retired_at is not None
    assert doc.chunk_count == 0
    assert await chunk_ids(sessions, "document-signing.md") == set()

    # Listed again: indexed again.
    write_manifest(guide, "faq.md", "document-signing.md")
    report = await make(sessions, guide, CountingEmbedder()).ingest()
    assert report.added == ["document-signing.md"]
    doc = await document(sessions, "document-signing.md")
    assert doc is not None
    assert doc.status == "active"
    assert doc.retired_at is None


async def test_a_missing_file_keeps_the_indexed_version(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    kept = await chunk_ids(sessions, "document-signing.md")
    (guide / "document-signing.md").unlink()

    report = await make(sessions, guide, CountingEmbedder()).ingest()

    assert report.outcome == "partial"
    assert report.exit_code == 1
    assert [(e.path, e.code) for e in report.errors] == [("document-signing.md", "missing")]
    assert report.retired == []
    assert await chunk_ids(sessions, "document-signing.md") == kept
    async with sessions() as s:
        run = await s.scalar(
            select(PlatformKnowledgeRun).order_by(PlatformKnowledgeRun.started_at.desc())
        )
    assert run is not None
    assert run.outcome == "partial"
    assert run.failed == 1
    assert run.errors[0]["code"] == "missing"


async def test_a_new_embedding_model_reembeds_every_page(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    embedder = CountingEmbedder(model="local-hashing-v2")

    report = await make(sessions, guide, embedder).ingest()

    assert sorted(report.updated) == ["document-signing.md", "faq.md"]
    assert embedder.calls > 0
    async with sessions() as s:
        models = set(await s.scalars(select(PlatformKnowledgeChunk.embedding_model)))
    assert models == {"local-hashing-v2"}


async def test_force_reindexes_unchanged_pages(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    report = await make(sessions, guide, CountingEmbedder()).ingest(force=True)
    assert sorted(report.updated) == ["document-signing.md", "faq.md"]


# -------------------------------------------------------------------- safety


async def test_dry_run_writes_nothing(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    embedder = CountingEmbedder()
    report = await make(sessions, guide, embedder).ingest(dry_run=True)

    assert report.outcome == "dry_run"
    assert sorted(report.added) == ["document-signing.md", "faq.md"]
    assert embedder.calls == 0
    assert await run_count(sessions) == 0
    assert await document(sessions, "faq.md") is None


async def test_a_concurrent_run_is_refused(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    embedder = CountingEmbedder()
    async with sessions() as holder:
        await holder.execute(text("SELECT pg_advisory_lock(:k)"), {"k": INGESTION_LOCK_KEY})
        try:
            report = await make(sessions, guide, embedder).ingest()
        finally:
            await holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": INGESTION_LOCK_KEY})
    assert report.outcome == "busy"
    assert report.exit_code == 2
    assert embedder.calls == 0
    assert await run_count(sessions) == 0

    # The lock was released: the next run goes ahead.
    assert (await make(sessions, guide, embedder).ingest()).outcome == "succeeded"


async def test_an_embedding_failure_keeps_the_previous_version(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    kept = await chunk_ids(sessions, "faq.md")
    (guide / "faq.md").write_text(FAQ + "\nA new paragraph.\n")
    embedder = CountingEmbedder()
    embedder.fail = True

    report = await make(sessions, guide, embedder).ingest()

    assert report.outcome == "partial"  # signing is unchanged; faq failed
    assert [(e.path, e.code) for e in report.errors] == [("faq.md", "transient")]
    assert await chunk_ids(sessions, "faq.md") == kept
    # The recorded reason never carries guide text.
    assert "A new paragraph" not in json.dumps(report.as_dict())


async def test_a_bad_manifest_fails_without_changing_the_index(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    await make(sessions, guide, CountingEmbedder()).ingest()
    kept = await chunk_ids(sessions, "faq.md")
    (guide / "manifest.json").write_text(
        json.dumps({"version": 1, "documents": [{"path": "../../etc/passwd.md"}]})
    )

    report = await make(sessions, guide, CountingEmbedder()).ingest()

    assert report.outcome == "failed"
    assert report.exit_code == 2
    assert await chunk_ids(sessions, "faq.md") == kept
    async with sessions() as s:
        runs = list(await s.scalars(select(PlatformKnowledgeRun.outcome)))
    assert sorted(runs) == ["failed", "succeeded"]


async def test_no_guide_directory_is_reported(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ingestor = PlatformKnowledgeIngestor(sessions, CountingEmbedder(), None)
    report = await ingestor.ingest()
    assert report.outcome == "failed"
    assert "PLATFORM_GUIDE_DIR" in report.message


# -------------------------------------------------------------------- status


async def test_status_reports_each_page(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    ingestor = make(sessions, guide, CountingEmbedder())
    status = await index_status(ingestor)
    assert {p.path: p.state for p in status.pages} == {
        "document-signing.md": "not_indexed",
        "faq.md": "not_indexed",
    }
    assert not status.up_to_date

    await ingestor.ingest()
    status = await index_status(ingestor)
    assert status.up_to_date
    assert status.last_runs[0]["outcome"] == "succeeded"

    (guide / "faq.md").write_text(FAQ + "\nChanged.\n")
    (guide / "extra.md").write_text("# Extra\n\nNew page.\n")
    write_manifest(guide, "faq.md", "extra.md")
    states = {p.path: p.state for p in (await index_status(ingestor)).pages}
    assert states == {
        "faq.md": "changed",
        "extra.md": "not_indexed",
        "document-signing.md": "to_retire",
    }
    as_dict = (await index_status(ingestor)).as_dict()
    assert "Changed." not in json.dumps(as_dict)  # versions and counts, never text

    stale = make(sessions, guide, CountingEmbedder(model="other-model"))
    await ingestor.ingest()
    assert {p.state for p in (await index_status(stale)).pages} == {"stale_model"}


# ------------------------------------------------------------------ migration


async def _platform_tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_name LIKE 'platform_knowledge_%'"
                )
            )
            return {r[0] for r in rows}
    finally:
        await engine.dispose()


def test_migration_0030_downgrades_and_upgrades(migrated_test_db: str) -> None:
    def alembic(*args: str) -> None:
        subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "alembic", "-x", f"database_url={migrated_test_db}", *args],
            cwd=BACKEND_DIR,
            check=True,
            capture_output=True,
        )

    alembic("downgrade", "0029")
    try:
        assert asyncio.run(_platform_tables(migrated_test_db)) == set()
    finally:
        alembic("upgrade", "head")
    assert asyncio.run(_platform_tables(migrated_test_db)) == {
        "platform_knowledge_documents",
        "platform_knowledge_chunks",
        "platform_knowledge_runs",
    }
