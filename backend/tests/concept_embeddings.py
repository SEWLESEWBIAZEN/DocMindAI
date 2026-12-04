"""A deterministic test embedder that understands a little meaning.

The development embedder (``LocalHashingEmbeddingProvider``) only matches shared
words, so it can't show that something is found *by meaning*. This one maps
words with the same meaning to one concept ("sign-off", "approval" and
"authorize" are all *approve*; "buy" and "procurement" are *purchase*), drops
filler words, and hashes concepts into a normalized vector. Two texts are
similar when they talk about the same things, whatever words they use.

It is synthetic and small on purpose: enough vocabulary for the tests that use
it, no more.
"""

from __future__ import annotations

import hashlib
import math
import re

from documind.application.ports import EmbeddingBatch
from documind.domain.processing.tokens import estimate_tokens
from documind.domain.processing.vectors import VECTOR_DIMENSIONS

_WORD = re.compile(r"[a-z0-9]+")

_GROUPS: dict[str, str] = {
    "approve": "approval approvals approve approved approver approvers sign signoff signoffs"
    " authorize authorization consent sanction",
    "purchase": "purchase purchases purchasing buy buying bought procure procurement order"
    " orders spend spending expense expenses",
    "require": "require requires required requirement need needs must",
    "equipment": "laptop laptops computer computers hardware monitor",
    "brief": "concise short brief terse succinct compact",
    "answer": "answer answers reply replies response responses",
    "write": "draft drafts drafting write writing notes documents",
    "tool": "tool tools app apps application software",
    "leave": "vacation holiday holidays leave pto absence",
    "money": "euro euros eur dollars cost costing costs price",
}
_CONCEPT = {word: concept for concept, words in _GROUPS.items() for word in words.split()}
_FILLER_WORDS = (
    "a an the of for to do does did i me my we our you your it its is are was be how many"
    " much what which who when where why should can could would will with in on at by and"
    " or s off above below over under user"
)
_FILLER = frozenset(_FILLER_WORDS.split())


class ConceptEmbedder:
    """Synonyms share a dimension; filler words are ignored."""

    model = "test-concepts-v1"

    def __init__(self, model: str | None = None) -> None:
        if model is not None:
            self.model = model
        self.texts: list[str] = []

    @property
    def dimensions(self) -> int:
        return VECTOR_DIMENSIONS

    def concepts(self, text: str) -> list[str]:
        words = _WORD.findall(text.lower().replace("-", ""))
        return [_CONCEPT.get(w, w) for w in words if w not in _FILLER]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * VECTOR_DIMENSIONS
        for concept in self.concepts(text):
            digest = int.from_bytes(hashlib.blake2b(concept.encode(), digest_size=8).digest())
            vector[digest % VECTOR_DIMENSIONS] += 1.0
        norm = math.sqrt(sum(x * x for x in vector))
        if norm == 0:
            vector[0] = 1.0
            return vector
        return [x / norm for x in vector]

    async def embed(self, texts: list[str]) -> EmbeddingBatch:
        self.texts.extend(texts)
        return EmbeddingBatch(
            vectors=[self._vector(t) for t in texts],
            input_tokens=sum(estimate_tokens(t) for t in texts),
        )
