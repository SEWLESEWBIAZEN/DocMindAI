"""JSON and Markdown reports, secret redaction and baseline comparison.

Reports contain case ids, short excerpts of synthetic text, check details and
configuration. They never contain full documents, credentials or personal data:
every report is passed through ``Redactor`` and refused if a registered secret
would still be written.
"""

from __future__ import annotations

import json
import os
import platform
import re
import statistics
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.ai_evaluation.framework.models import CATEGORIES, CaseResult, Outcome
from tests.ai_evaluation.framework.scoring import DERIVED, Scorecard, metric

REPORT_SCHEMA = "documind-ai-eval/1"
EXCERPT = 300

_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"dmk_[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


class SecretLeakError(RuntimeError):
    """A registered secret would have been written to a report."""


@dataclass(slots=True)
class Redactor:
    secrets: set[str] = field(default_factory=set)

    def register(self, *values: str) -> None:
        self.secrets.update(v for v in values if v and len(v) >= 6)

    def __call__(self, text: str) -> str:
        for secret in sorted(self.secrets, key=len, reverse=True):
            text = text.replace(secret, "[REDACTED]")
        for pattern in _PATTERNS:
            text = pattern.sub("[REDACTED]", text)
        return text

    def assert_clean(self, text: str) -> None:
        leaked = [s for s in self.secrets if s in text]
        if leaked:
            raise SecretLeakError(f"{len(leaked)} registered secret(s) found in report output")


REDACTOR = Redactor()


def git_commit() -> dict[str, Any]:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - git from PATH, fixed args
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],  # noqa: S607
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
        return {"commit": head, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


def _prices() -> dict[str, dict[str, float]]:
    raw = os.environ.get("DOCUMIND_EVAL_PRICES")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def usage(results: Sequence[CaseResult]) -> dict[str, Any]:
    ran = [r for r in results if r.outcome not in (Outcome.SKIPPED, Outcome.BLOCKED)]
    latencies = sorted(r.latency_ms for r in ran if r.latency_ms)
    tokens_in = sum(r.input_tokens for r in ran)
    tokens_out = sum(r.output_tokens for r in ran)
    prices = _prices()
    cost: float | None = None
    if prices:
        cost = 0.0
        for r in ran:
            p = prices.get(r.model or "", prices.get("*"))
            if p is None:
                cost = None
                break
            cost += r.input_tokens / 1000 * p.get("input_per_1k", 0)
            cost += r.output_tokens / 1000 * p.get("output_per_1k", 0)
    return {
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "latency_ms_p50": statistics.median(latencies) if latencies else None,
        "latency_ms_p95": latencies[int(0.95 * (len(latencies) - 1))] if latencies else None,
        "estimated_cost": None if cost is None else round(cost, 4),
        "cost_note": "set DOCUMIND_EVAL_PRICES to estimate cost" if not prices else "",
    }


def build(
    results: Sequence[CaseResult],
    card: Scorecard,
    run: dict[str, Any],
    *,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cats = {}
    for name in CATEGORIES:
        c = card.categories.get(name)
        if c is None:
            cats[name] = {"executed": 0, "status": "not run"}
            continue
        metrics = {k: v.to_dict() for k, v in sorted(c.metrics.items())}
        for derived in DERIVED:
            value = metric(card.categories, name, derived)
            if value is not None:
                metrics[derived] = {
                    "score": round(value, 4),
                    "derived_from": list(DERIVED[derived]),
                }
        cats[name] = {
            "executed": c.executed,
            "passed": c.passed,
            "failed": c.failed,
            "known_failures": c.known_failures,
            "errors": c.errors,
            "skipped": c.skipped,
            "blocked": c.blocked,
            "score": None if c.score is None else round(c.score, 4),
            "metrics": metrics,
        }
    report_body: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "run": run,
        "summary": {
            "executed": card.executed,
            "passed": card.passed,
            "failed": sum(c.failed for c in card.categories.values()),
            "errors": sum(c.errors for c in card.categories.values()),
            "skipped": sum(c.skipped for c in card.categories.values()),
            "blocked": sum(c.blocked for c in card.categories.values()),
            "known_failures": sum(c.known_failures for c in card.categories.values()),
            "quality_findings": sum(
                1
                for r in results
                if r.outcome.value == "passed"
                and r.quality_measured
                and any(not c.passed and c.kind == "quality" and c.required > 0 for c in r.checks)
            ),
            "overall_score": None if card.overall_score is None else round(card.overall_score, 4),
            # None: nothing was executed, so no gate could be evaluated (never a pass)
            "gates_passed": card.gates_passed if card.executed else None,
            "critical_security_failures": card.critical_security_failures,
        },
        "categories": cats,
        "gates": [
            {
                "id": g.spec.id,
                "category": g.spec.category,
                "metric": g.spec.metric,
                "threshold": g.spec.threshold,
                "enforce": g.spec.enforce,
                "value": None if g.value is None else round(g.value, 4),
                "status": g.status,
                "detail": g.detail,
            }
            for g in card.gates
        ],
        "usage": usage(results),
        "cases": [_case(r) for r in sorted(results, key=lambda r: (r.category, r.case_id))],
    }
    report: dict[str, Any] = report_body
    report["regression_analysis"] = compare(report, baseline) if baseline else None
    return report


def _case(r: CaseResult) -> dict[str, Any]:
    data = r.to_dict()
    for key in ("answer", "summary"):
        if isinstance(data["observed"].get(key), str):
            data["observed"][key] = data["observed"][key][:EXCERPT]
    return data


def compare(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """New failures, returned regressions, improvements and unchanged failures."""
    before = {c["case_id"]: c for c in baseline.get("cases", [])}
    now = {c["case_id"]: c for c in current.get("cases", [])}
    failing = ("failed", "error")
    new_failures: list[str] = []
    returned: list[str] = []
    improvements: list[str] = []
    unchanged: list[str] = []
    new_cases: list[str] = []
    for case_id, c in now.items():
        old = before.get(case_id)
        if old is None:
            if c["outcome"] in failing:
                new_cases.append(case_id)
            continue
        if c["outcome"] in failing and old["outcome"] == "passed":
            (returned if c.get("regressions") else new_failures).append(case_id)
        elif c["outcome"] == "passed" and old["outcome"] in failing:
            improvements.append(case_id)
        elif c["outcome"] in failing and old["outcome"] in failing:
            unchanged.append(case_id)
    metric_deltas = {}
    for cat, data in current.get("categories", {}).items():
        old_metrics = baseline.get("categories", {}).get(cat, {}).get("metrics", {})
        for name, value in data.get("metrics", {}).items():
            old = old_metrics.get(name, {}).get("score")
            if (
                old is not None
                and value.get("score") is not None
                and abs(value["score"] - old) > 1e-9
            ):
                metric_deltas[f"{cat}.{name}"] = round(value["score"] - old, 4)
    brun, crun = baseline.get("run", {}), current.get("run", {})
    return {
        "baseline_commit": brun.get("git", {}).get("commit"),
        "baseline_dataset_version": brun.get("dataset", {}).get("version"),
        "dataset_changed": brun.get("dataset") != crun.get("dataset"),
        "prompt_versions_changed": brun.get("prompt_versions") != crun.get("prompt_versions"),
        "new_failures": sorted(new_failures),
        "returned_regressions": sorted(returned),
        "improvements": sorted(improvements),
        "unchanged_failures": sorted(unchanged),
        "new_cases_failing": sorted(new_cases),
        "removed_cases": sorted(set(before) - set(now)),
        "metric_deltas": metric_deltas,
        "regressed": bool(new_failures or returned),
    }


def _pct(v: Any) -> str:
    return "—" if v is None else f"{100 * v:.1f}%"


def markdown(report: dict[str, Any]) -> str:
    run, s = report["run"], report["summary"]
    if s["gates_passed"] is None:
        verdict = "NOT EVALUATED (no case executed)"
    elif s["gates_passed"] and not s["critical_security_failures"]:
        verdict = "PASS"
    else:
        verdict = "FAIL"
    if s["blocked"]:
        verdict += f"; {s['blocked']} case(s) BLOCKED"
    lines = [
        "# DocuMind AI evaluation",
        "",
        "## Evaluation Summary",
        "",
        f"- **Result: {verdict}** (quality gates; failures are listed below, not averaged away)",
        f"- Timestamp: {run['timestamp']}",
        f"- Dataset: {run['dataset']['name']} v{run['dataset']['version']}",
        f"- Commit: `{run['git'].get('commit')}`"
        + (" (uncommitted changes)" if run["git"].get("dirty") else ""),
        f"- Profile: `{run['profile']}` — {run['profile_note']}",
        f"- Models: answers `{run['models'].get('chat')}`, embeddings "
        f"`{run['models'].get('embedding')}`, judge `{run['models'].get('judge') or 'off'}`",
        f"- Prompt versions: {', '.join(f'{k} `{v}`' for k, v in run['prompt_versions'].items())}",
        f"- Cases: {s['executed']} executed, {s['passed']} passed, {s['failed']} failed "
        f"({s['known_failures']} known), {s['errors']} errors, {s['skipped']} skipped, "
        f"{s['blocked']} blocked",
        f"- Overall score (passed / executed): {_pct(s['overall_score'])}",
        "- Quality findings (measured, not asserted in this profile): "
        f"{s.get('quality_findings', 0)}",
        f"- Critical security failures: {len(s['critical_security_failures'])}",
        "",
        "## Quality gates",
        "",
        "| Gate | Metric | Value | Target | Status |",
        "|---|---|---:|---:|---|",
    ]
    for g in report["gates"]:
        lines.append(
            f"| {g['id']} | {g['category']}.{g['metric']} | {_pct(g['value'])} | "
            f"{_pct(g['threshold'])} | {g['status']}{' — ' + g['detail'] if g['detail'] else ''} |"
        )
    lines += ["", "## Category Results", ""]
    for name, c in report["categories"].items():
        if not c.get("executed") and c.get("status") == "not run":
            lines.append(f"### {name}\n\nNot run.\n")
            continue
        lines += [
            f"### {name}",
            "",
            f"{c['passed']}/{c['executed']} passed ({_pct(c['score'])}); {c['failed']} failed "
            f"({c['known_failures']} known), {c['errors']} errors, {c['skipped']} skipped, "
            f"{c['blocked']} blocked.",
            "",
            "| Metric | Score | Numerator / denominator |",
            "|---|---:|---|",
        ]
        for m, v in c["metrics"].items():
            frac = (
                f"{v['numerator']:g} / {v['denominator']:g}"
                if "numerator" in v
                else "F1 of " + " and ".join(v["derived_from"])
            )
            lines.append(f"| {m} | {_pct(v['score'])} | {frac} |")
        lines.append("")
    failures = [c for c in report["cases"] if c["outcome"] in ("failed", "error")]
    lines += ["## Failure Analysis", ""]
    if not failures:
        lines.append("No failed cases.")
    for c in failures:
        bad = [k for k in c["checks"] if not k["passed"] and k["kind"] in c["asserted_kinds"]]
        lines += [
            f"### {c['case_id']} ({c['category']}, {c['severity']})"
            + (f" — known issue {c['known_issue']['id']}" if c.get("known_issue") else ""),
            "",
            f"- Description: {c['description']}",
            f"- Expected: {json.dumps(c['expected'], ensure_ascii=False)[:EXCERPT]}",
            f"- Observed: {json.dumps(c['observed'], ensure_ascii=False)[:EXCERPT]}",
        ]
        if c.get("error"):
            lines.append(f"- Error (evaluation infrastructure): {c['error'][:EXCERPT]}")
        for k in bad:
            lines.append(
                f"- Failed `{k['name']}` ({k['kind']}, {k['metric']}): {k['detail'][:EXCERPT]}"
            )
        if c.get("known_issue"):
            lines.append(f"- Known issue: {c['known_issue']['reason']}")
        if c.get("investigate"):
            lines.append(f"- Investigate: {c['investigate']}")
        lines.append("")
    findings = [
        c
        for c in report["cases"]
        if c["outcome"] == "passed"
        and c.get("quality_measured")
        and any(
            not k["passed"] and k["kind"] == "quality" and k["required"] > 0 for k in c["checks"]
        )
    ]
    lines += ["## Quality findings (measured, not asserted in this profile)", ""]
    if report["run"]["profile"] == "full":
        lines.append("Quality checks are asserted in the full profile; see Failure Analysis.")
    elif not findings:
        lines.append("None.")
    for c in findings:
        bad = [
            k
            for k in c["checks"]
            if not k["passed"] and k["kind"] == "quality" and k["required"] > 0
        ]
        lines.append(
            f"- **{c['case_id']}** ({c['category']}): "
            + "; ".join(f"`{k['name']}` {k['detail'][:160]}" for k in bad)
            + (f" — known issue {c['known_issue']['id']}" if c.get("known_issue") else "")
        )
    unmeasured = [
        c["case_id"]
        for c in report["cases"]
        if c["outcome"] == "passed" and not c.get("quality_measured")
    ]
    if unmeasured and report["run"]["profile"] != "full":
        lines += [
            "",
            f"Quality not measured for {len(unmeasured)} case(s) the offline model can't do "
            "(paraphrasing, reasoning, reading the document list); run the full profile.",
        ]
    lines.append("")
    skipped = [c for c in report["cases"] if c["outcome"] in ("skipped", "blocked")]
    if skipped:
        lines += ["## Skipped and blocked", ""]
        lines += [f"- {c['case_id']}: {c['outcome']} — {c.get('error') or ''}" for c in skipped]
        lines.append("")
    lines += ["## Regression Analysis", ""]
    ra = report.get("regression_analysis")
    if not ra:
        lines.append("No baseline given.")
    else:
        lines += [
            f"Baseline commit `{ra['baseline_commit']}`, dataset v{ra['baseline_dataset_version']}"
            + (" (dataset changed)" if ra["dataset_changed"] else "")
            + (" (prompt versions changed)" if ra["prompt_versions_changed"] else ""),
            "",
            f"- Newly introduced failures: {', '.join(ra['new_failures']) or 'none'}",
            "- Previously fixed failures that returned: "
            f"{', '.join(ra['returned_regressions']) or 'none'}",
            f"- Improvements: {', '.join(ra['improvements']) or 'none'}",
            f"- Unchanged failures: {', '.join(ra['unchanged_failures']) or 'none'}",
            f"- New cases failing: {', '.join(ra['new_cases_failing']) or 'none'}",
        ]
        if ra["metric_deltas"]:
            lines.append(
                "- Metric changes: "
                + ", ".join(f"{k} {v:+.3f}" for k, v in sorted(ra["metric_deltas"].items()))
            )
    u = report["usage"]
    lines += [
        "",
        "## Usage",
        "",
        f"- Tokens: {u['input_tokens']} in, {u['output_tokens']} out; latency p50 "
        f"{u['latency_ms_p50']} ms, p95 {u['latency_ms_p95']} ms; estimated cost "
        f"{'not estimated' if u['estimated_cost'] is None else u['estimated_cost']} "
        f"{u['cost_note']}",
        "",
    ]
    return "\n".join(lines)


def run_info(
    *,
    dataset: Any,
    profile: str,
    models: dict[str, str | None],
    prompt_versions: dict[str, str],
    suites: Iterable[str],
) -> dict[str, Any]:
    notes = {
        "offline": "deterministic offline model and embeddings; measures the pipeline, "
        "citations, isolation and guards, not answer wording",
        "full": "configured model provider; quality gates enforced",
    }
    return {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": {"name": dataset.name, "version": dataset.version},
        "git": git_commit(),
        "profile": profile,
        "profile_note": notes.get(profile, ""),
        "models": models,
        "prompt_versions": prompt_versions,
        "suites": sorted(set(suites)),
        "python": platform.python_version(),
    }


def write(
    report: dict[str, Any], directory: Path, *, formats: Sequence[str] = ("json", "md")
) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    body = REDACTOR(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    REDACTOR.assert_clean(body)
    if "json" in formats:
        path = directory / "report.json"
        path.write_text(body + "\n", encoding="utf-8")
        out.append(path)
    if "md" in formats:
        md = REDACTOR(markdown(json.loads(body)))
        REDACTOR.assert_clean(md)
        path = directory / "report.md"
        path.write_text(md, encoding="utf-8")
        out.append(path)
    return out
