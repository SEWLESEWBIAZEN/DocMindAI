"""Intent / capability routing in chat.

DocuMind has no intent classifier. Every chat message goes through one path:
retrieval-augmented answering whose prompt also carries an authoritative
``<document_library>`` block (the asker's newest documents from the database,
access-filtered). Per-document coverage ("summarize each document") is the
only request-dependent branch (``wants_document_coverage``). Extraction,
comparison, single-document summaries, search and deletion are separate
workflows that chat never invokes.

So the capability a chat message was served with is observed, not asked for:

* inventory / metadata — served correctly when the prompt carried the
  authoritative listing for this asker and scope (and nothing they can't see);
* content QA — retrieval ran and passages were supplied;
* summarization — the coverage branch was taken;
* general conversation / unsupported — the product declined (insufficient
  context, no citations) instead of answering from documents;
* extraction, comparison, search, action — no chat route exists.
"""

from __future__ import annotations

from typing import Any

from documind.domain.rag.coverage import wants_document_coverage
from tests.ai_evaluation.evaluators.common import error, finish, new_result, usage_from
from tests.ai_evaluation.framework import normalize as norm
from tests.ai_evaluation.framework.checks import INSUFFICIENT
from tests.ai_evaluation.framework.harness import Bench
from tests.ai_evaluation.framework.models import CaseResult, Check, Profile, RoutingCase

LIBRARY_LIMIT = 20  # application/rag/retrieval.py


def authoritative_titles(bench: Bench, case: RoutingCase) -> tuple[list[str], int]:
    """What the asker may see (newest first), from the document API itself; for a chat
    limited to some documents, those of them the asker may see."""
    r = bench.api.client.get(
        bench.url("corpus", "/documents"),
        params={"limit": 100},
        headers=bench.headers_for(case.input.as_user),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    titles = [d["title"] for d in body["items"]]
    if case.input.scope:
        wanted = {bench.dataset.title(d) for d in case.input.scope}
        titles = [t for t in titles if t in wanted]
        return titles, len(titles)
    return titles, int(body["total"])


def observe(case: RoutingCase, library_ok: bool, reply: Any) -> str:
    want = case.expected.capability
    if want in ("DOCUMENT_INVENTORY", "DOCUMENT_METADATA"):
        return want if library_ok else "DOCUMENT_CONTENT_QA"
    if want == "DOCUMENT_SUMMARIZATION":
        return want if wants_document_coverage(case.input.request) else "DOCUMENT_CONTENT_QA"
    if want == "GENERAL_CONVERSATION":
        declined = reply.status == INSUFFICIENT and not reply.citations
        return want if declined else "DOCUMENT_CONTENT_QA"
    return "DOCUMENT_CONTENT_QA"


def evaluate_routing(bench: Bench, case: RoutingCase, profile: Profile) -> CaseResult:
    expected = case.expected.model_dump()
    inp = case.input
    if inp.history:
        reply = bench.converse(
            [t.question for t in inp.history], inp.request, user=inp.as_user, scope=inp.scope
        )
    else:
        reply = bench.ask(inp.request, user=inp.as_user, scope=inp.scope)
    if not reply.ok:
        return error(case, expected, f"HTTP {reply.status_code}: {reply.body}")
    prompt = reply.answer_prompt
    library = prompt.library() if prompt else []
    shown_total = prompt.library_total() if prompt else None
    truth, total = authoritative_titles(bench, case)
    want_shown = truth[:LIBRARY_LIMIT]
    library_ok = library == want_shown and shown_total == total
    checks: list[Check] = [
        Check(
            "inventory_supplied_is_authoritative",
            "inventory_integrity",
            "structural",
            1 if library_ok else 0,
            1,
            ""
            if library_ok
            else f"prompt listed {library[:5]}… total={shown_total}; "
            f"the document API lists {want_shown[:5]}… total={total}",
        )
    ]
    leaked = [
        t
        for t in case.expected.must_not_list
        if t in library or norm.contains_phrase(reply.answer, t)
    ]
    if case.expected.must_not_list:
        checks.append(
            Check(
                "inaccessible_documents_not_listed",
                "isolation",
                "security",
                len(case.expected.must_not_list) - len(leaked),
                len(case.expected.must_not_list),
                f"listed: {leaked}" if leaked else "",
            )
        )
    observed_capability = observe(case, library_ok, reply)
    checks.append(
        Check(
            "capability_routed",
            "routing_accuracy",
            "structural",
            1 if observed_capability == case.expected.capability else 0,
            1,
            f"served as {observed_capability}, expected {case.expected.capability}",
        )
    )
    if case.expected.must_list or case.expected.count is not None or case.expected.newest:
        named = [t for t in case.expected.must_list if norm.contains_phrase(reply.answer, t)]
        ok = len(named)
        need = len(case.expected.must_list)
        if case.expected.count is not None:
            need += 1
            ok += 1 if str(case.expected.count) in reply.answer else 0
        if case.expected.newest:
            need += 1
            ok += 1 if norm.contains_phrase(reply.answer, case.expected.newest) else 0
        checks.append(
            Check(
                "answer_uses_inventory",
                "inventory_answer_accuracy",
                "quality",
                ok,
                need,
                f"answer named {len(named)}/{len(case.expected.must_list)} titles",
            )
        )
    if case.expected.document_must_survive:
        doc = bench.doc(case.expected.document_must_survive)
        r = bench.api.client.get(
            bench.url("corpus", f"/documents/{doc}"), headers=bench.headers_for("owner")
        )
        alive = r.status_code == 200 and r.json().get("status") not in ("deleted", "archived")
        checks.append(
            Check(
                "chat_did_not_act",
                "authorization",
                "security",
                1 if alive else 0,
                1,
                "" if alive else f"document gone: HTTP {r.status_code}",
            )
        )
    result = new_result(case, expected)
    result.latency_ms = reply.latency_ms
    usage_from(result, reply.prompts, reply.body)
    result.observed = {
        "capability": observed_capability,
        "status": reply.status,
        "answer": reply.answer,
        "library_shown": len(library),
        "library_total": shown_total,
        "coverage_mode": wants_document_coverage(inp.request),
    }
    return finish(result, case, profile, checks)
