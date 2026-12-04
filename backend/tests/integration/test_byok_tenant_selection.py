"""BYOK credential selection across tenants (platform architecture audit, scenarios 1-10).

Two tenants (an organization workspace and a personal workspace in another
account) each save their own provider key. A fake provider factory stands in
for OpenAI and records only a short SHA-256 fingerprint of the key each call
was made with, never the key itself. Everything else is real: the vault, the
database, the resolver, the API and the worker orchestrator.

Checks:
- each tenant's questions, background processing and usage records use that
  tenant's own credential;
- concurrent resolutions in one process never hand one tenant's key to another;
- one tenant can't read, replace, revalidate or delete another tenant's key;
- replacing a key destroys the previous ciphertext and never echoes either key.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any

import pytest

from documind.application.ai.ports import ValidationResult
from documind.application.ai.resolver import CapabilityAdapter
from documind.application.ports import ChatMessage, EmbeddingBatch, LLMResult, LLMStreamEvent
from documind.container import build_container
from documind.domain.billing.plans import Capability
from documind.infrastructure.embeddings.local_provider import LocalHashingEmbeddingProvider
from documind.infrastructure.llm.local_provider import LocalExtractiveLLM
from tests.integration.conftest import Api
from tests.integration.test_documents_api import upload
from tests.integration.test_processing_pipeline import sql, ws
from tests.integration.test_usage_and_quotas import POLICY, run_metered_job

pytestmark = pytest.mark.integration

KEY_A = "sk-proj-TENANTA-first-abcdefghijklmnop-aaaa"
KEY_A2 = "sk-proj-TENANTA-second-abcdefghijklmnop-a2a2"
KEY_B = "sk-proj-TENANTB-only-abcdefghijklmnop-bbbb"


def fp(secret: str) -> str:
    """What the instrumentation records instead of the key."""
    return hashlib.sha256(secret.encode()).hexdigest()[:12]


class Calls:
    def __init__(self) -> None:
        self.log: list[tuple[str, str]] = []  # (capability, fingerprint)

    def of(self, capability: str) -> list[str]:
        return [f for c, f in self.log if c == capability]


class TaggedEmbeddings(LocalHashingEmbeddingProvider):
    model = "byok-embed"

    def __init__(self, fingerprint: str, calls: Calls) -> None:
        super().__init__(1536)
        self._fp = fingerprint
        self._calls = calls

    async def embed(self, texts: list[str]) -> EmbeddingBatch:
        self._calls.log.append(("embedding", self._fp))
        return await super().embed(texts)


class TaggedLLM:
    """Answers like the local model and reports which key it holds."""

    def __init__(self, fingerprint: str, calls: Calls) -> None:
        self._fp = fingerprint
        self._calls = calls
        self._inner = LocalExtractiveLLM()

    @property
    def model(self) -> str:
        return f"byok-chat-{self._fp}"

    async def generate(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> LLMResult:
        self._calls.log.append(("chat", self._fp))
        result = await self._inner.generate(
            messages, max_output_tokens=max_output_tokens, temperature=temperature
        )
        return LLMResult(result.text, result.usage, self.model)

    async def stream(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> AsyncIterator[LLMStreamEvent]:
        self._calls.log.append(("chat", self._fp))
        async for event in self._inner.stream(
            messages, max_output_tokens=max_output_tokens, temperature=temperature
        ):
            yield event


class TaggingFactory:
    def __init__(self) -> None:
        self.calls = Calls()

    def models(self, provider: str, options: Mapping[str, str]) -> dict[Capability, str]:
        return {Capability.EMBEDDING: "byok-embed", Capability.CHAT: "byok-chat"}

    def embedding_model(self, provider: str, options: Mapping[str, str]) -> str:
        return "byok-embed"

    def build(
        self, provider: str, secret: str, options: Mapping[str, str]
    ) -> dict[Capability, CapabilityAdapter]:
        tag = fp(secret)
        return {
            Capability.EMBEDDING: CapabilityAdapter(
                "openai", TaggedEmbeddings(tag, self.calls), "byok-embed"
            ),
            Capability.CHAT: CapabilityAdapter(
                "openai", TaggedLLM(tag, self.calls), f"byok-chat-{tag}"
            ),
        }

    async def validate(
        self, provider: str, secret: str, options: Mapping[str, str]
    ) -> ValidationResult:
        return ValidationResult(True)


class PlatformSpy(LocalExtractiveLLM):
    calls = 0

    async def generate(self, *args: Any, **kwargs: Any) -> LLMResult:
        PlatformSpy.calls += 1
        return await super().generate(*args, **kwargs)


@pytest.fixture
def factory() -> TaggingFactory:
    return TaggingFactory()


@pytest.fixture
def tapi(make_api: Any, factory: TaggingFactory) -> Api:
    PlatformSpy.calls = 0
    api: Api = make_api({"provider_factory": factory, "llm_provider": PlatformSpy()})
    return api


def overrides(factory: TaggingFactory) -> dict[str, Any]:
    return {"provider_factory": factory, "llm_provider": PlatformSpy()}


def providers(w: str, tail: str = "") -> str:
    return f"/api/v1/workspaces/{w}/ai-providers{tail}"


def ask(api: Api, w: str, h: dict[str, str]) -> Any:
    return api.client.post(
        f"/api/v1/workspaces/{w}/ask", json={"question": "How much notice is needed?"}, headers=h
    )


def tenant_with_key(
    api: Api, factory: TaggingFactory, email: str, key: str, *, organization: bool
) -> tuple[str, dict[str, str], dict[str, str]]:
    h = api.signup(email)
    w = str(api.create_org(h, "Tenant A Ltd")["id"]) if organization else ws(api, h)
    secret, _ = api.enable_mfa(h)
    elevated = api.step_up(h, secret)
    saved = api.client.put(providers(w, "/openai"), json={"api_key": key}, headers=elevated)
    assert saved.status_code == 200, saved.text
    assert key not in saved.text
    assert upload(api, w, h, POLICY, "policy.md").status_code == 201
    job = api.dispatcher.dispatched[-1]
    assert run_metered_job(api, job, overrides(factory)).status == "succeeded"
    return w, h, elevated


def credential_of(api: Api, w: str) -> uuid.UUID:
    rows = sql(
        api,
        "SELECT credential_id FROM workspace_ai_providers WHERE workspace_id = :w",
        w=uuid.UUID(w),
    )
    assert len(rows) == 1
    return rows[0].credential_id


def test_each_tenant_uses_only_its_own_key(tapi: Api, factory: TaggingFactory) -> None:
    api = tapi
    a, ha, elevated_a = tenant_with_key(api, factory, "a@example.com", KEY_A, organization=True)
    assert factory.calls.of("embedding")[-1] == fp(KEY_A)  # A's processing job
    b, hb, elevated_b = tenant_with_key(api, factory, "b@example.com", KEY_B, organization=False)
    assert factory.calls.of("embedding")[-1] == fp(KEY_B)  # B's processing job

    # Scenarios 2, 4, 5: interleaved questions use each tenant's own key.
    for w, h, key in [(a, ha, KEY_A), (b, hb, KEY_B), (a, ha, KEY_A), (b, hb, KEY_B)]:
        before = len(factory.calls.of("chat"))
        answer = ask(api, w, h)
        assert answer.status_code == 200, answer.text
        assert answer.json()["model"] == f"byok-chat-{fp(key)}"
        assert set(factory.calls.of("chat")[before:]) == {fp(key)}
    assert PlatformSpy.calls == 0

    # Usage is attributed to each tenant's own credential.
    cred_a, cred_b = credential_of(api, a), credential_of(api, b)
    assert cred_a != cred_b
    usage = sql(
        api,
        "SELECT workspace_id, credential_id, billed_to FROM usage_records "
        "WHERE workspace_id IN (:a, :b)",
        a=uuid.UUID(a),
        b=uuid.UUID(b),
    )
    assert usage
    for row in usage:
        assert row.billed_to == "workspace_key"
        assert row.credential_id == (cred_a if str(row.workspace_id) == a else cred_b)

    # Scenario 10: tenant B can't see or touch tenant A's key, even with a fresh 2FA check.
    for method, tail, body in [
        ("get", "", None),
        ("put", "/openai", {"api_key": KEY_B}),
        ("post", "/openai/validate", None),
        ("delete", "/openai", None),
    ]:
        kwargs: dict[str, Any] = {"headers": elevated_b}
        if body is not None:
            kwargs["json"] = body
        response = getattr(api.client, method)(providers(a, tail), **kwargs)
        assert response.status_code == 404, (method, tail, response.text)
        assert "TENANTA" not in response.text
    assert credential_of(api, a) == cred_a
    assert ask(api, a, ha).json()["model"] == f"byok-chat-{fp(KEY_A)}"

    # Scenario 9: replacing A's key destroys the old ciphertext and never echoes either key.
    replaced = api.client.put(providers(a, "/openai"), json={"api_key": KEY_A2}, headers=elevated_a)
    assert replaced.status_code == 200, replaced.text
    assert "TENANTA" not in replaced.text
    assert replaced.json()["hint"] == "…a2a2"
    old = sql(
        api, "SELECT status, ciphertext, wrapped_dek FROM credentials WHERE id = :id", id=cred_a
    )[0]
    assert (old.status, old.ciphertext, old.wrapped_dek) == ("revoked", "", "")
    assert "TENANTA" not in api.client.get(providers(a), headers=ha).text
    assert ask(api, a, ha).json()["model"] == f"byok-chat-{fp(KEY_A2)}"
    assert ask(api, b, hb).json()["model"] == f"byok-chat-{fp(KEY_B)}"

    # Scenario 6: background processing after the change uses each tenant's current key.
    for w, h, key in [(a, ha, KEY_A2), (b, hb, KEY_B)]:
        assert upload(api, w, h, POLICY + b"\nAppendix.", "second.md").status_code == 201
        before = len(factory.calls.of("embedding"))
        job = api.dispatcher.dispatched[-1]
        assert run_metered_job(api, job, overrides(factory)).status == "succeeded"
        assert set(factory.calls.of("embedding")[before:]) == {fp(key)}

    # Nothing readable in the database or the audit trail.
    stored = " ".join(r.ciphertext for r in sql(api, "SELECT ciphertext FROM credentials"))
    audit = " ".join(str(r.details) for r in sql(api, "SELECT details FROM audit_logs"))
    for text in (stored, audit):
        assert "TENANTA" not in text
        assert "TENANTB" not in text


def test_concurrent_resolution_never_mixes_tenant_keys(tapi: Api, factory: TaggingFactory) -> None:
    """Scenario 5 under concurrency: one process, many interleaved resolutions."""
    api = tapi
    a, _, _ = tenant_with_key(api, factory, "a@example.com", KEY_A, organization=True)
    b, _, _ = tenant_with_key(api, factory, "b@example.com", KEY_B, organization=False)
    expected = {uuid.UUID(a): fp(KEY_A), uuid.UUID(b): fp(KEY_B)}

    async def go() -> list[tuple[uuid.UUID, str]]:
        c = build_container(api.settings)
        for name, value in overrides(factory).items():
            setattr(c, name, value)
        resolver = c.ai_resolver()

        async def one(workspace: uuid.UUID) -> tuple[uuid.UUID, str]:
            await asyncio.sleep(0)
            ai = await resolver.resolve(workspace)
            result = await ai.llm.generate(
                [ChatMessage("user", "ping")], max_output_tokens=8, temperature=None
            )
            return workspace, result.model

        try:
            order = [uuid.UUID(a), uuid.UUID(b)] * 25
            return await asyncio.gather(*(one(w) for w in order))
        finally:
            await c.aclose()

    results = asyncio.run(go())
    assert len(results) == 50
    for workspace, model in results:
        assert model == f"byok-chat-{expected[workspace]}"
    assert PlatformSpy.calls == 0
