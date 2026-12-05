"""Turns ``[n]`` markers in a generated answer into verified citations.

Only numbers that refer to a source actually given to the model are kept;
anything else (a hallucinated reference) is removed from the text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from documind.domain.processing.chunking import split_sentences
from documind.domain.rag.models import (
    PLATFORM_KINDS,
    Citation,
    ContextSource,
    KnowledgeDomain,
    RetrievedChunk,
    SourceKind,
)
from documind.domain.rag.prompts import INSUFFICIENT_CONTEXT_SENTINEL

_MARKER = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")
_WORD = re.compile(r"\w{3,}")
EXCERPT_MAX_CHARS = 300


@dataclass(frozen=True, slots=True)
class SupportCheck:
    text: str
    #: Citation markers removed because the cited passage shares nothing with the claim.
    removed: int
    #: (sentence, source number) pairs that were removed, for tests and traces.
    details: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedAnswer:
    text: str
    citations: tuple[Citation, ...]
    invalid_markers: int


def split_insufficient(text: str) -> tuple[bool, str]:
    """Detect (and strip) the model's insufficient-context sentinel."""
    stripped = text.lstrip()
    if stripped.startswith(INSUFFICIENT_CONTEXT_SENTINEL):
        return True, stripped[len(INSUFFICIENT_CONTEXT_SENTINEL) :].strip()
    return False, text


def markers_in(text: str) -> frozenset[int]:
    """Every source number cited in ``text`` ("[1]", "[2, 3]")."""
    return frozenset(
        int(n) for group in _MARKER.findall(text) for n in re.split(r"\s*[,;]\s*", group)
    )


def strip_markers(text: str) -> str:
    """Remove every [n] marker: for answers that carry no citations."""
    cleaned = _MARKER.sub("", text)
    return re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", cleaned)).strip()


def _labels(
    title: str, start: int | None, end: int | None, path: tuple[str, ...]
) -> tuple[str, str]:
    if start is None:
        where = f"section {path[-1]}" if path else ""
        return (f"{title}, {where}" if where else title), (f"{title}, {where}" if where else title)
    if end in (None, start):
        return f"{title}, p. {start}", f"{title}, page {start}"
    return f"{title}, pp. {start}\u2013{end}", f"{title}, pages {start} to {end}"


GUIDE_LABEL = "DocuMind product guide"


def _platform_labels(chunk: RetrievedChunk) -> tuple[str, str]:
    """ "DocuMind product guide · Sending an agreement"; the catalog by its own name."""
    if chunk.kind is SourceKind.PRODUCT_GUIDE:
        section = chunk.heading_path[-1] if chunk.heading_path else ""
        if section:
            return f"{GUIDE_LABEL} \u00b7 {section}", f"{GUIDE_LABEL}, section {section}"
        return GUIDE_LABEL, GUIDE_LABEL
    return chunk.document_title, chunk.document_title


def _excerpt(chunk_text: str, evidence: str) -> str:
    """The chunk sentence(s) that best support the citing text."""
    wanted = {w.lower() for w in _WORD.findall(evidence)}
    sentences = split_sentences(" ".join(chunk_text.split())) or [chunk_text]
    best = max(sentences, key=lambda s: len(wanted & {w.lower() for w in _WORD.findall(s)}))
    if len(best) > EXCERPT_MAX_CHARS:
        best = best[: EXCERPT_MAX_CHARS - 1].rsplit(" ", 1)[0] + "\u2026"
    return best


def _citing_sentence(text: str, position: int) -> str:
    start = max(text.rfind(". ", 0, position), text.rfind("\n", 0, position)) + 1
    end_candidates = [i for i in (text.find(". ", position), text.find("\n", position)) if i != -1]
    end = min(end_candidates) if end_candidates else len(text)
    return text[start:end]


def resolve_citations(
    answer: str, sources: Sequence[ContextSource], question: str
) -> ResolvedAnswer:
    by_number = {s.number: s for s in sources}
    order: list[int] = []
    evidence: dict[int, list[str]] = {}
    invalid = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal invalid
        numbers = [int(n) for n in re.split(r"\s*[,;]\s*", match.group(1))]
        kept = []
        for n in numbers:
            if n in by_number:
                kept.append(n)
                if n not in order:
                    order.append(n)
                evidence.setdefault(n, []).append(_citing_sentence(answer, match.start()))
            else:
                invalid += 1
        return "".join(f"[{n}]" for n in kept)

    text = _MARKER.sub(replace, answer)
    text = re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", text)).strip()

    citations = []
    for n in order:
        chunk = by_number[n].chunk
        if chunk.kind in PLATFORM_KINDS:
            label, spoken = _platform_labels(chunk)
        else:
            label, spoken = _labels(
                chunk.document_title, chunk.page_start, chunk.page_end, chunk.heading_path
            )
        # Only the workspace's own documents are cited by id: web pages and DocuMind's
        # product guide have no row in the workspace's documents (ADR 0044), and a
        # citation snapshot must never point at one as if it were a customer file.
        own = chunk.url is None and chunk.domain is KnowledgeDomain.USER_DOCUMENTS
        citations.append(
            Citation(
                number=n,
                document_id=chunk.document_id if own else None,
                document_name=chunk.document_title,
                chunk_id=chunk.chunk_id if own else None,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                heading_path=chunk.heading_path,
                excerpt=_excerpt(chunk.text, " ".join(evidence.get(n, [])) + " " + question),
                label=label,
                spoken_label=spoken,
                url=chunk.url,
                source_kind=(SourceKind.WEB if chunk.url else chunk.kind).value,
                source_ref=chunk.source_ref if chunk.kind is SourceKind.PRODUCT_GUIDE else None,
            )
        )
    return ResolvedAnswer(text=text, citations=tuple(citations), invalid_markers=invalid)


# --- Citation support (ADR 0042) ---------------------------------------------------

_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "for",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "they",
        "them",
        "their",
        "you",
        "your",
        "i",
        "me",
        "my",
        "we",
        "our",
        "he",
        "she",
        "his",
        "her",
        "not",
        "no",
        "do",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "will",
        "may",
        "might",
        "must",
        "have",
        "has",
        "had",
        "than",
        "then",
        "so",
        "such",
        "also",
        "into",
        "about",
        "over",
        "under",
        "more",
        "most",
        "less",
        "very",
        "just",
        "only",
        "any",
        "each",
        "every",
        "all",
        "some",
        "what",
        "which",
        "who",
        "whom",
        "when",
        "where",
        "why",
        "how",
        "there",
        "here",
    ]
)
_TOKEN = re.compile(r"[^\W\d_]{3,}|\d+(?:[.,]\d+)*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


def _stem(word: str) -> str:
    for suffix in ("ing", "ies", "ed", "es", "s", "ly"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _content(tokens: Sequence[str]) -> set[str]:
    return {_stem(t) for t in tokens if t not in _STOP and not t[0].isdigit() and len(t) >= 4}


def _english_share(tokens: Sequence[str]) -> float:
    words = [t for t in tokens if not t[0].isdigit()]
    return sum(1 for t in words if t in _STOP) / len(words) if words else 0.0


def cited_claim_supported(claim: str, passage: str) -> bool | None:
    """Does ``passage`` plausibly support ``claim``? ``None`` when it can't be judged.

    Deterministic and deliberately lenient: a citation is only rejected when the
    claim shares no content word *and* no number with the passage. A real citation
    can still be weak; this catches the clearly unrelated ones (a networking claim
    "supported" by a passage about time blocking). Text in a different language
    than the claim can't be judged lexically and is left alone.
    """
    claim_tokens, passage_tokens = _tokens(strip_markers(claim)), _tokens(passage)
    if min(_english_share(claim_tokens), _english_share(passage_tokens)) < 0.12:
        return None  # not both English-like: no lexical judgement
    claim_words = _content(claim_tokens)
    if not claim_words:
        return None
    numbers = set(_NUMBER.findall(claim))
    if numbers & set(_NUMBER.findall(passage)):
        return True
    return bool(claim_words & _content(passage_tokens))


def verify_support(answer: str, sources: Sequence[ContextSource]) -> SupportCheck:
    """Remove citation markers whose passage clearly does not support the sentence.

    Only the marker is removed (the sentence stays, now uncited) and never replaced
    by another source: if no supplied passage was cited correctly, the claim is
    shown as the model's own statement rather than as a sourced fact.
    """
    by_number = {s.number: s for s in sources}
    removed: list[tuple[str, int]] = []

    def replace(match: re.Match[str]) -> str:
        numbers = [int(n) for n in re.split(r"\s*[,;]\s*", match.group(1))]
        sentence = _citing_sentence(answer, match.start())
        kept = []
        for n in numbers:
            src = by_number.get(n)
            if src is not None and cited_claim_supported(sentence, src.chunk.text) is False:
                removed.append((sentence.strip(), n))
                continue
            kept.append(n)
        return "".join(f"[{n}]" for n in kept)

    text = _MARKER.sub(replace, answer)
    if removed:
        text = re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", text))
    return SupportCheck(text, len(removed), tuple(removed))
