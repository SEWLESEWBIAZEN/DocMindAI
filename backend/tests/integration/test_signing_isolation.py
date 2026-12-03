"""DocuMind Sign: portal isolation and link security (design §13, M1.7).

The workspace API is covered by the tenant sweep (an agreement is part of its victim). These
tests cover the public portal, where access comes from a link token instead of a membership:
tokens at rest, expiry, reuse after finishing, other agreements and workspaces, brute force,
and the cookie that carries the session.
"""

# ruff: noqa: F811
from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.integration.conftest import Api
from tests.integration.test_processing_pipeline import sql
from tests.integration.test_signing_api import (  # noqa: F401 - sapi is a fixture
    CSRF,
    RecordingSigningDispatch,
    base,
    draft,
    open_portal,
    org,
    pump,
    sapi,
    send,
    sign_everything,
    sign_link,
)

pytestmark = pytest.mark.integration


def sent_agreement(
    api: Api, email: str, **kwargs: Any
) -> tuple[str, dict[str, str], dict[str, Any]]:
    w, h = org(api)
    a = draft(api, w, h, [("Pat Partner", email, 1)], **kwargs)
    send(api, w, h, a["id"])
    pump(api)
    return w, h, api.client.get(base(w, f"/{a['id']}"), headers=h).json()


def field_of(detail: dict[str, Any], kind: str = "signature") -> str:
    return str(next(f["id"] for f in detail["fields"] if f["type"] == kind))


def exchange(api: Api, token: str) -> int:
    api.client.cookies.clear()
    return api.client.post("/api/v1/sign/session", json={"token": token}, headers=CSRF).status_code


def test_links_are_stored_as_hashes_and_stop_at_their_expiry(sapi: Api) -> None:
    api = sapi
    _, _, a = sent_agreement(api, "pat@outside.example")
    link = sign_link(api, "pat@outside.example")
    rows = sql(
        api, "SELECT token_hash, kind FROM signing_tokens WHERE agreement_id = :a", a=a["id"]
    )
    assert rows
    stored = {r.token_hash for r in rows}
    assert link not in stored  # never the raw token
    assert link[4:] not in stored
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in stored)  # SHA-256 hex digests

    sql(
        api,
        "UPDATE signing_tokens SET expires_at = now() - interval '1 minute' "
        "WHERE agreement_id = :a AND kind = 'invite'",
        a=a["id"],
    )
    refused = api.client.post("/api/v1/sign/session", json={"token": link}, headers=CSRF)
    assert refused.status_code == 403
    assert refused.json()["code"] == "invalid_or_expired_link"


def test_a_portal_session_ends_at_its_expiry(sapi: Api) -> None:
    api = sapi
    _, _, a = sent_agreement(api, "pat@outside.example")
    open_portal(api, sign_link(api, "pat@outside.example"))
    sql(
        api,
        "UPDATE signing_tokens SET expires_at = now() - interval '1 second' "
        "WHERE agreement_id = :a AND kind = 'session'",
        a=a["id"],
    )
    gone = api.client.get("/api/v1/sign/agreement")
    assert gone.status_code == 403
    assert gone.json()["code"] == "invalid_or_expired_link"


def test_the_session_cookie_is_http_only_strict_and_scoped_to_the_portal(sapi: Api) -> None:
    api = sapi
    sent_agreement(api, "pat@outside.example")
    api.client.cookies.clear()
    started = api.client.post(
        "/api/v1/sign/session", json={"token": sign_link(api, "pat@outside.example")}, headers=CSRF
    )
    assert started.status_code == 200
    cookie = started.headers["set-cookie"]
    assert cookie.startswith("documind_sign=")
    attributes = {part.strip().split("=")[0].lower(): part for part in cookie.split(";")[1:]}
    assert "httponly" in attributes
    assert attributes["samesite"].strip().lower() == "samesite=strict"
    assert attributes["path"].strip() == "Path=/api/v1/sign"
    assert "dms_" not in started.text  # the session token travels only in the cookie
    # Leaving ends the session on the server, not just in the browser.
    session = api.client.cookies.get("documind_sign")
    assert api.client.delete("/api/v1/sign/session", headers=CSRF).status_code == 204
    api.client.cookies.set(
        "documind_sign", session or "", domain="testserver.local", path="/api/v1/sign"
    )
    assert api.client.get("/api/v1/sign/agreement").status_code == 403


def test_a_session_reaches_nothing_outside_its_own_agreement(sapi: Api) -> None:
    api = sapi
    # Same workspace, another agreement; and another workspace altogether.
    w, h, mine = sent_agreement(api, "pat@outside.example", text_field=True)
    other = draft(api, w, h, [("Quinn", "quinn@outside.example", 1)], text_field=True)
    send(api, w, h, other["id"])
    _, _, foreign = sent_agreement(api, "ray@outside.example", text_field=True)
    pump(api)
    other = api.client.get(base(w, f"/{other['id']}"), headers=h).json()

    view = open_portal(api, sign_link(api, "pat@outside.example"))
    assert view["title"] == mine["title"]
    assert {f["id"] for f in view["fields"]} <= {f["id"] for f in mine["fields"]}
    assert api.client.post("/api/v1/sign/consent", headers=CSRF).status_code == 200
    for detail in (other, foreign):
        text = api.client.put(
            f"/api/v1/sign/fields/{field_of(detail, 'text')}", json={"value": "x"}, headers=CSRF
        )
        assert text.status_code == 404, text.text
        signature = api.client.post(
            "/api/v1/sign/signature",
            data={"field_id": field_of(detail), "method": "typed", "text": "Pat"},
            headers=CSRF,
        )
        assert signature.status_code == 404, signature.text
    unknown = api.client.put(
        f"/api/v1/sign/fields/{uuid.uuid4()}", json={"value": "x"}, headers=CSRF
    )
    assert unknown.status_code == 404
    # The other agreement is untouched.
    after = api.client.get(base(w, f"/{other['id']}"), headers=h).json()
    assert all(f["value"] is None and not f["completed"] for f in after["fields"])


def test_after_finishing_a_link_can_view_and_download_but_change_nothing(sapi: Api) -> None:
    api = sapi
    _, _, a = sent_agreement(api, "pat@outside.example", text_field=True)
    link = sign_link(api, "pat@outside.example")
    done = sign_everything(api, open_portal(api, link))
    assert done["recipient_status"] == "signed"
    # Retrying "finish" is harmless; anything else is refused.
    again = api.client.post(
        "/api/v1/sign/complete", headers={**CSRF, "Idempotency-Key": uuid.uuid4().hex}
    )
    assert again.status_code == 200
    assert again.json()["recipient_status"] == "signed"
    text = api.client.put(
        f"/api/v1/sign/fields/{field_of(a, 'text')}", json={"value": "Changed"}, headers=CSRF
    )
    assert text.status_code == 409
    declined = api.client.post("/api/v1/sign/decline", json={"reason": "Too late"}, headers=CSRF)
    assert declined.status_code == 409
    # The link still opens the finished agreement, read-only.
    view = open_portal(api, link)
    assert view["recipient_status"] == "signed"
    assert view["your_turn"] is False


def test_link_exchange_is_rate_limited_per_token_and_per_address(make_api: Any) -> None:
    api: Api = make_api(
        {"signing_dispatch": RecordingSigningDispatch()},
        rate_limit_signing_per_token=3,
        rate_limit_signing_per_ip=6,
    )
    guess = "dms_" + "a" * 43
    assert [exchange(api, guess) for _ in range(4)] == [403, 403, 403, 429]
    # Different guesses from one address run into the per-address limit.
    statuses = [exchange(api, "dms_" + uuid.uuid4().hex * 2) for _ in range(4)]
    assert statuses[-1] == 429
    assert 429 not in statuses[:2]


def test_portal_errors_do_not_reveal_whether_a_link_ever_existed(sapi: Api) -> None:
    api = sapi
    w, h, a = sent_agreement(api, "pat@outside.example")
    link = sign_link(api, "pat@outside.example")
    assert (
        api.client.post(base(w, f"/{a['id']}/void"), json={"reason": "x"}, headers=h).status_code
        == 200
    )
    answers = []
    # Never issued, malformed, tampered, and real but revoked: one answer for all.
    for token in ("dms_" + "z" * 43, "not-a-token", link[:-2] + "xx", link):
        api.client.cookies.clear()
        r = api.client.post("/api/v1/sign/session", json={"token": token}, headers=CSRF)
        answers.append((r.status_code, r.json().get("code")))
    assert len(set(answers)) == 1
    assert answers[0][0] == 403
