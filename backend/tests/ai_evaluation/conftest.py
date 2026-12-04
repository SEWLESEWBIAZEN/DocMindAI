"""Fixtures for the AI evaluation suites and the end-of-session report.

The integration suites reuse the integration test infrastructure (test database,
bucket, Redis db 15) and build one benchmark environment per module.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager
from typing import Any

import pytest

from documind.core.config import Settings
from tests.ai_evaluation.framework import reporting, scoring
from tests.ai_evaluation.framework import session as ev
from tests.ai_evaluation.framework.provider_adapters import RecordingLLM
from tests.integration.conftest import (  # noqa: F401 - session fixtures
    live_settings,
    migrated_test_db,
    test_bucket,
    test_database_url,
)


@pytest.fixture(scope="session")
def eval_settings(
    live_settings: Settings,  # noqa: F811 - fixture arguments shadow the imported fixtures
    migrated_test_db: str,  # noqa: F811
    test_bucket: str,  # noqa: F811
) -> Settings:
    from tests.integration.conftest import app_test_settings

    base = app_test_settings(live_settings, migrated_test_db, test_bucket)
    checked = ev.load_config(live_settings)
    ev.CONFIG.blocked = checked.blocked
    if ev.CONFIG.profile == "offline" or checked.blocked:
        return base
    update: dict[str, Any] = {
        "llm_provider": ev.CONFIG.llm_provider,
        "embedding_provider": ev.CONFIG.embedding_provider,
    }
    if ev.CONFIG.llm_model:
        update["llm_model"] = ev.CONFIG.llm_model
    return base.model_copy(update=update)


def _platform_llm(settings: Settings) -> Any:
    from documind.container import _build_llm_provider

    return _build_llm_provider(settings)


@pytest.fixture(scope="session")
def make_bench(eval_settings: Settings) -> Callable[..., AbstractContextManager[Any]]:
    """``with make_bench(["corpus"], extra_overrides) as bench:`` — a fresh environment."""
    from tests.ai_evaluation.framework.harness import bench

    if ev.CONFIG.profile == "full" and not ev.CONFIG.blocked and ev.CONFIG.judge:
        from tests.ai_evaluation.framework.judge import LLMJudge

        judge_settings = eval_settings
        if ev.CONFIG.judge_model:
            judge_settings = eval_settings.model_copy(update={"llm_model": ev.CONFIG.judge_model})
        ev.JUDGE = LLMJudge(_platform_llm(judge_settings), system_model=eval_settings.llm_model)

    def factory(workspaces: Sequence[str], extra: dict[str, Any] | None = None) -> Any:
        llm = RecordingLLM(_platform_llm(eval_settings))
        ev.RUN_NOTES["models"] = {
            "chat": llm.model,
            "embedding": eval_settings.embedding_provider,
            "judge": ev.JUDGE.model if ev.JUDGE else None,
        }
        return bench(eval_settings, ev.DATASET, llm, workspaces, extra)

    return factory


def module_bench(
    workspaces: Sequence[str], extra: Callable[[], dict[str, Any]] | None = None
) -> Any:
    """A module-scoped fixture building the given workspaces once (or None when the
    profile is blocked, so every case reports BLOCKED instead of erroring)."""

    @pytest.fixture(scope="module")
    def _fixture(make_bench: Callable[..., Any]) -> Iterator[Any]:
        if ev.CONFIG.blocked:
            yield None
            return
        with make_bench(workspaces, extra() if extra else None) as b:
            yield b

    return _fixture


def run_case(suite: str, bench: Any, case: Any, evaluate: Callable[..., Any]) -> None:
    if bench is None:
        ev.blocked(case, ev.CONFIG.blocked or "environment unavailable")
    ev.conclude(suite, evaluate(bench, case, ev.CONFIG.profile))


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    """Write report.json and report.md when benchmark cases ran in this session."""
    if not ev.RESULTS:
        return
    card = scoring.scorecard(ev.RESULTS, ev.DATASET.gates, ev.CONFIG.profile)
    from documind.application.extraction.prompts import EXTRACTION_PROMPT_VERSION

    run = reporting.run_info(
        dataset=ev.DATASET,
        profile=ev.CONFIG.profile,
        models=ev.RUN_NOTES.get("models", {}),
        prompt_versions=_prompt_versions(EXTRACTION_PROMPT_VERSION),
        suites=ev.SUITES,
    )
    run["blocked"] = ev.CONFIG.blocked
    report = reporting.build(ev.RESULTS, card, run, baseline=ev.baseline())
    formats = os.environ.get("DOCUMIND_EVAL_REPORT_FORMATS", "json,md").split(",")
    paths = reporting.write(report, ev.CONFIG.report_dir, formats=[f.strip() for f in formats])
    ev.RUN_NOTES["report_paths"] = [str(p) for p in paths]
    ev.RUN_NOTES["gates_passed"] = card.gates_passed


def _prompt_versions(extraction: str) -> dict[str, str]:
    from documind.domain.rag.prompts import PROMPT_VERSION
    from tests.ai_evaluation.framework.judge import JUDGE_PROMPT_VERSION

    return {"answer": PROMPT_VERSION, "extraction": extraction, "judge": JUDGE_PROMPT_VERSION}
