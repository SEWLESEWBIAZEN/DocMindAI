"""Detect and pack answers that must cover every document in scope.

Ordinary retrieval returns the best chunks globally. Questions like "summarize
each of them" need every in-scope document represented, not only the titles
that happened to appear in the top hits.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence

from documind.domain.rag.models import RetrievedChunk

# Soft cap so a workspace-wide "all" chat cannot flood the prompt.
COVERAGE_DOCUMENT_LIMIT = 40

# Phrases that ask about every document in the current selection / workspace.
_COVERAGE = re.compile(
    r"(?ix)"
    r"("
    r"\beach\b.*\b(one|doc(?:ument)?s?|of\s+them|of\s+these)\b"
    r"|\bevery\b.*\b(doc(?:ument)?s?|one|of\s+them)\b"
    r"|\ball\b.*\b(of\s+them|of\s+these|doc(?:ument)?s?)\b"
    r"|\b(each|every|all)\s+doc(?:ument)?s?\b"
    r"|\bfor\s+each\b"
    r"|\bone\s+by\s+one\b"
    r"|\b(summarize|summary|summarise|overview|core\s+points?|key\s+points?)"
    r"\b.*\b(them|these|each|every|all)\b"
    r")"
)


def wants_document_coverage(question: str) -> bool:
    """True when the question asks to cover each/all documents in scope."""
    text = " ".join(question.split())
    return bool(text and _COVERAGE.search(text))


def diversify_chunks(
    ranked: Sequence[RetrievedChunk],
    *,
    document_ids: Sequence[uuid.UUID],
    max_chunks: int,
) -> list[RetrievedChunk]:
    """Prefer at least one chunk per document, then fill remaining slots by rank.

    ``ranked`` is best-first. ``document_ids`` is the coverage order (inventory).
    """
    if max_chunks <= 0:
        return []
    by_doc: dict[uuid.UUID, list[RetrievedChunk]] = {}
    for chunk in ranked:
        by_doc.setdefault(chunk.document_id, []).append(chunk)

    chosen: list[RetrievedChunk] = []
    seen: set[uuid.UUID] = set()
    for doc_id in document_ids:
        hits = by_doc.get(doc_id)
        if not hits:
            continue
        best = hits[0]
        if best.chunk_id in seen:
            continue
        chosen.append(best)
        seen.add(best.chunk_id)
        if len(chosen) >= max_chunks:
            return chosen

    for chunk in ranked:
        if chunk.chunk_id in seen:
            continue
        chosen.append(chunk)
        seen.add(chunk.chunk_id)
        if len(chosen) >= max_chunks:
            break
    return chosen
