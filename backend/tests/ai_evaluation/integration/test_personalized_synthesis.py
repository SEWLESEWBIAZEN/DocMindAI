"""Personalized knowledge synthesis on the real pipeline (ADR 0042)."""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.personalized import evaluate_personalized
from tests.ai_evaluation.framework.models import CAREER_WORKSPACES
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(list(CAREER_WORKSPACES))


@pytest.mark.parametrize("case", DATASET.category("personalized"), ids=lambda c: c.id)
def test_personalized(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("personalized", bench, case, evaluate_personalized)
