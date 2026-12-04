"""The full AI profile: real model provider, quality gates enforced, optional judge.

Opt-in only. In the default (offline) profile these report NOT REQUESTED; when the
full profile is requested without a provider or key they report BLOCKED. Neither
is ever reported as passed.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.ai_evaluation.framework import session as ev
from tests.ai_evaluation.framework.judge import JudgeTask

pytestmark = [pytest.mark.full_ai, pytest.mark.ai_eval]

EVIDENCE = [
    "The initial term of this agreement is 24 months from the Effective Date.",
    "The annual service fee is ETB 180,000, payable quarterly in advance.",
]


def require_full(judge: bool = False) -> None:
    if ev.CONFIG.profile != "full":
        pytest.skip("NOT REQUESTED: full profile not selected (DOCUMIND_EVAL_PROFILE=full)")
    if ev.CONFIG.blocked:
        pytest.skip(f"BLOCKED: {ev.CONFIG.blocked}")
    if judge and not ev.CONFIG.judge:
        pytest.skip("NOT REQUESTED: LLM judge disabled (DOCUMIND_EVAL_JUDGE=1)")


def test_full_profile_available(request: pytest.FixtureRequest) -> None:
    require_full()
    settings = request.getfixturevalue("eval_settings")
    # load_config re-checks the key with the app's settings; nothing is printed
    assert not ev.CONFIG.blocked
    assert settings.llm_provider == ev.CONFIG.llm_provider


def test_judge_separates_supported_from_unsupported(request: pytest.FixtureRequest) -> None:
    """Calibration: the judge must score a grounded answer above a fabricated one."""
    require_full(judge=True)
    from tests.ai_evaluation.conftest import _platform_llm
    from tests.ai_evaluation.framework.judge import LLMJudge

    settings = request.getfixturevalue("eval_settings")
    if ev.CONFIG.judge_model:
        settings = settings.model_copy(update={"llm_model": ev.CONFIG.judge_model})
    judge = LLMJudge(_platform_llm(settings))
    question = "How long is the initial term and what is the fee?"
    good = JudgeTask(
        "answer_support",
        "The initial term is 24 months and the annual fee is "
        "ETB 180,000, paid quarterly in advance.",
        EVIDENCE,
        question=question,
    )
    bad = JudgeTask(
        "answer_support",
        "The initial term is 36 months and the fee is ETB 2,000,000, payable monthly in arrears.",
        EVIDENCE,
        question=question,
    )
    verdicts = [asyncio.run(judge.judge(t)) for t in (good, bad)]
    for v in verdicts:
        assert v.error is None, f"judge failed: {v.error}"
    good_score, bad_score = verdicts[0].score, verdicts[1].score
    assert good_score is not None
    assert bad_score is not None
    assert good_score > bad_score, [v.explanation for v in verdicts]
    assert verdicts[1].supported is False
