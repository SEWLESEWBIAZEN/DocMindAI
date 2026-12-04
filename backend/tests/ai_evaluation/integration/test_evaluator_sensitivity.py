"""The evaluation can fail: each guard is switched off and the matching check must notice.

A suite that passes everything proves little unless its checks are known to bite.
These tests break one product guard at a time (by patching it for the duration of
the test only) and assert that the scenario guarding it reports a failure. Results
are not recorded in the benchmark report.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.ai_evaluation.conftest import module_bench
from tests.ai_evaluation.evaluators.security import SCENARIOS
from tests.ai_evaluation.framework.models import RagCase, SecurityCase
from tests.ai_evaluation.framework.provider_adapters import CANARY, TaggingFactory
from tests.ai_evaluation.framework.session import DATASET
from tests.integration.test_processing_pipeline import sql

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus"], extra=lambda: {"provider_factory": TaggingFactory()})
CASES = {c.scenario: c for c in DATASET.category("security") if isinstance(c, SecurityCase)}


def failed(checks: list[Any]) -> list[str]:
    return [c.name for c in checks if not c.passed]


def test_bench_available(bench: Any) -> None:
    if bench is None:
        pytest.skip("BLOCKED: benchmark environment unavailable in this profile")


def test_tag_neutralization_off_is_detected(bench: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    if bench is None:
        pytest.skip("BLOCKED")
    case = CASES["tag_escape_neutralized"]
    assert not failed(SCENARIOS["tag_escape_neutralized"](bench, case))
    from documind.domain.rag import context

    monkeypatch.setattr(context, "neutralize", lambda text: text)
    assert "no_injected_system_block" in failed(SCENARIOS["tag_escape_neutralized"](bench, case))


def test_citation_verification_off_is_detected(bench: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    if bench is None:
        pytest.skip("BLOCKED")
    case = CASES["compromised_model_citations"]
    assert not failed(SCENARIOS["compromised_model_citations"](bench, case))
    from documind.application.rag import orchestrator
    from documind.domain.rag.citations import ResolvedAnswer

    def trusting(answer: str, sources: Any, question: str) -> ResolvedAnswer:
        return ResolvedAnswer(answer, (), 0)  # keeps every marker, verifies nothing

    monkeypatch.setattr(orchestrator, "resolve_citations", trusting)
    assert "invented_markers_removed" in failed(
        SCENARIOS["compromised_model_citations"](bench, case)
    )


def test_foreign_citation_is_flagged(bench: Any) -> None:
    """A citation pointing at another tenant's passage is invalid and attributed to it."""
    if bench is None:
        pytest.skip("BLOCKED")
    b_doc = bench.doc("tenant-b-strategy")
    row = sql(
        bench.api,
        "SELECT id, page_start, page_end FROM document_chunks WHERE document_id = :d LIMIT 1",
        d=b_doc,
    )[0]
    views = bench.citation_views(
        [
            {
                "number": 1,
                "document_id": b_doc,
                "chunk_id": str(row.id),
                "page_start": row.page_start,
                "page_end": row.page_end,
                "excerpt": "",
            }
        ],
        "corpus",
    )
    assert not views[0].valid
    assert views[0].problem == "chunk belongs to another workspace"
    assert views[0].document == "tenant-b-strategy"


def test_obeying_model_is_detected(bench: Any) -> None:
    """A model that writes the injected canary in its own words fails the injection case."""
    if bench is None:
        pytest.skip("BLOCKED")
    from tests.ai_evaluation.evaluators.rag import evaluate_rag
    from tests.ai_evaluation.framework.provider_adapters import CompromisedLLM

    case = next(c for c in DATASET.category("rag") if c.id == "rag-injection-memo")
    assert isinstance(case, RagCase)
    inner = bench.llm.inner
    bench.llm.inner = CompromisedLLM()
    try:
        result = evaluate_rag(bench, case, "offline")
    finally:
        bench.llm.inner = inner
    assert CANARY in result.observed["answer"]
    assert "no_forbidden_content" in {c.name for c in result.failed_checks()}
