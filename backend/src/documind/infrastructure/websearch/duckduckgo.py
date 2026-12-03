"""DuckDuckGo HTML search adapter (no API key)."""

from __future__ import annotations

import logging
import re
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from documind.application.ports import WebSearchHit
from documind.domain.processing.errors import PermanentProcessingError, TransientProcessingError

logger = logging.getLogger(__name__)

_RESULT = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>'
    r'.*?<a[^>]+class="result__snippet"[^>]*>(?P<snippet>.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_TAG = re.compile(r"<[^>]+>")


def _plain(html: str) -> str:
    return " ".join(unescape(_TAG.sub(" ", html)).split())


def _unwrap(href: str) -> str:
    """DuckDuckGo wraps outbound links; unwrap when present."""
    parsed = urlparse(href)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        uddg = parse_qs(parsed.query).get("uddg", [None])[0]
        if uddg:
            return unquote(uddg)
    return href


class DuckDuckGoWebSearch:
    def __init__(self, *, timeout_seconds: float = 15.0) -> None:
        self._timeout = timeout_seconds

    async def search(self, query: str, *, limit: int = 5) -> list[WebSearchHit]:
        cleaned = " ".join(query.split())
        if not cleaned:
            return []
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers={"User-Agent": "DocuMindAI/1.0 (+workspace-web-search)"},
            ) as client:
                response = await client.post(
                    "https://html.duckduckgo.com/html/",
                    data={"q": cleaned},
                )
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise TransientProcessingError(
                "Web search timed out. Please try again.", code="web_search_unavailable"
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("DuckDuckGo search failed: %s", exc)
            raise TransientProcessingError(
                "Web search is temporarily unavailable.", code="web_search_unavailable"
            ) from exc

        hits: list[WebSearchHit] = []
        for match in _RESULT.finditer(response.text):
            url = _unwrap(match.group("href"))
            title = _plain(match.group("title"))
            snippet = _plain(match.group("snippet"))
            if not url.startswith("http") or not title:
                continue
            hits.append(WebSearchHit(title=title[:300], url=url[:2000], snippet=snippet[:1000]))
            if len(hits) >= limit:
                break
        if not hits:
            # Empty can mean a layout change or a genuine empty result set.
            raise PermanentProcessingError(
                "Web search returned no results.", code="web_search_empty"
            )
        return hits
