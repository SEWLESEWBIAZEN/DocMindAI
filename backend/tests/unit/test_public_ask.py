"""ADR 0044: visitors on the public website can ask about DocuMind before signing up.

Nothing of any customer is reachable from a visitor's question: no document search,
no memory, no web search and no workspace plan; only DocuMind's product guide and
plan catalog. The answer is written for a visitor but follows every platform rule,
and DocuMind pays for it, so it is bounded per IP and per day.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from documind.api.dependencies import get_container, get_public_product_assistant
from documind.application.platform_knowledge.public_qa import (
    MAX_HISTORY_TURNS,
    MAX_QUESTION_CHARS,
    SCOPE_ALL,
    SCOPE_IP,
    SCOPE_IP_DAY,
    PublicProductAssistant,
    VisitorQueryEmbedder,
    VisitorTurn,
    visitor_context,
)
from documind.application.rag.orchestrator import AnswerRequest
from documind.application.rag.prompting import PromptManager
from documind.domain.errors import NotFoundError, RateLimitedError, ValidationFailedError
from documind.domain.identity.permissions import Permission
from documind.domain.processing.errors import TransientProcessingError
from documind.domain.rag.context import build_context
from documind.domain.rag.intent import (
    KnowledgeNeed,
    QueryIntent,
    analyze_query,
    visitor_plan,
)
from documind.domain.rag.models import KnowledgeDomain
from documind.domain.rag.prompts import (
    PLATFORM_PROMPT_SUFFIX,
    PLATFORM_RULES,
    SYSTEM_PROMPT,
    VISITOR_NOT_COVERED_ANSWER,
    VISITOR_PROMPT_SUFFIX,
    VISITOR_RULES,
)
from tests.unit.test_platform_routing import (
    INVOICE,
    SAML,
    Platform,
    Recall,
    Retrieval,
    make,
)
from tests.unit.test_platform_routing import settings as make_settings
from tests.unit.test_rag_orchestrator import ScriptedLLM

# -------------------------------------------------------------------- routing


@pytest.mark.parametrize(
    "question",
    [
        "What is the invoice total?",  # a member's document question
        "Remember that I prefer bullets",
        "What's the weather in Paris?",
        "Does DocuMind support SAML?",
    ],
)
def test_a_visitor_question_only_ever_reaches_platform_knowledge(question: str) -> None:
    plan = visitor_plan(question, analyze_query(question))
    assert plan.domains == frozenset({KnowledgeDomain.PLATFORM_KNOWLEDGE})
    assert plan.intent == QueryIntent.PLATFORM_KNOWLEDGE_QA
    assert KnowledgeNeed.PLATFORM_KNOWLEDGE in plan.needs
    assert plan.stated_name is None
    assert "visitor" in plan.signals


@pytest.mark.parametrize("question", ["How much does it cost?", "What plans do you have?"])
def test_a_visitor_price_question_uses_the_plan_catalog(question: str) -> None:
    assert KnowledgeNeed.PLAN_CATALOG in visitor_plan(question, analyze_query(question)).needs


def test_a_visitor_feature_question_does_not_load_the_catalog() -> None:
    question = "Can I search scanned PDFs?"
    assert KnowledgeNeed.PLAN_CATALOG not in visitor_plan(question, analyze_query(question)).needs


# -------------------------------------------------------------------- prompt


def test_visitor_rules_come_after_the_platform_rules_and_change_the_version() -> None:
    context = build_context([SAML], max_tokens=2000)
    prompts = PromptManager()
    system = prompts.answer_messages("Does DocuMind support SAML?", context, audience="visitor")[0]
    assert system.content == SYSTEM_PROMPT + PLATFORM_RULES + VISITOR_RULES
    assert prompts.version_for(None, context, "visitor").endswith(
        PLATFORM_PROMPT_SUFFIX + VISITOR_PROMPT_SUFFIX
    )
    # A member's prompt is unchanged.
    member = prompts.answer_messages("Does DocuMind support SAML?", context)[0]
    assert VISITOR_RULES not in member.content


def test_the_visitor_rules_keep_limits_visible_and_forbid_hype() -> None:
    text = VISITOR_RULES.lower()
    for phrase in ("good to know:", "never hide", "no superlatives", "citation marker", "never"):
        assert phrase in text, phrase
    assert "[insufficient_context]" in text


# ---------------------------------------------------------------- orchestrator


async def test_a_visitor_answer_uses_only_the_guide() -> None:
    retrieval, platform, recall = Retrieval(), Platform(), Recall()
    rag = make(retrieval, ScriptedLLM("You can sign in with OpenID Connect [1]."), platform)
    prep = await rag.prepare(
        visitor_context(),
        AnswerRequest(
            "What is the invoice total?",
            recall=recall,
            allow_web_search=True,
            audience="visitor",
        ),
    )
    result = await rag.generate(prep)

    assert retrieval.searched == []  # the customer's documents are never searched
    assert recall.calls == 0
    assert prep.memory is None
    assert "Vendor invoice" not in prep.context.text
    assert [s.chunk.domain for s in prep.context.sources] == [KnowledgeDomain.PLATFORM_KNOWLEDGE]
    assert platform.calls[0]["plan_catalog"] is False
    assert result.prompt_version.endswith(VISITOR_PROMPT_SUFFIX)
    assert [c.source_kind for c in result.citations] == ["product_guide"]
    assert all(c.document_id is None for c in result.citations)


async def test_a_visitor_question_the_guide_does_not_cover_gets_the_visitor_decline() -> None:
    llm = ScriptedLLM("unused")
    rag = make(Retrieval(), llm, Platform(chunks=()))
    result = await rag.generate(
        await rag.prepare(
            visitor_context(), AnswerRequest("Does DocuMind make coffee?", audience="visitor")
        )
    )
    assert result.status == "insufficient_context"
    assert result.answer == VISITOR_NOT_COVERED_ANSWER
    assert result.citations == ()


def test_the_visitor_context_grants_nothing_but_asking() -> None:
    ctx = visitor_context()
    assert ctx.public_only is True
    assert ctx.permissions == frozenset({Permission.CONVERSATIONS_USE})
    assert ctx.workspace_id.int == 0
    assert ctx.user_id.int == 0


# ---------------------------------------------------------------- embedder


class _Embedder:
    model = "emb"
    dimensions = 2

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def embed(self, texts: list[str]) -> Any:
        if self.fail:
            raise TransientProcessingError("down", code="embedding_unavailable")
        return SimpleNamespace(vectors=[[0.5, 0.5]], input_tokens=4)


async def test_the_visitor_embedder_holds_no_documents() -> None:
    embedder = VisitorQueryEmbedder(cast(Any, _Embedder()))
    found = await embedder.retrieve(visitor_context(), "the invoice total")
    assert found.chunks == []
    assert found.query_vector == (0.5, 0.5)


async def test_the_visitor_embedder_falls_back_to_keywords_when_embedding_fails() -> None:
    found = await VisitorQueryEmbedder(cast(Any, _Embedder(fail=True))).embed_query("SAML")
    assert found.chunks == []
    assert found.query_vector is None


# ------------------------------------------------------------------ service


class Limiter:
    def __init__(self, deny: str | None = None) -> None:
        self.deny = deny
        self.hits: list[tuple[str, str, int, int]] = []

    async def hit(self, scope: str, identifier: str, limit: int, window_seconds: int) -> None:
        self.hits.append((scope, identifier, limit, window_seconds))
        if scope == self.deny:
            raise RateLimitedError(60)


class Rag:
    def __init__(self) -> None:
        self.requests: list[AnswerRequest] = []

    async def prepare(self, ctx: Any, request: AnswerRequest) -> AnswerRequest:
        assert ctx.public_only
        self.requests.append(request)
        return request

    async def generate(self, prep: Any) -> str:
        return "answer"


def assistant(
    limiter: Limiter | None = None, **settings: Any
) -> tuple[PublicProductAssistant, Rag, Limiter]:
    rag, limiter = Rag(), limiter or Limiter()
    s = make_settings(**settings)
    return PublicProductAssistant(cast(Any, rag), limiter, s), rag, limiter


async def test_a_visitor_question_is_counted_per_ip_per_day_and_globally() -> None:
    service, rag, limiter = assistant(
        public_product_qa_per_ip=5,
        public_product_qa_window_seconds=300,
        public_product_qa_per_ip_daily=20,
        public_product_qa_daily_limit=100,
    )
    answer: object = await service.ask("  What   is DocuMind? ", [], client="203.0.113.9")
    assert answer == "answer"
    assert limiter.hits == [
        (SCOPE_IP, "203.0.113.9", 5, 300),
        (SCOPE_IP_DAY, "203.0.113.9", 20, 86_400),
        (SCOPE_ALL, "all", 100, 86_400),
    ]
    assert rag.requests[0].question == "What is DocuMind?"
    assert rag.requests[0].audience == "visitor"
    assert rag.requests[0].memory is None
    assert rag.requests[0].recall is None


@pytest.mark.parametrize("scope", [SCOPE_IP, SCOPE_IP_DAY, SCOPE_ALL])
async def test_over_any_limit_nothing_is_answered(scope: str) -> None:
    service, rag, _ = assistant(Limiter(deny=scope))
    with pytest.raises(RateLimitedError):
        await service.ask("What is DocuMind?", [], client="203.0.113.9")
    assert rag.requests == []


@pytest.mark.parametrize("question", ["", "  ", "hi", "x" * (MAX_QUESTION_CHARS + 1)])
async def test_empty_or_long_questions_are_refused_before_counting(question: str) -> None:
    service, rag, limiter = assistant()
    with pytest.raises(ValidationFailedError):
        await service.ask(question, [], client="203.0.113.9")
    assert limiter.hits == []
    assert rag.requests == []


@pytest.mark.parametrize(
    "switch", [{"public_product_qa_enabled": False}, {"rate_limit_enabled": False}]
)
async def test_switched_off_it_is_not_found(switch: dict[str, bool]) -> None:
    # Without rate limits nothing would bound what anonymous visitors cost.
    service, _rag, limiter = assistant(None, **switch)
    with pytest.raises(NotFoundError):
        await service.ask("What is DocuMind?", [], client="203.0.113.9")
    assert limiter.hits == []


async def test_only_the_last_turns_of_the_visit_are_kept_and_trimmed() -> None:
    service, rag, _ = assistant()
    history = [VisitorTurn(f"question {i}", "a" * 5000) for i in range(6)]
    await service.ask("And the price?", history, client="203.0.113.9")
    turns = rag.requests[0].history
    assert [t.question for t in turns] == [f"question {i}" for i in range(6 - MAX_HISTORY_TURNS, 6)]
    assert all(len(t.answer) <= 1500 for t in turns)


# ------------------------------------------------------------------- route


class _Answer(SimpleNamespace):
    pass


class _StubAssistant:
    def __init__(self, citations: list[Any], status: str = "grounded") -> None:
        self.citations = citations
        self.status = status
        self.clients: list[str] = []

    async def ask(self, question: str, history: Any, *, client: str) -> Any:
        self.clients.append(client)
        return _Answer(
            answer="You can sign in with OpenID Connect [1].",
            status=self.status,
            citations=self.citations,
        )


def _client(stub: _StubAssistant, enabled: bool = True) -> TestClient:
    from documind.main import create_app

    app = create_app()
    settings = make_settings(public_product_qa_enabled=enabled)
    app.dependency_overrides[get_container] = lambda: SimpleNamespace(settings=settings)
    app.dependency_overrides[get_public_product_assistant] = lambda: stub
    return TestClient(app)


def _citation(kind: str) -> Any:
    return SimpleNamespace(
        number=1,
        label="DocuMind product guide · Sign-in",
        excerpt="OpenID Connect sign-in is available.",
        source_kind=kind,
    )


def test_the_route_needs_no_account_but_needs_the_csrf_header() -> None:
    stub = _StubAssistant([_citation("product_guide")])
    client = _client(stub)
    refused = client.post("/api/v1/ask-documind", json={"question": "Does it support SSO?"})
    assert refused.status_code == 403
    assert stub.clients == []

    ok = client.post(
        "/api/v1/ask-documind",
        json={"question": "Does it support SSO?"},
        headers={"X-CSRF-Protection": "1"},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "grounded"
    assert body["citations"] == [
        {
            "number": 1,
            "label": "DocuMind product guide · Sign-in",
            "excerpt": "OpenID Connect sign-in is available.",
            "source_kind": "product_guide",
        }
    ]
    # Only what the browser needs: no ids, models, usage or traces.
    assert set(body) == {"answer", "status", "citations"}


def test_a_non_platform_citation_is_never_shown_to_a_visitor() -> None:
    stub = _StubAssistant([_citation("document")])
    body = (
        _client(stub)
        .post(
            "/api/v1/ask-documind",
            json={"question": "Does it support SSO?"},
            headers={"X-CSRF-Protection": "1"},
        )
        .json()
    )
    assert body["citations"] == []
    assert body["status"] == "insufficient_context"


def test_the_info_route_says_whether_asking_is_on() -> None:
    client = _client(_StubAssistant([]), enabled=False)
    info = client.get("/api/v1/ask-documind").json()
    assert info == {
        "enabled": False,
        "max_question_chars": MAX_QUESTION_CHARS,
        "max_history_turns": MAX_HISTORY_TURNS,
    }


def test_unknown_fields_and_long_history_are_rejected() -> None:
    client = _client(_StubAssistant([]))
    headers = {"X-CSRF-Protection": "1"}
    extra = client.post(
        "/api/v1/ask-documind", json={"question": "Hi there", "workspace_id": "x"}, headers=headers
    )
    assert extra.status_code == 422
    long = client.post(
        "/api/v1/ask-documind",
        json={"question": "Hi there", "history": [{"question": "q", "answer": "a"}] * 11},
        headers=headers,
    )
    assert long.status_code == 422


def test_no_invoice_text_leaks_through_the_fixtures() -> None:
    # Guard for the fixtures above: the planted invoice is a customer document.
    assert INVOICE.domain != KnowledgeDomain.PLATFORM_KNOWLEDGE
