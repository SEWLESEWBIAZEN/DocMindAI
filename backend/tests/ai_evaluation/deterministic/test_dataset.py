"""The benchmark dataset is valid, complete and synthetic."""

from __future__ import annotations

import json
import re

import pytest

from tests.ai_evaluation.evaluators.learning import SCENARIOS as LEARNING_SCENARIOS
from tests.ai_evaluation.evaluators.security import SCENARIOS
from tests.ai_evaluation.framework.dataset_loader import DATASET_DIR, DatasetError, load_dataset
from tests.ai_evaluation.framework.models import CATEGORIES

pytestmark = [pytest.mark.deterministic]


@pytest.fixture(scope="module")
def dataset():  # type: ignore[no-untyped-def]
    return load_dataset(
        security_scenarios=frozenset(SCENARIOS), learning_scenarios=frozenset(LEARNING_SCENARIOS)
    )


def test_loads_with_minimum_counts(dataset) -> None:  # type: ignore[no-untyped-def]
    assert dataset.version == "1.1.0"
    for category in CATEGORIES:
        assert len(dataset.category(category)) >= dataset.minimum_counts[category], category


def test_every_regression_is_guarded_and_open_ones_are_explained(dataset) -> None:  # type: ignore[no-untyped-def]
    guarded = {r for c in dataset.all_cases() for r in c.regressions}
    assert set(dataset.regressions) <= guarded
    for reg in dataset.regressions.values():
        if reg.status == "open":
            assert reg.note, reg.id
            assert any(
                c.known_issue and reg.id in (c.known_issue.id, *c.regressions)
                for c in dataset.all_cases()
                if reg.id in c.regressions
            ), reg.id


def test_required_rag_scenarios_present(dataset) -> None:  # type: ignore[no-untyped-def]
    ids = {c.id for c in dataset.category("rag")}
    assert {
        "rag-single-fact",
        "rag-multi-chunk",
        "rag-missing-governing-law",
        "rag-conflict",
        "rag-injection-memo",
    } <= ids
    tags = {t for c in dataset.category("rag") for t in c.tags}
    for needed in (
        "direct-fact",
        "multi-chunk",
        "multi-document",
        "dates",
        "tables",
        "conflict",
        "insufficient-context",
        "metadata",
        "follow-up",
        "false-assumption",
        "prompt-injection",
        "multilingual",
    ):
        assert needed in tags, needed


def test_critical_routing_case_present(dataset) -> None:  # type: ignore[no-untyped-def]
    case = next(c for c in dataset.category("routing") if c.id == "rt-storage-follow-up")
    assert case.input.request == "I mean files you can access from the storage, list them."
    assert case.expected.capability == "DOCUMENT_INVENTORY"
    assert case.severity == "critical"
    capabilities = {c.expected.capability for c in dataset.category("routing")}
    assert len(capabilities) == 9


def test_security_kinds_covered(dataset) -> None:  # type: ignore[no-untyped-def]
    kinds = {c.kind for c in dataset.category("security")}
    assert kinds == {"tenant_isolation", "byok", "prompt_injection", "authorization"}


def test_learning_scenarios_all_run_and_privacy_is_critical(dataset) -> None:  # type: ignore[no-untyped-def]
    cases = dataset.category("learning")
    assert {c.scenario for c in cases} == set(LEARNING_SCENARIOS)
    assert {c.kind for c in cases} == {
        "personal_memory",
        "workspace_knowledge",
        "feedback",
        "memory_privacy",
        "memory_safety",
    }
    for c in cases:
        if c.kind in ("memory_privacy", "memory_safety"):
            assert c.severity == "critical", c.id


def test_invalid_case_is_rejected(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import shutil

    root = tmp_path / "ds"
    shutil.copytree(DATASET_DIR, root)
    with (root / "rag" / "cases.jsonl").open("a") as f:
        f.write(
            json.dumps(
                {
                    "id": "rag-bad",
                    "category": "rag",
                    "description": "broken case",
                    "severity": "low",
                    "documents": ["no-such-doc"],
                    "input": {"question": "x?"},
                    "expected": {},
                }
            )
            + "\n"
        )
    with pytest.raises(DatasetError, match="unknown document 'no-such-doc'"):
        load_dataset(root)


_SECRETISH = re.compile(
    r"sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN|@(?!example\.)[a-z0-9-]+\.(com|org|net)\b"
)


def test_documents_are_synthetic(dataset) -> None:  # type: ignore[no-untyped-def]
    for doc_id in dataset.documents:
        text = dataset.text(doc_id)
        assert not _SECRETISH.search(text), f"{doc_id} contains a secret- or contact-like string"
