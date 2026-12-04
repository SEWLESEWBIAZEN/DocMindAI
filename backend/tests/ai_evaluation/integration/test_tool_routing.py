"""Intent / capability routing in chat (category E). See evaluators/routing.py for
how the capability is observed in a product without an intent router."""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.routing import evaluate_routing
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus"])


@pytest.mark.parametrize("case", DATASET.category("routing"), ids=lambda c: c.id)
def test_routing(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("routing", bench, case, evaluate_routing)
