"""What a document is *for*, as a source of knowledge (ADR 0042).

A knowledge role says how an answer should use a document: a CV describes a
person, a book supplies principles, a contract states obligations. It is
retrieval and prompting metadata only. It never grants or restricts access:
who may read a document is decided by workspace membership and collection
access, exactly as before.

``classify_document`` is deterministic and explainable: it scores cue phrases
in the title and the opening text and returns the best role with a confidence.
Low-confidence results are flagged for review instead of being trusted. A role
set by a person (``source="user"``) always wins over the automatic one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class KnowledgeRole(StrEnum):
    USER_PROFILE = "user_profile"  # describes a person: CV, résumé, biography
    REFERENCE_MATERIAL = "reference_material"  # books, guides, articles, courses
    ORGANIZATION_KNOWLEDGE = "organization_knowledge"  # procedures, handbooks, minutes
    BUSINESS_DOCUMENT = "business_document"  # invoices, reports, plans, budgets
    LEGAL_DOCUMENT = "legal_document"  # contracts and agreements
    TECHNICAL_DOCUMENT = "technical_document"  # architecture, APIs, runbooks
    POLICY_DOCUMENT = "policy_document"  # policies and rules
    OTHER = "other"


ROLE_SOURCES = ("auto", "user")
#: Below this an automatic role is shown as "needs review" and never used to decide
#: whose profile a document is.
REVIEW_THRESHOLD = 0.6
#: How much of the document the classifier reads.
SAMPLE_CHARS = 6000


@dataclass(frozen=True, slots=True)
class Classification:
    role: KnowledgeRole
    confidence: float
    signals: tuple[str, ...] = ()

    @property
    def needs_review(self) -> bool:
        return self.confidence < REVIEW_THRESHOLD


def _cues(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p, re.IGNORECASE | re.MULTILINE) for p in patterns)


# (pattern, weight). Title cues are strong; body cues add up.
_TITLE: dict[KnowledgeRole, tuple[re.Pattern[str], ...]] = {
    KnowledgeRole.USER_PROFILE: _cues(
        r"\b(curriculum vitae|cv|r[ée]sum[ée]|biography|bio|profile|portfolio)\b"
    ),
    KnowledgeRole.LEGAL_DOCUMENT: _cues(
        r"\b(agreement|contract|nda|addendum|amendment|terms of service|lease)\b"
    ),
    KnowledgeRole.POLICY_DOCUMENT: _cues(r"\b(policy|policies|code of conduct|guidelines?)\b"),
    KnowledgeRole.BUSINESS_DOCUMENT: _cues(
        r"\b(invoice|receipt|quote|quotation|budget|financial|report|plan|forecast|"
        r"proposal|price list|price schedule|statement)\b"
    ),
    KnowledgeRole.ORGANIZATION_KNOWLEDGE: _cues(
        r"\b(handbook|procedures?|minutes|operating|onboarding|playbook|memo|office guide)\b"
    ),
    KnowledgeRole.TECHNICAL_DOCUMENT: _cues(
        r"\b(architecture|api|specification|spec|runbook|design doc|technical|manual|sdk)\b"
    ),
    KnowledgeRole.REFERENCE_MATERIAL: _cues(
        r"\b(book|guide to|introduction to|principles|handbook of|course|lecture|textbook)\b"
    ),
}

_BODY: dict[KnowledgeRole, tuple[re.Pattern[str], ...]] = {
    KnowledgeRole.USER_PROFILE: _cues(
        r"^\W*(professional\s+)?experience\b",
        r"^\W*(education|academic background)\b",
        r"^\W*(technical\s+)?skills\b",
        r"^\W*(career\s+)?(summary|objective|goals?)\b",
        r"^\W*certifications?\b",
        r"\b(19|20)\d{2}\s*[\u2013-]\s*(present|current|now|(19|20)\d{2})\b",
        r"\b(bsc|b\.sc|msc|m\.sc|ph\.?d|bachelor|master)'?s?\b.*\b(university|college|institute)\b",
    ),
    KnowledgeRole.LEGAL_DOCUMENT: _cues(
        r"\b(hereinafter|the parties|this agreement|governing law|indemnif|termination)\b",
        r"\b(shall|warrants?|liabilit(y|ies))\b",
    ),
    KnowledgeRole.POLICY_DOCUMENT: _cues(
        r"\bthis policy\b",
        r"\b(applies to all|employees must|staff must|is prohibited|must be approved)\b",
    ),
    KnowledgeRole.BUSINESS_DOCUMENT: _cues(
        r"\b(invoice number|total due|amount due|revenue|profit|quarter|budget|net income)\b",
        r"\b(ETB|USD|EUR|KES|\$)\s?\d",
    ),
    KnowledgeRole.ORGANIZATION_KNOWLEDGE: _cues(
        r"\b(our team|our company|all staff|the office|meeting|attendees|action items)\b",
        r"\b(procedure|step \d|escalat)\w*",
    ),
    KnowledgeRole.TECHNICAL_DOCUMENT: _cues(
        r"\b(endpoint|database|deployment|kubernetes|latency|schema|service|config)\b",
        r"```|\bGET /|\bPOST /",
    ),
    KnowledgeRole.REFERENCE_MATERIAL: _cues(
        r"^\W*chapter\s+\d+",
        r"\b(isbn|preface|foreword|table of contents|in this book|this book)\b",
        r"\b(you should|ask yourself|the key is|successful people|research shows)\b",
    ),
}

_TITLE_WEIGHT = 3.0
_BODY_CAP = 6  # one cue family can't win on sheer repetition


def classify_document(title: str, text: str, *, page_count: int | None = None) -> Classification:
    """Best role for a document from its title and opening text."""
    sample = text[:SAMPLE_CHARS]
    scores: dict[KnowledgeRole, float] = {}
    signals: dict[KnowledgeRole, list[str]] = {}
    for role, patterns in _TITLE.items():
        if any(p.search(title or "") for p in patterns):
            scores[role] = scores.get(role, 0.0) + _TITLE_WEIGHT
            signals.setdefault(role, []).append("title")
    for role, patterns in _BODY.items():
        hits = 0
        for p in patterns:
            found = len(p.findall(sample))
            if found:
                hits += min(found, 3)
                signals.setdefault(role, []).append(p.pattern[:40])
        if hits:
            scores[role] = scores.get(role, 0.0) + min(hits, _BODY_CAP)
    if page_count and page_count >= 40:
        scores[KnowledgeRole.REFERENCE_MATERIAL] = (
            scores.get(KnowledgeRole.REFERENCE_MATERIAL, 0.0) + 2.0
        )
        signals.setdefault(KnowledgeRole.REFERENCE_MATERIAL, []).append("long")
    if not scores:
        return Classification(KnowledgeRole.OTHER, 0.0)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0].value))
    best, top = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
    # Confidence: how much the winner stands out, and how much evidence there is.
    margin = (top - runner_up) / top
    strength = min(top / 8.0, 1.0)
    confidence = round(0.5 * margin + 0.5 * strength, 2)
    return Classification(best, confidence, tuple(signals.get(best, ())))
