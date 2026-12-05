"""Turn public web hits into the same numbered <source> context RAG uses."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from documind.application.ports import WebSearchHit
from documind.domain.processing.tokens import estimate_tokens
from documind.domain.rag.context import neutralize, source_block
from documind.domain.rag.models import BuiltContext, ContextSource, RetrievedChunk, SourceKind

# Stable namespace so the same URL maps to the same synthetic ids within a process.
_WEB_NS = uuid.UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")  # URL namespace


def build_web_context(hits: Sequence[WebSearchHit], *, max_tokens: int) -> BuiltContext:
    chosen: list[RetrievedChunk] = []
    blocks: list[str] = []
    tokens = 0
    for hit in hits:
        chunk_id = uuid.uuid5(_WEB_NS, hit.url)
        chunk = RetrievedChunk(
            chunk_id=chunk_id,
            document_id=chunk_id,
            document_title=hit.title or hit.url,
            chunk_index=0,
            text=hit.snippet or hit.title,
            page_start=None,
            page_end=None,
            heading_path=(),
            score=1.0,
            url=hit.url,
            kind=SourceKind.WEB,
        )
        block = source_block(len(chosen) + 1, chunk)
        # Include the URL in the block so the model can cite the page.
        block = block.replace(
            f'document="{_attr(chunk.document_title)}"',
            f'document="{_attr(chunk.document_title)}" url="{_attr(hit.url)}"',
            1,
        )
        size = estimate_tokens(block)
        if chosen and tokens + size > max_tokens:
            break
        chosen.append(chunk)
        blocks.append(block)
        tokens += size
    return BuiltContext(
        sources=tuple(ContextSource(i + 1, c) for i, c in enumerate(chosen)),
        text="\n\n".join(blocks),
        token_count=tokens,
        dropped=max(0, len(hits) - len(chosen)),
    )


def _attr(value: str) -> str:
    cleaned = " ".join(neutralize(value).split())
    return (
        cleaned.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
