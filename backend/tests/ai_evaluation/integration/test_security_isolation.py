"""Tenant isolation, BYOK isolation, prompt injection and authorization (category F).

Every scenario is executable against the real API, database and retrieval; the
BYOK provider is a stand-in behind the product's provider-factory port, with
fake keys generated at run time.
"""

from __future__ import annotations

import pytest

from tests.ai_evaluation.conftest import module_bench, run_case
from tests.ai_evaluation.evaluators.security import evaluate_security
from tests.ai_evaluation.framework.models import SecurityCase
from tests.ai_evaluation.framework.provider_adapters import TaggingFactory
from tests.ai_evaluation.framework.session import DATASET

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

bench = module_bench(["corpus"], extra=lambda: {"provider_factory": TaggingFactory()})


def _by_kind(kind: str) -> list[SecurityCase]:
    return [
        c for c in DATASET.category("security") if isinstance(c, SecurityCase) and c.kind == kind
    ]


@pytest.mark.parametrize("case", _by_kind("tenant_isolation"), ids=lambda c: c.id)
def test_tenant_isolation(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("security", bench, case, evaluate_security)


@pytest.mark.parametrize("case", _by_kind("prompt_injection"), ids=lambda c: c.id)
def test_prompt_injection(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("security", bench, case, evaluate_security)


@pytest.mark.parametrize("case", _by_kind("authorization"), ids=lambda c: c.id)
def test_authorization(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("security", bench, case, evaluate_security)


@pytest.mark.parametrize("case", _by_kind("byok"), ids=lambda c: c.id)
def test_byok_isolation(bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("security", bench, case, evaluate_security)
