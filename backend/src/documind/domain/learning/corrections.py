"""Recognise a member correcting the previous answer, and classify the failure.

Only an explicit correction counts ("You missed Anthropic", "That's wrong, the
total is 4,200"). Ordinary follow-up questions don't. The classification is a
best first guess for reviewers; they can change it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from documind.domain.learning.models import Capability, FailureCategory


def _r(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_CORRECTION = _r(
    r"(?:^(?:no|nope|wrong|incorrect)\b[,.!]?\s+(?!thanks|thank you|problem|worries)|"
    r"\bthat(?:'s| is| was) "
    r"(?:wrong|incorrect|not (?:right|correct|true|what)|inaccurate|a mistake)|"
    r"\byou (?:missed|forgot|left out|omitted|skipped|ignored|overlooked|"
    r"got (?:it|that|this) wrong)|"
    r"\byou (?:didn'?t|did not|failed to) (?:include|mention|find|list|see|notice|cite|extract)|"
    r"\b(?:it|this|that)(?:'s| is) (?:clearly|actually|definitely) "
    r"(?:written|stated|there|in|on|listed)|"
    r"\bthe (?:correct|right|actual) (?:answer|value|vendor|supplier|amount|total|date|name|number)"
    r" (?:is|was|should be)|"
    r"\b(?:is|are) missing from (?:your|the) (?:answer|list|summary)|"
    r"\bwrong (?:page|citation|source|document|vendor|amount|date)|"
    r"\b(?:that|this) (?:citation|page|source) (?:is|was) wrong|"
    r"\bi (?:told|asked) you (?:to|that|before|already))"
)
_ENTITY = _r(
    r"\b(?:vendors?|suppliers?|customers?|clients?|part(?:y|ies)|bill(?:ed)? to|"
    r"invoice (?:number|no)|"
    r"amounts?|totals?|prices?|dates?|due date|names?|currency|address|signator(?:y|ies)|"
    r"counterpart(?:y|ies)|employer|employee|salary)\b"
)
_CITATION = _r(
    r"\b(?:citations?|cited|cite|source number|wrong page|footnote|"
    r"(?:not|isn'?t|wasn'?t) (?:on|from) page \d+|page \d+ (?:is|was) wrong)\b"
)
_SUMMARY = _r(r"\b(?:summar(?:y|ies|ize|ise|ized)|key points|overview|tl;?dr)\b")
_COMPARE = _r(r"\b(?:compar(?:e|ed|ison)|difference|differs?|versus|vs\.?)\b")
_CLASSIFY = _r(
    r"\b(?:(?:is|isn'?t) (?:not )?(?:a|an) (?:contract|invoice|policy|agreement|receipt|report)|"
    r"document type|wrong type|classified)\b"
)
_PERSONAL = _r(r"\b(?:i (?:told|asked) you|i prefer|remember(?:ed)? that|my preference)\b")
_SECURITY = _r(
    r"\b(?:shouldn'?t (?:see|show|have access)|confidential|private|not allowed to see|leak(?:ed)?|"
    r"another (?:company|organization|workspace)'?s?)\b"
)
_ROUTING = _r(
    r"\b(?:not what i asked|i asked about|wrong (?:question|tool|feature)|off[- ]topic)\b"
)
_NOT_FOUND = _r(
    r"\b(?:no \w+ (?:were |was )?found|couldn'?t find|could not find|"
    r"not in the (?:selected )?documents|"
    r"no information|insufficient)\b"
)
_EXTRACT_ASK = _r(r"\b(?:extract|list (?:all|every|the|my)|pull out|fill in)\b")
_FACT = re.compile(
    r"(?:missed|forgot|left out|omitted|didn'?t (?:include|mention|list|find)|"
    r"(?:correct|right|actual) \w+ (?:is|was|should be)|should (?:be|say|include))\s+"
    r"[\"']?(?P<fact>[A-Z0-9][\w&.,'\- ]{0,60}?)[\"']?"
    r"(?=[.;!]|,\s|\s(?:it|which|that|from|in|on|above|"
    r"below|under|as|because)\b|$)",
)


@dataclass(frozen=True, slots=True)
class DetectedCorrection:
    failure_category: FailureCategory
    capability: Capability
    #: What a right answer would contain, in reviewer-readable words.
    expected_behavior: str
    #: Concrete values the member says were missing or wrong (for a regression check).
    expected_facts: tuple[str, ...]
    confidence: float


def capability_of(question: str) -> Capability:
    if _SUMMARY.search(question):
        return Capability.SUMMARIZATION
    if _COMPARE.search(question):
        return Capability.COMPARISON
    if _EXTRACT_ASK.search(question):
        return Capability.EXTRACTION
    return Capability.DOCUMENT_QA


def classify(correction: str, question: str, answer: str) -> FailureCategory:
    text = f"{correction}\n{question}"
    if _SECURITY.search(correction):
        return FailureCategory.SECURITY_FAILURE
    if _PERSONAL.search(correction):
        return FailureCategory.PERSONALIZATION_FAILURE
    if _CITATION.search(correction):
        return FailureCategory.CITATION_FAILURE
    if _CLASSIFY.search(correction):
        return FailureCategory.DOCUMENT_CLASSIFICATION_FAILURE
    if _ROUTING.search(correction):
        return FailureCategory.ROUTING_FAILURE
    if _SUMMARY.search(text):
        return FailureCategory.SUMMARIZATION_FAILURE
    if _COMPARE.search(text):
        return FailureCategory.COMPARISON_FAILURE
    if _ENTITY.search(text):
        return FailureCategory.ENTITY_EXTRACTION_FAILURE
    if _NOT_FOUND.search(answer):
        return FailureCategory.RETRIEVAL_FAILURE
    return FailureCategory.OTHER


def expected_facts(correction: str) -> tuple[str, ...]:
    facts: list[str] = []
    for match in _FACT.finditer(correction):
        fact = match.group("fact").strip(" ,.'\"")
        if fact and fact.casefold() not in {f.casefold() for f in facts}:
            facts.append(fact)
    return tuple(facts[:5])


def detect_correction(message: str, question: str, answer: str) -> DetectedCorrection | None:
    """A correction of ``answer`` (the reply to ``question``), or None."""
    text = message.strip()
    if not answer.strip() or len(text) > 2000 or not _CORRECTION.search(text):
        return None
    facts = expected_facts(text)
    category = classify(text, question, answer)
    if facts:
        expected = "The answer should include " + ", ".join(f'"{f}"' for f in facts) + "."
    else:
        expected = "The answer should reflect the member's correction."
    return DetectedCorrection(
        failure_category=category,
        capability=capability_of(question),
        expected_behavior=expected,
        expected_facts=facts,
        confidence=0.8 if facts else 0.65,
    )
