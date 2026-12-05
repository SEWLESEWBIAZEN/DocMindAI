"""Platform knowledge index (ADR 0044): the DocuMind product guide, searchable.

Control-plane tables only. They have **no workspace column**: they belong to
DocuMind, not to a customer, so no workspace-scoped query can return them, they
are never copied into a dedicated or customer-hosted data plane (they are not in
``DATA_PLANE_TABLES``), and they never appear in a library, export or quota.
They are written only by the operator's ingestion command and read only through
the platform knowledge retriever.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from documind.domain.processing.vectors import VECTOR_DIMENSIONS
from documind.infrastructure.database.base import Base
from documind.infrastructure.database.models.identity import TZ


class PlatformKnowledgeDocument(Base):
    """One guide page, as last indexed. ``retired`` pages have no chunks."""

    __tablename__ = "platform_knowledge_documents"
    __table_args__ = (CheckConstraint("status IN ('active', 'retired')", name="status"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    #: Path relative to the guide directory, e.g. ``document-signing.md``.
    source_path: Mapped[str] = mapped_column(String(255), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    #: SHA-256 of the file as indexed: the version citations point to.
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ingested_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    retired_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class PlatformKnowledgeChunk(Base):
    """A searchable passage of a guide page, with its section and status."""

    __tablename__ = "platform_knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index"),
        Index(
            "ix_platform_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_platform_knowledge_chunks_search_tsv", "search_tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("platform_knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    heading_path: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    #: The guide's status words for this section ("Not fully verified", ...), if stated.
    capability_status: Mapped[str | None] = mapped_column(String(200))
    #: The document's content hash when this chunk was made.
    content_hash: Mapped[str] = mapped_column(String(64))
    #: Title, headings and text: what keyword search matches (headings carry the
    #: question in the FAQ, e.g. "Does DocuMind support SAML?").
    search_text: Mapped[str] = mapped_column(Text)
    search_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english'::regconfig, search_text)", persisted=True)
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(VECTOR_DIMENSIONS))
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class PlatformKnowledgeRun(Base):
    """One ingestion run: what it did and which files failed (no document text)."""

    __tablename__ = "platform_knowledge_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    started_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(TZ)
    #: running | succeeded | partial | failed
    outcome: Mapped[str] = mapped_column(String(16), default="running")
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    added: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    retired: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    embedding_tokens: Mapped[int] = mapped_column(Integer, default=0)
    #: [{"path": ..., "code": ..., "message": ...}] — never document text.
    errors: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
