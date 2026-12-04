"""Facts about the asker, with provenance and status (ADR 0042).

A CV is a snapshot written at some point in the past. "Currently pursuing a BSc"
was true when it was written; it may not be true today. This module reads the
asker's profile passages and turns the few facts whose *status* matters into
``ProfileFact`` records. Each fact keeps the source it came from and says how it
is known:

``document_stated``   the document says so (as of when it was written);
``user_confirmed``    the asker said so in this conversation (more recent);
``inferred``          derived (for example: an expected graduation date has passed);
``conflicting``       two sources disagree and neither explains which applies;
``unknown``           not stated anywhere.

Only these statuses are given to the model. It never receives an inference
presented as a verified fact. Nothing here calls a model.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from documind.domain.rag.intent import UserStatement
from documind.domain.rag.models import ContextSource


class FactStatus(StrEnum):
    DOCUMENT_STATED = "document_stated"
    USER_CONFIRMED = "user_confirmed"
    INFERRED = "inferred"
    UNKNOWN = "unknown"
    CONFLICTING = "conflicting"


@dataclass(frozen=True, slots=True)
class ProfileFact:
    field: str  # "education" | "current_role"
    value: str
    status: FactStatus
    source_number: int | None = None
    document_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    page: int | None = None
    confidence: float = 1.0
    note: str = ""


@dataclass(frozen=True, slots=True)
class ContextConflict:
    field: str
    description: str
    source_numbers: tuple[int, ...]
    #: The asker's own, more recent statement resolves it.
    resolved_by_user: bool


_DEGREE = re.compile(
    r"\b(b\.?\s?sc|m\.?\s?sc|b\.?\s?a|m\.?\s?a|mba|ph\.?\s?d|bachelor(?:'s)?|master(?:'s)?|"
    r"doctorate|diploma|degree|associate degree|certificate)\b",
    re.IGNORECASE,
)
_IN_PROGRESS = re.compile(
    r"\b(currently\s+(pursuing|studying|enrolled)|pursuing|in\s+progress|ongoing|"
    r"expected(\s+graduation)?|anticipated|candidate|present|current\s+student|"
    r"final[- ]year|undergraduate\s+student)\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"\b(19[5-9]\d|20\d{2})\b")
_RANGE_DONE = re.compile(r"\b(19|20)\d{2}\s*[\u2013-]\s*((19|20)\d{2})\b")
_USER_DONE = re.compile(
    r"\b(completed|finished|graduated|earned|got|have|hold|received|obtained)\b", re.IGNORECASE
)
_USER_NOT_DONE = re.compile(
    r"\b(still\s+(studying|pursuing)|not\s+(yet\s+)?(finished|completed|graduated))\b",
    re.IGNORECASE,
)
_CURRENT_JOB = re.compile(
    r"^\W*(?:#+\s*)?(?P<role>[^,\n]{2,80}?),\s*(?P<org>[^(\n]{2,80}?)\s*"
    r"\((?P<span>[^)]*\b(present|current|now)\b[^)]*)\)",
    re.IGNORECASE | re.MULTILINE,
)
_BIO_JOB = re.compile(
    r"\b(?:is|works\s+as)\s+(?:a|an|the)\s+(?P<role>[^.,;]{2,60}?)\s+at\s+"
    r"(?P<org>[A-Z][\w&.'\u2019-]*(?:\s+[A-Z][\w&.'\u2019-]*){0,4})",
)
_USER_JOB = re.compile(
    r"\b(?:i\s+(?:now\s+|currently\s+)?work\s+(?:at|for)|i\s+(?:recently\s+|just\s+)?joined|"
    r"i'?m\s+(?:now\s+)?(?:a|an)\s+[^.,]{2,40}?\s+at)\s+"
    r"(?P<org>[A-Z][\w&.'\u2019-]*(?:\s+[A-Z][\w&.'\u2019-]*){0,4})",
    re.IGNORECASE,
)
_ORG_SUFFIX = re.compile(r"\b(plc|ltd|llc|inc|sc|s\.c\.|share company|co)\.?$", re.IGNORECASE)


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _norm_org(name: str) -> str:
    cleaned = _ORG_SUFFIX.sub("", name.strip().rstrip(".")).strip().lower()
    return re.sub(r"[^\w ]", "", cleaned)


def _degree_key(text: str) -> str | None:
    m = _DEGREE.search(text)
    if not m:
        return None
    key = re.sub(r"[\s.']", "", m.group(1).lower())
    return {"bachelor": "bsc", "bachelors": "bsc", "master": "msc", "masters": "msc"}.get(key, key)


def _fact(
    field: str, value: str, status: FactStatus, src: ContextSource, **kw: object
) -> ProfileFact:
    return ProfileFact(
        field=field,
        value=value[:240],
        status=status,
        source_number=src.number,
        document_id=src.chunk.document_id,
        chunk_id=src.chunk.chunk_id,
        page=src.chunk.page_start,
        **kw,  # type: ignore[arg-type]
    )


def extract_profile_facts(sources: Sequence[ContextSource], *, today: date) -> list[ProfileFact]:
    """Education status and current role from profile passages, with provenance."""
    facts: list[ProfileFact] = []
    seen: set[tuple[str, FactStatus, str]] = set()

    def add(fact: ProfileFact) -> None:
        key = (fact.field, fact.status, " ".join(fact.value.lower().split()))
        if key not in seen:  # the same heading can open several passages
            seen.add(key)
            facts.append(fact)

    for src in sources:
        # Headings count: a CV's "Role, Company (2022 - present)" is often a heading,
        # kept in the heading path rather than in the passage text.
        text = "\n".join([*src.chunk.heading_path, src.chunk.text])
        for line in _lines(text):
            if _DEGREE.search(line) and (
                _IN_PROGRESS.search(line) or _RANGE_DONE.search(line) or _YEAR.search(line)
            ):
                for fact in _education(line, src, today):
                    add(fact)
        for m in _CURRENT_JOB.finditer(text):
            add(
                _fact(
                    "current_role",
                    f"{m.group('role').strip()} at {m.group('org').strip()} "
                    f"({m.group('span').strip()})",
                    FactStatus.DOCUMENT_STATED,
                    src,
                    note="the document lists this position as current when it was written",
                )
            )
        for m in _BIO_JOB.finditer(text):
            add(
                _fact(
                    "current_role",
                    f"{m.group('role').strip()} at {m.group('org').strip()}",
                    FactStatus.DOCUMENT_STATED,
                    src,
                    note="the document describes this as the person's current position",
                )
            )
    return facts


def _education(line: str, src: ContextSource, today: date) -> list[ProfileFact]:
    if _IN_PROGRESS.search(line) and not _RANGE_DONE.search(line):
        years = [int(y) for y in _YEAR.findall(line)]
        out = [
            _fact(
                "education",
                line,
                FactStatus.DOCUMENT_STATED,
                src,
                note="the document describes this qualification as in progress",
            )
        ]
        expected = max(years) if years else None
        if expected is not None and expected < today.year:
            out.append(
                _fact(
                    "education",
                    line,
                    FactStatus.INFERRED,
                    src,
                    confidence=0.5,
                    note=(
                        f"the expected completion ({expected}) is in the past, so it may be "
                        "complete now; the document does not confirm this"
                    ),
                )
            )
        return out
    done = _RANGE_DONE.search(line)
    if done and int(done.group(2)) <= today.year:
        return [
            _fact(
                "education",
                line,
                FactStatus.DOCUMENT_STATED,
                src,
                note=f"the document lists this qualification with an end year of {done.group(2)}",
            )
        ]
    return []


def _in_progress(fact: ProfileFact) -> bool:
    return fact.field == "education" and "in progress" in fact.note


def find_conflicts(
    facts: Sequence[ProfileFact], statements: Sequence[UserStatement]
) -> tuple[list[ProfileFact], list[ContextConflict]]:
    """Statements by the asker that update the documents, and documents that disagree.

    Returns user-confirmed facts and conflicts. The asker's own statement in this
    conversation is newer than any document, so it resolves the conflict for the
    asker's *current* situation; the document is still what it is.
    """
    confirmed: list[ProfileFact] = []
    conflicts: list[ContextConflict] = []
    for st in statements:
        said = st.text.rstrip(".")
        degree = _degree_key(st.text)
        if degree and _USER_DONE.search(st.text) and not _USER_NOT_DONE.search(st.text):
            confirmed.append(ProfileFact("education", st.text, FactStatus.USER_CONFIRMED))
            stale = [f for f in facts if _in_progress(f) and _degree_key(f.value) == degree]
            if stale:
                conflicts.append(
                    ContextConflict(
                        "education",
                        "The profile document describes this qualification as in progress, but "
                        f'the user said in this conversation: "{said}". Use the user\'s '
                        "statement for their current status; cite the document only for what "
                        "it says.",
                        tuple(sorted({f.source_number for f in stale if f.source_number})),
                        True,
                    )
                )
        job = _USER_JOB.search(st.text)
        if job:
            confirmed.append(ProfileFact("current_role", st.text, FactStatus.USER_CONFIRMED))
            org = _norm_org(job.group("org"))
            stale = [
                f
                for f in facts
                if f.field == "current_role" and org and org not in _norm_org(_org_of(f.value))
            ]
            if stale:
                conflicts.append(
                    ContextConflict(
                        "current_role",
                        "A profile document names a different current position than the user "
                        f'stated in this conversation ("{said}"). Use the user\'s statement '
                        "for their current situation.",
                        tuple(sorted({f.source_number for f in stale if f.source_number})),
                        True,
                    )
                )
    if not any(c.field == "current_role" for c in conflicts):
        roles = [f for f in facts if f.field == "current_role" and f.source_number]
        orgs = {_norm_org(_org_of(f.value)) for f in roles}
        docs = {f.document_id for f in roles}
        if len(orgs) > 1 and len(docs) > 1:
            conflicts.append(
                ContextConflict(
                    "current_role",
                    "The profile documents name different current employers: "
                    + "; ".join(f"{f.value} [{f.source_number}]" for f in roles)
                    + ". Do not pick one as the truth; say they differ and, if it matters, "
                    "ask which is current.",
                    tuple(sorted({f.source_number for f in roles if f.source_number})),
                    False,
                )
            )
    return confirmed, conflicts


def _org_of(value: str) -> str:
    part = value.split(" at ", 1)[-1]
    return part.split("(", 1)[0].strip()
