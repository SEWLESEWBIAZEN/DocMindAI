"""Retrieval and answer value objects."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    chunk_index: int
    text: str
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    # Fused relevance (higher is better) and its components.
    score: float
    vector_similarity: float | None = None
    keyword_rank: float | None = None
    #: Set for public-web hits used when workspace web search is enabled.
    url: str | None = None


@dataclass(frozen=True, slots=True)
class LibraryDocument:
    """A document the asker can see, for questions about the documents themselves
    ("which did I upload last?") rather than their content."""

    title: str
    uploaded_at: datetime
    status: str
    uploaded_by_asker: bool


@dataclass(frozen=True, slots=True)
class ContextSource:
    number: int
    chunk: RetrievedChunk


@dataclass(frozen=True, slots=True)
class BuiltContext:
    sources: tuple[ContextSource, ...]
    text: str
    token_count: int
    dropped: int  # retrieved chunks left out (budget or near-duplicates)


@dataclass(frozen=True, slots=True)
class Citation:
    number: int
    document_id: uuid.UUID | None
    document_name: str
    chunk_id: uuid.UUID | None
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    excerpt: str
    # "Halcyon MSA, p. 14" for display; "Halcyon MSA, page 14" for speech (ADR 0011).
    label: str
    spoken_label: str
    #: Public web URL when this citation came from workspace web search.
    url: str | None = None


@dataclass(frozen=True, slots=True)
class Turn:
    """One earlier exchange of a conversation: a question and its completed answer."""

    question: str
    answer: str
