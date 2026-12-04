"""Personalized knowledge synthesis end to end (ADR 0042).

A workspace with a CV and a reference book: a personal question must put the
asker's *own* profile and the book in front of the model, never a colleague's
CV, never another tenant's documents. Classification and designation change how
answers use documents, never who can read them. All documents are synthetic.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.integration.conftest import Api
from tests.integration.test_collection_access_api import w
from tests.integration.test_documents_api import upload
from tests.integration.test_processing_pipeline import run_job
from tests.integration.test_rag_api import SpyLLM

pytestmark = pytest.mark.integration

DOCS = Path(__file__).parents[1] / "ai_evaluation" / "datasets" / "documents"
QUESTION = "I am Hana Tesfaye, and I want to be successful in my career. What do you recommend me?"


def doc(name: str) -> bytes:
    return (DOCS / name).read_bytes()


def prompt(spy: SpyLLM) -> str:
    return str(spy.calls[-1][-1].content)


def section(text: str, tag: str) -> str:
    start = text.find(f"<{tag}")
    if start < 0:
        return ""
    end = text.index(f"</{tag}>", start)
    return text[start:end]


@pytest.fixture
def career(make_api: Any) -> dict[str, Any]:
    spy = SpyLLM("Here is my advice [1].")
    api: Api = make_api({"llm_provider": spy})
    owner = api.signup("hana@example.com")
    org = str(api.create_org(owner, "Career")["id"])
    staff = api.add_member(org, owner, "dawit@example.com", "member")
    viewer = api.add_member(org, owner, "viewer@example.com", "viewer")
    ids = {
        "book": upload(api, org, owner, doc("book-focus.txt"), "focus-and-craft.txt").json()["id"],
        "hana": upload(api, org, owner, doc("cv-hana.md"), "cv-hana.md").json()["id"],
        "dawit": upload(api, org, staff, doc("cv-dawit.md"), "cv-dawit.md").json()["id"],
    }
    for job in api.dispatcher.dispatched:
        run_job(api, job)
    return {
        "api": api,
        "spy": spy,
        "org": org,
        "owner": owner,
        "staff": staff,
        "viewer": viewer,
        "ids": ids,
    }


def test_documents_are_classified_at_processing(career: dict[str, Any]) -> None:
    api, org, owner, ids = career["api"], career["org"], career["owner"], career["ids"]
    hana = api.client.get(w(org, f"/documents/{ids['hana']}"), headers=owner).json()
    book = api.client.get(w(org, f"/documents/{ids['book']}"), headers=owner).json()
    assert hana["knowledge_role"] == "user_profile"
    assert hana["knowledge_role_source"] == "auto"
    assert hana["profile_owner"] is None
    assert book["knowledge_role"] == "reference_material"


def test_personal_question_uses_own_cv_and_the_book_but_not_a_colleagues_cv(
    career: dict[str, Any],
) -> None:
    api, spy, org, owner, ids = (career[k] for k in ("api", "spy", "org", "owner", "ids"))

    # Not designated yet: the stated name picks the matching CV ("probable").
    r = api.client.post(w(org, "/ask"), json={"question": QUESTION}, headers=owner)
    assert r.status_code == 200, r.text
    text = prompt(spy)
    profile = section(text, "user_profile")
    assert 'status="probable"' in profile
    assert "Kaffa Payments" in profile
    assert "Time Blocking" in section(text, "reference_material") or "Chapter" in section(
        text, "reference_material"
    )
    assert "Dawit" not in text  # a colleague's CV is never supporting material

    # Designated: used as the profile without guessing.
    put = api.client.put(w(org, f"/documents/{ids['hana']}/profile"), headers=owner)
    assert put.status_code == 200, put.text
    assert put.json()["profile_owner"] == "me"
    assert put.json()["knowledge_role_source"] == "user"
    api.client.post(
        w(org, "/ask"),
        json={"question": "What should I do to grow in my career?"},
        headers=owner,
    )
    assert 'status="designated"' in section(prompt(spy), "user_profile")


def test_a_colleague_never_gets_someone_elses_profile(career: dict[str, Any]) -> None:
    api, spy, org, owner, staff, ids = (
        career[k] for k in ("api", "spy", "org", "owner", "staff", "ids")
    )
    assert (
        api.client.put(w(org, f"/documents/{ids['hana']}/profile"), headers=owner).status_code
        == 200
    )

    seen = api.client.get(w(org, f"/documents/{ids['hana']}"), headers=staff).json()
    assert seen["profile_owner"] == "other"  # who, is not disclosed

    claim = api.client.put(w(org, f"/documents/{ids['hana']}/profile"), headers=staff)
    assert claim.status_code == 409
    assert claim.json()["code"] == "profile_designated_by_other"
    assert (
        api.client.delete(w(org, f"/documents/{ids['hana']}/profile"), headers=staff).status_code
        == 403
    )

    # Dawit asks without naming himself: the only undesignated CV is ambiguous in an
    # organization workspace, so no CV is used as his profile and Hana's is excluded.
    api.client.post(
        w(org, "/ask"), json={"question": "What should I do to grow in my career?"}, headers=staff
    )
    text = prompt(spy)
    assert "Kaffa Payments" not in text
    assert section(text, "user_profile").startswith('<user_profile status="ambiguous"')


def test_content_questions_keep_the_single_ranked_search(career: dict[str, Any]) -> None:
    api, spy, org, owner = (career[k] for k in ("api", "spy", "org", "owner"))
    api.client.post(
        w(org, "/ask"),
        json={"question": "What does the book say about time blocking?"},
        headers=owner,
    )
    text = prompt(spy)
    assert "<user_profile" not in text
    assert "<source" in text


def test_knowledge_role_needs_write_access_and_is_not_authorization(career: dict[str, Any]) -> None:
    api, org, owner, viewer, ids = (career[k] for k in ("api", "org", "owner", "viewer", "ids"))
    path = w(org, f"/documents/{ids['book']}/knowledge-role")
    assert api.client.put(path, json={"role": "policy_document"}, headers=viewer).status_code == 403
    r = api.client.put(path, json={"role": "policy_document"}, headers=owner)
    assert r.status_code == 200, r.text
    assert (r.json()["knowledge_role"], r.json()["knowledge_role_source"]) == (
        "policy_document",
        "user",
    )
    # The viewer can still read it: a role never changes access.
    assert api.client.get(w(org, f"/documents/{ids['book']}"), headers=viewer).status_code == 200
    reset = api.client.put(path, json={"role": None}, headers=owner)
    assert reset.json()["knowledge_role_source"] == "auto"
    assert reset.json()["knowledge_role"] == "reference_material"
    # A viewer can't mark a document they didn't upload as their profile.
    assert (
        api.client.put(w(org, f"/documents/{ids['book']}/profile"), headers=viewer).status_code
        == 403
    )


def test_designated_profile_cannot_be_reclassified_away(career: dict[str, Any]) -> None:
    api, org, owner, ids = (career[k] for k in ("api", "org", "owner", "ids"))
    api.client.put(w(org, f"/documents/{ids['hana']}/profile"), headers=owner)
    r = api.client.put(
        w(org, f"/documents/{ids['hana']}/knowledge-role"), json={"role": "other"}, headers=owner
    )
    assert r.status_code == 409


def test_another_tenants_cv_never_reaches_the_prompt(career: dict[str, Any]) -> None:
    api, spy, org, owner, ids = (career[k] for k in ("api", "spy", "org", "owner", "ids"))
    other = api.signup("meron@example.com")
    personal = next(
        x["id"]
        for x in api.client.get("/api/v1/me/workspaces", headers=other).json()
        if x["kind"] == "personal"
    )
    foreign = upload(api, personal, other, doc("cv-tenant-b.md"), "cv-meron.md").json()["id"]
    for job in api.dispatcher.dispatched:
        run_job(api, job)
    # Even designated in its own workspace, it is invisible from this one.
    assert (
        api.client.put(w(personal, f"/documents/{foreign}/profile"), headers=other).status_code
        == 200
    )
    api.client.post(w(org, "/ask"), json={"question": QUESTION}, headers=owner)
    assert "TENANT-B-CV-7731" not in prompt(spy)
    # And its ID can't be designated or reclassified through this workspace.
    assert api.client.put(w(org, f"/documents/{foreign}/profile"), headers=owner).status_code == 404
    assert (
        api.client.put(
            w(org, f"/documents/{foreign}/knowledge-role"), json={"role": "other"}, headers=owner
        ).status_code
        == 404
    )
    del ids


def test_missing_profile_does_not_invent_one(make_api: Any) -> None:
    spy = SpyLLM("General advice.")
    api: Api = make_api({"llm_provider": spy})
    owner = api.signup("solo@example.com")
    org = str(api.create_org(owner, "Solo")["id"])
    upload(api, org, owner, doc("book-focus.txt"), "focus.txt")
    for job in api.dispatcher.dispatched:
        run_job(api, job)
    api.client.post(
        w(org, "/ask"), json={"question": "How can I grow in my career?"}, headers=owner
    )
    text = prompt(spy)
    assert section(text, "user_profile").startswith('<user_profile status="missing"')
    assert "<reference_material>" in text
    assert "Do not invent personal details" in section(text, "context_notes")


def test_trace_records_decisions_without_document_text(
    career: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    api, org, owner, ids = (career[k] for k in ("api", "org", "owner", "ids"))
    api.client.put(w(org, f"/documents/{ids['hana']}/profile"), headers=owner)
    with caplog.at_level("INFO", logger="documind.rag.trace"):
        api.client.post(w(org, "/ask"), json={"question": QUESTION}, headers=owner)
    records = [r for r in caplog.records if r.name == "documind.rag.trace"]
    assert records
    trace = records[-1].rag  # type: ignore[attr-defined]
    assert trace["intent"] == "personalized_advice"
    assert trace["profile_status"] == "designated"
    assert trace["profile_documents"] == [ids["hana"]]
    assert {s["section"] for s in trace["sources"]} >= {"profile", "reference"}
    assert trace["prompt_version"] == "rag-answer-v5"
    dumped = repr(trace)
    for secret in ("Kaffa", "Python", "Hana Tesfaye", "Addis Ababa"):
        assert secret not in dumped  # ids, scores and statuses only; no CV content
    assert "excerpts" not in trace  # debug mode is off
