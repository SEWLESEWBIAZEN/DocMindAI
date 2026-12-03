"""Multi-document coverage: intent detection, diversification, and prompt scope."""

from __future__ import annotations

import uuid

import pytest

from documind.application.rag.prompting import PromptManager
from documind.domain.rag.context import build_context
from documind.domain.rag.coverage import (
    COVERAGE_DOCUMENT_LIMIT,
    diversify_chunks,
    wants_document_coverage,
)
from documind.domain.rag.models import RetrievedChunk
from documind.domain.rag.prompts import PROMPT_VERSION, SYSTEM_PROMPT


def chunk(
    text: str,
    *,
    doc: uuid.UUID,
    title: str,
    score: float = 1.0,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=doc,
        document_title=title,
        chunk_index=0,
        text=text,
        page_start=1,
        page_end=1,
        heading_path=(),
        score=score,
    )


@pytest.mark.parametrize(
    "question",
    [
        "can you summarize the core points of each one of them",
        "Summarize each of them",
        "Give me an overview of all documents",
        "key points of every document",
        "for each document, list the author",
        "summarize all of these",
        "What does every one of them say about pricing?",
    ],
)
def test_detects_document_coverage_questions(question: str) -> None:
    assert wants_document_coverage(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is the notice period?",
        "compare these two clauses",
        "Who signed the Halcyon MSA?",
        "",
    ],
)
def test_ordinary_questions_are_not_coverage(question: str) -> None:
    assert not wants_document_coverage(question)


def test_diversify_prefers_one_chunk_per_document() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ranked = [
        chunk("a1", doc=a, title="A", score=0.99),
        chunk("a2", doc=a, title="A", score=0.98),
        chunk("a3", doc=a, title="A", score=0.97),
        chunk("b1", doc=b, title="B", score=0.5),
        chunk("c1", doc=c, title="C", score=0.4),
    ]
    chosen = diversify_chunks(ranked, document_ids=[a, b, c], max_chunks=3)
    assert [x.document_id for x in chosen] == [a, b, c]
    assert [x.text for x in chosen] == ["a1", "b1", "c1"]


def test_diversify_fills_remaining_slots_by_rank() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    ranked = [
        chunk("a1", doc=a, title="A", score=0.9),
        chunk("a2", doc=a, title="A", score=0.8),
        chunk("b1", doc=b, title="B", score=0.7),
    ]
    chosen = diversify_chunks(ranked, document_ids=[a, b], max_chunks=3)
    assert [x.text for x in chosen] == ["a1", "b1", "a2"]


def test_build_context_coverage_orders_one_per_document_first() -> None:
    docs = [uuid.uuid4() for _ in range(4)]
    # Three high-scoring chunks from doc0 would normally dominate.
    ranked = [
        chunk("d0-a", doc=docs[0], title="D0", score=0.99),
        chunk("d0-b", doc=docs[0], title="D0", score=0.98),
        chunk("d0-c", doc=docs[0], title="D0", score=0.97),
        chunk("d1", doc=docs[1], title="D1", score=0.4),
        chunk("d2", doc=docs[2], title="D2", score=0.3),
        chunk("d3", doc=docs[3], title="D3", score=0.2),
    ]
    ctx = build_context(ranked, max_tokens=10_000, cover_document_ids=docs)
    titles = [s.chunk.document_title for s in ctx.sources[:4]]
    assert titles == ["D0", "D1", "D2", "D3"]


def test_prompt_includes_documents_in_scope_inventory() -> None:
    doc = uuid.uuid4()
    context = build_context(
        [chunk("Passage about Node.", doc=doc, title="Node.js Design Patterns")],
        max_tokens=1000,
    )
    titles = [
        "Node.js Design Patterns",
        "Designing Data-Intensive Applications",
        "Alex Hormozi 100M Leads",
        "Book Four",
        "Book Five",
        "Book Six",
        "Book Seven",
        "Book Eight",
    ]
    messages = PromptManager().answer_messages(
        "can you summarize the core points of each one of them",
        context,
        scope_titles=titles,
    )
    user = messages[-1].content
    assert "<documents_in_scope>" in user
    for title in titles:
        assert title in user
    assert "8. Book Eight" in user
    assert PROMPT_VERSION == "rag-answer-v3"
    assert "documents_in_scope" in SYSTEM_PROMPT
    assert "Do not treat a question about each/all documents as ambiguous" in SYSTEM_PROMPT
    assert COVERAGE_DOCUMENT_LIMIT >= 8
