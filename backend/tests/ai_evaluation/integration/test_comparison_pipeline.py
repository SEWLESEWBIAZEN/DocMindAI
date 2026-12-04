"""Document comparison: one extraction run over two documents, read side by side (category C)."""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.extraction import evaluate_comparison
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["lab"])


@pytest.mark.parametrize("case", DATASET.category("comparison"), ids=lambda c: c.id)
def test_comparison(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("comparison", bench, case, evaluate_comparison)
