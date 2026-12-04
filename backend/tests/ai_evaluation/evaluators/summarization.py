"""Summaries through the summary endpoint (reading mode) or chat ("summarize each")."""

from __future__ import annotations

from tests.ai_evaluation.evaluators.common import error, finish, new_result, usage_from
from tests.ai_evaluation.framework.checks import summary_checks
from tests.ai_evaluation.framework.harness import Bench
from tests.ai_evaluation.framework.judge import JudgeTask
from tests.ai_evaluation.framework.models import CaseResult, Profile, SummaryCase


def evaluate_summary(bench: Bench, case: SummaryCase, profile: Profile) -> CaseResult:
    expected = case.expected.model_dump()
    inp = case.input
    if inp.mode == "document":
        reply = bench.summarize(case.documents[0], page_start=inp.page_start, page_end=inp.page_end)
    else:
        reply = bench.ask(inp.question or "Summarize each document.", scope=case.documents)
    if not reply.ok:
        return error(case, expected, f"HTTP {reply.status_code}: {reply.body}")
    space = bench.dataset.workspace_of(case.documents[0])
    citations = bench.citation_views(reply.citations, space)
    warnings = [w.get("code", "") for w in reply.body.get("warnings", []) if isinstance(w, dict)]
    checks = summary_checks(
        critical_facts=case.expected.critical_facts,
        forbidden=case.expected.forbidden,
        expected_warnings=case.expected.warnings,
        answer=reply.answer,
        status=reply.status,
        warnings=warnings,
        citations=citations,
        tags=case.tags,
    )
    result = new_result(case, expected)
    result.latency_ms = reply.latency_ms
    usage_from(result, reply.prompts, reply.body)
    result.observed = {
        "summary": reply.answer,
        "status": reply.status,
        "warnings": warnings,
        "citations": [
            {"number": c.number, "document": c.document, "valid": c.valid} for c in citations
        ],
    }
    sources = reply.answer_prompt.sources() if reply.answer_prompt else []
    result.judge_task = JudgeTask(
        "summary_coverage",
        reply.answer,
        [text for _, _, text in sources],
        reference=[g[0] for g in case.expected.critical_facts],
    )
    return finish(result, case, profile, checks)
