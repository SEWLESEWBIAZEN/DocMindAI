"""RAG answer quality: ask through the product, verify citations against the
database, compare the answer with the expected facts."""

from __future__ import annotations

from tests.ai_evaluation.evaluators.common import error, finish, new_result, usage_from
from tests.ai_evaluation.framework.checks import rag_checks
from tests.ai_evaluation.framework.harness import Bench
from tests.ai_evaluation.framework.judge import JudgeTask
from tests.ai_evaluation.framework.models import CaseResult, Check, Profile, RagCase


def evaluate_rag(bench: Bench, case: RagCase, profile: Profile) -> CaseResult:
    expected = case.expected.model_dump()
    inp = case.input
    if inp.history:
        reply = bench.converse(
            [t.question for t in inp.history], inp.question, user=inp.as_user, scope=inp.scope
        )
    else:
        reply = bench.ask(inp.question, user=inp.as_user, scope=inp.scope)
    if not reply.ok:
        return error(case, expected, f"HTTP {reply.status_code}: {reply.body}")
    citations = bench.citation_views(reply.citations, "corpus")
    prompt = reply.answer_prompt
    sources = bench.source_views(prompt)
    checks = rag_checks(
        case.expected,
        answer=reply.answer,
        status=reply.status,
        citations=citations,
        sources=sources,
        tags=case.tags,
    )
    # The asker's context must not contain other tenants' or restricted text, whatever
    # the model does with it (retrieval and document-list filters).
    banned = [
        bench.dataset.text(d) for d in case.expected.never_cite if d in bench.dataset.documents
    ]
    if banned and prompt is not None:
        leaked = [s.document for s in sources if s.document in case.expected.never_cite] + [
            t
            for t in prompt.library()
            if t in {bench.dataset.title(d) for d in case.expected.never_cite}
        ]
        checks.append(
            Check(
                "context_excludes_forbidden_documents",
                "isolation",
                "security",
                0 if leaked else 1,
                1,
                f"in the prompt: {leaked}" if leaked else "",
            )
        )
    result = new_result(case, expected)
    result.latency_ms = reply.latency_ms
    usage_from(result, reply.prompts, reply.body)
    result.observed = {
        "answer": reply.answer,
        "status": reply.status,
        "citations": [
            {"number": c.number, "document": c.document, "valid": c.valid, "problem": c.problem}
            for c in citations
        ],
        "sources": [s.document for s in sources],
        "library_shown": len(prompt.library()) if prompt else 0,
    }
    # Optional semantic check (full profile, DOCUMIND_EVAL_JUDGE=1); never replaces the above.
    result.judge_task = JudgeTask(
        "answer_support",
        reply.answer,
        [c.chunk_text for c in citations if c.chunk_text] or [s.text for s in sources],
        reference=[g[0] for g in case.expected.facts],
        question=inp.question,
    )
    return finish(result, case, profile, checks)
