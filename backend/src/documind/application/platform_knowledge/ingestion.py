"""Index the DocuMind product guide (ADR 0044).

The Markdown in ``docs/product-guide`` is the source of truth. An ingestion run
reads the pages listed in its manifest and brings the control-plane index in
line with them:

* an unchanged page (same content hash, same embedding model) is left alone: no
  writes and no embedding calls, so running it again is free;
* a new or changed page is extracted with the same Markdown extractor and
  chunker as customer uploads, embedded with DocuMind's **own** embedding
  provider (DocuMind's documentation is DocuMind's cost, never a workspace's or a
  customer key's), and its chunks are replaced in one transaction;
* a page no longer in the manifest is retired: its chunks are deleted, so it can't
  be retrieved;
* a listed page that can't be read, extracted or embedded fails on its own: its
  previously indexed version stays, and the run reports the failure.

Runs are serialized with a database advisory lock and recorded with their counts
and per-file errors (never document text). Only the operator command runs this;
there is no HTTP route.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from documind.application.ports import EmbeddingProvider
from documind.domain.errors import DomainError
from documind.domain.platform_knowledge.guide import (
    MANIFEST_NAME,
    MAX_GUIDE_FILE_BYTES,
    GuideFile,
    ManifestError,
    SyncPlan,
    content_hash,
    parse_manifest,
    plan_sync,
    section_statuses,
    status_for,
    title_of,
)
from documind.domain.processing.chunking import ChunkingOptions, chunk_document, embedding_input
from documind.domain.processing.errors import ProcessingError
from documind.domain.processing.vectors import VECTOR_DIMENSIONS
from documind.infrastructure.database.models.platform_knowledge import PlatformKnowledgeDocument
from documind.infrastructure.database.repositories.platform_knowledge import (
    NewChunk,
    PlatformKnowledgeRepository,
)
from documind.infrastructure.processing.extractors import ExtractionLimits, TextExtractor

logger = logging.getLogger(__name__)

#: Shown before every passage's headings in its embedding input, so a product
#: passage and a customer passage about the same topic stay distinguishable.
SOURCE_LABEL = "DocuMind product guide"

Outcome = Literal["succeeded", "partial", "failed", "unchanged", "busy", "dry_run"]


def default_guide_dirs() -> tuple[Path, ...]:
    """Where the guide is looked for when ``PLATFORM_GUIDE_DIR`` isn't set: the
    image's copy, then the repository checkout (development and tests)."""
    repo = Path(__file__).resolve().parents[5] / "docs" / "product-guide"
    return (Path("/app/product-guide"), repo)


def resolve_guide_dir(configured: str | None) -> Path | None:
    if configured:
        return Path(configured)
    for candidate in default_guide_dirs():
        if (candidate / MANIFEST_NAME).is_file():
            return candidate
    return None


@dataclass(frozen=True, slots=True)
class FileError:
    path: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


@dataclass(slots=True)
class IngestionReport:
    outcome: Outcome
    guide_dir: str | None
    embedding_model: str | None
    run_id: uuid.UUID | None = None
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    retired: list[str] = field(default_factory=list)
    errors: list[FileError] = field(default_factory=list)
    embedding_tokens: int = 0
    message: str = ""

    @property
    def exit_code(self) -> int:
        """0 done (or nothing to do), 1 some pages failed, 2 nothing could be done."""
        if self.outcome in ("succeeded", "unchanged", "dry_run"):
            return 0
        return 1 if self.outcome == "partial" else 2

    def as_dict(self) -> dict[str, object]:
        return {
            "outcome": self.outcome,
            "guide_dir": self.guide_dir,
            "embedding_model": self.embedding_model,
            "run_id": str(self.run_id) if self.run_id else None,
            "added": self.added,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "retired": self.retired,
            "errors": [e.as_dict() for e in self.errors],
            "embedding_tokens": self.embedding_tokens,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class _Page:
    path: str
    data: bytes
    digest: str


class PlatformKnowledgeIngestor:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: EmbeddingProvider,
        guide_dir: Path | None,
        *,
        chunking: ChunkingOptions | None = None,
        batch_size: int = 64,
    ) -> None:
        self._sessions = session_factory
        self._embedder = embedder
        self._dir = guide_dir
        self._chunking = chunking or ChunkingOptions(respect_pages=False)
        self._batch = max(1, batch_size)
        self._extractor = TextExtractor(ExtractionLimits(), markdown=True)

    @property
    def embedding_model(self) -> str:
        return self._embedder.model

    @property
    def guide_dir(self) -> Path | None:
        return self._dir

    @property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        return self._sessions

    # ------------------------------------------------------------------- reading

    def read_manifest(self) -> tuple[GuideFile, ...]:
        if self._dir is None:
            raise ManifestError("The product guide wasn't found (set PLATFORM_GUIDE_DIR).")
        try:
            data = (self._dir / MANIFEST_NAME).read_bytes()
        except OSError as exc:
            raise ManifestError(f"The guide manifest can't be read in {self._dir}.") from exc
        return parse_manifest(data)

    def _read(self, path: str) -> _Page:
        if self._dir is None:
            raise ManifestError("The product guide wasn't found (set PLATFORM_GUIDE_DIR).")
        full = (self._dir / path).resolve()
        if not full.is_relative_to(self._dir.resolve()):
            raise ManifestError(f"'{path}' is outside the guide directory.")
        if full.stat().st_size > MAX_GUIDE_FILE_BYTES:
            raise ManifestError(f"'{path}' is larger than {MAX_GUIDE_FILE_BYTES} bytes.")
        data = full.read_bytes()
        return _Page(path, data, content_hash(data))

    def read_pages(self, files: Sequence[GuideFile]) -> tuple[dict[str, _Page], list[FileError]]:
        pages: dict[str, _Page] = {}
        errors: list[FileError] = []
        for f in files:
            try:
                pages[f.path] = self._read(f.path)
            except FileNotFoundError:
                errors.append(FileError(f.path, "missing", "Listed in the manifest but not found."))
            except (OSError, ManifestError) as exc:
                errors.append(FileError(f.path, "unreadable", str(exc) or "Couldn't be read."))
        return pages, errors

    # ------------------------------------------------------------------ planning

    async def plan(
        self, *, force: bool = False
    ) -> tuple[SyncPlan, dict[str, _Page], list[FileError]]:
        files = self.read_manifest()
        pages, errors = self.read_pages(files)
        current: dict[str, str | None] = {
            f.path: (pages[f.path].digest if f.path in pages else None) for f in files
        }
        async with self._sessions() as session:
            indexed = await PlatformKnowledgeRepository(session).indexed()
        plan = plan_sync(indexed, current, embedding_model=self._embedder.model, force=force)
        return plan, pages, errors

    # ----------------------------------------------------------------- ingesting

    async def ingest(self, *, force: bool = False, dry_run: bool = False) -> IngestionReport:
        model = self._embedder.model
        report = IngestionReport(
            outcome="failed", guide_dir=str(self._dir) if self._dir else None, embedding_model=model
        )
        try:
            plan, pages, read_errors = await self.plan(force=force)
        except ManifestError as exc:
            report.message = str(exc)
            await self._record_failure(report)
            return report
        report.errors.extend(read_errors)
        report.unchanged = list(plan.unchanged)
        if dry_run:
            report.outcome = "dry_run"
            report.added, report.updated, report.retired = (
                list(plan.add),
                list(plan.update),
                list(plan.retire),
            )
            return report

        async with self._sessions() as lock_session:
            lock = PlatformKnowledgeRepository(lock_session)
            if not await lock.try_lock():
                report.outcome = "busy"
                report.message = "Another ingestion run is in progress."
                return report
            try:
                await self._run(plan, pages, report)
            except Exception as exc:
                # Unexpected: close the run as failed (pages already stored stay
                # stored, each in its own transaction), then let it surface.
                report.outcome = "failed"
                report.message = _safe_message(exc)
                await self._finish_run(report)
                raise
            finally:
                await lock.unlock()
                await lock_session.commit()
        return report

    async def _run(self, plan: SyncPlan, pages: dict[str, _Page], report: IngestionReport) -> None:
        async with self._sessions() as session:
            run = await PlatformKnowledgeRepository(session).start_run(self._embedder.model)
            await session.commit()
            report.run_id = run.id

        for path in (*plan.add, *plan.update):
            try:
                tokens = await self._index_page(pages[path])
            except (ProcessingError, DomainError) as exc:
                code = getattr(exc, "code", None) or "embedding_failed"
                report.errors.append(FileError(path, code, _safe_message(exc)))
                continue
            except ValueError as exc:  # e.g. a vector of the wrong size
                report.errors.append(FileError(path, "invalid", str(exc)))
                continue
            report.embedding_tokens += tokens
            (report.added if path in plan.add else report.updated).append(path)

        for path in plan.retire:
            async with self._sessions() as session:
                if await PlatformKnowledgeRepository(session).retire(path, _now()):
                    report.retired.append(path)
                await session.commit()

        changed = report.added or report.updated or report.retired
        if report.errors:
            report.outcome = "partial" if (changed or report.unchanged) else "failed"
        else:
            report.outcome = "succeeded" if changed else "unchanged"
        await self._finish_run(report)

    async def _index_page(self, page: _Page) -> int:
        """Extract, chunk, embed and store one page. Returns the embedding tokens."""
        markdown = page.data.decode("utf-8-sig")
        extracted = self._extractor.extract(page.data)
        title = title_of(markdown, page.path)
        statuses = section_statuses(markdown)
        chunks = chunk_document(extracted, self._chunking)
        if not chunks:
            raise ValueError("The page has no text to index.")
        inputs = [
            embedding_input(f"{SOURCE_LABEL}: {title}", c.heading_path, c.text) for c in chunks
        ]
        vectors: list[list[float]] = []
        tokens = 0
        for start in range(0, len(inputs), self._batch):
            batch = await self._embedder.embed(inputs[start : start + self._batch])
            vectors.extend(batch.vectors)
            tokens += batch.input_tokens
        if len(vectors) != len(chunks) or any(len(v) != VECTOR_DIMENSIONS for v in vectors):
            raise ValueError(
                f"The embedding provider returned vectors that don't fit the index "
                f"({VECTOR_DIMENSIONS} dimensions)."
            )
        new = [
            NewChunk(
                chunk_index=c.index,
                heading_path=c.heading_path,
                text=c.text,
                token_count=c.token_count,
                capability_status=status_for(c.heading_path, statuses),
                search_text="\n".join([title, *c.heading_path, c.text]),
                embedding=vector,
                embedding_model=self._embedder.model,
            )
            for c, vector in zip(chunks, vectors, strict=True)
        ]
        async with self._sessions() as session:
            await PlatformKnowledgeRepository(session).replace_document(
                source_path=page.path,
                title=title,
                content_hash=page.digest,
                embedding_model=self._embedder.model,
                chunks=new,
                now=_now(),
            )
            await session.commit()
        return tokens

    # ------------------------------------------------------------------- records

    async def _finish_run(self, report: IngestionReport) -> None:
        if report.run_id is None:
            return
        async with self._sessions() as session:
            run = await PlatformKnowledgeRepository(session).run(report.run_id)
            if run is None:
                return
            run.finished_at = _now()
            run.outcome = report.outcome if report.outcome != "unchanged" else "succeeded"
            run.added, run.updated = len(report.added), len(report.updated)
            run.unchanged, run.retired = len(report.unchanged), len(report.retired)
            run.failed = len(report.errors)
            run.embedding_tokens = report.embedding_tokens
            run.errors = [e.as_dict() for e in report.errors]
            await session.commit()
        for e in report.errors:
            logger.warning("platform knowledge: %s failed (%s)", e.path, e.code)

    async def _record_failure(self, report: IngestionReport) -> None:
        """A run that couldn't start (no guide, bad manifest): recorded, nothing changed."""
        async with self._sessions() as session:
            run = await PlatformKnowledgeRepository(session).start_run(self._embedder.model)
            run.finished_at = _now()
            run.outcome = "failed"
            run.errors = [{"path": MANIFEST_NAME, "code": "manifest", "message": report.message}]
            run.failed = 1
            report.run_id = run.id
            await session.commit()
        logger.warning("platform knowledge: ingestion didn't start: %s", report.message)


# ---------------------------------------------------------------------- status


PageState = Literal["current", "changed", "not_indexed", "missing", "stale_model", "to_retire"]


@dataclass(frozen=True, slots=True)
class PageStatus:
    path: str
    state: PageState
    title: str | None
    indexed_hash: str | None
    chunk_count: int
    ingested_at: datetime | None


@dataclass(frozen=True, slots=True)
class IndexStatus:
    guide_dir: str | None
    embedding_model: str
    manifest_error: str | None
    pages: tuple[PageStatus, ...]
    retired: tuple[str, ...]
    last_runs: tuple[dict[str, object], ...]

    @property
    def up_to_date(self) -> bool:
        return self.manifest_error is None and all(p.state == "current" for p in self.pages)

    def as_dict(self) -> dict[str, object]:
        return {
            "guide_dir": self.guide_dir,
            "embedding_model": self.embedding_model,
            "manifest_error": self.manifest_error,
            "up_to_date": self.up_to_date,
            "pages": [
                {
                    "path": p.path,
                    "state": p.state,
                    "title": p.title,
                    "indexed_version": p.indexed_hash[:12] if p.indexed_hash else None,
                    "chunks": p.chunk_count,
                    "ingested_at": p.ingested_at.isoformat() if p.ingested_at else None,
                }
                for p in self.pages
            ],
            "retired": list(self.retired),
            "last_runs": list(self.last_runs),
        }


async def index_status(ingestor: PlatformKnowledgeIngestor, *, runs: int = 5) -> IndexStatus:
    """Which version of each page is indexed, what changed since, and the last runs."""
    model = ingestor.embedding_model
    manifest_error: str | None = None
    files: tuple[GuideFile, ...] = ()
    try:
        files = ingestor.read_manifest()
    except ManifestError as exc:
        manifest_error = str(exc)
    pages, _ = ingestor.read_pages(files)
    async with ingestor.sessions() as session:
        repo = PlatformKnowledgeRepository(session)
        docs = {d.source_path: d for d in await repo.documents()}
        recent = await repo.runs(runs)
    listed = {f.path for f in files}
    out: list[PageStatus] = []
    for f in files:
        doc = docs.get(f.path)
        active = doc if doc is not None and doc.status == "active" else None
        state: PageState
        if f.path not in pages:
            state = "missing"
        elif active is None:
            state = "not_indexed"
        elif active.content_hash != pages[f.path].digest:
            state = "changed"
        elif active.embedding_model != model:
            state = "stale_model"
        else:
            state = "current"
        out.append(_page_status(f.path, state, active))
    if manifest_error is None:
        # Indexed but no longer listed: still served until the next run retires them.
        for path, doc in docs.items():
            if doc.status == "active" and path not in listed:
                out.append(_page_status(path, "to_retire", doc))
    retired = tuple(p for p, d in docs.items() if d.status == "retired")
    return IndexStatus(
        guide_dir=str(ingestor.guide_dir) if ingestor.guide_dir else None,
        embedding_model=model,
        manifest_error=manifest_error,
        pages=tuple(out),
        retired=retired,
        last_runs=tuple(
            {
                "id": str(r.id),
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                "outcome": r.outcome,
                "embedding_model": r.embedding_model,
                "added": r.added,
                "updated": r.updated,
                "unchanged": r.unchanged,
                "retired": r.retired,
                "failed": r.failed,
                "errors": r.errors,
            }
            for r in recent
        ),
    )


def _page_status(path: str, state: PageState, doc: PlatformKnowledgeDocument | None) -> PageStatus:
    if doc is None:
        return PageStatus(path, state, None, None, 0, None)
    return PageStatus(path, state, doc.title, doc.content_hash, doc.chunk_count, doc.ingested_at)


def _now() -> datetime:
    return datetime.now(UTC)


def _safe_message(exc: Exception) -> str:
    """A short reason, without provider payloads (which could echo input text)."""
    message = getattr(exc, "message", None) or exc.__class__.__name__
    return str(message)[:300]
