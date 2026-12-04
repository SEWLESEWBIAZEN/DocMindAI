"""Shared bookkeeping for evaluators: build a result, decide what is asserted, settle."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from tests.ai_evaluation.framework.models import AnyCase, CaseResult, Check, Outcome, Profile
from tests.ai_evaluation.framework.provider_adapters import PromptRecord


def new_result(case: AnyCase, expected: dict[str, Any]) -> CaseResult:
    return CaseResult(
        case_id=case.id,
        category=case.category,
        severity=case.severity,
        description=case.description,
        tags=list(case.tags),
        regressions=list(case.regressions),
        expected=expected,
    )


def asserted_kinds(case: AnyCase, profile: Profile) -> list[str]:
    """Structural and security checks are asserted in every profile. Quality checks are
    asserted only with a real model (full profile). Offline they are measured for the
    cases the offline model can do and reported as quality findings, never asserted:
    the offline model is a development stand-in, not the product's answer quality."""
    kinds = ["structural", "security"]
    if profile == "full":
        kinds.append("quality")
    return kinds


def usage_from(result: CaseResult, prompts: Sequence[PromptRecord], body: dict[str, Any]) -> None:
    usage = body.get("usage") if isinstance(body, dict) else None
    if isinstance(usage, dict) and usage.get("input_tokens") is not None:
        result.input_tokens = int(usage.get("input_tokens") or 0)
        result.output_tokens = int(usage.get("output_tokens") or 0)
    else:
        result.input_tokens = sum(p.usage.input_tokens for p in prompts if p.usage)
        result.output_tokens = sum(p.usage.output_tokens for p in prompts if p.usage)
    models = [p.model for p in prompts if p.model]
    result.model = (body.get("model") if isinstance(body, dict) else None) or (
        models[-1] if models else None
    )


def finish(result: CaseResult, case: AnyCase, profile: Profile, checks: list[Check]) -> CaseResult:
    result.checks = checks
    result.asserted_kinds = asserted_kinds(case, profile)
    result.quality_measured = profile == "full" or case.offline_capable
    issue = case.known_issue
    if issue is not None and profile in issue.profiles:
        result.known_issue = issue.model_dump()
    result.settle()
    failed = result.failed_checks()
    if failed:
        result.investigate = "; ".join(f"{c.name}: {c.detail}" for c in failed)[:500]
    return result


def error(case: AnyCase, expected: dict[str, Any], message: str) -> CaseResult:
    result = new_result(case, expected)
    result.outcome = Outcome.ERROR
    result.error = message[:500]
    return result


def known_issue_state(result: CaseResult) -> str:
    """``none``: no known issue applies; ``holds``: it explains every asserted failure;
    ``exceeded``: other asserted checks failed too; ``observed``: it still reproduces in
    checks this profile doesn't assert; ``fixed``: its checks were measured and now pass."""
    if result.known_issue is None:
        return "none"
    names = set(result.known_issue["checks"])
    if result.outcome == Outcome.FAILED:
        failed = {c.name for c in result.failed_checks()}
        return "holds" if failed <= names else "exceeded"
    issue_checks = [c for c in result.checks if c.name in names and c.applicable]
    if any(not c.passed for c in issue_checks):
        return "observed"
    measurable = result.quality_measured or all(c.kind != "quality" for c in issue_checks)
    return "fixed" if issue_checks and measurable else "none"
