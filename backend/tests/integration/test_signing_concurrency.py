"""DocuMind Sign under concurrency (design §14, M1.7): two signers finishing at the same moment,
and the same finalization delivered twice. Real PostgreSQL row locks decide the outcome.
"""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
import threading
import uuid
from typing import Any

import pytest

from documind.container import build_container
from documind.worker import runtime
from tests.integration.conftest import Api, RecordingDispatcher
from tests.integration.test_processing_pipeline import sql
from tests.integration.test_signing_api import (  # noqa: F401 - sapi is a fixture
    CSRF,
    base,
    draft,
    org,
    pump,
    sapi,
    send,
    sign_link,
)

pytestmark = pytest.mark.integration


def ready_to_finish(client: Any, token: str) -> None:
    """Open the portal, consent and sign, stopping just before "finish"."""
    assert (
        client.post("/api/v1/sign/session", json={"token": token}, headers=CSRF).status_code == 200
    )
    view = client.get("/api/v1/sign/agreement").json()
    assert client.post("/api/v1/sign/consent", headers=CSRF).status_code == 200
    for f in view["fields"]:
        if f["type"] == "signature":
            data = {"field_id": f["id"], "method": "typed", "text": view["recipient_name"]}
            assert client.post("/api/v1/sign/signature", data=data, headers=CSRF).status_code == 201


def test_two_signers_finishing_together_queue_one_finalization(sapi: Api) -> None:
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
    # One app event loop, two threads: the requests really overlap inside the server.
    sessions = []
    for email in ("ann@outside.example", "ben@outside.example"):
        api.client.cookies.clear()
        ready_to_finish(api.client, sign_link(api, email))
        sessions.append(api.client.cookies.get("documind_sign"))
    api.client.cookies.clear()

    start = threading.Barrier(2)
    results: list[int] = []

    def finish(session: str | None) -> None:
        start.wait()
        r = api.client.post(
            "/api/v1/sign/complete",
            headers={
                **CSRF,
                "Idempotency-Key": uuid.uuid4().hex,
                "Cookie": f"documind_sign={session}",
            },
        )
        results.append(r.status_code)

    threads = [threading.Thread(target=finish, args=(s,)) for s in sessions]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert results == [200, 200]
    detail = api.client.get(base(w, f"/{a['id']}"), headers=h).json()
    assert {r["status"] for r in detail["recipients"]} == {"signed"}
    assert detail["status"] == "finalizing"
    # Exactly one of the two saw "everyone is done" and queued the finalization.
    assert len(api.signing.finalize_calls) == 1  # type: ignore[attr-defined]
    events = api.client.get(base(w, f"/{a['id']}/events"), headers=h).json()
    assert [e["type"] for e in events].count("agreement.all_completed") == 1


def test_a_finalization_delivered_twice_produces_one_signed_copy(sapi: Api) -> None:
    api = sapi
    w, h = org(api)
    a = draft(api, w, h, [("Cy", "cy@outside.example", 1)])
    send(api, w, h, a["id"])
    pump(api)
    api.client.cookies.clear()
    ready_to_finish(api.client, sign_link(api, "cy@outside.example"))
    done = api.client.post("/api/v1/sign/complete", headers={**CSRF, "Idempotency-Key": "once"})
    assert done.status_code == 200
    queued = list(api.signing.finalize_calls)  # type: ignore[attr-defined]
    assert len(queued) == 1
    aid, ws = queued[0]

    async def run_twice() -> list[Any]:
        c = build_container(api.settings)
        c.email_sender = api.mail
        c.job_dispatcher = RecordingDispatcher()
        c.signing_dispatch = api.signing  # type: ignore[attr-defined]
        try:
            return list(
                await asyncio.gather(
                    runtime.signing_finalize(aid, ws, c), runtime.signing_finalize(aid, ws, c)
                )
            )
        finally:
            await c.aclose()

    outcomes = asyncio.run(run_twice())
    assert len(outcomes) == 2
    detail = api.client.get(base(w, f"/{a['id']}"), headers=h).json()
    assert detail["status"] == "completed"
    kinds = [f["kind"] for f in detail["files"]]
    assert kinds.count("final") == 1
    assert kinds.count("certificate") == 1
    copies = sql(
        api,
        "SELECT count(*) AS n FROM documents WHERE workspace_id = :w AND id = :d",
        w=w,
        d=detail["signed_document_id"],
    )
    assert copies[0].n == 1
    # And running it again later changes nothing.
    pump(api)
    assert api.client.get(base(w, f"/{a['id']}"), headers=h).json()["files"] == detail["files"]
