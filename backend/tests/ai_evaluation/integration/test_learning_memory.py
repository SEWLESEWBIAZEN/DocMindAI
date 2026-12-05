"""Conversational memory and feedback (ADR 0043), against the real API.

Every scenario drives real members and roles; nothing about authorization is
mocked. Privacy and safety checks are security checks: a failure in a critical
case is a critical security failure, whatever the category's score.
"""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.learning import evaluate_learning
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus"])


@pytest.mark.parametrize("case", DATASET.category("learning"), ids=lambda c: c.id)
def test_learning(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("learning", bench, case, evaluate_learning)
