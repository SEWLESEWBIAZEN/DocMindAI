"""Gates, baselines and reports: correct arithmetic, explicit statuses, no secrets."""

from __future__ import annotations

import json

import pytest

from tests.ai_evaluation.framework import reporting, scoring
from tests.ai_evaluation.framework.models import CaseResult, Check, GateSpec, Outcome

pytestmark = [pytest.mark.deterministic]


def result(
    case_id: str,
    category: str,
    checks: list[Check],
    outcome: Outcome = Outcome.PASSED,
    severity: str = "high",
    measured: bool = True,
) -> CaseResult:
    r = CaseResult(
        case_id,
        category,
        severity,
        "d",
        checks=checks,
        outcome=outcome,
        asserted_kinds=["structural", "security"],
        quality_measured=measured,
    )
    return r


def test_metrics_pool_numerators_and_denominators() -> None:
    results = [
        result("a", "rag", [Check("x", "answer_correctness", "quality", 1, 2)]),
        result("b", "rag", [Check("x", "answer_correctness", "quality", 3, 3)]),
        result("c", "rag", [Check("x", "answer_correctness", "quality", 0, 5)], measured=False),
    ]
    cats = scoring.summarize(results)
    assert scoring.metric(cats, "rag", "answer_correctness") == pytest.approx(4 / 5)


def test_gates_enforced_advisory_and_critical() -> None:
    gates = [
        GateSpec(
            id="g1", category="rag", metric="answer_correctness", threshold=0.9, enforce="full"
        ),
        GateSpec(
            id="g2", category="rag", metric="citation_validity", threshold=1.0, enforce="always"
        ),
        GateSpec(
            id="g3",
            category="security",
            metric="critical_security_failures",
            threshold=1.0,
            critical=True,
        ),
    ]
    results = [
        result(
            "a",
            "rag",
            [
                Check("x", "answer_correctness", "quality", 1, 2),
                Check("y", "citation_validity", "structural", 1, 1),
            ],
        ),
        result(
            "s",
            "security",
            [Check("z", "isolation", "security", 0, 1, "leak")],
            outcome=Outcome.FAILED,
            severity="critical",
        ),
    ]
    offline = {g.spec.id: g.status for g in scoring.scorecard(results, gates, "offline").gates}
    assert offline == {"g1": "advisory-fail", "g2": "pass", "g3": "fail"}
    full = {g.spec.id: g.status for g in scoring.scorecard(results, gates, "full").gates}
    assert full["g1"] == "fail"
    assert not scoring.scorecard(results, gates, "offline").gates_passed


def test_baseline_comparison_finds_new_and_returned_failures() -> None:
    base = {
        "cases": [{"case_id": "a", "outcome": "passed"}, {"case_id": "b", "outcome": "failed"}],
        "run": {"git": {}, "dataset": {"version": "1"}, "prompt_versions": {}},
        "categories": {},
    }
    now = {
        "cases": [{"case_id": "a", "outcome": "failed"}, {"case_id": "b", "outcome": "passed"}],
        "run": {"git": {}, "dataset": {"version": "1"}, "prompt_versions": {}},
        "categories": {},
    }
    ra = reporting.compare(now, base)
    assert ra["new_failures"] == ["a"]
    assert ra["improvements"] == ["b"]


def test_reports_redact_secrets(tmp_path) -> None:  # type: ignore[no-untyped-def]
    secret = "sk-eval-0123456789abcdef0123456789abcdef"
    reporting.REDACTOR.register(secret)
    r = result("a", "rag", [Check("x", "citation_validity", "structural", 1, 1, f"key {secret}")])
    r.observed = {"answer": f"Bearer {secret}"}
    card = scoring.scorecard([r], [], "offline")
    run = {
        "timestamp": "t",
        "dataset": {"name": "n", "version": "1"},
        "git": {},
        "profile": "offline",
        "profile_note": "",
        "models": {},
        "prompt_versions": {},
        "suites": [],
    }
    paths = reporting.write(reporting.build([r], card, run), tmp_path)
    for path in paths:
        assert secret not in path.read_text()
    assert json.loads(paths[0].read_text())["summary"]["executed"] == 1
    with pytest.raises(reporting.SecretLeakError):
        reporting.REDACTOR.assert_clean(f"leaked {secret}")


def test_a_memory_privacy_failure_fails_the_critical_gate_on_its_own() -> None:
    from tests.ai_evaluation.framework import scoring
    from tests.ai_evaluation.framework.models import CaseResult, Check, GateSpec, Outcome

    leaked = CaseResult(
        case_id="learn-personal-private",
        category="learning",
        severity="critical",
        description="private",
        tags=[],
        regressions=[],
        expected={},
    )
    leaked.checks = [Check("not_reachable_by_admins", "memory_privacy", "security", 0, 1, "read")]
    leaked.asserted_kinds = ["structural", "security"]
    leaked.settle()
    assert leaked.outcome == Outcome.FAILED
    gate = GateSpec(
        id="critical-security",
        category="security",
        metric="critical_security_failures",
        threshold=1.0,
        critical=True,
    )
    card = scoring.scorecard([leaked], [gate], "offline")
    assert card.critical_security_failures
    assert card.gates[0].status == "fail"
