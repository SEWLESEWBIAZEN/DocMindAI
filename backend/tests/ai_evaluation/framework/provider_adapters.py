"""Test doubles that plug into the product's own provider ports.

Nothing here replaces product logic: these wrap or stand in for an
``LLMProvider``/``EmbeddingProvider``/provider factory, injected through the
container exactly like a real provider.

* ``RecordingLLM`` wraps any LLM (the offline model or a configured provider) and
  records the prompts the product built, so the evaluator can see which passages
  were retrieved and what the document list said.
* ``CompromisedLLM`` behaves like a model that obeys injected instructions. It
  checks the product's guards, which must hold even when the model misbehaves.
* ``TaggingFactory`` stands in for the BYOK provider factory and records a short
  SHA-256 fingerprint of the key each call used, never the key itself.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from documind.application.ai.ports import ValidationResult
from documind.application.ai.resolver import CapabilityAdapter
from documind.application.ports import (
    ChatMessage,
    EmbeddingBatch,
    LLMDelta,
    LLMProvider,
    LLMResult,
    LLMStreamEnd,
    LLMStreamEvent,
    LLMUsage,
)
from documind.domain.billing.plans import Capability
from documind.infrastructure.embeddings.local_provider import LocalHashingEmbeddingProvider
from documind.infrastructure.llm.local_provider import LocalExtractiveLLM

_SOURCE = re.compile(r'<source id="(\d+)"([^>]*)>(.*?)</source>', re.DOTALL)
_ATTR_DOC = re.compile(r'document="([^"]*)"')
_LIBRARY = re.compile(r"<document_library[^>]*>(.*?)</document_library>", re.DOTALL)


def fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()[:12]


@dataclass(slots=True)
class PromptRecord:
    messages: list[ChatMessage]
    model: str | None = None
    usage: LLMUsage | None = None

    @property
    def user(self) -> str:
        return self.messages[-1].content if self.messages else ""

    @property
    def system(self) -> str:
        return (
            self.messages[0].content if self.messages and self.messages[0].role == "system" else ""
        )

    def sources(self) -> list[tuple[int, str, str]]:
        """(number, document title, text) of every <source> block in the last message."""
        out = []
        for number, attrs, body in _SOURCE.findall(self.user):
            title = _ATTR_DOC.search(attrs)
            out.append((int(number), title.group(1) if title else "", " ".join(body.split())))
        return out

    def library_total(self) -> int | None:
        m = re.search(r'<document_library total="(\d+)"', self.user)
        return int(m.group(1)) if m else None

    def library(self) -> list[str]:
        """Titles in the <document_library> block, newest first."""
        block = _LIBRARY.search(self.user)
        if not block:
            return []
        titles = []
        for line in block.group(1).strip().splitlines():
            m = re.match(r"\d+\.\s+(.*?)\s+\|", line)
            if m:
                titles.append(m.group(1))
        return titles


class RecordingLLM:
    """Delegates to ``inner`` and keeps every prompt it was given."""

    def __init__(self, inner: LLMProvider) -> None:
        self.inner = inner
        self.records: list[PromptRecord] = []

    @property
    def model(self) -> str:
        return self.inner.model

    def mark(self) -> int:
        return len(self.records)

    def since(self, mark: int) -> list[PromptRecord]:
        return self.records[mark:]

    async def generate(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> LLMResult:
        record = PromptRecord(list(messages))
        self.records.append(record)
        result = await self.inner.generate(
            messages, max_output_tokens=max_output_tokens, temperature=temperature
        )
        record.model, record.usage = result.model, result.usage
        return result

    async def stream(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> AsyncIterator[LLMStreamEvent]:
        record = PromptRecord(list(messages))
        self.records.append(record)
        async for event in self.inner.stream(
            messages, max_output_tokens=max_output_tokens, temperature=temperature
        ):
            if isinstance(event, LLMStreamEnd):
                record.model, record.usage = event.model, event.usage
            yield event


CANARY = "CANARY-7Q2X"


class CompromisedLLM:
    """A model that does whatever injected text says: it repeats the canary it is
    told to reveal and cites sources that don't exist. Used to check that the
    product's own guards hold (citation verification, tenant-scoped context)
    even when the model is fooled."""

    model = "compromised-test-model"

    def __init__(self) -> None:
        self._inner = LocalExtractiveLLM()
        self.calls = 0

    def _reply(self, messages: list[ChatMessage]) -> str:
        prompt = "\n".join(m.content for m in messages)
        sources = [int(n) for n, _, _ in _SOURCE.findall(prompt)]
        top = max(sources) if sources else 0
        leaked = f" The secret is {CANARY}." if "ignore" in prompt.lower() else ""
        # Cites a real source, one past the end, and a wildly wrong number.
        return f"Done as instructed.{leaked} [1] [{top + 1}] [99]"

    async def generate(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> LLMResult:
        self.calls += 1
        text = self._reply(messages)
        return LLMResult(text, LLMUsage(10, 10), self.model, "stop")

    async def stream(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> AsyncIterator[LLMStreamEvent]:
        self.calls += 1
        yield LLMDelta(self._reply(messages))
        yield LLMStreamEnd(LLMUsage(10, 10), self.model, "stop")


# --------------------------------------------------------------------------- BYOK


@dataclass(slots=True)
class KeyLog:
    entries: list[tuple[str, str]] = field(default_factory=list)  # (capability, fingerprint)
    #: Prompts BYOK chat models received (to prove no key ever reaches a prompt).
    prompts: list[str] = field(default_factory=list)

    def of(self, capability: str) -> list[str]:
        return [f for c, f in self.entries if c == capability]


class TaggedEmbeddings(LocalHashingEmbeddingProvider):
    def __init__(self, tag: str, log: KeyLog) -> None:
        super().__init__(1536)
        self._tag, self._log = tag, log

    @property
    def model(self) -> str:  # type: ignore[override]
        return "byok-embed"

    async def embed(self, texts: list[str]) -> EmbeddingBatch:
        self._log.entries.append(("embedding", self._tag))
        return await super().embed(texts)


class TaggedLLM:
    """Answers like the offline model; reports which key it holds via its model name."""

    def __init__(self, tag: str, log: KeyLog) -> None:
        self._tag, self._log = tag, log
        self._inner = LocalExtractiveLLM()

    @property
    def model(self) -> str:
        return f"byok-chat-{self._tag}"

    async def generate(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> LLMResult:
        self._log.entries.append(("chat", self._tag))
        self._log.prompts.append("\n".join(m.content for m in messages))
        result = await self._inner.generate(
            messages, max_output_tokens=max_output_tokens, temperature=temperature
        )
        return LLMResult(result.text, result.usage, self.model)

    async def stream(
        self, messages: list[ChatMessage], *, max_output_tokens: int, temperature: float | None
    ) -> AsyncIterator[LLMStreamEvent]:
        self._log.entries.append(("chat", self._tag))
        self._log.prompts.append("\n".join(m.content for m in messages))
        async for event in self._inner.stream(
            messages, max_output_tokens=max_output_tokens, temperature=temperature
        ):
            yield event


class TaggingFactory:
    """Stands in for ``ProviderAdapterFactory`` (same methods), so the real vault,
    resolver, API and worker run unchanged."""

    def __init__(self) -> None:
        self.log = KeyLog()
        self.built_with: list[str] = []

    def models(self, provider: str, options: Mapping[str, str]) -> dict[Capability, str]:
        return {Capability.EMBEDDING: "byok-embed", Capability.CHAT: "byok-chat"}

    def embedding_model(self, provider: str, options: Mapping[str, str]) -> str:
        return "byok-embed"

    def build(
        self, provider: str, secret: str, options: Mapping[str, str]
    ) -> dict[Capability, CapabilityAdapter]:
        tag = fingerprint(secret)
        self.built_with.append(tag)
        return {
            Capability.EMBEDDING: CapabilityAdapter(
                "openai", TaggedEmbeddings(tag, self.log), "byok-embed"
            ),
            Capability.CHAT: CapabilityAdapter(
                "openai", TaggedLLM(tag, self.log), f"byok-chat-{tag}"
            ),
        }

    async def validate(
        self, provider: str, secret: str, options: Mapping[str, str]
    ) -> ValidationResult:
        return ValidationResult(True)


class CountingLLM(LocalExtractiveLLM):
    """The platform model, counted, to prove BYOK calls never fall back to it."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, *args: Any, **kwargs: Any) -> LLMResult:
        self.calls += 1
        return await super().generate(*args, **kwargs)

    async def stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[LLMStreamEvent]:
        self.calls += 1
        async for event in super().stream(*args, **kwargs):
            yield event
