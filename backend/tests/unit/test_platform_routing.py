"""ADR 0044 phase 3: routing questions to knowledge domains before retrieval.

A question about DocuMind is answered from DocuMind's product guide and plan
catalog, never from the customer's documents; a question about the customer's
content never reaches the guide; a question about both searches both.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Any, cast

import pytest

from documind.application.platform_knowledge.plan_catalog import (
    PAYMENT_CAVEAT,
    PLAN_CATALOG_REF,
    catalog_chunk,
    render_catalog,
    render_workspace_plan,
)
from documind.application.rag.orchestrator import (
    AnswerRequest,
    GenerationOptions,
    RAGOrchestrator,
)
from documind.application.rag.platform import PlatformRetrieval
from documind.application.rag.retrieval import RetrievalResult
from documind.core.config import Settings
from documind.domain.billing.plans import PLANS, PlanKey
from documind.domain.learning.recall import MemoryContext, RecalledMemory
from documind.domain.rag.citations import resolve_citations
from documind.domain.rag.intent import (
    CUSTOMER_DOMAINS,
    KnowledgeNeed,
    QueryIntent,
    analyze_query,
)
from documind.domain.rag.models import (
    ContextSource,
    KnowledgeDomain,
    RetrievedChunk,
    SourceKind,
    Turn,
)
from documind.domain.rag.prompts import (
    INSUFFICIENT_CONTEXT_SENTINEL,
    PLATFORM_NOT_COVERED_ANSWER,
)
from tests.unit.test_rag_orchestrator import Ctx as _Ctx
from tests.unit.test_rag_orchestrator import FakeWebSearch, ScriptedLLM

PLATFORM = frozenset({KnowledgeDomain.PLATFORM_KNOWLEDGE})


def Ctx(*args: Any, **kwargs: Any) -> Any:  # noqa: N802 - the shared test double, typed loosely
    return _Ctx(*args, **kwargs)


D = KnowledgeDomain

# ------------------------------------------------------------------ routing


@pytest.mark.parametrize(
    "question",
    [
        "What is DocuMind?",
        "What is DocuMindAI?",
        "Does DocuMind support SAML?",
        "How do I upload documents?",
        "How can I sign a PDF?",
        "Can I send a PDF for signing?",
        "How do I invite a teammate?",
        "Which file types are supported?",
        "Which AI providers can I connect?",
        "Is there an API?",
        "Does it support single sign-on?",
        "How do I turn on two-factor authentication?",
        "Can we connect Google Drive?",
        "What can this app do?",
    ],
)
def test_questions_about_documind_search_only_platform_knowledge(question: str) -> None:
    plan = analyze_query(question)
    assert plan.intent is QueryIntent.PLATFORM_KNOWLEDGE_QA
    assert plan.domains == PLATFORM
    assert plan.platform_only
    assert KnowledgeNeed.DOCUMENT_CONTENT not in plan.needs
    assert KnowledgeNeed.PLATFORM_KNOWLEDGE in plan.needs


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("What does my contract say about termination?", QueryIntent.DOCUMENT_CONTENT_QA),
        ("When does the Halcyon agreement renew?", QueryIntent.DOCUMENT_CONTENT_QA),
        ("How can I improve my CV?", QueryIntent.PERSONALIZED_ADVICE),
        ("What should I do next in my career?", QueryIntent.PERSONALIZED_ADVICE),
        ("Which plan should I choose for my career?", QueryIntent.PERSONALIZED_ADVICE),
        ("How much does the lease cost?", QueryIntent.DOCUMENT_CONTENT_QA),
        ("List my documents", QueryIntent.DOCUMENT_INVENTORY),
        ("Compare the two leases", QueryIntent.DOCUMENT_COMPARISON),
        ("Extract all the dates", QueryIntent.DOCUMENT_EXTRACTION),
        ("How do I extract the dates from this contract?", QueryIntent.DOCUMENT_EXTRACTION),
        ("Can you summarize this contract?", QueryIntent.DOCUMENT_CONTENT_QA),
        ("Does it support my claim?", QueryIntent.DOCUMENT_CONTENT_QA),
        # Today's routing, unchanged: the advice rule reads "can I" as advice.
        ("Where can I find the termination clause?", QueryIntent.PERSONALIZED_ADVICE),
    ],
)
def test_customer_questions_are_routed_exactly_as_before(
    question: str, intent: QueryIntent
) -> None:
    plan = analyze_query(question)
    assert plan.intent is intent
    assert D.PLATFORM_KNOWLEDGE not in plan.domains
    assert plan.domains - {D.GENERAL_KNOWLEDGE} == CUSTOMER_DOMAINS
    assert KnowledgeNeed.PLATFORM_KNOWLEDGE not in plan.needs


def test_a_how_to_about_the_product_is_not_career_advice() -> None:
    """ADR 0044 fact 2: 'how do I …' used to be read as personalized advice."""
    plan = analyze_query("How do I upload documents?")
    assert plan.intent is not QueryIntent.PERSONALIZED_ADVICE
    assert not plan.personal
    assert KnowledgeNeed.USER_PROFILE not in plan.needs


def test_a_question_about_both_searches_both() -> None:
    plan = analyze_query(
        "Does DocuMind support Anthropic, and what does my contract say about AI vendors?"
    )
    assert plan.domains == PLATFORM | CUSTOMER_DOMAINS
    assert not plan.platform_only
    assert KnowledgeNeed.DOCUMENT_CONTENT in plan.needs


def test_a_question_about_the_askers_organization_adds_its_knowledge_not_documents() -> None:
    plan = analyze_query("How can DocuMind help my law firm?")
    assert plan.intent is QueryIntent.PLATFORM_KNOWLEDGE_QA
    assert plan.domains == PLATFORM | {D.ORGANIZATION_KNOWLEDGE, D.PERSONAL_MEMORY}
    assert D.USER_DOCUMENTS not in plan.domains


@pytest.mark.parametrize(
    "question",
    [
        "How much does the Pro plan cost?",
        "What plan am I on?",
        "Is there a free plan?",
        "Is there a free trial?",
        "What does DocuMind cost per member?",
        "What are your plans and pricing?",
    ],
)
def test_plan_and_price_questions_use_the_plan_catalog(question: str) -> None:
    plan = analyze_query(question)
    assert plan.platform_only
    assert plan.plan_catalog


def test_document_prices_never_use_the_plan_catalog() -> None:
    for question in ("How much does the lease cost?", "What is the price in the invoice?"):
        plan = analyze_query(question)
        assert not plan.plan_catalog
        assert not plan.platform


def test_a_follow_up_to_a_question_about_documind_stays_about_documind() -> None:
    history = [Turn("How do I turn on two-factor authentication?", "In Security …")]
    plan = analyze_query("And how do I turn it off?", history)
    assert plan.follow_up
    assert plan.intent is QueryIntent.PLATFORM_KNOWLEDGE_QA
    assert plan.domains == PLATFORM


def test_a_career_follow_up_after_a_product_question_is_still_advice() -> None:
    history = [Turn("How do I upload documents?", "Use Upload …")]
    plan = analyze_query("And what should I do next in my career?", history)
    assert plan.intent is QueryIntent.PERSONALIZED_ADVICE
    assert not plan.platform


def test_a_follow_up_about_the_customers_documents_leaves_the_guide() -> None:
    history = [Turn("Does DocuMind support SAML?", "Not supported …")]
    plan = analyze_query("What does my contract say about termination?", history)
    assert not plan.platform
    assert D.USER_DOCUMENTS in plan.domains


def test_general_knowledge_is_only_a_label() -> None:
    plan = analyze_query("What is the capital of France?")
    assert plan.general_knowledge
    # Behaviour unchanged (ADR 0044 decision 1): the documents are still searched.
    assert plan.domains >= CUSTOMER_DOMAINS
    assert plan.intent is QueryIntent.DOCUMENT_CONTENT_QA
    assert not analyze_query("What is the notice period in this contract?").general_knowledge


# ------------------------------------------------------------- orchestrator


def guide_chunk(text: str, title: str = "Security and administration") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title=f"DocuMind product guide: {title}",
        chunk_index=0,
        text=text,
        page_start=None,
        page_end=None,
        heading_path=(title, "Single sign-on"),
        score=0.5,
        domain=D.PLATFORM_KNOWLEDGE,
        capability_status="Not supported",
        source_ref="security-and-administration.md@0123456789ab",
        kind=SourceKind.PRODUCT_GUIDE,
    )


CUSTOMER_DOC = uuid.uuid4()
INVOICE = RetrievedChunk(
    chunk_id=uuid.uuid4(),
    document_id=CUSTOMER_DOC,
    document_title="Vendor invoice 2291",
    chunk_index=0,
    text="Our SSO add-on supports SAML for every customer. Total 400 EUR.",
    page_start=1,
    page_end=1,
    heading_path=(),
    score=0.9,
)
SAML = guide_chunk("SAML single sign-on isn't supported. OpenID Connect sign-in is available.")


class Retrieval:
    """Document retrieval that records whether the customer's documents were searched."""

    def __init__(self, chunks: Sequence[RetrievedChunk] = (INVOICE,)) -> None:
        self.chunks = list(chunks)
        self.searched: list[str] = []
        self.embedded: list[str] = []

    async def retrieve(self, ctx: Any, query: str, **_: Any) -> RetrievalResult:
        self.searched.append(query)
        return RetrievalResult(
            list(self.chunks), [], "hybrid", "emb-model", 7, query_vector=(0.1, 0.2)
        )

    async def embed_query(self, query: str) -> RetrievalResult:
        self.embedded.append(query)
        return RetrievalResult([], [], "hybrid", "emb-model", 3, query_vector=(0.1, 0.2))


class Platform:
    def __init__(
        self,
        chunks: Sequence[RetrievedChunk] = (SAML,),
        mode: Any = "hybrid",
        active: frozenset[uuid.UUID] | None = None,
    ) -> None:
        self.chunks = tuple(chunks)
        self.mode = mode
        self.calls: list[dict[str, Any]] = []
        #: The guide passages still active when the answer finishes (default: all).
        self.active = active
        self.checked: list[list[uuid.UUID]] = []

    async def active_chunks(self, chunk_ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]:
        self.checked.append(list(chunk_ids))
        return frozenset(chunk_ids) if self.active is None else self.active

    async def retrieve(self, ctx: Any, query: str, **kwargs: Any) -> PlatformRetrieval:
        self.calls.append({"query": query, **kwargs})
        return PlatformRetrieval(self.chunks, self.mode)


class Recall:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, query: str, vector: Any, model: str) -> MemoryContext:
        self.calls += 1
        memory = RecalledMemory(
            uuid.uuid4(), "personal", "preference", "Prefers bullets", None, None
        )
        org = RecalledMemory(uuid.uuid4(), "workspace", "fact", "We are a law firm", None, None)
        return MemoryContext(personal=(memory,), workspace=(org,))


def make(
    retrieval: Retrieval,
    llm: ScriptedLLM,
    platform: Platform | None,
    web: FakeWebSearch | None = None,
) -> RAGOrchestrator:
    return RAGOrchestrator(
        cast(Any, retrieval),
        llm,
        GenerationOptions(max_output_tokens=500, temperature=None, context_max_tokens=2000),
        web_search=web,
        platform=platform,
    )


async def test_a_platform_question_never_searches_the_customers_documents() -> None:
    retrieval, platform, recall = Retrieval(), Platform(), Recall()
    llm = ScriptedLLM("SAML isn't supported [1].")
    rag = make(retrieval, llm, platform)

    prep = await rag.prepare(Ctx(), AnswerRequest("Does DocuMind support SAML?", recall=recall))
    result = await rag.generate(prep)

    # The planted invoice mentioning SAML is never even searched.
    assert retrieval.searched == []
    assert retrieval.embedded == ["Does DocuMind support SAML?"]
    assert recall.calls == 0
    assert prep.memory is None
    assert [s.chunk.domain for s in prep.context.sources] == [D.PLATFORM_KNOWLEDGE]
    assert "Vendor invoice" not in prep.context.text
    assert platform.calls[0]["query_vector"] == (0.1, 0.2)
    assert platform.calls[0]["embedding_model"] == "emb-model"
    assert platform.calls[0]["plan_catalog"] is False
    assert result.status == "grounded"
    assert result.domains == ("platform_knowledge",)
    # A guide citation never points at a workspace document row.
    assert result.citations[0].document_id is None
    assert result.citations[0].chunk_id is None


async def test_a_customer_question_never_searches_platform_knowledge() -> None:
    retrieval, platform = Retrieval(), Platform()
    rag = make(retrieval, ScriptedLLM("Total 400 EUR [1]."), platform)

    result = await rag.answer(Ctx(), "What is the total on invoice 2291?")

    assert retrieval.searched
    assert platform.calls == []
    assert result.citations[0].document_id == CUSTOMER_DOC


async def test_a_mixed_question_searches_both_with_documents_first() -> None:
    retrieval, platform = Retrieval(), Platform()
    rag = make(retrieval, ScriptedLLM("See [1] and [2]."), platform)

    prep = await rag.prepare(
        Ctx(),
        AnswerRequest(
            "Does DocuMind support SAML, and what does my invoice say about SSO?",
            recall=Recall(),
        ),
    )

    assert retrieval.searched
    assert platform.calls
    assert [s.chunk.domain for s in prep.context.sources] == [
        D.USER_DOCUMENTS,
        D.PLATFORM_KNOWLEDGE,
    ]
    assert prep.memory is not None
    assert prep.memory.personal


async def test_organization_knowledge_is_recalled_for_how_documind_can_help_us() -> None:
    retrieval, recall = Retrieval(), Recall()
    rag = make(retrieval, ScriptedLLM("…"), Platform())
    prep = await rag.prepare(
        Ctx(), AnswerRequest("How can DocuMind help my law firm?", recall=recall)
    )
    assert retrieval.searched == []
    assert recall.calls == 1
    assert prep.memory is not None
    assert prep.memory.workspace


async def test_plan_questions_ask_for_the_catalog() -> None:
    platform = Platform()
    rag = make(Retrieval(), ScriptedLLM("…"), platform)
    await rag.prepare(Ctx(), AnswerRequest("How much does the Pro plan cost?"))
    assert platform.calls[0]["plan_catalog"] is True


async def test_an_uncovered_platform_question_is_declined_not_answered_from_elsewhere() -> None:
    web = FakeWebSearch()
    llm = ScriptedLLM("should not be called")
    rag = make(Retrieval(), llm, Platform(chunks=()), web)

    result = await rag.answer(
        Ctx(web_search_enabled=True), "Does DocuMind support carrier pigeons?"
    )

    assert result.answer == PLATFORM_NOT_COVERED_ANSWER
    assert result.status == "insufficient_context"
    assert llm.calls == []
    assert web.calls == []


async def test_the_model_saying_insufficient_on_a_platform_question_never_goes_to_the_web() -> None:
    web = FakeWebSearch()
    llm = ScriptedLLM(INSUFFICIENT_CONTEXT_SENTINEL)
    rag = make(Retrieval(), llm, Platform(), web)
    result = await rag.answer(Ctx(web_search_enabled=True), "Does DocuMind support SAML?")
    assert result.answer == PLATFORM_NOT_COVERED_ANSWER
    assert web.calls == []


async def test_without_a_platform_source_the_question_is_declined_with_a_warning() -> None:
    rag = make(Retrieval(), ScriptedLLM("…"), None)
    result = await rag.answer(Ctx(), "Does DocuMind support SAML?")
    assert result.answer == PLATFORM_NOT_COVERED_ANSWER
    assert [w.code for w in result.warnings] == ["platform_knowledge_unavailable"]


async def test_a_failed_platform_search_is_reported() -> None:
    rag = make(Retrieval(), ScriptedLLM("…"), Platform(chunks=(), mode="unavailable"))
    result = await rag.answer(Ctx(), "Does DocuMind support SAML?")
    assert "platform_knowledge_unavailable" in [w.code for w in result.warnings]


async def test_platform_knowledge_needs_permission_to_ask() -> None:
    from documind.domain.errors import PermissionDeniedError

    rag = make(Retrieval(), ScriptedLLM("…"), Platform())
    with pytest.raises(PermissionDeniedError):
        await rag.prepare(Ctx(set()), AnswerRequest("Does DocuMind support SAML?"))


async def test_the_trace_records_domains_and_platform_sources(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rag = make(Retrieval(), ScriptedLLM("Not supported [1]."), Platform())
    with caplog.at_level(logging.INFO, logger="documind.rag.trace"):
        await rag.answer(Ctx(), "Does DocuMind support SAML?")
    data = next(r for r in caplog.records if r.name == "documind.rag.trace").rag  # type: ignore[attr-defined]
    assert data["domains"] == ["platform_knowledge"]
    assert data["platform_mode"] == "hybrid"
    assert data["general_knowledge"] is False
    assert data["sources"][0]["domain"] == "platform_knowledge"
    assert data["sources"][0]["source_ref"] == "security-and-administration.md@0123456789ab"


async def test_the_trace_labels_unanswered_general_knowledge(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rag = make(Retrieval(chunks=()), ScriptedLLM("…"), Platform())
    with caplog.at_level(logging.INFO, logger="documind.rag.trace"):
        result = await rag.answer(Ctx(), "What is the capital of France?")
    data = next(r for r in caplog.records if r.name == "documind.rag.trace").rag  # type: ignore[attr-defined]
    assert result.status == "insufficient_context"  # declined as before
    assert data["general_knowledge"] is True
    assert "general_knowledge" in data["domains"]


# ----------------------------------------------------------------- citations


def test_platform_and_catalog_citations_carry_no_document_id() -> None:
    catalog = catalog_chunk(
        "Pro: $19 per member per month.", title="DocuMind plan catalog", ref=PLAN_CATALOG_REF
    )
    sources = (ContextSource(1, SAML), ContextSource(2, catalog), ContextSource(3, INVOICE))
    resolved = resolve_citations("No SAML [1]. Pro is $19 [2]. Total 400 EUR [3].", sources, "q")
    by_number = {c.number: c for c in resolved.citations}
    assert by_number[1].document_id is None
    assert by_number[1].chunk_id is None
    assert by_number[2].document_id is None
    assert by_number[3].document_id == CUSTOMER_DOC  # the customer's own document, as before


# ---------------------------------------------------------------- plan catalog


def settings(**overrides: Any) -> Settings:
    return Settings(database_url="postgresql+asyncpg://u@h/d", **overrides)


def test_the_catalog_text_comes_from_the_plan_catalog() -> None:
    text = render_catalog(settings())
    for plan in PLANS.values():
        assert f"{plan.name} plan: {plan.description}" in text
    pro = PLANS[PlanKey.PRO].pricing.monthly_cents_per_member
    assert pro is not None
    assert f"${pro // 100} per member per month" in text
    assert "Enterprise plan" in text
    assert "by quote" in text
    assert PAYMENT_CAVEAT in text


def test_the_catalog_says_when_checkout_is_off() -> None:
    assert "Online checkout isn't enabled" in render_catalog(settings())


def test_the_workspace_plan_text() -> None:
    plan = PLANS[PlanKey.FREE]
    text = render_workspace_plan(plan, plan.entitlements, adjusted=True)
    assert text.startswith("This workspace is on the Free plan.")
    assert "adjusted" in text


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Does DocuMind support SAML?", "Does support SAML?"),
        ("Is DocuMindAI able to read scanned PDFs?", "Is able to read scanned PDFs?"),
        ("What is DocuMind?", "What is DocuMind?"),  # nothing else to search for
        ("How do I upload documents?", "How do I upload documents?"),
    ],
)
def test_the_guide_keyword_query_drops_the_product_name(question: str, expected: str) -> None:
    from documind.application.platform_knowledge.retrieval import keyword_query

    assert keyword_query(question) == expected
