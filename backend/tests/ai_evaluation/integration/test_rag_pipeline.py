"""RAG answer quality on the real pipeline (category A)."""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.rag import evaluate_rag
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus"])


@pytest.mark.parametrize("case", DATASET.category("rag"), ids=lambda c: c.id)
def test_rag(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("rag", bench, case, evaluate_rag)
