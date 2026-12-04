"""DocuMind Sign end to end through the API, against the real database and storage (M1.5).

Queued work (emails, finalization) is recorded by a stand-in dispatcher and run in-line by
:func:`pump`, the way the worker would run it.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any

import pikepdf
import pytest
from botocore.exceptions import ClientError
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from documind.container import build_container
from documind.infrastructure.storage.client import create_s3_client
from documind.worker import runtime
from tests.integration.conftest import Api, RecordingDispatcher
from tests.integration.test_account_self_service import run_async
from tests.integration.test_documents_api import upload
from tests.integration.test_processing_pipeline import sql
from tests.integration.test_usage_and_quotas import assign

pytestmark = pytest.mark.integration

CSRF = {"X-CSRF-Protection": "1"}


@dataclass
class RecordingSigningDispatch:
    notified: list[uuid.UUID] = field(default_factory=list)
    finalize_calls: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list)

    async def notify(self, workspace_id: uuid.UUID) -> bool:
        self.notified.append(workspace_id)
        return True

    async def finalize(self, agreement_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
        self.finalize_calls.append((agreement_id, workspace_id))
        return True


@pytest.fixture
def sapi(make_api: Any) -> Api:
    dispatch = RecordingSigningDispatch()

    async def no_export(export_id: uuid.UUID) -> bool:
        return True

    api: Api = make_api({"signing_dispatch": dispatch, "export_dispatch": no_export})
    api.signing = dispatch  # type: ignore[attr-defined]
    return api


def pump(api: Api) -> dict[str, Any]:
    """Run what the API queued: emails for each workspace, then finalizations."""
    dispatch: RecordingSigningDispatch = api.signing  # type: ignore[attr-defined]
    notified, dispatch.notified = set(dispatch.notified), []
    finals, dispatch.finalize_calls = list(dispatch.finalize_calls), []
    results: dict[str, Any] = {"emails": 0, "finalized": []}

    async def go() -> None:
        c = build_container(api.settings)
        c.email_sender = api.mail
        c.job_dispatcher = RecordingDispatcher()
        c.signing_dispatch = dispatch
        try:
            for aid, ws in finals:
                results["finalized"].append(await runtime.signing_finalize(aid, ws, c))
            for ws in notified | set(dispatch.notified):
                results["emails"] += await runtime.signing_notify(ws, c)
        finally:
            await c.aclose()

    asyncio.run(go())
    dispatch.notified = []
    return results


def source_pdf(pages: int = 2) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for n in range(pages):
        c.drawString(72, 720, f"Mutual NDA page {n + 1} {uuid.uuid4().hex}")
        c.showPage()
    c.save()
    return buf.getvalue()


def signature_png() -> bytes:
    img = Image.new("RGBA", (400, 120), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.line([(20, 90), (120, 30), (220, 90), (380, 40)], fill=(10, 10, 60, 255), width=6)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def stored(api: Api, key: str) -> bytes:
    client = create_s3_client(api.settings)
    try:
        body: bytes = client.get_object(Bucket=api.settings.s3_bucket, Key=key)["Body"].read()
        return body
    finally:
        client.close()


def _nested(xobject: Any) -> list[Any]:
    """Images inside a form XObject (stamps are merged as forms)."""
    resources = xobject.get("/Resources") or {}
    return list((resources.get("/XObject") or {}).values())


def sign_link(api: Api, email: str) -> str:
    for message in reversed(api.mail.to(email)):
        match = re.search(r"/sign#(dms_[\w\-]+)", message.text)
        if match:
            return match.group(1)
    raise AssertionError(f"No signing link emailed to {email}")


def org(api: Api, plan: str = "pro") -> tuple[str, dict[str, str]]:
    h = api.signup(f"sender-{uuid.uuid4().hex[:6]}@example.com", name="Sam Sender")
    w = str(api.create_org(h, "Acme")["id"])
    assign(api, w, plan)
    return w, h


def base(w: str, tail: str = "") -> str:
    return f"/api/v1/workspaces/{w}/agreements{tail}"


def draft(
    api: Api,
    w: str,
    h: dict[str, str],
    people: list[tuple[str, str, int]],
    *,
    routing: str = "sequential",
    text_field: bool = False,
) -> dict[str, Any]:
    up = upload(api, w, h, source_pdf(), "nda.pdf")
    assert up.status_code == 201, up.text
    created = api.client.post(
        base(w),
        json={"title": "Mutual NDA", "document_id": up.json()["id"], "routing": routing},
        headers=h,
    )
    assert created.status_code == 201, created.text
    a = created.json()
    assert a["status"] == "draft"
    assert len(a["pages"]) == 2
    rec = api.client.put(
        base(w, f"/{a['id']}/recipients"),
        json={
            "lock_version": a["lock_version"],
            "recipients": [{"name": n, "email": e, "order": o} for n, e, o in people],
        },
        headers=h,
    )
    assert rec.status_code == 200, rec.text
    a = rec.json()
    fields: list[dict[str, Any]] = []
    for i, r in enumerate(a["recipients"]):
        y = 500 + i * 120
        fields += [
            {
                "recipient_id": r["id"],
                "type": "signature",
                "page_index": 1,
                "x": 72,
                "y": y,
                "width": 200,
                "height": 50,
            },
            {
                "recipient_id": r["id"],
                "type": "full_name",
                "page_index": 1,
                "x": 300,
                "y": y,
                "width": 200,
                "height": 20,
            },
            {
                "recipient_id": r["id"],
                "type": "date_signed",
                "page_index": 1,
                "x": 300,
                "y": y + 25,
                "width": 120,
                "height": 20,
            },
        ]
        if text_field and i == 0:
            fields.append(
                {
                    "recipient_id": r["id"],
                    "type": "text",
                    "page_index": 0,
                    "x": 72,
                    "y": 200,
                    "width": 250,
                    "height": 20,
                    "label": "Company",
                }
            )
    put = api.client.put(
        base(w, f"/{a['id']}/fields"),
        json={"lock_version": a["lock_version"], "fields": fields},
        headers=h,
    )
    assert put.status_code == 200, put.text
    return dict(put.json())


def send(api: Api, w: str, h: dict[str, str], aid: str) -> dict[str, Any]:
    sent = api.client.post(base(w, f"/{aid}/send"), headers={**h, "Idempotency-Key": "k-" + aid})
    assert sent.status_code == 200, sent.text
    return dict(sent.json())


def open_portal(api: Api, token: str) -> dict[str, Any]:
    api.client.cookies.clear()
    started = api.client.post("/api/v1/sign/session", json={"token": token}, headers=CSRF)
    assert started.status_code == 200, started.text
    view = api.client.get("/api/v1/sign/agreement")
    assert view.status_code == 200, view.text
    return dict(view.json())


def sign_everything(api: Api, view: dict[str, Any], *, typed: bool = False) -> dict[str, Any]:
    assert api.client.post("/api/v1/sign/consent", headers=CSRF).status_code == 200
    for f in view["fields"]:
        if f["type"] == "signature":
            if typed:
                data = {"field_id": f["id"], "method": "typed", "text": view["recipient_name"]}
                r = api.client.post("/api/v1/sign/signature", data=data, headers=CSRF)
            else:
                r = api.client.post(
                    "/api/v1/sign/signature",
                    data={"field_id": f["id"], "method": "drawn"},
                    files={"image": ("sig.png", signature_png(), "image/png")},
                    headers=CSRF,
                )
            assert r.status_code == 201, r.text
        elif f["type"] == "text":
            r = api.client.put(
                f"/api/v1/sign/fields/{f['id']}", json={"value": "Acme Ltd"}, headers=CSRF
            )
            assert r.status_code == 200, r.text
    done = api.client.post(
        "/api/v1/sign/complete", headers={**CSRF, "Idempotency-Key": uuid.uuid4().hex}
    )
    assert done.status_code == 200, done.text
    return dict(done.json())


# --------------------------------------------------------------------------- tests


def test_sequential_agreement_from_draft_to_signed_document(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(
        api,
        w,
        h,
        [("Ada Signer", "ada@outside.example", 1), ("Bo Signer", "bo@outside.example", 2)],
        text_field=True,
    )
    aid = a["id"]
    sent = send(api, w, h, aid)
    assert sent["status"] == "sent"
    # A retried send with the same key returns the same agreement, not an error.
    again = api.client.post(base(w, f"/{aid}/send"), headers={**h, "Idempotency-Key": "k-" + aid})
    assert again.status_code == 200
    assert again.json()["status"] == "sent"

    assert pump(api)["emails"] >= 1
    assert api.mail.to("bo@outside.example") == []  # not their turn yet
    view = open_portal(api, sign_link(api, "ada@outside.example"))
    assert view["your_turn"]
    assert view["consent_required"]
    assert {f["type"] for f in view["fields"]} == {"signature", "full_name", "date_signed", "text"}
    assert [p["name"] for p in view["participants"]] == ["Ada Signer", "Bo Signer"]
    assert "email" not in view["participants"][0]  # other recipients: names only
    assert [p["finished_at"] for p in view["participants"]] == [None, None]
    doc = api.client.get("/api/v1/sign/agreement/document")
    assert doc.status_code == 200
    assert doc.content.startswith(b"%PDF")

    done = sign_everything(api, view)
    assert done["recipient_status"] == "signed"
    assert not done["your_turn"]
    assert api.client.get(base(w, f"/{aid}"), headers=h).json()["status"] == "partially_signed"

    pump(api)
    view = open_portal(api, sign_link(api, "bo@outside.example"))
    assert view["your_turn"]
    # The next signer can check that the one before them has signed, and when.
    ada, bo = view["participants"]
    assert (ada["status"], ada["is_you"]) == ("signed", False)
    assert ada["finished_at"] is not None
    assert (bo["status"], bo["is_you"], bo["finished_at"]) == ("invited", True, None)
    sign_everything(api, view, typed=True)
    assert api.client.get(base(w, f"/{aid}"), headers=h).json()["status"] == "finalizing"

    result = pump(api)
    assert result["finalized"] == ["completed"], result
    detail = api.client.get(base(w, f"/{aid}"), headers=h).json()
    assert detail["status"] == "completed"
    assert {f["kind"] for f in detail["files"]} == {"snapshot", "final", "certificate"}
    assert detail["signed_document_id"]

    # The signed PDF opens and has the same pages; the certificate is a PDF too.
    link = api.client.get(base(w, f"/{aid}/files/final"), headers=h)
    assert link.status_code == 200
    assert link.json()["url"]
    final_key = sql(
        api,
        "SELECT storage_key FROM agreement_files WHERE agreement_id = :a AND kind = 'final'",
        a=uuid.UUID(aid),
    )[0].storage_key
    assert final_key.startswith(f"workspaces/{w}/agreements/{aid}/")
    with pikepdf.open(io.BytesIO(stored(api, final_key))) as final:
        assert len(final.pages) == 2
        images = [
            name
            for name, obj in (final.pages[1].Resources.get("/XObject") or {}).items()
            if obj.get("/Subtype") == "/Image"
            or any(o.get("/Subtype") == "/Image" for o in _nested(obj))
        ]
        assert images, "the signatures are drawn on the signature page"

    check = api.client.post(base(w, f"/{aid}/verify"), headers=h)
    assert check.status_code == 200, check.text
    assert check.json()["ok"], check.text
    events = api.client.get(base(w, f"/{aid}/events"), headers=h).json()
    types = [e["type"] for e in events]
    for expected in (
        "agreement.created",
        "agreement.sent",
        "recipient.signed",
        "agreement.completed",
    ):
        assert expected in types, types
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))

    # C4: the signed document lives in a restricted agreement collection, with the sender.
    rows = sql(
        api,
        "SELECT c.kind, c.restricted FROM document_collection_items i "
        "JOIN document_collections c "
        "ON c.id = i.collection_id WHERE i.document_id = :d",
        d=uuid.UUID(detail["signed_document_id"]),
    )
    assert [(r.kind, r.restricted) for r in rows] == [("agreement", True)]
    doc_key = sql(
        api,
        "SELECT storage_key FROM document_versions WHERE document_id = :d",
        d=uuid.UUID(detail["signed_document_id"]),
    )[0].storage_key
    assert doc_key != final_key  # its own copy (ADR 0041)

    # Everyone hears that it's complete, and recipients can download their copy.
    assert any("complete" in m.subject.lower() for m in api.mail.to("ada@outside.example"))
    open_portal(api, sign_link(api, "ada@outside.example"))
    assert api.client.get("/api/v1/sign/download").status_code == 200


def test_parallel_decline_closes_the_agreement_and_every_link(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(
        api,
        w,
        h,
        [("Ann", "ann@outside.example", 1), ("Ben", "ben@outside.example", 1)],
        routing="parallel",
    )
    send(api, w, h, a["id"])
    pump(api)
    ann, ben = sign_link(api, "ann@outside.example"), sign_link(api, "ben@outside.example")
    open_portal(api, ann)
    ann_cookie = api.client.cookies.get("documind_sign")
    view = open_portal(api, ben)
    assert view["your_turn"]
    declined = api.client.post("/api/v1/sign/decline", json={"reason": "Wrong terms"}, headers=CSRF)
    assert declined.status_code == 200, declined.text
    assert api.client.get(base(w, f"/{a['id']}"), headers=h).json()["status"] == "declined"

    # Ann's session and both links stop working, with a generic error.
    api.client.cookies.clear()
    api.client.cookies.set(
        "documind_sign", ann_cookie or "", domain="testserver.local", path="/api/v1/sign"
    )
    gone = api.client.get("/api/v1/sign/agreement")
    assert gone.status_code == 403
    assert gone.json()["code"] == "invalid_or_expired_link"
    again = api.client.post("/api/v1/sign/session", json={"token": ann}, headers=CSRF)
    assert again.status_code == 403
    pump(api)
    assert any("declined" in m.subject.lower() for m in api.mail.to("ann@outside.example"))


def test_void_revokes_links(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(api, w, h, [("Cy", "cy@outside.example", 1)])
    send(api, w, h, a["id"])
    pump(api)
    link = sign_link(api, "cy@outside.example")
    voided = api.client.post(base(w, f"/{a['id']}/void"), json={"reason": "Superseded"}, headers=h)
    assert voided.status_code == 200
    assert voided.json()["status"] == "voided"
    assert (
        api.client.post("/api/v1/sign/session", json={"token": link}, headers=CSRF).status_code
        == 403
    )


def test_a_recipient_session_reaches_only_its_own_fields(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(
        api,
        w,
        h,
        [("Di", "di@outside.example", 1), ("Ed", "ed@outside.example", 1)],
        routing="parallel",
    )
    send(api, w, h, a["id"])
    pump(api)
    detail = api.client.get(base(w, f"/{a['id']}"), headers=h).json()
    ed = next(r["id"] for r in detail["recipients"] if r["email"] == "ed@outside.example")
    eds_field = next(f["id"] for f in detail["fields"] if f["recipient_id"] == ed)

    view = open_portal(api, sign_link(api, "di@outside.example"))
    assert all(f["id"] != eds_field for f in view["fields"])
    assert api.client.post("/api/v1/sign/consent", headers=CSRF).status_code == 200
    r = api.client.post(
        "/api/v1/sign/signature",
        data={"field_id": eds_field, "method": "typed", "text": "Di"},
        headers=CSRF,
    )
    assert r.status_code == 404, r.text
    # Mutations need the CSRF header; a forged token is a generic error.
    assert api.client.post("/api/v1/sign/consent").status_code == 403
    api.client.cookies.clear()
    bogus = api.client.post("/api/v1/sign/session", json={"token": "dms_" + "x" * 40}, headers=CSRF)
    assert bogus.status_code == 403
    assert api.client.get("/api/v1/sign/agreement").status_code == 403


def test_visibility_plan_gate_and_in_app_signing(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    member_email = f"mo-{uuid.uuid4().hex[:6]}@example.com"
    other_email = f"ola-{uuid.uuid4().hex[:6]}@example.com"
    mo = api.add_member(w, h, member_email, "member")
    ola = api.add_member(w, h, other_email, "member")
    a = draft(api, w, h, [("Mo Member", member_email, 1)])
    send(api, w, h, a["id"])

    # R11: a recipient member sees it; another member doesn't know it exists.
    assert api.client.get(base(w, f"/{a['id']}"), headers=mo).status_code == 200
    assert api.client.get(base(w, f"/{a['id']}"), headers=ola).status_code == 404
    tabs = api.client.get(base(w, "?tab=waiting_for_me"), headers=mo).json()
    assert [x["id"] for x in tabs["items"]] == [a["id"]]
    assert api.client.get(base(w), headers=ola).json()["total"] == 0

    # C3: sign in the app, without the emailed link. The plan requires 2FA, so the
    # member needs a recent 2FA check (design §13).
    api.client.cookies.clear()
    refused = api.client.post(base(w, f"/{a['id']}/signing-session"), headers=mo)
    assert refused.status_code == 403
    assert refused.json()["code"] == "mfa_enrollment_required"
    secret, _ = api.enable_mfa(mo)
    mo = api.step_up(mo, secret)
    started = api.client.post(base(w, f"/{a['id']}/signing-session"), headers=mo)
    assert started.status_code == 200, started.text
    view = api.client.get("/api/v1/sign/agreement").json()
    assert view["your_turn"]
    assert view["recipient_email"] == member_email
    assert api.client.post(base(w, f"/{a['id']}/signing-session"), headers=ola).status_code == 404

    # C2: Sign needs Pro or above.
    free_h = api.signup(f"free-{uuid.uuid4().hex[:6]}@example.com")
    free_w = str(api.create_org(free_h, "Free")["id"])
    assign(api, free_w, "free")
    up = upload(api, free_w, free_h, source_pdf(1), "x.pdf")
    refused = api.client.post(
        base(free_w), json={"title": "X", "document_id": up.json()["id"]}, headers=free_h
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "signing_plan_required"


def test_snapshot_is_a_clean_copy_of_the_source(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(api, w, h, [("Fay", "fay@outside.example", 1)])
    snap = api.client.get(base(w, f"/{a['id']}/snapshot"), headers=h)
    assert snap.status_code == 200
    assert snap.headers["content-type"] == "application/pdf"
    with pikepdf.open(io.BytesIO(snap.content)) as pdf:
        assert len(pdf.pages) == 2
    # Drafts can be deleted; sent agreements can't.
    other = draft(api, w, h, [("Gus", "gus@outside.example", 1)])
    assert api.client.delete(base(w, f"/{other['id']}"), headers=h).status_code == 204
    send(api, w, h, a["id"])
    assert api.client.delete(base(w, f"/{a['id']}"), headers=h).status_code == 409


def test_export_lists_agreements_and_deleting_the_organization_removes_them(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    done = draft(api, w, h, [("Hal", "hal@outside.example", 1)])
    send(api, w, h, done["id"])
    pump(api)
    sign_everything(api, open_portal(api, sign_link(api, "hal@outside.example")))
    assert pump(api)["finalized"] == ["completed"]
    open_one = draft(api, w, h, [("Ivy", "ivy@outside.example", 1)])
    send(api, w, h, open_one["id"])
    pump(api)
    keys = [
        r.storage_key
        for r in sql(
            api,
            "SELECT storage_key FROM agreement_files WHERE workspace_id = :w",
            w=uuid.UUID(w),
        )
    ]
    assert len(keys) >= 5  # 2 snapshots, a signature, the signed PDF, its certificate

    # The data export lists what the person sent.
    requested = api.client.post("/api/v1/me/exports", headers=h)
    assert requested.status_code == 202, requested.text
    export_id = uuid.UUID(requested.json()["id"])
    assert run_async(api, lambda c: runtime.data_export(export_id, c)) == "ready"
    key = sql(api, "SELECT object_key FROM data_exports WHERE id = :i", i=export_id)[0].object_key
    archive = zipfile.ZipFile(io.BytesIO(stored(api, key)))
    listed = json.loads(archive.read("workspaces/Acme/agreements.json"))
    assert sorted((x["your_part"], x["status"]) for x in listed) == [
        ("sender", "completed"),
        ("sender", "sent"),
    ]

    # C1: deleting the organization deletes the agreements and their files, and the
    # person still waiting to sign is told directly.
    elevated = api.elevated(h)
    gone = api.client.request(
        "DELETE", f"/api/v1/workspaces/{w}", json={"confirm_name": "Acme"}, headers=elevated
    )
    assert gone.status_code == 204, gone.text
    for table in ("agreements", "agreement_files", "agreement_events", "signing_tokens"):
        query = f"SELECT count(*) AS n FROM {table} WHERE workspace_id = :w"  # noqa: S608
        count = sql(api, query, w=uuid.UUID(w))
        assert count[0].n == 0, table
    for k in keys:
        with pytest.raises(ClientError):
            stored(api, k)
    cancelled = api.mail.to("ivy@outside.example")[-1]
    assert cancelled.subject == "Cancelled: Mutual NDA"
    assert "closed its DocuMind account" in cancelled.text
    # Hal's agreement was complete: no cancellation for them.
    assert not any(m.subject.startswith("Cancelled") for m in api.mail.to("hal@outside.example"))


def test_the_sweep_expires_overdue_agreements(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(api, w, h, [("Jo", "jo@outside.example", 1)])
    send(api, w, h, a["id"])
    pump(api)
    link = sign_link(api, "jo@outside.example")
    sql(
        api,
        "UPDATE agreements SET expires_at = now() - interval '1 minute' WHERE id = :a",
        a=uuid.UUID(a["id"]),
    )
    totals = run_async(api, runtime.signing_sweep)
    assert totals["expired"] == 1
    detail = api.client.get(base(w, f"/{a['id']}"), headers=h).json()
    assert detail["status"] == "expired"
    assert [r["status"] for r in detail["recipients"]] == ["expired"]
    started = api.client.post("/api/v1/sign/session", json={"token": link}, headers=CSRF)
    assert started.status_code == 403


def test_failed_finalization_can_be_retried(make_api: Any) -> None:
    dispatch = RecordingSigningDispatch()

    async def no_export(export_id: uuid.UUID) -> bool:
        return True

    api: Api = make_api(
        {"signing_dispatch": dispatch, "export_dispatch": no_export},
        signing_finalize_max_attempts=1,
    )
    api.signing = dispatch  # type: ignore[attr-defined]
    w, h = org(api)
    a = draft(api, w, h, [("Kim", "kim@outside.example", 1)])
    send(api, w, h, a["id"])
    pump(api)
    sign_everything(api, open_portal(api, sign_link(api, "kim@outside.example")))

    # The snapshot goes missing: finalization fails and, at the attempt limit, stops.
    key = sql(
        api,
        "SELECT storage_key FROM agreement_files WHERE agreement_id = :a AND kind = 'snapshot'",
        a=uuid.UUID(a["id"]),
    )[0].storage_key
    original = stored(api, key)
    client = create_s3_client(api.settings)
    client.delete_object(Bucket=api.settings.s3_bucket, Key=key)
    assert pump(api)["finalized"] == ["failed"]
    detail = api.client.get(base(w, f"/{a['id']}"), headers=h).json()
    assert detail["status"] == "finalization_failed"
    assert detail["signed_document_id"] is None
    events = [e["type"] for e in api.client.get(base(w, f"/{a['id']}/events"), headers=h).json()]
    assert "finalization.failed" in events

    # Once the file is back, an admin retries and it completes.
    client.put_object(Bucket=api.settings.s3_bucket, Key=key, Body=original)
    client.close()
    retried = api.client.post(base(w, f"/{a['id']}/finalize"), headers=h)
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "finalizing"
    assert pump(api)["finalized"] == ["completed"]
    assert api.client.get(base(w, f"/{a['id']}"), headers=h).json()["status"] == "completed"
