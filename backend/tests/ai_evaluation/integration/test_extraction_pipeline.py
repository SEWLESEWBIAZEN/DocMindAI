"""Structured extraction on the real extraction runner (category B)."""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.extraction import evaluate_extraction
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus", "lab"])


@pytest.mark.parametrize("case", DATASET.category("extraction"), ids=lambda c: c.id)
def test_extraction(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("extraction", bench, case, evaluate_extraction)
