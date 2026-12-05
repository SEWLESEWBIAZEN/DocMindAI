"""Command-line entry point for the AI evaluation.

    python -m tests.ai_evaluation.framework.runner --mode deterministic
    python -m tests.ai_evaluation.framework.runner --mode integration [--suite rag ...]
    python -m tests.ai_evaluation.framework.runner --mode full --provider openai [--judge]
    ... --baseline tests/ai_evaluation/baselines/offline.json [--update-baseline]

Run from ``backend/`` (with ``PYTHONPATH=src:.``). ``integration`` and ``full`` need
the local stack (PostgreSQL, Redis, MinIO). ``full`` calls the configured model
provider and is never selected implicitly. Exit status: non-zero when pytest
fails; for benchmark runs, 1 when a gate enforced in this profile fails and 2 when
cases were BLOCKED (nothing about a blocked run is reported as passing).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

# A command-line tool: printing the outcome is its output.
# ruff: noqa: T201

ROOT = Path(__file__).resolve().parent.parent
BLOCKED_EXIT = 2  # some or all benchmark cases could not run here
SUITES = {
    "rag": ["integration/test_rag_pipeline.py"],
    "extraction": ["integration/test_extraction_pipeline.py"],
    "comparison": ["integration/test_comparison_pipeline.py"],
    "summarization": ["integration/test_summarization_pipeline.py"],
    "routing": ["integration/test_tool_routing.py"],
    "security": ["integration/test_security_isolation.py"],
    "learning": ["integration/test_learning_memory.py"],
    "personalized": ["integration/test_personalized_synthesis.py"],
    "platform": ["integration/test_platform_knowledge.py"],
    "sensitivity": ["integration/test_evaluator_sensitivity.py"],
}


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="ai-eval", description=__doc__.split("\n\n")[0])
    p.add_argument(
        "--mode", choices=["deterministic", "integration", "full"], default="deterministic"
    )
    p.add_argument(
        "--suite", action="append", choices=sorted(SUITES), help="repeatable; default all"
    )
    p.add_argument("--report-dir", type=Path, default=ROOT / "reports" / "latest")
    p.add_argument("--report-format", default="json,md", help="comma list of json, md")
    p.add_argument("--baseline", type=Path)
    p.add_argument(
        "--update-baseline",
        action="store_true",
        help="copy report.json to baselines/<profile>.json",
    )
    p.add_argument("--provider", choices=["openai", "anthropic"], help="full mode: model provider")
    p.add_argument("--model", help="full mode: chat model")
    p.add_argument("--embeddings", choices=["local", "openai"], default="local")
    p.add_argument("--judge", action="store_true", help="full mode: run the LLM judge")
    p.add_argument("--judge-model")
    p.add_argument("pytest_args", nargs="*", help="extra pytest arguments (after --)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    profile = "full" if args.mode == "full" else "offline"
    env = {
        "DOCUMIND_EVAL_PROFILE": profile,
        "DOCUMIND_EVAL_REPORT_DIR": str(args.report_dir),
        "DOCUMIND_EVAL_REPORT_FORMATS": args.report_format,
    }
    if args.baseline:
        env["DOCUMIND_EVAL_BASELINE"] = str(args.baseline)
    if args.mode == "full":
        env |= {
            "DOCUMIND_EVAL_LLM_PROVIDER": args.provider or "",
            "DOCUMIND_EVAL_LLM_MODEL": args.model or "",
            "DOCUMIND_EVAL_EMBEDDING_PROVIDER": args.embeddings,
            "DOCUMIND_EVAL_JUDGE": "1" if args.judge else "0",
            "DOCUMIND_EVAL_JUDGE_MODEL": args.judge_model or "",
        }
    os.environ.update(env)  # before tests.ai_evaluation is imported by pytest

    if args.mode == "deterministic":
        targets, marker = [str(ROOT / "deterministic"), str(ROOT / "regression")], "deterministic"
    else:
        files = [f for s in (args.suite or SUITES) for f in SUITES[s]]
        targets = [str(ROOT / f) for f in files] + [str(ROOT / "regression")]
        if args.mode == "full":
            targets.append(str(ROOT / "full"))
        marker = "deterministic or integration or full_ai"
    report = args.report_dir / "report.json"
    if report.exists():
        report.unlink()  # never read a stale report as this run's result
    code = int(pytest.main(["-m", marker, "-p", "no:cacheprovider", *targets, *args.pytest_args]))
    if args.mode == "deterministic":
        return code
    if not report.exists():
        print("ai-eval: no benchmark case ran; no report written", file=sys.stderr)
        return code or 1
    data = json.loads(report.read_text(encoding="utf-8"))
    summary = data["summary"]
    gates = {True: "PASSED", False: "FAILED", None: "NOT EVALUATED"}[summary["gates_passed"]]
    print(
        f"ai-eval: {summary['executed']} cases, {summary['passed']} passed, "
        f"{summary['failed']} failed, {summary['known_failures']} known, "
        f"{summary['blocked']} blocked; gates {gates}; report: {args.report_dir}"
    )
    if summary["blocked"]:
        print(f"ai-eval: BLOCKED: {data['run'].get('blocked') or 'see report'}", file=sys.stderr)
    if summary["executed"] == 0 or summary["blocked"]:
        # an incomplete run is never a success, and never becomes a baseline
        return code or BLOCKED_EXIT
    if args.update_baseline:
        target = ROOT / "baselines" / f"{profile}.json"
        shutil.copyfile(report, target)
        print(f"ai-eval: baseline updated: {target}")
    if not summary["gates_passed"]:
        return code or 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
