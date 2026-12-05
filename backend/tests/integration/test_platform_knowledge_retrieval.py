"""Platform knowledge retrieval (ADR 0044 phase 3) against PostgreSQL with pgvector.

Ingests a small guide with the local embedder, then searches it the way an
answer does: hybrid when the asker's embedding model matches the index, keyword
otherwise; retired pages never come back; the plan catalog and the workspace's
own plan appear only when asked for and allowed.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from documind.application.platform_knowledge.ingestion import PlatformKnowledgeIngestor
from documind.application.platform_knowledge.plan_catalog import (
    PLAN_CATALOG_REF,
    WORKSPACE_PLAN_REF,
)
from documind.application.platform_knowledge.retrieval import PlatformKnowledgeRetriever
from documind.core.config import Settings
from documind.domain.errors import PermissionDeniedError
from documind.domain.identity.permissions import ROLE_PERMISSIONS, Permission, RoleKey
from documind.domain.identity.policies import WorkspaceContext, WorkspaceKind
from documind.domain.processing.chunking import ChunkingOptions
from documind.domain.processing.vectors import VECTOR_DIMENSIONS
from documind.domain.rag.models import KnowledgeDomain
from documind.infrastructure.embeddings.local_provider import LocalHashingEmbeddingProvider

pytestmark = pytest.mark.integration

PK_TABLES = "platform_knowledge_chunks, platform_knowledge_documents, platform_knowledge_runs"

SECURITY = """# Security and administration

## Single sign-on

Status: Not supported

SAML single sign-on isn't supported. OpenID Connect sign-in is available.

## Two-factor authentication

Status: Available

Members can turn on two-factor authentication with an authenticator app.
"""

SIGNING = """# Document signing

## Sending a PDF for signature

Status: Not fully verified; Configuration-dependent

Owners send a PDF for signature and each signer gets a link by email.
"""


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
async def guide(tmp_path: Path, sessions: async_sessionmaker[AsyncSession]) -> Path:
    d = tmp_path / "guide"
    d.mkdir()
    (d / "security.md").write_text(SECURITY)
    (d / "signing.md").write_text(SIGNING)
    write_manifest(d, "security.md", "signing.md")
    report = await ingestor(sessions, d).ingest()
    assert report.outcome == "succeeded"
    return d


def write_manifest(d: Path, *paths: str) -> None:
    (d / "manifest.json").write_text(
        json.dumps({"version": 1, "documents": [{"path": p} for p in paths]})
    )


EMBEDDER = LocalHashingEmbeddingProvider(VECTOR_DIMENSIONS)


def ingestor(sessions: async_sessionmaker[AsyncSession], d: Path) -> PlatformKnowledgeIngestor:
    return PlatformKnowledgeIngestor(
        sessions,
        EMBEDDER,
        d,
        chunking=ChunkingOptions(max_tokens=80, overlap_tokens=0, respect_pages=False),
    )


def ctx(role: RoleKey = RoleKey.MEMBER, *, public_only: bool = False) -> WorkspaceContext:
    return WorkspaceContext(
        workspace_id=uuid.uuid4(),
        workspace_kind=WorkspaceKind.ORGANIZATION,
        user_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        role=role,
        permissions=ROLE_PERMISSIONS[role],
        public_only=public_only,
    )


def retriever(sessions: async_sessionmaker[AsyncSession]) -> PlatformKnowledgeRetriever:
    return PlatformKnowledgeRetriever(
        sessions,
        Settings(database_url="postgresql+asyncpg://u@h/d"),
        top_k=3,
    )


async def vector(question: str) -> list[float]:
    return (await EMBEDDER.embed([question])).vectors[0]


async def test_hybrid_search_finds_the_section_with_its_status(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    q = "Does DocuMind support SAML single sign-on?"
    found = await retriever(sessions).retrieve(
        ctx(), q, query_vector=await vector(q), embedding_model=EMBEDDER.model, plan_catalog=False
    )
    assert found.mode == "hybrid"
    top = found.chunks[0]
    assert "SAML" in top.text
    assert top.domain is KnowledgeDomain.PLATFORM_KNOWLEDGE
    assert top.capability_status == "Not supported"
    assert top.heading_path == ("Security and administration", "Single sign-on")
    assert top.document_title == "DocuMind product guide: Security and administration"
    assert top.source_ref is not None
    assert top.source_ref.startswith("security.md@")
    assert top.vector_similarity is not None
    assert top.keyword_rank is not None


async def test_another_embedding_model_gets_keyword_search(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    q = "How do I send a PDF for signature?"
    found = await retriever(sessions).retrieve(
        ctx(),
        q,
        query_vector=await vector(q),
        embedding_model="text-embedding-3-small",
        plan_catalog=False,
    )
    assert found.mode == "keyword"
    assert found.chunks
    assert "signature" in found.chunks[0].text
    assert all(c.vector_similarity is None for c in found.chunks)


async def test_no_query_vector_gets_keyword_search(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    found = await retriever(sessions).retrieve(
        ctx(),
        "two-factor authentication",
        query_vector=None,
        embedding_model=None,
        plan_catalog=False,
    )
    assert found.mode == "keyword"
    assert "two-factor" in found.chunks[0].text


async def test_a_retired_page_is_never_returned(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    write_manifest(guide, "security.md")
    assert (await ingestor(sessions, guide).ingest()).retired == ["signing.md"]
    q = "send a PDF for signature"
    found = await retriever(sessions).retrieve(
        ctx(), q, query_vector=await vector(q), embedding_model=EMBEDDER.model, plan_catalog=False
    )
    assert not any(c.source_ref and c.source_ref.startswith("signing.md") for c in found.chunks)


async def test_the_plan_catalog_comes_first_and_the_workspace_plan_needs_usage_read(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    q = "How much does the Pro plan cost?"
    member = await retriever(sessions).retrieve(
        ctx(RoleKey.MEMBER), q, query_vector=None, embedding_model=None, plan_catalog=True
    )
    assert member.chunks[0].source_ref == PLAN_CATALOG_REF
    assert "Pro plan" in member.chunks[0].text
    assert Permission.USAGE_READ not in ROLE_PERMISSIONS[RoleKey.MEMBER]
    assert WORKSPACE_PLAN_REF not in {c.source_ref for c in member.chunks}

    admin = await retriever(sessions).retrieve(
        ctx(RoleKey.ADMIN), q, query_vector=None, embedding_model=None, plan_catalog=True
    )
    plan = next(c for c in admin.chunks if c.source_ref == WORKSPACE_PLAN_REF)
    assert plan.text.startswith("This workspace is on the Free plan.")  # no plan row: Free

    # Never in an answer posted where others read it.
    shared = await retriever(sessions).retrieve(
        ctx(RoleKey.ADMIN, public_only=True),
        q,
        query_vector=None,
        embedding_model=None,
        plan_catalog=True,
    )
    assert WORKSPACE_PLAN_REF not in {c.source_ref for c in shared.chunks}


async def test_the_catalog_is_only_added_when_asked_for(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    found = await retriever(sessions).retrieve(
        ctx(), "SAML", query_vector=None, embedding_model=None, plan_catalog=False
    )
    assert PLAN_CATALOG_REF not in {c.source_ref for c in found.chunks}


async def test_asking_requires_conversations_use(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    c = ctx()
    no_chat = WorkspaceContext(
        **{**{f: getattr(c, f) for f in c.__dataclass_fields__}, "permissions": frozenset()}
    )
    with pytest.raises(PermissionDeniedError):
        await retriever(sessions).retrieve(
            no_chat, "SAML", query_vector=None, embedding_model=None, plan_catalog=False
        )


async def test_the_search_session_is_read_only(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    """The retriever's transaction refuses writes, so a bug can't modify the guide."""
    from sqlalchemy.exc import DBAPIError

    async with sessions() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        with pytest.raises(DBAPIError):
            await session.execute(text("DELETE FROM platform_knowledge_chunks"))


# ------------------------------------------------- phase 4: citation checks


async def test_a_cited_passage_stops_being_active_when_its_page_changes(
    sessions: async_sessionmaker[AsyncSession], guide: Path
) -> None:
    """An answer checks its guide citations against the active guide when it finishes."""
    r = retriever(sessions)
    found = await r.retrieve(
        ctx(), "SAML single sign-on", query_vector=None, embedding_model=None, plan_catalog=False
    )
    saml = next(c for c in found.chunks if "SAML" in c.text)
    signing = (
        await r.retrieve(
            ctx(), "signature", query_vector=None, embedding_model=None, plan_catalog=False
        )
    ).chunks[0]
    assert await r.active_chunks([saml.chunk_id, signing.chunk_id]) == {
        saml.chunk_id,
        signing.chunk_id,
    }

    # The security page is rewritten and the signing page retired.
    (guide / "security.md").write_text(SECURITY.replace("isn't supported", "is planned"))
    write_manifest(guide, "security.md")
    assert (await ingestor(sessions, guide).ingest()).outcome == "succeeded"
    assert await r.active_chunks([saml.chunk_id, signing.chunk_id]) == frozenset()
    assert await r.active_chunks([]) == frozenset()


async def test_citation_source_kinds_are_checked_by_the_database(migrated_test_db: str) -> None:
    engine = create_async_engine(migrated_test_db)
    try:
        async with engine.connect() as conn:
            check = await conn.scalar(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = 'ck_message_citations_source_kind_valid'"
                )
            )
    finally:
        await engine.dispose()
    assert check is not None
    assert "source_kind IS NULL" in check  # rows written before the column existed
    for kind in ("document", "web", "product_guide", "plan_catalog"):
        assert f"'{kind}'" in check
