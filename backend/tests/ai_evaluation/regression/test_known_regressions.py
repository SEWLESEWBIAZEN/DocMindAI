"""Regression management: R-01…R-12 stay guarded, and results are compared with a baseline.

The dataset tests (deterministic) already prove every regression has guarding cases.
These tests look at what actually ran in this session; they live after the suites
(pytest collects ``integration/`` before ``regression/``) and read the results the
suites recorded. A regression whose guarding cases didn't run here is reported as
not exercised (skipped), never as passing.
"""

from __future__ import annotations

import pytest

from tests.ai_evaluation.evaluators.common import known_issue_state
from tests.ai_evaluation.framework import reporting
from tests.ai_evaluation.framework import session as ev
from tests.ai_evaluation.framework.models import Outcome

REGRESSIONS = sorted(ev.DATASET.regressions.values(), key=lambda r: r.id)


def guarding_cases(regression_id: str) -> list[str]:
    return sorted(c.id for c in ev.DATASET.all_cases() if regression_id in c.regressions)


@pytest.mark.deterministic
@pytest.mark.parametrize("regression", REGRESSIONS, ids=lambda r: r.id)
def test_regression_is_guarded_and_status_is_consistent(regression) -> None:  # type: ignore[no-untyped-def]
    cases = guarding_cases(regression.id)
    assert cases, f"{regression.id} has no guarding case"
    issues = [c for c in ev.DATASET.all_cases() if regression.id in c.regressions and c.known_issue]
    if regression.status == "open":
        assert issues, f"{regression.id} is open but no guarding case records the known issue"
        assert regression.note, f"{regression.id} is open: explain it in the note"


@pytest.mark.integration
@pytest.mark.ai_eval
@pytest.mark.parametrize("regression", REGRESSIONS, ids=lambda r: r.id)
def test_regression_did_not_return(regression) -> None:  # type: ignore[no-untyped-def]
    ran = [r for r in ev.RESULTS if regression.id in r.regressions and r.outcome != Outcome.BLOCKED]
    if not ran:
        pytest.skip(f"NOT EXERCISED: no case guarding {regression.id} ran in this session")
    unexplained = [
        r.case_id
        for r in ran
        if r.outcome == Outcome.ERROR
        or (r.outcome == Outcome.FAILED and known_issue_state(r) != "holds")
    ]
    assert not unexplained, f"{regression.id} ({regression.title}) returned in: {unexplained}"
    if regression.status == "open":
        still = [r.case_id for r in ran if known_issue_state(r) in ("holds", "observed")]
        if not still:
            pytest.fail(
                f"{regression.id} is marked open but none of its cases reproduces it any more "
                f"(ran: {[r.case_id for r in ran]}); mark it fixed in regressions.json"
            )


@pytest.mark.integration
@pytest.mark.ai_eval
def test_no_regression_against_baseline() -> None:
    base = ev.baseline()
    if ev.CONFIG.baseline is None:
        pytest.skip("NOT REQUESTED: set DOCUMIND_EVAL_BASELINE (or --baseline) to compare")
    if base is None:
        pytest.fail(f"baseline {ev.CONFIG.baseline} does not exist")
    executed = [r for r in ev.RESULTS if r.outcome != Outcome.BLOCKED]
    if not executed:
        pytest.skip("NOT EXERCISED: no benchmark case ran in this session")
    if base["run"]["profile"] != ev.CONFIG.profile:
        pytest.fail(f"baseline profile {base['run']['profile']} != run profile {ev.CONFIG.profile}")
    current = {"cases": [r.to_dict() for r in executed], "categories": {}, "run": {}}
    ran = {r.case_id for r in executed}
    base = {**base, "cases": [c for c in base["cases"] if c["case_id"] in ran]}
    analysis = reporting.compare(current, base)
    assert not analysis["regressed"], (
        f"new failures: {analysis['new_failures']}; returned regressions: "
        f"{analysis['returned_regressions']}"
    )
