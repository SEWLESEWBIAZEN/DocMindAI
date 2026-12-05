"""Retrieval and answer value objects."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class KnowledgeDomain(StrEnum):
    """Where an answer's knowledge comes from (ADR 0044). Decided before retrieval."""

    #: DocuMind's own product guide and plan catalog: DocuMind's, never a customer's.
    PLATFORM_KNOWLEDGE = "platform_knowledge"
    #: The workspace's documents, under the usual visibility rules.
    USER_DOCUMENTS = "user_documents"
    #: Approved workspace knowledge (ADR 0043).
    ORGANIZATION_KNOWLEDGE = "organization_knowledge"
    #: The asker's own approved memories (ADR 0043).
    PERSONAL_MEMORY = "personal_memory"
    #: World knowledge. Recorded only: there is no ungrounded answer path (ADR 0044
    #: decision 1); such questions are declined, or use web search if allowed.
    GENERAL_KNOWLEDGE = "general_knowledge"


class SourceKind(StrEnum):
    """What a source is, for the model's context and the citation card (ADR 0044)."""

    DOCUMENT = "document"  # one of the workspace's documents
    WEB = "web"  # a public web page (workspace web search)
    PRODUCT_GUIDE = "product_guide"  # DocuMind's product guide
    PLAN_CATALOG = "plan_catalog"  # DocuMind's plans and prices (or the workspace's plan)


#: Kinds that describe DocuMind itself rather than anything of the customer's.
PLATFORM_KINDS = frozenset({SourceKind.PRODUCT_GUIDE, SourceKind.PLAN_CATALOG})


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
    #: The knowledge domain this passage belongs to. Anything but USER_DOCUMENTS has
    #: no row in the workspace's documents, so it is never cited by document id.
    domain: KnowledgeDomain = KnowledgeDomain.USER_DOCUMENTS
    #: Platform knowledge: the guide section's status words ("Not fully verified", ...).
    capability_status: str | None = None
    #: Platform knowledge: where the passage came from and which version
    #: ("document-signing.md@3f2a9c01d4e5"), for tracing and citations.
    source_ref: str | None = None
    kind: SourceKind = SourceKind.DOCUMENT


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
    #: What was cited (ADR 0044): "document", "web", "product_guide" or "plan_catalog".
    source_kind: str = SourceKind.DOCUMENT.value
    #: For the product guide: page and indexed version ("document-signing.md@3f2a9c01d4e5").
    source_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Turn:
    """One earlier exchange of a conversation: a question and its completed answer."""

    question: str
    answer: str
