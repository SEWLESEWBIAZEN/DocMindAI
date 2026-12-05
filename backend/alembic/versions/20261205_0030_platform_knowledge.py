"""Platform knowledge index (ADR 0044): the DocuMind product guide, searchable.

Control plane only: these tables hold DocuMind's own documentation, have no
workspace column, and are never part of a data plane.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "platform_knowledge_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_path", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("embedding_model", sa.String(length=100), nullable=True),
        sa.Column("chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("ingested_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("retired_at", TZ, nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'retired')", name="ck_platform_knowledge_documents_status"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_knowledge_documents"),
        sa.UniqueConstraint("source_path", name="uq_platform_knowledge_documents_source_path"),
    )
    op.create_table(
        "platform_knowledge_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column(
            "heading_path",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("capability_status", sa.String(length=200), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column(
            "search_tsv",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english'::regconfig, search_text)", persisted=True),
            nullable=True,
        ),
        sa.Column("embedding", Vector(1536), nullable=True),
        sa.Column("embedding_model", sa.String(length=100), nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["platform_knowledge_documents.id"],
            name="fk_platform_knowledge_chunks_document",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_knowledge_chunks"),
        sa.UniqueConstraint(
            "document_id",
            "chunk_index",
            name="uq_platform_knowledge_chunks_document_id_chunk_index",
        ),
    )
    op.create_index(
        "ix_platform_knowledge_chunks_document_id",
        "platform_knowledge_chunks",
        ["document_id"],
    )
    op.create_index(
        "ix_platform_knowledge_chunks_embedding_hnsw",
        "platform_knowledge_chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_platform_knowledge_chunks_search_tsv",
        "platform_knowledge_chunks",
        ["search_tsv"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "platform_knowledge_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("started_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", TZ, nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("embedding_model", sa.String(length=100), nullable=True),
        sa.Column("added", sa.Integer(), nullable=False),
        sa.Column("updated", sa.Integer(), nullable=False),
        sa.Column("unchanged", sa.Integer(), nullable=False),
        sa.Column("retired", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("embedding_tokens", sa.Integer(), nullable=False),
        sa.Column(
            "errors",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_knowledge_runs"),
    )
    op.create_index(
        "ix_platform_knowledge_runs_started_at", "platform_knowledge_runs", ["started_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_platform_knowledge_runs_started_at", table_name="platform_knowledge_runs")
    op.drop_table("platform_knowledge_runs")
    op.drop_index("ix_platform_knowledge_chunks_search_tsv", table_name="platform_knowledge_chunks")
    op.drop_index(
        "ix_platform_knowledge_chunks_embedding_hnsw", table_name="platform_knowledge_chunks"
    )
    op.drop_index(
        "ix_platform_knowledge_chunks_document_id", table_name="platform_knowledge_chunks"
    )
    op.drop_table("platform_knowledge_chunks")
    op.drop_table("platform_knowledge_documents")
