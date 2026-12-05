"""Tenant-scoped chunk retrieval: vector (pgvector HNSW) and keyword (Postgres FTS).

Every query applies the full visibility filter in SQL, so nothing outside the
caller's workspace (or archived, unfinished, superseded or embedded with a
different model) can ever be returned, even before Python sees a row:

- ``chunk.workspace_id`` and ``document.workspace_id`` both equal the workspace;
- the document is ``ready`` and not archived;
- the chunk belongs to the document's *current* version;
- the chunk was embedded with the configured model (vector search only);
- optional source selection: chunks of the selected documents *or* of
  documents in the selected collections (an empty selection matches nothing).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    case,
    cast,
    exists,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from documind.domain.rag.models import LibraryDocument, RetrievedChunk
from documind.infrastructure.database.models import (
    Document,
    DocumentChunk,
    DocumentCollection,
    DocumentCollectionItem,
)
from documind.infrastructure.database.repositories.visibility import (
    collection_visible,
    document_visible,
)

_TS_CONFIG = "english"


@dataclass(frozen=True, slots=True)
class SearchScope:
    """``None`` for both means the whole workspace; otherwise the union of the two."""

    workspace_id: uuid.UUID
    document_ids: frozenset[uuid.UUID] | None = None
    collection_ids: frozenset[uuid.UUID] | None = None
    #: Filter to what this user may see (ADR 0036); ``None``: no filter.
    viewer: uuid.UUID | None = None
    #: Documents never returned from this scope (ADR 0042: e.g. other people's CVs
    #: when gathering supporting knowledge). Narrows only; never widens.
    exclude_document_ids: frozenset[uuid.UUID] = frozenset()

    def only(self, document_ids: frozenset[uuid.UUID]) -> SearchScope:
        """This scope narrowed to ``document_ids``, which must come from a query over this
        same scope (as ``profile_candidates`` does), so nothing outside it is added.
        Workspace, visibility and exclusions still apply in SQL."""
        return SearchScope(
            self.workspace_id, document_ids, None, self.viewer, self.exclude_document_ids
        )

    def without(self, document_ids: frozenset[uuid.UUID]) -> SearchScope:
        return SearchScope(
            self.workspace_id,
            self.document_ids,
            self.collection_ids,
            self.viewer,
            self.exclude_document_ids | document_ids,
        )

    @property
    def restricted(self) -> bool:
        return self.document_ids is not None or self.collection_ids is not None

    @property
    def empty(self) -> bool:
        return self.restricted and not (self.document_ids or self.collection_ids)


@dataclass(frozen=True, slots=True)
class KnowledgeDocument:
    """A searchable document's knowledge metadata (ADR 0042). No content."""

    id: uuid.UUID
    title: str
    knowledge_role: str | None
    role_source: str | None
    role_confidence: float | None
    profile_user_id: uuid.UUID | None
    uploaded_by_user_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class DocumentAvailability:
    id: uuid.UUID
    title: str
    status: str
    archived: bool


def _visible(scope: SearchScope) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        DocumentChunk.workspace_id == scope.workspace_id,
        Document.workspace_id == scope.workspace_id,
        Document.status == "ready",
        Document.archived_at.is_(None),
        DocumentChunk.document_version_id == Document.current_version_id,
        document_visible(Document.id, scope.viewer),
    ]
    if scope.exclude_document_ids:
        conditions.append(DocumentChunk.document_id.not_in(scope.exclude_document_ids))
    if scope.restricted:
        selected: list[ColumnElement[bool]] = []
        if scope.document_ids:
            selected.append(DocumentChunk.document_id.in_(scope.document_ids))
        if scope.collection_ids:
            selected.append(
                exists().where(
                    DocumentCollectionItem.workspace_id == scope.workspace_id,
                    DocumentCollectionItem.document_id == DocumentChunk.document_id,
                    DocumentCollectionItem.collection_id.in_(scope.collection_ids),
                )
            )
        conditions.append(or_(*selected) if selected else false())
    return conditions


def _base(*extra: Any) -> Select[Any]:
    return select(DocumentChunk, Document.title, *extra).join(
        Document,
        and_(
            Document.id == DocumentChunk.document_id,
            Document.workspace_id == DocumentChunk.workspace_id,
        ),
    )


def _to_domain(
    chunk: DocumentChunk,
    title: str,
    *,
    score: float,
    similarity: float | None = None,
    keyword_rank: float | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        document_title=title,
        chunk_index=chunk.chunk_index,
        text=chunk.text,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        heading_path=tuple(chunk.heading_path or ()),
        score=score,
        vector_similarity=similarity,
        keyword_rank=keyword_rank,
    )


def _documents_in(scope: SearchScope) -> list[ColumnElement[bool]]:
    """Non-archived documents of the workspace the viewer may see, within the selection."""
    conditions: list[ColumnElement[bool]] = [
        Document.workspace_id == scope.workspace_id,
        Document.archived_at.is_(None),
        document_visible(Document.id, scope.viewer),
    ]
    if scope.exclude_document_ids:
        conditions.append(Document.id.not_in(scope.exclude_document_ids))
    if scope.restricted:
        selected: list[ColumnElement[bool]] = []
        if scope.document_ids:
            selected.append(Document.id.in_(scope.document_ids))
        if scope.collection_ids:
            selected.append(
                exists().where(
                    DocumentCollectionItem.workspace_id == scope.workspace_id,
                    DocumentCollectionItem.document_id == Document.id,
                    DocumentCollectionItem.collection_id.in_(scope.collection_ids),
                )
            )
        conditions.append(or_(*selected) if selected else false())
    return conditions


class RetrievalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def vector_search(
        self,
        scope: SearchScope,
        vector: Sequence[float],
        *,
        embedding_model: str,
        limit: int,
        min_similarity: float,
        ef_search: int,
    ) -> list[RetrievedChunk]:
        """Nearest chunks by cosine similarity (1 - cosine distance), best first."""
        # Filtered HNSW scans can return fewer rows than LIMIT; iterative scans
        # (pgvector >= 0.8) keep scanning until enough rows pass the filters.
        # Transaction-local, so pooled connections are unaffected.
        await self._s.execute(
            select(
                func.set_config("hnsw.iterative_scan", "relaxed_order", True),
                func.set_config("hnsw.ef_search", str(max(ef_search, limit)), True),
            )
        )
        distance = DocumentChunk.embedding.cosine_distance(list(vector)).label("distance")
        stmt = (
            _base(distance)
            .where(*_visible(scope), DocumentChunk.embedding_model == embedding_model)
            .order_by(distance)
            .limit(limit)
        )
        hits: list[RetrievedChunk] = []
        for chunk, title, dist in (await self._s.execute(stmt)).all():
            similarity = 1.0 - float(dist)
            if similarity >= min_similarity:
                hits.append(_to_domain(chunk, title, score=similarity, similarity=similarity))
        # relaxed_order may return rows slightly out of order.
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits

    async def stale_documents(
        self, scope: SearchScope, embedding_model: str, *, sample: int = 3
    ) -> tuple[int, list[str]]:
        """Searchable documents in scope with chunks from another embedding model.

        Vector search can't see those chunks, so callers tell the user rather than
        answering as if the documents didn't exist. Returns the count and a few titles.
        """
        stale = (
            select(DocumentChunk.document_id)
            .join(
                Document,
                and_(
                    Document.id == DocumentChunk.document_id,
                    Document.workspace_id == DocumentChunk.workspace_id,
                ),
            )
            .where(*_visible(scope), DocumentChunk.embedding_model != embedding_model)
            .distinct()
            .subquery()
        )
        count = int((await self._s.execute(select(func.count()).select_from(stale))).scalar_one())
        if not count:
            return 0, []
        titles = (
            await self._s.execute(
                select(Document.title)
                .where(Document.id.in_(select(stale.c.document_id)))
                .order_by(Document.title)
                .limit(sample)
            )
        ).scalars()
        return count, list(titles)

    async def keyword_search(
        self, scope: SearchScope, query: str, *, limit: int
    ) -> list[RetrievedChunk]:
        """Full-text matches ranked by cover density (``ts_rank_cd``), best first.

        ``websearch_to_tsquery`` parses free text safely (quotes, ``or``, ``-``)
        and never raises on user input. Its AND between terms is relaxed to OR,
        because questions contain words a relevant passage need not repeat;
        passages matching more (and closer) terms still rank higher. Quoted
        phrases keep their phrase operator, and a query with an exclusion
        (``-term``) keeps strict AND so the exclusion still applies.
        """
        parsed = cast(func.websearch_to_tsquery(_TS_CONFIG, query), Text)
        relaxed = case(
            (func.strpos(parsed, "!") > 0, parsed),
            else_=func.replace(parsed, " & ", " | "),
        )
        tsquery = cast(relaxed, TSQUERY)
        rank = func.ts_rank_cd(DocumentChunk.search_tsv, tsquery).label("rank")
        stmt = (
            _base(rank)
            .where(*_visible(scope), DocumentChunk.search_tsv.op("@@")(tsquery))
            .order_by(rank.desc(), DocumentChunk.id)
            .limit(limit)
        )
        return [
            _to_domain(chunk, title, score=float(r), keyword_rank=float(r))
            for chunk, title, r in (await self._s.execute(stmt)).all()
        ]

    async def document_chunks(
        self,
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        page_start: int | None,
        page_end: int | None,
        limit: int,
        viewer: uuid.UUID | None = None,
    ) -> list[RetrievedChunk]:
        """A document's current chunks in reading order, optionally limited to pages.

        Same visibility filter as search: ready, not archived, current version.
        """
        scope = SearchScope(workspace_id, frozenset({document_id}), None, viewer)
        stmt = _base().where(*_visible(scope))
        if page_start is not None:
            stmt = stmt.where(
                func.coalesce(DocumentChunk.page_end, DocumentChunk.page_start) >= page_start
            )
        if page_end is not None:
            stmt = stmt.where(DocumentChunk.page_start <= page_end)
        stmt = stmt.order_by(DocumentChunk.chunk_index).limit(limit)
        return [
            _to_domain(chunk, title, score=1.0)
            for chunk, title in (await self._s.execute(stmt)).all()
        ]

    async def documents(
        self, workspace_id: uuid.UUID, ids: set[uuid.UUID], *, viewer: uuid.UUID | None = None
    ) -> dict[uuid.UUID, DocumentAvailability]:
        stmt = select(Document.id, Document.title, Document.status, Document.archived_at).where(
            Document.workspace_id == workspace_id,
            Document.id.in_(ids),
            document_visible(Document.id, viewer),
        )
        return {
            row.id: DocumentAvailability(row.id, row.title, row.status, row.archived_at is not None)
            for row in (await self._s.execute(stmt)).all()
        }

    async def searchable_documents(
        self, scope: SearchScope, *, limit: int
    ) -> tuple[list[DocumentAvailability], int]:
        """Ready, non-archived documents visible in ``scope``, title order.

        Returns the capped list and the total count before the limit.
        """
        if scope.empty:
            return [], 0
        conditions = [
            *_documents_in(scope),
            Document.status == "ready",
            Document.current_version_id.is_not(None),
        ]
        total = int(
            (
                await self._s.execute(select(func.count()).select_from(Document).where(*conditions))
            ).scalar_one()
        )
        if total == 0 or limit <= 0:
            return [], total
        rows = (
            await self._s.execute(
                select(Document.id, Document.title, Document.status, Document.archived_at)
                .where(*conditions)
                .order_by(Document.title, Document.id)
                .limit(limit)
            )
        ).all()
        docs = [
            DocumentAvailability(row.id, row.title, row.status, row.archived_at is not None)
            for row in rows
        ]
        return docs, total

    async def knowledge_documents(
        self, scope: SearchScope, *, limit: int = 500
    ) -> list[KnowledgeDocument]:
        """Searchable documents in ``scope`` with their knowledge role and profile owner.

        Same workspace, visibility and selection filter as retrieval: a document the
        asker can't read is never returned, so it can never be treated as their
        profile or as supporting material.
        """
        if scope.empty:
            return []
        stmt = (
            select(
                Document.id,
                Document.title,
                Document.knowledge_role,
                Document.knowledge_role_source,
                Document.knowledge_role_confidence,
                Document.profile_user_id,
                Document.uploaded_by_user_id,
            )
            .where(*_documents_in(scope), Document.status == "ready")
            .order_by(Document.created_at.desc(), Document.id)
            .limit(limit)
        )
        rows = (await self._s.execute(stmt)).all()
        return [KnowledgeDocument(*row) for row in rows]

    async def first_chunk_text(
        self, workspace_id: uuid.UUID, document_id: uuid.UUID, *, viewer: uuid.UUID | None
    ) -> str:
        """Opening text of a document (its header: name, title), or ``""``.

        Headings are included: a Markdown or Word document's top heading (often the
        person's name on a CV) is kept in the heading path, not in the chunk text.
        """
        chunks = await self.document_chunks(
            workspace_id, document_id, page_start=None, page_end=None, limit=1, viewer=viewer
        )
        if not chunks:
            return ""
        return "\n".join([*chunks[0].heading_path, chunks[0].text])

    async def recent_documents(
        self, scope: SearchScope, *, asker: uuid.UUID | None, limit: int
    ) -> tuple[list[LibraryDocument], int]:
        """Documents visible in ``scope``, newest upload first, whatever their processing
        status, with the total before the limit. ``asker`` marks their own uploads."""
        if scope.empty or limit <= 0:
            return [], 0
        conditions = _documents_in(scope)
        total = int(
            (
                await self._s.execute(select(func.count()).select_from(Document).where(*conditions))
            ).scalar_one()
        )
        if total == 0:
            return [], 0
        rows = (
            await self._s.execute(
                select(
                    Document.title,
                    Document.created_at,
                    Document.status,
                    Document.uploaded_by_user_id,
                )
                .where(*conditions)
                .order_by(Document.created_at.desc(), Document.id.desc())
                .limit(limit)
            )
        ).all()
        docs = [
            LibraryDocument(
                title=row.title,
                uploaded_at=row.created_at,
                status=row.status,
                uploaded_by_asker=asker is not None and row.uploaded_by_user_id == asker,
            )
            for row in rows
        ]
        return docs, total

    async def collection_ids(
        self, workspace_id: uuid.UUID, ids: set[uuid.UUID], *, viewer: uuid.UUID | None = None
    ) -> set[uuid.UUID]:
        stmt = select(DocumentCollection.id).where(
            DocumentCollection.workspace_id == workspace_id,
            DocumentCollection.id.in_(ids),
            collection_visible(viewer),
        )
        return set((await self._s.execute(stmt)).scalars())
