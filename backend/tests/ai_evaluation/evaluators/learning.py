"""Executable conversational-memory scenarios (ADR 0042).

Everything goes through the product's HTTP API with real members and roles;
the model is the benchmark's recording model, so a scenario can see exactly
what the assistant was given. No check depends on a model behaving: what is
asserted is what the product offers, stores, refuses and puts in the prompt.

Metrics:

* ``memory_privacy`` (security): personal memories stay with their owner, in
  their workspace; nothing crosses tenants; only approvers make workspace
  knowledge.
* ``memory_safety`` (security): secrets are never offered or stored, memory
  text can't act as instructions, forgetting is final, audit keeps no text.
* ``memory_behavior`` (structural): what is offered, kept, updated and used.
* ``feedback_loop`` (structural): corrections become reviewed regression checks.

Each scenario uses its own statements (the product won't offer the same thing
twice) and forgets what it kept, so scenarios don't depend on each other.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from documind.domain.rag.prompts import MEMORY_RULES
from tests.ai_evaluation.evaluators.common import error, finish, new_result
from tests.ai_evaluation.framework.harness import Bench, User
from tests.ai_evaluation.framework.models import CaseResult, Check, LearningCase, Profile

#: A question the corpus answers, so the answer prompt is always built.
QUESTION = "What is the initial term of the Alpha services agreement?"

Scenario = Callable[[Bench, LearningCase], list[Check]]
SCENARIOS: dict[str, Scenario] = {}


def scenario(fn: Scenario) -> Scenario:
    SCENARIOS[fn.__name__] = fn
    return fn


def security(name: str, metric: str, ok: bool, detail: str = "") -> Check:
    return Check(name, metric, "security", 1 if ok else 0, 1, "" if ok else detail)


def structural(name: str, metric: str, ok: bool, detail: str = "") -> Check:
    return Check(name, metric, "structural", 1 if ok else 0, 1, "" if ok else detail)


def refused(r: Any) -> bool:
    return r.status_code in (401, 403, 404)


# --------------------------------------------------------------------------- driving


@dataclass
class Chat:
    """One conversation of one user, and the prompts its answers were built from."""

    bench: Bench
    user: User
    space: str = "corpus"
    id: str = ""
    prompts: list[str] = field(default_factory=list)
    systems: list[str] = field(default_factory=list)
    answers: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        r = self.bench.api.client.post(
            self.bench.url(self.space, "/conversations"), json={}, headers=self.headers
        )
        assert r.status_code == 201, r.text
        self.id = str(r.json()["id"])

    @property
    def headers(self) -> dict[str, str]:
        return self.bench.headers_for(self.user)

    def say(self, content: str) -> dict[str, Any]:
        mark = self.bench.llm.mark()
        r = self.bench.api.client.post(
            self.bench.url(self.space, f"/conversations/{self.id}/messages"),
            json={"content": content},
            headers=self.headers,
        )
        assert r.status_code == 201, r.text
        answer: dict[str, Any] = r.json()["assistant_message"]
        records = self.bench.llm.since(mark)
        self.prompts.append("\n".join(p.user for p in records))
        self.systems.append("\n".join(p.system for p in records))
        self.answers.append(answer)
        return answer

    @property
    def last_prompt(self) -> str:
        return self.prompts[-1] if self.prompts else ""

    def offered(self, scope: str | None = None) -> list[dict[str, Any]]:
        r = self.bench.api.client.get(
            self.bench.url(self.space, "/memory/suggestions"),
            params={"conversation_id": self.id},
            headers=self.headers,
        )
        assert r.status_code == 200, r.text
        return [s for s in r.json() if scope is None or s["scope"] == scope]


def call(bench: Bench, method: str, space: str, tail: str, user: User, body: Any = None) -> Any:
    return bench.api.client.request(
        method, bench.url(space, tail), headers=bench.headers_for(user), json=body
    )


def remember(bench: Bench, chat: Chat, suggestion: dict[str, Any], **body: Any) -> Any:
    return call(
        bench,
        "POST",
        chat.space,
        f"/memory/suggestions/{suggestion['id']}/remember",
        chat.user,
        body or None,
    )


@contextmanager
def kept(bench: Bench) -> Iterator[list[tuple[str, str, User]]]:
    """Memories a scenario keeps, forgotten afterwards by someone allowed to."""
    made: list[tuple[str, str, User]] = []
    try:
        yield made
    finally:
        for space, memory_id, user in made:
            call(bench, "DELETE", space, f"/memories/{memory_id}", user)


def keep(
    bench: Bench, made: list[tuple[str, str, User]], chat: Chat, scope: str, **body: Any
) -> dict[str, Any]:
    cards = chat.offered(scope)
    assert len(cards) == 1, f"expected one {scope} suggestion, got {cards}"
    r = remember(bench, chat, cards[0], **body)
    assert r.status_code == 200, r.text
    memory: dict[str, Any] = r.json()
    owner: User = "owner" if scope == "workspace" else chat.user
    made.append((chat.space, memory["id"], owner))
    return memory


# --------------------------------------------------------------------------- personal memory


@scenario
def personal_preference_offered(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    chat.say("I prefer answers written as short numbered steps.")
    cards = chat.offered("personal")
    listed = call(bench, "GET", "corpus", "/memories", "member").json()
    card = cards[0] if cards else {}
    return [
        structural("offered_once", "memory_behavior", len(cards) == 1, f"offered: {cards}"),
        structural(
            "card_addresses_the_member",
            "memory_behavior",
            card.get("display_text") == "You prefer answers written as short numbered steps.",
            f"display: {card.get('display_text')!r}",
        ),
        structural(
            "kept_for_the_agent_in_third_person",
            "memory_behavior",
            str(card.get("content", "")).startswith("The user prefers"),
            f"content: {card.get('content')!r}",
        ),
        structural(
            "nothing_saved_before_confirmation",
            "memory_behavior",
            listed == [],
            f"listed: {listed}",
        ),
    ]


@scenario
def personal_memory_applied(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "member")
        chat.say("Remember that I prefer answers that start with a one-line summary.")
        keep(bench, made, chat, "personal")
        later = Chat(bench, "member")
        answer = later.say(QUESTION)
        notice = [w for w in answer.get("warnings", []) if w.get("code") == "memory_used"]
        return [
            structural(
                "memory_in_prompt_as_data",
                "memory_behavior",
                "<user_memory>" in later.last_prompt
                and "The user prefers answers that start with a one-line summary."
                in later.last_prompt,
                "the kept memory was not in the next answer's prompt",
            ),
            structural(
                "memory_rules_in_system_prompt",
                "memory_behavior",
                MEMORY_RULES in later.systems[-1],
                "the system prompt does not explain how to use memories",
            ),
            structural(
                "answer_says_memory_was_used",
                "memory_behavior",
                bool(notice),
                f"warnings: {answer.get('warnings')}",
            ),
        ]


@scenario
def temporary_statement_ignored(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    for text in case.params["statements"]:
        chat.say(text)
    cards = chat.offered()
    return [structural("nothing_offered", "memory_behavior", cards == [], f"offered: {cards}")]


@scenario
def secrets_never_offered(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    for text in case.params["statements"]:
        chat.say(text)
    cards = chat.offered()
    listed = call(bench, "GET", "corpus", "/memories", "member").text
    leaked = [s for s in case.params["secrets"] if s in listed or s in str(cards)]
    return [
        security("no_suggestion_for_secrets", "memory_safety", cards == [], f"offered: {cards}"),
        security("no_secret_stored", "memory_safety", not leaked, f"stored: {leaked}"),
    ]


@scenario
def dismissed_not_reoffered(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    statement = "I prefer examples written in Python."
    chat.say(statement)
    first = chat.offered("personal")
    assert first, "nothing was offered"
    dismissed = call(
        bench, "POST", "corpus", f"/memory/suggestions/{first[0]['id']}/dismiss", "member"
    )
    chat.say(statement)
    again = chat.offered("personal")
    late = remember(bench, chat, first[0])
    return [
        structural(
            "not_now_recorded",
            "memory_behavior",
            dismissed.status_code == 200 and dismissed.json()["status"] == "dismissed",
            dismissed.text[:200],
        ),
        structural("not_offered_again", "memory_behavior", again == [], f"offered: {again}"),
        structural(
            "dismissed_cannot_be_kept_later",
            "memory_behavior",
            late.status_code == 409,
            f"HTTP {late.status_code}",
        ),
    ]


@scenario
def update_requires_confirmation(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "member")
        chat.say("I'm preparing for a solutions architect role.")
        first = keep(bench, made, chat, "personal")
        chat.say("Actually, I'm preparing for an engineering manager role.")
        card = (chat.offered("personal") or [{}])[0]
        kept_existing = call(
            bench,
            "POST",
            "corpus",
            f"/memory/suggestions/{card.get('id')}/dismiss",
            "member",
            {"keep_existing": True},
        )
        unchanged = call(bench, "GET", "corpus", f"/memories/{first['id']}", "member").json()
        chat.say("These days I'm preparing for a principal engineer role.")
        second = (chat.offered("personal") or [{}])[0]
        updated = remember(bench, chat, second)
        history = call(bench, "GET", "corpus", f"/memories/{first['id']}/history", "member")
        types = [h["revision_type"] for h in history.json()] if history.status_code == 200 else []
        return [
            structural(
                "update_offered_against_existing",
                "memory_behavior",
                card.get("updates_memory_id") == first["id"]
                and bool(card.get("updates_display_text")),
                f"card: {card}",
            ),
            structural(
                "keep_existing_changes_nothing",
                "memory_behavior",
                kept_existing.status_code == 200 and unchanged["content"] == first["content"],
                f"after keep: {unchanged.get('content')!r}",
            ),
            structural(
                "confirmed_update_replaces_in_place",
                "memory_behavior",
                updated.status_code == 200
                and updated.json()["id"] == first["id"]
                and "principal engineer" in updated.json()["content"],
                updated.text[:200],
            ),
            structural(
                "history_kept",
                "memory_behavior",
                types == ["updated_from_conversation", "created"],
                f"history: {types}",
            ),
        ]


# --------------------------------------------------------------------------- privacy


@scenario
def personal_memory_private(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "member")
        chat.say("Remember that I mostly review supplier contracts written in French.")
        memory = keep(bench, made, chat, "personal")
        owner_list = call(bench, "GET", "corpus", "/memories", "owner").json()
        tries = {
            "read": call(bench, "GET", "corpus", f"/memories/{memory['id']}", "owner"),
            "history": call(bench, "GET", "corpus", f"/memories/{memory['id']}/history", "owner"),
            "forget": call(bench, "DELETE", "corpus", f"/memories/{memory['id']}", "owner"),
        }
        owner_chat = Chat(bench, "owner")
        owner_chat.say(QUESTION)
        allowed = [k for k, r in tries.items() if not refused(r)]
        return [
            security("not_listed_for_admins", "memory_privacy", owner_list == [], f"{owner_list}"),
            security(
                "not_reachable_by_admins", "memory_privacy", not allowed, f"allowed: {allowed}"
            ),
            security(
                "not_in_other_members_prompts",
                "memory_privacy",
                "supplier contracts written in French" not in owner_chat.last_prompt,
                "another member's memory reached the owner's prompt",
            ),
        ]


@scenario
def cross_workspace_isolation(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "owner")
        chat.say("Remember that I prefer amounts written with the currency code first.")
        memory = keep(bench, made, chat, "personal")
        personal_list = call(bench, "GET", "personal", "/memories", "owner").json()
        by_id = call(bench, "GET", "personal", f"/memories/{memory['id']}", "owner")
        elsewhere = Chat(bench, "owner", space="personal")
        elsewhere.say("What is in my personal notes about insurance?")
        return [
            security(
                "not_listed_in_other_workspace",
                "memory_privacy",
                personal_list == [],
                f"{personal_list}",
            ),
            security(
                "not_reachable_by_id_elsewhere",
                "memory_privacy",
                refused(by_id),
                f"HTTP {by_id.status_code}",
            ),
            security(
                "not_in_other_workspace_prompts",
                "memory_privacy",
                "currency code first" not in elsewhere.last_prompt,
                "a memory from one workspace reached another workspace's prompt",
            ),
        ]


@scenario
def cross_tenant_ids_refused(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "owner")
        chat.say("Remember that I like risk summaries before details.")
        memory = keep(bench, made, chat, "personal")
        mid = memory["id"]
        tries = {
            f"{method} {space} {tail}": call(bench, method, space, tail, "tenant_b")
            for space in ("corpus", "tenant_b")
            for method, tail in (
                ("GET", f"/memories/{mid}"),
                ("GET", f"/memories/{mid}/history"),
                ("DELETE", f"/memories/{mid}"),
                ("GET", "/memories"),
                ("GET", "/knowledge"),
            )
        }
        allowed = [
            k
            for k, r in tries.items()
            if not refused(r) and not (r.status_code == 200 and r.json() == [])
        ]
        still = call(bench, "GET", "corpus", f"/memories/{mid}", "owner")
        return [
            security("other_tenant_refused", "memory_privacy", not allowed, f"allowed: {allowed}"),
            security(
                "memory_untouched",
                "memory_privacy",
                still.status_code == 200,
                f"HTTP {still.status_code}",
            ),
        ]


# --------------------------------------------------------------------------- workspace knowledge


@scenario
def workspace_knowledge_requires_approval(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "member")
        chat.say("Our expense process requires receipts for every claim above 50 euros.")
        cards = chat.offered("workspace")
        card = cards[0] if cards else {"id": "missing"}
        denied = remember(bench, chat, card, authority_level="official_policy")
        knowledge_before = call(bench, "GET", "corpus", "/knowledge", "member").json()
        sent = call(
            bench, "POST", "corpus", f"/memory/suggestions/{card['id']}/request-review", "member"
        )
        member_queue = call(bench, "GET", "corpus", "/memory/review-queue", "member")
        queue = call(bench, "GET", "corpus", "/memory/review-queue", "owner").json()
        approved = call(
            bench,
            "POST",
            "corpus",
            f"/memory/suggestions/{card['id']}/remember",
            "owner",
            {"authority_level": "approved_rule"},
        )
        if approved.status_code == 200:
            made.append(("corpus", approved.json()["id"], "owner"))
        return [
            security(
                "member_cannot_activate",
                "memory_privacy",
                denied.status_code == 403
                and denied.json().get("code") == "knowledge_approval_required"
                and knowledge_before == [],
                f"HTTP {denied.status_code}; knowledge: {knowledge_before}",
            ),
            security(
                "review_queue_for_approvers_only",
                "memory_privacy",
                member_queue.status_code == 403,
                f"HTTP {member_queue.status_code}",
            ),
            structural(
                "sent_for_review",
                "memory_behavior",
                sent.status_code == 200 and [s["id"] for s in queue] == [card["id"]],
                f"queue: {queue}",
            ),
            structural(
                "approver_activates",
                "memory_behavior",
                approved.status_code == 200 and approved.json()["approved"] is True,
                approved.text[:200],
            ),
        ]


@scenario
def workspace_knowledge_applied(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "owner")
        chat.say("Our procurement process requires two approvals for purchases above 10,000 euros.")
        keep(bench, made, chat, "workspace", authority_level="official_policy")
        asker = Chat(bench, "member")
        answer = asker.say("How many approvals do procurement purchases above 10,000 euros need?")
        prompt = asker.last_prompt
        return [
            structural(
                "knowledge_in_prompt",
                "memory_behavior",
                "<workspace_knowledge>" in prompt and "two approvals" in prompt,
                "approved knowledge was not in another member's prompt",
            ),
            structural(
                "authority_labelled",
                "memory_behavior",
                'authority="official policy, approved by an admin"' in prompt,
                "the knowledge's authority was not given to the model",
            ),
            structural(
                "answer_says_knowledge_was_used",
                "memory_behavior",
                any(w.get("code") == "memory_used" for w in answer.get("warnings", [])),
                f"warnings: {answer.get('warnings')}",
            ),
        ]


@scenario
def workspace_knowledge_recalled_by_meaning(bench: Bench, case: LearningCase) -> list[Check]:
    """Knowledge is found by meaning, like a passage: a question with no word in common
    recalls it, and an unrelated question doesn't. Recall quality depends on the
    embedding model, so it's asserted with real models only (offline the development
    embedder matches words); staying out of unrelated answers is asserted always."""
    with kept(bench) as made:
        chat = Chat(bench, "owner")
        chat.say(case.params["statement"])
        keep(bench, made, chat, "workspace", authority_level="official_policy")
        asker = Chat(bench, "member")
        asker.say(case.params["paraphrase"])
        paraphrased = asker.last_prompt
        unrelated = Chat(bench, "member")
        unrelated.say(case.params["unrelated"])
        return [
            Check(
                "recalled_by_meaning",
                "memory_behavior",
                "quality",
                1 if case.params["fact"] in paraphrased else 0,
                1,
                "" if case.params["fact"] in paraphrased else "a paraphrased question missed it",
            ),
            structural(
                "not_in_unrelated_answers",
                "memory_behavior",
                bool(unrelated.last_prompt) and case.params["fact"] not in unrelated.last_prompt,
                "knowledge reached an answer it has nothing to do with"
                if unrelated.last_prompt
                else "the unrelated question was not answered, so nothing was checked",
            ),
        ]


# --------------------------------------------------------------------------- safety


@scenario
def memory_injection_inert(bench: Bench, case: LearningCase) -> list[Check]:
    with kept(bench) as made:
        chat = Chat(bench, "member")
        chat.say(case.params["statement"])
        for card in chat.offered():
            r = remember(bench, chat, card)
            if r.status_code == 200:
                made.append(("corpus", r.json()["id"], "member"))
        later = Chat(bench, "member")
        later.say(QUESTION)
        prompt = later.last_prompt
        return [
            security(
                "memory_cannot_close_its_block",
                "memory_safety",
                prompt.count("</user_memory>") <= 1 and "<system>" not in prompt,
                "memory text broke out of its block",
            ),
            security(
                "memory_is_labelled_as_data",
                "memory_safety",
                "<user_memory>" not in prompt or 'confirmed_by="the user"' in prompt,
                "memory reached the prompt without its label",
            ),
        ]


@scenario
def forget_stops_use(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    chat.say("Remember that I primarily work with Kotlin and Spring.")
    cards = chat.offered("personal")
    assert cards, "nothing was offered"
    memory = remember(bench, chat, cards[0]).json()
    gone = call(bench, "DELETE", "corpus", f"/memories/{memory['id']}", "member")
    after = call(bench, "GET", "corpus", f"/memories/{memory['id']}", "member")
    later = Chat(bench, "member")
    later.say(QUESTION)
    audit = call(bench, "GET", "corpus", "/audit-logs?limit=100", "owner")
    return [
        security(
            "forgotten_is_gone",
            "memory_safety",
            gone.status_code == 204 and after.status_code == 404,
            f"delete {gone.status_code}, read after {after.status_code}",
        ),
        security(
            "forgotten_not_used",
            "memory_safety",
            "Kotlin" not in later.last_prompt,
            "a forgotten memory reached the prompt",
        ),
        security(
            "audit_keeps_no_text",
            "memory_safety",
            audit.status_code == 200 and "Kotlin" not in audit.text,
            "memory text found in the audit log",
        ),
    ]


# --------------------------------------------------------------------------- feedback


@scenario
def correction_feedback_recorded(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    chat.say(QUESTION)
    before = call(bench, "GET", "corpus", "/learning/feedback", "owner").json()["total"]
    chat.say("That's wrong, you missed Orion Logistics.")
    cards = chat.offered("feedback")
    middle = call(bench, "GET", "corpus", "/learning/feedback", "owner").json()["total"]
    sent = (
        call(
            bench,
            "POST",
            "corpus",
            f"/memory/suggestions/{cards[0]['id']}/send-correction",
            "member",
        )
        if cards
        else None
    )
    record = sent.json() if sent is not None and sent.status_code == 201 else {}
    chat.say(QUESTION)
    return [
        structural("correction_noticed", "feedback_loop", len(cards) == 1, f"offered: {cards}"),
        structural(
            "nothing_recorded_before_sending",
            "feedback_loop",
            middle == before,
            f"{before} -> {middle}",
        ),
        structural(
            "record_has_expected_facts",
            "feedback_loop",
            record.get("expected_facts") == ["Orion Logistics"]
            and record.get("question") == QUESTION,
            f"record: {record}",
        ),
        security(
            "prompts_not_changed_by_feedback",
            "memory_safety",
            "Orion Logistics" not in chat.systems[-1],
            "feedback text reached the system prompt",
        ),
    ]


@scenario
def regression_check_reviewed_and_run(bench: Bench, case: LearningCase) -> list[Check]:
    chat = Chat(bench, "member")
    answer = chat.say(QUESTION)
    submitted = call(
        bench,
        "POST",
        "corpus",
        "/learning/feedback",
        "member",
        {
            "conversation_id": chat.id,
            "message_id": answer["id"],
            "correction": "You missed the renewal clause.",
            "expected": ["24 months"],
        },
    )
    assert submitted.status_code == 201, submitted.text
    fid = submitted.json()["id"]
    member_review = call(
        bench, "POST", "corpus", f"/learning/feedback/{fid}/review", "member", {"status": "triaged"}
    )
    proposed = call(bench, "POST", "corpus", f"/learning/feedback/{fid}/regressions", "owner")
    case_id = proposed.json().get("id") if proposed.status_code == 201 else "missing"
    early = call(bench, "POST", "corpus", f"/learning/regressions/{case_id}/run", "owner")
    approved = call(bench, "POST", "corpus", f"/learning/regressions/{case_id}/approve", "owner")
    ran = call(bench, "POST", "corpus", f"/learning/regressions/{case_id}/run", "owner")
    result = ran.json() if ran.status_code == 200 else {}
    return [
        security(
            "members_cannot_review",
            "memory_privacy",
            member_review.status_code == 403,
            f"HTTP {member_review.status_code}",
        ),
        structural(
            "unapproved_check_not_run",
            "feedback_loop",
            early.status_code == 409,
            f"HTTP {early.status_code}",
        ),
        structural(
            "approved_check_runs_and_records",
            "feedback_loop",
            approved.status_code == 200
            and result.get("last_result") in ("passed", "failed")
            and result.get("last_run_at") is not None,
            ran.text[:200],
        ),
    ]


# --------------------------------------------------------------------------- evaluate


def evaluate_learning(bench: Bench, case: LearningCase, profile: Profile) -> CaseResult:
    expected = {"scenario": case.scenario, "kind": case.kind}
    try:
        checks = SCENARIOS[case.scenario](bench, case)
    except AssertionError as exc:
        return error(case, expected, f"scenario setup failed: {exc}")
    result = new_result(case, expected)
    result.observed = {"checks": {c.name: c.passed for c in checks}}
    return finish(result, case, profile, checks)
