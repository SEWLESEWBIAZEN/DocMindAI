"""Web search adapter, context builder and settings helpers."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from documind.application.identity.common import RequestMeta
from documind.application.ports import WebSearchHit
from documind.application.rag.web_context import build_web_context
from documind.application.websearch.service import WebSearchSettingsService
from documind.domain.errors import PermissionDeniedError
from documind.domain.identity.permissions import Permission, RoleKey
from documind.domain.identity.policies import WorkspaceContext, WorkspaceKind
from documind.domain.processing.errors import PermanentProcessingError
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
