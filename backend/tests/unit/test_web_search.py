"""Web search adapter, context builder and settings helpers."""

from __future__ import annotations

import uuid
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError

from documind.application.conversations.views import _citation_url, citation_info
from documind.application.identity.common import RequestMeta
from documind.application.ports import WebSearchHit
from documind.application.rag.web_context import build_web_context
from documind.application.websearch.flags import read_web_search_enabled
from documind.application.websearch.service import WebSearchSettingsService
from documind.domain.errors import PermissionDeniedError
from documind.domain.identity.permissions import Permission, RoleKey
from documind.domain.identity.policies import WorkspaceContext, WorkspaceKind
from documind.domain.processing.errors import PermanentProcessingError
from documind.infrastructure.database.models import MessageCitation
from documind.infrastructure.database.repositories.conversations import _CITATION_READ
from documind.infrastructure.websearch.duckduckgo import DuckDuckGoWebSearch, _unwrap

DDG = "documind.infrastructure.websearch.duckduckgo.httpx.AsyncClient"

HTML = """
<html><body>
<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">
Alpha Title</a>
<a class="result__snippet">Alpha snippet text.</a>
<a class="result__a" href="https://example.com/b">Beta Title</a>
<a class="result__snippet">Beta snippet text.</a>
</body></html>
"""


def test_unwrap_duckduckgo_redirect() -> None:
    wrapped = "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage"
    assert _unwrap(wrapped) == "https://example.com/page"
    assert _unwrap("https://example.com/direct") == "https://example.com/direct"


@pytest.mark.asyncio
async def test_duckduckgo_parses_html(monkeypatch: pytest.MonkeyPatch) -> None:
    response = MagicMock()
    response.text = HTML
    response.raise_for_status = MagicMock()

    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.post = AsyncMock(return_value=response)
    monkeypatch.setattr(DDG, lambda **_: client)

    hits = await DuckDuckGoWebSearch().search("notice", limit=5)
    assert hits[0].url == "https://example.com/a"
    assert hits[0].title == "Alpha Title"
    assert "Alpha snippet" in hits[0].snippet
    assert hits[1].url == "https://example.com/b"


@pytest.mark.asyncio
async def test_duckduckgo_empty_is_permanent(monkeypatch: pytest.MonkeyPatch) -> None:
    response = MagicMock()
    response.text = "<html><body>no results</body></html>"
    response.raise_for_status = MagicMock()
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.post = AsyncMock(return_value=response)
    monkeypatch.setattr(DDG, lambda **_: client)

    with pytest.raises(PermanentProcessingError) as exc:
        await DuckDuckGoWebSearch().search("zzzz")
    assert exc.value.code == "web_search_empty"


def test_build_web_context_sets_urls() -> None:
    hits = [
        WebSearchHit("One", "https://example.com/1", "Snippet one"),
        WebSearchHit("Two", "https://example.com/2", "Snippet two"),
    ]
    ctx = build_web_context(hits, max_tokens=2000)
    assert len(ctx.sources) == 2
    assert ctx.sources[0].chunk.url == "https://example.com/1"
    assert 'url="https://example.com/1"' in ctx.text


@pytest.mark.asyncio
async def test_settings_service_requires_update_permission() -> None:
    session = AsyncMock()
    service = WebSearchSettingsService(session, RequestMeta(), provider_configured=True)
    ctx = WorkspaceContext(
        workspace_id=uuid.uuid4(),
        workspace_kind=WorkspaceKind.ORGANIZATION,
        user_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        role=RoleKey.MEMBER,
        permissions=frozenset({Permission.WORKSPACE_READ}),
    )
    with pytest.raises(PermissionDeniedError):
        await service.set_enabled(ctx, True)


@pytest.mark.asyncio
async def test_read_web_search_enabled_missing_column() -> None:
    session = AsyncMock()
    nested = AsyncMock()
    nested.__aenter__ = AsyncMock(return_value=nested)
    nested.__aexit__ = AsyncMock(return_value=False)
    session.begin_nested = MagicMock(return_value=nested)
    session.scalar = AsyncMock(side_effect=ProgrammingError("SELECT", {}, Exception("undefined")))
    assert await read_web_search_enabled(session, uuid.uuid4()) is False


def test_citation_url_skipped_when_deferred_unloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    citation = MessageCitation(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        number=1,
        document_id=None,
        chunk_id=None,
        document_name="Doc",
        page_start=1,
        page_end=1,
        heading_path=[],
        excerpt="x",
        label="Doc, p. 1",
        spoken_label="Doc, page 1",
    )

    class _State:
        unloaded: ClassVar[set[str]] = {"url"}

    monkeypatch.setattr(
        "documind.application.conversations.views.sa_inspect", lambda _obj: _State()
    )
    assert _citation_url(citation) is None
    info = citation_info(citation, available=True)
    assert info.url is None
    assert info.document_available is True


def test_citation_select_sql_omits_url() -> None:
    from sqlalchemy.dialects import postgresql

    stmt = select(MessageCitation).options(_CITATION_READ)
    sql = str(stmt.compile(dialect=postgresql.dialect())).lower()
    assert "document_name" in sql
    assert "message_citations.url" not in sql.replace('"', "")
