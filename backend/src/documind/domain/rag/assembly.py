"""Source-aware context assembly for answers that combine kinds of knowledge (ADR 0042).

``build_context`` packs one ranked list of passages. That is right for "what
does the contract say", and wrong for "what should I do with my career given
this book": the book's passages are all similar to the question, so they win
every slot and the asker's CV never reaches the model.

``assemble_context`` packs *sections* instead, each with its own share of the
token budget (unused budget flows to the next section):

``<user_profile>``          the asker's own profile passages, plus a short list of
                            profile facts with their status (see ``profile.py``);
``<reference_material>``    supporting knowledge to apply;
``<other_documents>``       other relevant passages;
``<conversation_context>``  what the asker said about themselves in this chat;
``<context_notes>``         conflicts and missing knowledge, stated plainly.

Sources are numbered 1..n across all sections, so citation handling is
unchanged. All document text is neutralised (prompt-injection guard).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from documind.domain.processing.tokens import estimate_tokens
from documind.domain.rag.context import (
    _attr,
    _is_near_duplicate,
    _source_block,
    neutralize,
)
from documind.domain.rag.intent import UserStatement
from documind.domain.rag.models import BuiltContext, ContextSource, RetrievedChunk
from documind.domain.rag.profile import (
    ContextConflict,
    FactStatus,
    ProfileFact,
    extract_profile_facts,
    find_conflicts,
)

#: How the asker's profile was identified, shown to the model.
ProfileStatus = str  # "designated" | "probable" | "ambiguous" | "missing" | "not_needed"


@dataclass(frozen=True, slots=True)
class SectionShares:
    """Fractions of the context budget reserved per section (unused share flows on)."""

    profile: float = 0.35
    reference: float = 0.45
    other: float = 0.20


@dataclass(frozen=True, slots=True)
class AssemblyInput:
    profile: Sequence[RetrievedChunk] = ()
    reference: Sequence[RetrievedChunk] = ()
    other: Sequence[RetrievedChunk] = ()
    statements: Sequence[UserStatement] = ()
    profile_status: ProfileStatus = "not_needed"
    profile_titles: Sequence[str] = ()
    #: Plain-language notes about missing knowledge (no document text).
    notes: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class AssembledContext:
    context: BuiltContext
    facts: tuple[ProfileFact, ...] = ()
    conflicts: tuple[ContextConflict, ...] = ()
    #: Source numbers per section, for tracing and evaluation.
    sections: dict[str, tuple[int, ...]] = field(default_factory=dict)


def _pack(
    chunks: Sequence[RetrievedChunk],
    *,
    start: int,
    budget: int,
    chosen: list[RetrievedChunk],
    seen: set[uuid.UUID],
) -> tuple[list[tuple[int, RetrievedChunk, str]], int]:
    """Best-first packing of one section into ``budget`` tokens."""
    packed: list[tuple[int, RetrievedChunk, str]] = []
    used = 0
    for chunk in chunks:
        if chunk.chunk_id in seen or _is_near_duplicate(chunk, chosen):
            continue
        number = start + len(packed)
        block = _source_block(number, chunk)
        size = estimate_tokens(block)
        if used + size > budget and (packed or budget <= 0):
            continue
        packed.append((number, chunk, block))
        chosen.append(chunk)
        seen.add(chunk.chunk_id)
        used += size
    return packed, used


def _fact_line(fact: ProfileFact) -> str:
    where = f" [{fact.source_number}]" if fact.source_number else ""
    status = {
        FactStatus.DOCUMENT_STATED: "stated in the document",
        FactStatus.USER_CONFIRMED: "stated by the user in this conversation",
        FactStatus.INFERRED: "inference, not confirmed",
        FactStatus.CONFLICTING: "sources conflict",
        FactStatus.UNKNOWN: "unknown",
    }[fact.status]
    note = f"; {fact.note}" if fact.note else ""
    return f"- {fact.field}: {neutralize(fact.value)}{where} ({status}{note})"


def assemble_context(
    data: AssemblyInput,
    *,
    max_tokens: int,
    today: date,
    shares: SectionShares | None = None,
) -> AssembledContext:
    shares = shares or SectionShares()
    chosen: list[RetrievedChunk] = []
    seen: set[uuid.UUID] = set()
    remaining = max_tokens
    sections: dict[str, list[tuple[int, RetrievedChunk, str]]] = {}
    total = 0
    order = (
        ("profile", data.profile, shares.profile),
        ("reference", data.reference, shares.reference),
        ("other", data.other, shares.other),
    )
    present = [name for name, chunks, _ in order if chunks]
    share_sum = sum(s for name, _, s in order if name in present) or 1.0
    for i, (name, chunks, share) in enumerate(order):
        if not chunks:
            continue
        last = name == present[-1]
        budget = remaining if last else int(max_tokens * share / share_sum)
        budget = min(budget, remaining)
        packed, used = _pack(chunks, start=total + 1, budget=budget, chosen=chosen, seen=seen)
        sections[name] = packed
        total += len(packed)
        remaining -= used
        del i

    sources = tuple(
        ContextSource(number, chunk)
        for name in ("profile", "reference", "other")
        for number, chunk, _ in sections.get(name, [])
    )
    profile_sources = [ContextSource(n, c) for n, c, _ in sections.get("profile", [])]
    facts = extract_profile_facts(profile_sources, today=today) if profile_sources else []
    confirmed, conflicts = find_conflicts(facts, data.statements)
    all_facts = [*facts, *confirmed]

    parts: list[str] = [f'<today date="{today.isoformat()}"/>']
    if data.profile_status != "not_needed":
        titles = "; ".join(neutralize(t) for t in data.profile_titles)
        attrs = f'status="{data.profile_status}"'
        if titles:
            attrs += f' documents="{_attr(titles)}"'
        body: list[str] = []
        if all_facts:
            body.append(
                "<profile_facts>\n"
                + "\n".join(_fact_line(f) for f in all_facts)
                + "\n</profile_facts>"
            )
        body.extend(block for _, _, block in sections.get("profile", []))
        parts.append(f"<user_profile {attrs}>\n" + "\n\n".join(body) + "\n</user_profile>")
    if sections.get("reference"):
        parts.append(
            "<reference_material>\n"
            + "\n\n".join(b for _, _, b in sections["reference"])
            + "\n</reference_material>"
        )
    if sections.get("other"):
        parts.append(
            "<other_documents>\n"
            + "\n\n".join(b for _, _, b in sections["other"])
            + "\n</other_documents>"
        )
    if data.statements:
        lines = "\n".join(
            f'<user_statement turns_ago="{s.turns_ago}">{neutralize(s.text)}</user_statement>'
            for s in data.statements
        )
        parts.append(f"<conversation_context>\n{lines}\n</conversation_context>")
    notes = [neutralize(n) for n in data.notes]
    notes += [f"CONFLICT ({c.field}): {neutralize(c.description)}" for c in conflicts]
    if notes:
        parts.append(
            "<context_notes>\n" + "\n".join(f"- {n}" for n in notes) + "\n</context_notes>"
        )

    text = "\n\n".join(parts)
    context = BuiltContext(
        sources=sources,
        text=text,
        token_count=estimate_tokens(text),
        dropped=len(data.profile) + len(data.reference) + len(data.other) - len(sources),
    )
    return AssembledContext(
        context=context,
        facts=tuple(all_facts),
        conflicts=tuple(conflicts),
        sections={k: tuple(n for n, _, _ in v) for k, v in sections.items()},
    )
