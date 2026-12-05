"""Run configuration and the results collected during one pytest session.

Configuration comes from environment variables (the runner sets them):

``DOCUMIND_EVAL_PROFILE``          ``offline`` (default) or ``full``
``DOCUMIND_EVAL_LLM_PROVIDER``     full profile: ``openai`` or ``anthropic`` (keys come
                                   from the app's own settings: OPENAI_API_KEY / ANTHROPIC_API_KEY)
``DOCUMIND_EVAL_LLM_MODEL``        full profile: model name (default: the app's LLM_MODEL)
``DOCUMIND_EVAL_EMBEDDING_PROVIDER`` full profile: ``local`` (default) or ``openai``
``DOCUMIND_EVAL_JUDGE``            ``1`` to run the LLM judge (full profile only)
``DOCUMIND_EVAL_JUDGE_MODEL``      judge model (default: the system model; flagged as such)
``DOCUMIND_EVAL_REPORT_DIR``       where report.json / report.md go (default: reports/latest)
``DOCUMIND_EVAL_BASELINE``         a previous report.json to compare against
``DOCUMIND_EVAL_PRICES``           JSON {model: {"input": $/1M, "output": $/1M}} for cost

Nothing here calls a model: the offline profile needs no credentials at all,
and the full profile is only used when explicitly selected.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.ai_evaluation.evaluators.common import known_issue_state, new_result
from tests.ai_evaluation.evaluators.learning import SCENARIOS as LEARNING_SCENARIOS
from tests.ai_evaluation.evaluators.platform import SCENARIOS as PLATFORM_SCENARIOS
from tests.ai_evaluation.evaluators.security import SCENARIOS
from tests.ai_evaluation.framework.dataset_loader import load_dataset
from tests.ai_evaluation.framework.judge import JudgeTask, LLMJudge
from tests.ai_evaluation.framework.models import AnyCase, CaseResult, Outcome, Profile

EVAL_DIR = Path(__file__).resolve().parent.parent
DATASET = load_dataset(
    security_scenarios=frozenset(SCENARIOS),
    learning_scenarios=frozenset(LEARNING_SCENARIOS),
    platform_scenarios=frozenset(PLATFORM_SCENARIOS),
)


@dataclass
class EvalConfig:
    profile: Profile = "offline"
    llm_provider: str = "local"
    llm_model: str | None = None
    embedding_provider: str = "local"
    judge: bool = False
    judge_model: str | None = None
    report_dir: Path = EVAL_DIR / "reports" / "latest"
    baseline: Path | None = None
    blocked: str | None = None
    notes: list[str] = field(default_factory=list)


def load_config(settings: Any | None = None) -> EvalConfig:
    env = os.environ
    profile = env.get("DOCUMIND_EVAL_PROFILE", "offline")
    if profile not in ("offline", "full"):
        raise ValueError(f"DOCUMIND_EVAL_PROFILE must be offline or full, not {profile!r}")
    config = EvalConfig(
        profile=profile,  # type: ignore[arg-type]
        report_dir=Path(env.get("DOCUMIND_EVAL_REPORT_DIR") or EVAL_DIR / "reports" / "latest"),
        baseline=Path(env["DOCUMIND_EVAL_BASELINE"]) if env.get("DOCUMIND_EVAL_BASELINE") else None,
    )
    if profile == "offline":
        return config
    config.llm_provider = env.get("DOCUMIND_EVAL_LLM_PROVIDER", "")
    config.llm_model = env.get("DOCUMIND_EVAL_LLM_MODEL") or None
    config.embedding_provider = env.get("DOCUMIND_EVAL_EMBEDDING_PROVIDER", "local")
    config.judge = env.get("DOCUMIND_EVAL_JUDGE") == "1"
    config.judge_model = env.get("DOCUMIND_EVAL_JUDGE_MODEL") or None
    if config.llm_provider not in ("openai", "anthropic"):
        config.blocked = "full profile needs DOCUMIND_EVAL_LLM_PROVIDER=openai|anthropic"
    elif settings is not None:
        needed = {"openai": "openai_api_key", "anthropic": "anthropic_api_key"}[config.llm_provider]
        if getattr(settings, needed, None) is None:
            config.blocked = f"full profile needs {needed.upper()} in the environment"
        elif config.embedding_provider == "openai" and settings.openai_api_key is None:
            config.blocked = "DOCUMIND_EVAL_EMBEDDING_PROVIDER=openai needs OPENAI_API_KEY"
    return config


CONFIG = load_config()
RESULTS: list[CaseResult] = []
SUITES: set[str] = set()
RUN_NOTES: dict[str, Any] = {}
JUDGE: LLMJudge | None = None


def blocked(case: AnyCase, reason: str) -> None:
    """Record a case that couldn't run here, then skip it (reported as BLOCKED)."""
    result = new_result(case, {})
    result.outcome = Outcome.BLOCKED
    result.error = reason
    RESULTS.append(result)
    pytest.skip(f"BLOCKED: {reason}")


def _judge(result: CaseResult) -> None:
    task: JudgeTask | None = result.judge_task
    if JUDGE is None or task is None:
        return
    verdict = asyncio.run(JUDGE.judge(task))
    result.judge = verdict.to_dict()


def conclude(suite: str, result: CaseResult) -> None:
    """Record the result, then turn it into a pytest outcome."""
    SUITES.add(suite)
    _judge(result)
    RESULTS.append(result)
    if result.outcome == Outcome.ERROR:
        pytest.fail(f"evaluation error: {result.error}")
    state = known_issue_state(result)
    issue = result.known_issue or {}
    if state == "holds":
        pytest.xfail(f"known issue {issue['id']}: {issue['reason']}")
    if state == "fixed":
        pytest.fail(
            f"known issue {issue['id']} no longer reproduces: remove it from the "
            "case (and update the regression status) so the case guards the fix"
        )
    if result.outcome == Outcome.FAILED:
        pytest.fail(result.investigate or "asserted checks failed")


def baseline() -> dict[str, Any] | None:
    if CONFIG.baseline is None or not CONFIG.baseline.is_file():
        return None
    data: dict[str, Any] = json.loads(CONFIG.baseline.read_text(encoding="utf-8"))
    return data
