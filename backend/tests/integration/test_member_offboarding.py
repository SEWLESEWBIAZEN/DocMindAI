"""Ending a membership revokes what it granted (audit finding P-8).

Removal, leaving and SCIM deprovisioning each revoke the person's API keys in
that workspace, stop the Drive connections they set up (destroying the stored
Google token) and remove their Slack links. Re-adding the person brings none
of it back. Other people's keys and connections are untouched.

Drive and Slack rows are seeded directly, so no Google or Slack app is needed.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from documind.infrastructure.sso.oidc import OidcClient
from tests.integration.conftest import Api
from tests.integration.test_api_keys_and_mcp import bearer, new_key, w
from tests.integration.test_processing_pipeline import sql
from tests.integration.test_sso_api import FakeIdp, approve, org_with_sso
from tests.integration.test_usage_and_quotas import assign

pytestmark = pytest.mark.integration


def user_id(api: Api, org: str, owner: dict[str, str], email: str) -> uuid.UUID:
    members = api.client.get(w(org, "/members"), headers=owner).json()
    return uuid.UUID(next(m["user_id"] for m in members if m["email"] == email))


def seed_integrations(api: Api, org: str, user: uuid.UUID, tag: str) -> dict[str, Any]:
    """A Drive connection with a stored token, and a Slack link, owned by ``user``."""
    ws = uuid.UUID(org)
    cred, conn = uuid.uuid4(), uuid.uuid4()
    sql(
        api,
        "INSERT INTO credentials (id, workspace_id, kind, ciphertext, wrapped_dek, kek_id, "
        "status, created_by_user_id) VALUES (:id, :ws, 'connector_token', 'c', 'd', 'k1', "
        "'active', :u)",
        id=cred,
        ws=ws,
        u=user,
    )
    sql(
        api,
        "INSERT INTO connector_connections (id, workspace_id, provider, status, credential_id, "
        "created_by_user_id) VALUES (:id, :ws, 'google_drive', 'active', :cred, :u)",
        id=conn,
        ws=ws,
        cred=cred,
        u=user,
    )
    install = sql(api, "SELECT id FROM slack_installations WHERE workspace_id = :ws", ws=ws) or [
        None
    ]
    installation = install[0].id if install[0] is not None else uuid.uuid4()
    if install[0] is None:
        sql(
            api,
            "INSERT INTO slack_installations (id, workspace_id, team_id, status) "
            "VALUES (:id, :ws, :team, 'active')",
            id=installation,
            ws=ws,
            team=f"T{uuid.uuid4().hex[:10]}",
        )
    sql(
        api,
        "INSERT INTO slack_user_links (installation_id, slack_user_id, user_id) "
        "VALUES (:i, :s, :u)",
        i=installation,
        s=f"U{tag}",
        u=user,
    )
    return {"credential": cred, "connection": conn, "slack_user": f"U{tag}"}


def assert_released(api: Api, seeded: dict[str, Any], key: str, org: str) -> None:
    conn = sql(
        api,
        "SELECT status, last_error FROM connector_connections WHERE id = :id",
        id=seeded["connection"],
    )[0]
    assert (conn.status, conn.last_error) == ("error", "owner_left")
    cred = sql(
        api,
        "SELECT status, ciphertext FROM credentials WHERE id = :id",
        id=seeded["credential"],
    )[0]
    assert (cred.status, cred.ciphertext) == ("revoked", "")
    assert not sql(
        api, "SELECT 1 FROM slack_user_links WHERE slack_user_id = :s", s=seeded["slack_user"]
    )
    assert api.client.get(w(org, "/documents"), headers=bearer(key)).status_code == 401


def assert_untouched(api: Api, seeded: dict[str, Any], key: str, org: str) -> None:
    conn = sql(
        api, "SELECT status FROM connector_connections WHERE id = :id", id=seeded["connection"]
    )[0]
    assert conn.status == "active"
    cred = sql(api, "SELECT status FROM credentials WHERE id = :id", id=seeded["credential"])[0]
    assert cred.status == "active"
    assert sql(
        api, "SELECT 1 FROM slack_user_links WHERE slack_user_id = :s", s=seeded["slack_user"]
    )
    assert api.client.get(w(org, "/documents"), headers=bearer(key)).status_code == 200


def pro_org_with_admin(api: Api) -> tuple[str, dict[str, str], dict[str, str], dict[str, str]]:
    owner = api.signup("owner@example.com")
    org = str(api.create_org(owner, "Acme")["id"])
    assign(api, org, "pro")
    owner_secret, _ = api.enable_mfa(owner)
    admin = api.add_member(org, owner, "ada@example.com", "admin")
    admin_secret, _ = api.enable_mfa(admin)
    return (
        org,
        owner,
        api.step_up(owner, owner_secret),
        api.step_up(admin, admin_secret),
    )


def test_removing_a_member_revokes_what_they_granted(api: Api) -> None:
    org, owner, owner_elevated, admin_elevated = pro_org_with_admin(api)
    ada = user_id(api, org, owner, "ada@example.com")
    owner_id = user_id(api, org, owner, "owner@example.com")
    ada_key = new_key(api, org, admin_elevated, "documents:read")
    owner_key = new_key(api, org, owner_elevated, "documents:read")
    ada_stuff = seed_integrations(api, org, ada, "ADA")
    owner_stuff = seed_integrations(api, org, owner_id, "OWNER")
    assert api.client.get(w(org, "/documents"), headers=bearer(ada_key)).status_code == 200

    member = api.member_id(org, owner, "ada@example.com")
    assert api.client.delete(w(org, f"/members/{member}"), headers=owner).status_code == 204

    assert_released(api, ada_stuff, ada_key, org)
    assert_untouched(api, owner_stuff, owner_key, org)
    revoked = sql(
        api,
        "SELECT revoked_at FROM api_keys WHERE workspace_id = :ws AND created_by_user_id = :u",
        ws=uuid.UUID(org),
        u=ada,
    )
    assert revoked
    assert all(r.revoked_at is not None for r in revoked)
    audit = sql(
        api,
        "SELECT action, actor_user_id, details FROM audit_logs WHERE workspace_id = :ws "
        "AND action IN ('api_key.revoked', 'connector.owner_left', 'slack.user_unlinked')",
        ws=uuid.UUID(org),
    )
    assert {a.action for a in audit} == {
        "api_key.revoked",
        "connector.owner_left",
        "slack.user_unlinked",
    }
    assert all(a.actor_user_id == owner_id for a in audit)
    assert all(a.details["reason"] == "member_removed" for a in audit)

    # Re-adding the person brings none of it back.
    invited = api.client.post(
        w(org, "/invitations"), json={"email": "ada@example.com", "role": "admin"}, headers=owner
    )
    assert invited.status_code == 201, invited.text
    token = api.mail.last_token("ada@example.com", "/invitations/accept")
    accepted = api.client.post(
        "/api/v1/invitations/accept", json={"token": token}, headers=admin_elevated
    )
    assert accepted.status_code == 200, accepted.text
    assert api.client.get(w(org, "/documents"), headers=bearer(ada_key)).status_code == 401
    assert_released(api, ada_stuff, ada_key, org)
    assert_untouched(api, owner_stuff, owner_key, org)


def test_leaving_revokes_what_you_granted(api: Api) -> None:
    org, owner, _, admin_elevated = pro_org_with_admin(api)
    ada = user_id(api, org, owner, "ada@example.com")
    ada_key = new_key(api, org, admin_elevated, "documents:read")
    ada_stuff = seed_integrations(api, org, ada, "ADA")

    assert api.client.post(w(org, "/leave"), headers=admin_elevated).status_code == 204

    assert_released(api, ada_stuff, ada_key, org)
    reasons = {
        r.details["reason"]
        for r in sql(
            api,
            "SELECT details FROM audit_logs "
            "WHERE action = 'api_key.revoked' AND workspace_id = :ws",
            ws=uuid.UUID(org),
        )
    }
    assert reasons == {"member_left"}


def test_scim_deprovisioning_revokes_what_they_granted(make_api: Any) -> None:
    idp = FakeIdp()
    oidc = OidcClient(
        allowed_private_hosts=frozenset({"localhost"}),
        http=httpx.AsyncClient(transport=httpx.MockTransport(idp.handler)),
    )
    api: Api = make_api({"oidc": oidc})
    org, owner, _, secret = org_with_sso(api, idp)
    approve(api, org)
    elevated = api.step_up(owner, secret)
    token = api.client.post(w(org, "/sso/scim-token"), headers=elevated).json()["token"]
    scim = {"Authorization": f"Bearer {token}"}
    created = api.client.post(
        "/api/v1/scim/v2/Users",
        json={"userName": "carol@acme.example.com", "active": True},
        headers=scim,
    )
    assert created.status_code == 201, created.text
    carol = uuid.UUID(created.json()["id"])
    carol_stuff = seed_integrations(api, org, carol, "CAROL")
    key_id = uuid.uuid4()
    sql(
        api,
        "INSERT INTO api_keys (id, workspace_id, created_by_user_id, name, prefix, token_hash, "
        "scopes) VALUES (:id, :ws, :u, 'Carol CI', 'dmk_x', :h, '[\"documents:read\"]')",
        id=key_id,
        ws=uuid.UUID(org),
        u=carol,
        h=uuid.uuid4().hex,
    )

    patched = api.client.patch(
        f"/api/v1/scim/v2/Users/{carol}",
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "replace", "value": {"active": False}}],
        },
        headers=scim,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["active"] is False

    key = sql(api, "SELECT revoked_at FROM api_keys WHERE id = :id", id=key_id)[0]
    assert key.revoked_at is not None
    conn = sql(
        api,
        "SELECT status, last_error FROM connector_connections WHERE id = :id",
        id=carol_stuff["connection"],
    )[0]
    assert (conn.status, conn.last_error) == ("error", "owner_left")
    cred = sql(api, "SELECT status FROM credentials WHERE id = :id", id=carol_stuff["credential"])[
        0
    ]
    assert cred.status == "revoked"
    assert not sql(api, "SELECT 1 FROM slack_user_links WHERE slack_user_id = 'UCAROL'")
    audit = sql(
        api,
        "SELECT actor_user_id, details FROM audit_logs WHERE action = 'api_key.revoked' "
        "AND workspace_id = :ws",
        ws=uuid.UUID(org),
    )
    assert [(a.actor_user_id, a.details["reason"]) for a in audit] == [(None, "scim_deprovisioned")]
