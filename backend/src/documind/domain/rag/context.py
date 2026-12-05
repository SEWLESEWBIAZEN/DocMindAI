"""Builds the model context from retrieved chunks.

* Packs the best chunks into a token budget, skipping near-duplicates.
* Numbers sources 1..n; the answer cites them as [n].
* Neutralises markup in document text and metadata so a document can't close
  its <source> block and smuggle in instructions (prompt injection).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence

from documind.domain.processing.tokens import estimate_tokens
from documind.domain.rag.models import (
    PLATFORM_KINDS,
    BuiltContext,
    ContextSource,
    RetrievedChunk,
)

# Every tag the prompts use for structure (answer and follow-up condensation).
_TAG = re.compile(
    r"<(\s*/?\s*)(sources?|question|system|instructions?|conversation|latest|"
    r"documents_in_scope|document_library|today|user_profile|profile_facts|"
    r"reference_material|other_documents|conversation_context|user_statements?|"
    r"context_notes)\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"\w+")
_NEAR_DUPLICATE = 0.8


def neutralize(text: str) -> str:
    """Make prompt-structure tags inert while keeping the text readable."""
    return _TAG.sub(lambda m: "\u2039" + m.group(1) + m.group(2), text)


def _attr(value: str) -> str:
    cleaned = " ".join(neutralize(value).split())
    return (
        cleaned.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def page_label(start: int | None, end: int | None) -> str:
    if start is None:
        return ""
    return str(start) if end in (None, start) else f"{start}-{end}"


def source_block(number: int, chunk: RetrievedChunk) -> str:
    """One numbered ``<source>`` block; its text is neutralized (prompt-injection guard)."""
    return _source_block(number, chunk)


def _source_block(number: int, chunk: RetrievedChunk) -> str:
    attrs = [f'id="{number}"']
    if chunk.kind in PLATFORM_KINDS:
        # ADR 0044: DocuMind's own documentation, labelled so the model never mistakes
        # it for a customer document (or a customer document for it). Customer
        # document blocks are unchanged.
        attrs.append(f'kind="{chunk.kind.value}"')
        if chunk.capability_status:
            attrs.append(f'status="{_attr(chunk.capability_status)}"')
    attrs.append(f'document="{_attr(chunk.document_title)}"')
    pages = page_label(chunk.page_start, chunk.page_end)
    if pages:
        attrs.append(f'page="{pages}"')
    if chunk.heading_path:
        attrs.append(f'section="{_attr(" > ".join(chunk.heading_path))}"')
    return f"<source {' '.join(attrs)}>\n{neutralize(chunk.text)}\n</source>"


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def _is_near_duplicate(candidate: RetrievedChunk, chosen: list[RetrievedChunk]) -> bool:
    words = _words(candidate.text)
    for other in chosen:
        if other.document_id != candidate.document_id:
            continue
        other_words = _words(other.text)
        union = words | other_words
        if union and len(words & other_words) / len(union) >= _NEAR_DUPLICATE:
            return True
    return False


def build_context(
    chunks: Sequence[RetrievedChunk],
    *,
    max_tokens: int,
    cover_document_ids: Sequence[uuid.UUID] | None = None,
) -> BuiltContext:
    """``chunks`` must already be ordered best-first (or coverage-first).

    When ``cover_document_ids`` is set, pack one chunk from each listed document
    before filling remaining budget by the given order, so an "each document"
    answer is not dominated by several passages from the same few titles.
    """
    ordered = list(chunks)
    if cover_document_ids:
        ordered = _coverage_first(ordered, cover_document_ids)

    chosen: list[RetrievedChunk] = []
    blocks: list[str] = []
    tokens = 0
    for chunk in ordered:
        if _is_near_duplicate(chunk, chosen):
            continue
        block = _source_block(len(chosen) + 1, chunk)
        size = estimate_tokens(block)
        if chosen and tokens + size > max_tokens:
            continue  # a smaller, lower-ranked chunk may still fit
        chosen.append(chunk)
        blocks.append(block)
        tokens += size
    return BuiltContext(
        sources=tuple(ContextSource(i + 1, c) for i, c in enumerate(chosen)),
        text="\n\n".join(blocks),
        token_count=tokens,
        dropped=len(chunks) - len(chosen),
    )


def _coverage_first(
    chunks: Sequence[RetrievedChunk], document_ids: Sequence[uuid.UUID]
) -> list[RetrievedChunk]:
    """One best chunk per listed document, then the remaining chunks in order."""
    by_doc: dict[uuid.UUID, list[RetrievedChunk]] = {}
    for chunk in chunks:
        by_doc.setdefault(chunk.document_id, []).append(chunk)
    first: list[RetrievedChunk] = []
    seen: set[uuid.UUID] = set()
    for doc_id in document_ids:
        hits = by_doc.get(doc_id)
        if not hits:
            continue
        best = hits[0]
        first.append(best)
        seen.add(best.chunk_id)
    rest = [c for c in chunks if c.chunk_id not in seen]
    return first + rest
