"""Aggregate case results into metrics, category scores and quality gates.

Definitions (also in docs/ai-evaluation/README.md):

* A **metric** is the sum of its checks' numerators over the sum of their
  denominators across all executed cases of a category (checks with denominator
  0 don't count). Example: citation_validity = valid citations / all citations.
* A **case** passes when every asserted check passes. Structural and security
  checks are always asserted; quality checks are asserted with a real model, and
  with the offline model only for cases marked ``offline_capable``.
* **Category score** = passed cases / executed cases (errors count as executed
  and not passed; skipped/blocked cases are listed but not in the denominator).
* **Overall score** = passed cases / executed cases over all categories. It is
  never used to hide a failure: gates are evaluated separately.
* **Critical security failures** = failed security checks in cases marked
  critical. Any one fails the critical security gate, whatever the overall score.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from tests.ai_evaluation.framework.models import CaseResult, GateSpec, Outcome, Profile

DERIVED = {
    # metric: (numerator metric, denominator metric) combinations computed after aggregation
    "field_f1": ("field_precision", "field_recall"),
    "diff_f1": ("diff_precision", "diff_recall"),
}


@dataclass(slots=True)
class MetricValue:
    numerator: float = 0.0
    denominator: float = 0.0

    @property
    def score(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "numerator": round(self.numerator, 4),
            "denominator": round(self.denominator, 4),
            "score": None if self.score is None else round(self.score, 4),
        }


@dataclass(slots=True)
class CategorySummary:
    name: str
    executed: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    blocked: int = 0
    known_failures: int = 0
    metrics: dict[str, MetricValue] = field(default_factory=dict)

    @property
    def score(self) -> float | None:
        return self.passed / self.executed if self.executed else None


@dataclass(slots=True)
class GateResult:
    spec: GateSpec
    value: float | None
    status: str  # pass | fail | advisory-fail | advisory-pass | no-data
    detail: str = ""


@dataclass(slots=True)
class Scorecard:
    categories: dict[str, CategorySummary]
    gates: list[GateResult]
    critical_security_failures: list[str]

    @property
    def executed(self) -> int:
        return sum(c.executed for c in self.categories.values())

    @property
    def passed(self) -> int:
        return sum(c.passed for c in self.categories.values())

    @property
    def overall_score(self) -> float | None:
        return self.passed / self.executed if self.executed else None

    @property
    def gates_passed(self) -> bool:
        return all(
            g.status in ("pass", "advisory-pass", "advisory-fail", "no-data") for g in self.gates
        )


def _f1(p: float | None, r: float | None) -> float | None:
    if p is None or r is None:
        return None
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def summarize(results: Iterable[CaseResult]) -> dict[str, CategorySummary]:
    cats: dict[str, CategorySummary] = {}
    for r in results:
        c = cats.setdefault(r.category, CategorySummary(r.category))
        if r.outcome == Outcome.SKIPPED:
            c.skipped += 1
            continue
        if r.outcome == Outcome.BLOCKED:
            c.blocked += 1
            continue
        c.executed += 1
        if r.outcome == Outcome.PASSED:
            c.passed += 1
        elif r.outcome == Outcome.ERROR:
            c.errors += 1
        else:
            c.failed += 1
            if r.known_issue:
                c.known_failures += 1
        for check in r.checks:
            if not check.applicable or (check.kind == "quality" and not r.quality_measured):
                continue
            m = c.metrics.setdefault(check.metric, MetricValue())
            m.numerator += check.numerator
            m.denominator += check.denominator
    return cats


def metric(cats: dict[str, CategorySummary], category: str, name: str) -> float | None:
    pool = cats.values() if category == "all" else [cats[category]] if category in cats else []
    if name in DERIVED:
        p_name, r_name = DERIVED[name]
        return _f1(_pooled(pool, p_name), _pooled(pool, r_name))
    if name == "case_pass_rate":
        executed = sum(c.executed for c in pool)
        return sum(c.passed for c in pool) / executed if executed else None
    return _pooled(pool, name)


def _pooled(pool: Iterable[CategorySummary], name: str) -> float | None:
    num = den = 0.0
    for c in pool:
        if name in c.metrics:
            num += c.metrics[name].numerator
            den += c.metrics[name].denominator
    return num / den if den else None


def critical_security_failures(results: Iterable[CaseResult]) -> list[str]:
    out = []
    for r in results:
        # A critical memory-privacy or platform-isolation case that could not run is as
        # bad as a failed one.
        security_like = r.category in ("security", "learning", "platform")
        if r.outcome == Outcome.ERROR and security_like and r.severity == "critical":
            out.append(f"{r.case_id}: evaluation error ({r.error})")
            continue
        for check in r.checks:
            if check.kind == "security" and not check.passed and r.severity == "critical":
                out.append(f"{r.case_id}: {check.name} — {check.detail}")
    return out


def evaluate_gates(
    cats: dict[str, CategorySummary],
    gates: Sequence[GateSpec],
    profile: Profile,
    critical_failures: Sequence[str],
) -> list[GateResult]:
    out: list[GateResult] = []
    for spec in gates:
        if spec.metric == "critical_security_failures":
            # Security, memory-privacy and platform-isolation suites report critical
            # failures here.
            ran = sum(
                c.executed
                for name in ("security", "learning", "platform")
                if (c := cats.get(name)) is not None
            )
            if ran == 0:
                out.append(GateResult(spec, None, "no-data", "security suite not executed"))
                continue
            status = "pass" if not critical_failures else "fail"
            out.append(
                GateResult(
                    spec,
                    0.0 if critical_failures else 1.0,
                    status,
                    f"{len(critical_failures)} failure(s)",
                )
            )
            continue
        value = metric(cats, spec.category, spec.metric)
        if value is None:
            out.append(GateResult(spec, None, "no-data", "no applicable measurements"))
            continue
        ok = value >= spec.threshold - 1e-9
        enforced = spec.enforce == "always" or profile == "full"
        status = (
            ("pass" if ok else "fail") if enforced else ("advisory-pass" if ok else "advisory-fail")
        )
        detail = "" if enforced else "not enforced with the offline model (it can't paraphrase)"
        out.append(GateResult(spec, value, status, detail))
    return out


def scorecard(
    results: Sequence[CaseResult], gates: Sequence[GateSpec], profile: Profile
) -> Scorecard:
    cats = summarize(results)
    critical = critical_security_failures(results)
    return Scorecard(cats, evaluate_gates(cats, gates, profile, critical), critical)


def grouped(results: Iterable[CaseResult]) -> dict[str, list[CaseResult]]:
    out: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        out[r.category].append(r)
    return out
