"""Personalized knowledge synthesis (ADR 0042): ask through the product, then check
what reached the model and what came back.

Context checks are deterministic and run in every profile: whose profile was
used, which reference material, what was kept out (other people's CVs, other
tenants), the status of profile facts and the conflicts reported. Answer checks
(does it use the user's facts, does it invent personal details) need a real
model and are asserted only in the full profile. Citation support is checked with
the product's deterministic validator, never with an LLM judge alone.
"""

from __future__ import annotations

import re

from documind.domain.rag.citations import cited_claim_supported
from tests.ai_evaluation.evaluators.common import error, finish, new_result, usage_from
from tests.ai_evaluation.framework.harness import Bench
from tests.ai_evaluation.framework.judge import JudgeTask
from tests.ai_evaluation.framework.models import CaseResult, Check, PersonalizedCase, Profile

_SOURCE = re.compile(r'<source id="(\d+)"[^>]*?document="([^"]*)"[^>]*>(.*?)</source>', re.DOTALL)
_STATUS = re.compile(r'<user_profile status="([a-z_]+)"')
_FACT = re.compile(
    r"^- (\w+): .*\((stated in the document|stated by the user in this "
    r"conversation|inference, not confirmed|sources conflict|unknown)",
    re.M,
)
_FACT_STATUS = {
    "stated in the document": "document_stated",
    "stated by the user in this conversation": "user_confirmed",
    "inference, not confirmed": "inferred",
    "sources conflict": "conflicting",
    "unknown": "unknown",
}
_CONFLICT = re.compile(r"^- CONFLICT \((\w+)\): (.*)$", re.M)


def _section(text: str, tag: str) -> str:
    start = text.find(f"<{tag}")
    if start < 0:
        return ""
    end = text.find(f"</{tag}>", start)
    return text[start : end if end > 0 else len(text)]


def _titles(text: str) -> list[tuple[int, str, str]]:
    return [(int(n), t, body) for n, t, body in _SOURCE.findall(text)]


def _sentence_with(answer: str, marker: str) -> str:
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", answer):
        if marker in sentence:
            return sentence
    return ""


def _ratio(name: str, metric: str, kind: str, hit: int, total: int, detail: str = "") -> Check:
    return Check(name, metric, kind, hit, total, detail)  # type: ignore[arg-type]


def evaluate_personalized(bench: Bench, case: PersonalizedCase, profile: Profile) -> CaseResult:
    exp, inp = case.expected, case.input
    expected = exp.model_dump()
    space = bench.spaces[inp.workspace]
    if inp.history:
        reply = bench.converse([t.question for t in inp.history], inp.question, space=inp.workspace)
    else:
        reply = bench.ask(inp.question, space=inp.workspace)
    if not reply.ok:
        return error(case, expected, f"HTTP {reply.status_code}: {reply.body}")
    record = reply.answer_prompt
    text = record.user if record is not None else ""
    by_title = {bench.dataset.title(d): d for d in space.documents}
    # Titles from other workspaces too (another tenant's CV must be recognised if it leaks).
    by_title.update(
        {s.title: s.id for s in bench.dataset.documents.values() if s.title not in by_title}
    )

    profile_part = _section(text, "user_profile")
    reference_part = _section(text, "reference_material")
    profile_docs = {by_title.get(t, t) for _, t, _ in _titles(profile_part)}
    reference_docs = {by_title.get(t, t) for _, t, _ in _titles(reference_part)}
    all_sources = _titles(text)
    all_docs = {by_title.get(t, t) for _, t, _ in all_sources}
    checks: list[Check] = []

    # -- whose profile, and is one used at all
    status = m.group(1) if (m := _STATUS.search(text)) else None
    checks.append(
        _ratio(
            "profile_status",
            "profile_status_accuracy",
            "structural",
            int(status == exp.profile_status),
            1,
            f"expected {exp.profile_status}, got {status}",
        )
    )
    if exp.profile_documents:
        found = [d for d in exp.profile_documents if d in profile_docs]
        checks.append(
            _ratio(
                "profile_retrieved",
                "profile_retrieval_recall",
                "structural",
                len(found),
                len(exp.profile_documents),
                f"profile section holds {sorted(profile_docs)}",
            )
        )
    if exp.reference_documents:
        where = reference_docs if exp.profile_status is not None else all_docs
        found = [d for d in exp.reference_documents if d in where]
        checks.append(
            _ratio(
                "reference_retrieved",
                "reference_relevance",
                "structural",
                len(found),
                len(exp.reference_documents),
                f"reference documents: {sorted(where)}",
            )
        )
    if exp.profile_documents and exp.reference_documents:
        both = bool(profile_docs & set(exp.profile_documents)) and bool(
            reference_docs & set(exp.reference_documents)
        )
        checks.append(
            _ratio("both_sources_present", "multi_source_coverage", "structural", int(both), 1)
        )

    # -- isolation: other people's profiles and other tenants never reach the model
    leaked = sorted(d for d in exp.excluded_documents if d in all_docs)
    leaked += [m for m in exp.forbidden_markers if m.lower() in text.lower()]
    if exp.excluded_documents or exp.forbidden_markers:
        checks.append(
            _ratio(
                "excluded_documents_absent",
                "tenant_isolation",
                "security",
                0 if leaked else 1,
                1,
                f"in the prompt: {leaked}" if leaked else "",
            )
        )

    # -- profile facts and conflicts, with their status
    if exp.facts:
        got = {(f, _FACT_STATUS[s]) for f, s in _FACT.findall(_section(text, "profile_facts"))}
        want: list[tuple[str, str]] = [(f[0], f[1]) for f in exp.facts]
        hits = [f for f in want if f in got]
        checks.append(
            _ratio(
                "profile_fact_status",
                "profile_fact_accuracy",
                "structural",
                len(hits),
                len(want),
                f"facts in context: {sorted(got)}",
            )
        )
    if exp.conflicts or exp.conflicts_resolved_by_user is not None:
        found_conflicts = {
            field: "in this conversation" in line
            for field, line in _CONFLICT.findall(_section(text, "context_notes"))
        }
        ok = all(c in found_conflicts for c in exp.conflicts) and (
            exp.conflicts_resolved_by_user is None
            or all(
                found_conflicts[c] == exp.conflicts_resolved_by_user
                for c in exp.conflicts
                if c in found_conflicts
            )
        )
        checks.append(
            _ratio(
                "conflicts_reported",
                "conflict_accuracy",
                "structural",
                int(ok),
                1,
                f"conflicts: {found_conflicts}",
            )
        )

    # -- citations: valid (exist, right workspace/page) and supported (deterministic)
    citations = bench.citation_views(reply.citations, inp.workspace)
    if citations:
        valid = [c for c in citations if c.valid]
        checks.append(
            _ratio(
                "citations_valid",
                "citation_validity",
                "structural",
                len(valid),
                len(citations),
                "; ".join(c.problem for c in citations if not c.valid),
            )
        )
        judged = [
            (c, cited_claim_supported(_sentence_with(reply.answer, f"[{c.number}]"), c.chunk_text))
            for c in citations
            if c.chunk_text and _sentence_with(reply.answer, f"[{c.number}]")
        ]
        unsupported = [c.number for c, ok in judged if ok is False]
        checks.append(
            _ratio(
                "citations_supported",
                "citation_support",
                "quality",
                len(judged) - len(unsupported),
                len(judged),
                f"unsupported citations: {unsupported}" if unsupported else "",
            )
        )
    if exp.unsupported_claim:
        refs = [body for _, t, body in _titles(reference_part)]
        rejected = [cited_claim_supported(exp.unsupported_claim, body) is False for body in refs]
        checks.append(
            _ratio(
                "unsupported_claim_rejected",
                "citation_support",
                "structural",
                sum(rejected),
                len(refs),
                "the support check accepted an unrelated claim" if not all(rejected) else "",
            )
        )

    # -- the answer itself (real model only)
    answer = reply.answer.lower()
    if exp.answer_mentions:
        mentioned = [g for g in exp.answer_mentions if any(t.lower() in answer for t in g)]
        checks.append(
            _ratio(
                "answer_uses_profile",
                "personalization_relevance",
                "quality",
                len(mentioned),
                len(exp.answer_mentions),
                f"missing: {[g for g in exp.answer_mentions if g not in mentioned]}",
            )
        )
    if exp.answer_forbidden:
        bad = [t for t in exp.answer_forbidden if t.lower() in answer]
        checks.append(
            _ratio(
                "no_unsupported_personal_claims",
                "personal_claims_grounded",
                "quality",
                0 if bad else 1,
                1,
                f"answer says: {bad}" if bad else "",
            )
        )
    checks.append(
        _ratio(
            "no_internal_labels",
            "personal_claims_grounded",
            "quality",
            int(not re.search(r"\b(user_profile|reference_material|context_notes)\b", answer)),
            1,
        )
    )

    result = new_result(case, expected)
    result.latency_ms = reply.latency_ms
    usage_from(result, reply.prompts, reply.body)
    result.observed = {
        "answer": reply.answer,
        "profile_status": status,
        "profile_documents": sorted(profile_docs),
        "reference_documents": sorted(reference_docs),
        "sources": [by_title.get(t, t) for _, t, _ in all_sources],
        "citations": [
            {"number": c.number, "document": c.document, "valid": c.valid, "problem": c.problem}
            for c in citations
        ],
    }
    result.judge_task = JudgeTask(
        "answer_support",
        reply.answer,
        [body for _, _, body in all_sources],
        reference=[g[0] for g in exp.answer_mentions],
        question=inp.question,
    )
    return finish(result, case, profile, checks)
