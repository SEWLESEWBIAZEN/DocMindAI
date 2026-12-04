"""Summaries from the summary endpoint and chat (category D)."""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.summarization import evaluate_summary
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus", "lab"])


@pytest.mark.parametrize("case", DATASET.category("summarization"), ids=lambda c: c.id)
def test_summarization(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("summarization", bench, case, evaluate_summary)
