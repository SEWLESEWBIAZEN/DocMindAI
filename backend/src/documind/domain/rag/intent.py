"""What a question needs before anything is retrieved (ADR 0042).

``analyze_query`` turns a question (and the conversation so far) into a
``QueryPlan``: the intent, and the *knowledge requirements*, meaning which kinds of
source the answer must draw on. A personalized career question needs the
asker's own profile *and* supporting reference material; "what does this book
say" needs the book only; "list my files" needs the document inventory.

The rules are deterministic, ordered and unit-tested. They decide only the
clear cases; everything else stays ``DOCUMENT_CONTENT_QA``, which is exactly the
behaviour before this module existed (one ranked search over the scope).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from documind.domain.rag.models import Turn


class QueryIntent(StrEnum):
    GENERAL_KNOWLEDGE_QA = "general_knowledge_qa"
    DOCUMENT_CONTENT_QA = "document_content_qa"
    PERSONALIZED_ADVICE = "personalized_advice"
    PERSONAL_PROFILE_QUERY = "personal_profile_query"
    MULTI_DOCUMENT_SYNTHESIS = "multi_document_synthesis"
    DOCUMENT_COMPARISON = "document_comparison"
    DOCUMENT_EXTRACTION = "document_extraction"
    DOCUMENT_INVENTORY = "document_inventory"
    DOCUMENT_METADATA = "document_metadata"
    DOCUMENT_ACTION = "document_action"
    FOLLOW_UP_QUESTION = "follow_up_question"


class KnowledgeNeed(StrEnum):
    USER_PROFILE = "user_profile"  # the asker's own background
    REFERENCE_MATERIAL = "reference_material"  # principles / knowledge to apply
    DOCUMENT_CONTENT = "document_content"  # what the documents say (default search)
    CONVERSATION_CONTEXT = "conversation_context"  # what was established earlier
    DOCUMENT_INVENTORY = "document_inventory"  # which documents exist (database list)


#: Intents whose answer is about the asker, so their profile is looked up.
PERSONAL_INTENTS = frozenset({QueryIntent.PERSONALIZED_ADVICE, QueryIntent.PERSONAL_PROFILE_QUERY})


@dataclass(frozen=True, slots=True)
class QueryPlan:
    intent: QueryIntent
    needs: frozenset[KnowledgeNeed]
    #: The question is a follow-up whose plan was inherited from an earlier turn.
    follow_up: bool = False
    #: A name the asker gave for themselves ("I am …", "my name is …"), if any.
    stated_name: str | None = None
    #: Which rules fired, for tracing (never contains document text).
    signals: tuple[str, ...] = ()

    @property
    def personal(self) -> bool:
        return self.intent in PERSONAL_INTENTS or (KnowledgeNeed.USER_PROFILE in self.needs)


@dataclass(frozen=True, slots=True)
class UserStatement:
    """Something the asker said about themselves in this conversation."""

    text: str
    #: 0 = the current question; 1 = the previous user turn; and so on.
    turns_ago: int


@dataclass(slots=True)
class _Signals:
    fired: list[str] = field(default_factory=list)

    def hit(self, name: str, pattern: re.Pattern[str], text: str) -> bool:
        if pattern.search(text):
            self.fired.append(name)
            return True
        return False


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.VERBOSE)


_INVENTORY = _rx(
    r"""\b(list|show|which|what|how\s+many|count|name)\b[^.?!]{0,40}
        \b(files?|documents?|docs|uploads?|pdfs?)\b
      | \b(files?|documents?)\b[^.?!]{0,30}
        \b(you\s+can\s+(access|see)|available|uploaded|in\s+(the\s+)?storage)\b
      | \b(last|latest|newest|most\s+recent(ly)?|oldest|first)\b[^.?!]{0,30}
        \b(upload(ed)?|added)\b"""
)
_METADATA = _rx(
    r"""\b(when\s+(was|were|did)|who\s+uploaded|upload\s+date|file\s+size|how\s+many\s+pages|page\s+count)\b"""
)
_ACTION = _rx(
    r"""^\s*(please\s+)?(delete|remove|rename|move|archive|restore|share|upload|download|tag)\b"""
)
_COMPARISON = _rx(
    r"""\b(compare|comparison|differences?\s+between|what\s+changed|versus|vs\.?|diff)\b"""
)
_EXTRACTION = _rx(
    r"""\b(extract|pull\s+out|make\s+a\s+table\s+of|list\s+(all|every)\s+(the\s+)?
        (dates?|amounts?|names?|parties|deadlines?|clauses?|fields?))\b"""
)
# First person, asking for guidance for themselves.
_ADVICE = _rx(
    r"""\b(what\s+(do|would|should)\s+you\s+(recommend|suggest|advise)
          |(recommend|suggest|advise)\s+(me|for\s+me)
          |(should|could|can)\s+i\b
          |what\s+(should|can|could)\s+i
          |how\s+(do|can|should|could)\s+i\b
          |help\s+me\s+(decide|choose|plan|improve|grow|get)
          |(my|for\s+my)\s+(career|future|next\s+step|growth|development|path|job\s+search)
          |i\s+want\s+to\s+(be|become|get|grow|improve|succeed|move|switch|learn)
          |based\s+on\s+my\b
          |given\s+my\b
          |for\s+someone\s+like\s+me)"""
)
# About the asker's own background (no advice requested).
_PROFILE = _rx(
    r"""\b(my|mine)\s+(\w+\s+){0,2}(skills?|experience|education|background|qualifications?|
          strengths?|weaknesses|achievements?|projects?|cv|r[ée]sum[ée]|profile|degree|career\s+history|
          certifications?|work\s+history)\b
      | \b(what|who)\s+am\s+i\b
      | \babout\s+me\b"""
)
# Refers to a specific supporting document ("this book", "the guide").
_REFERENCE = _rx(
    r"""\b(this|the|that|these)\s+(book|guide|article|course|paper|framework|principles?|method)\b"""
)
_SYNTHESIS = _rx(
    r"""\b(based\s+on|using|combine|combining|together\s+with|in\s+light\s+of)\b[^.?!]{0,60}
        \b(and|both|with)\b"""
)
_FOLLOW_UP = _rx(
    r"""^\s*(and|so|then|also|ok(ay)?|what\s+about|how\s+about)\b
      | \b(based\s+on\s+(that|this|those|these|it|your\s+(answer|advice|recommendations?))
          |(that|this|those|these|it)\s+(one|advice|plan|recommendations?|point)
          |you\s+(said|mentioned|recommended|suggested)
          |as\s+you\s+said)\b"""
)
_STATED_NAME = re.compile(
    r"\b(?i:i\s+am|i'm|my\s+name\s+is|this\s+is)\s+"
    r"((?:[A-Z][\w'\u2019-]+)(?:\s+[A-Z][\w'\u2019-]+){0,3})"
)
_NOT_NAMES = frozenset(
    {"I", "A", "An", "The", "Not", "Looking", "Trying", "Currently", "Working", "Interested"}
)
# Sentences in which the asker states a fact about themselves.
_SELF_FACT = _rx(
    r"""\b(i\s+(am|'m|was|have|'ve|had|hold|completed|finished|graduated|earned|got|work|
           worked|joined|left|moved|started|now|currently|recently|no\s+longer|studied|
           live|speak|lead|manage|want|plan|prefer|already|just)
          |my\s+(name|current|new|degree|role|job|title|goal|employer|company|plan))\b"""
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def stated_name(text: str) -> str | None:
    """A name the asker gives for themselves ("I am Hana Tesfaye") or ``None``."""
    for match in _STATED_NAME.finditer(text):
        words = [w for w in match.group(1).split() if w not in _NOT_NAMES]
        if words and words[0][0].isupper():
            return " ".join(words)
    return None


def user_statements(
    question: str, history: Sequence[Turn], *, limit: int = 8
) -> list[UserStatement]:
    """First-person facts the asker stated, newest first (current question first).

    Only the user's own turns are read; earlier *answers* are never treated as
    facts about the user.
    """
    out: list[UserStatement] = []
    turns = [question, *(t.question for t in reversed(history))]
    for age, text in enumerate(turns):
        for sentence in _SENTENCE.split(text):
            s = " ".join(sentence.split())
            if not s or s.endswith("?") or len(s) > 300:
                continue
            if _SELF_FACT.search(s):
                out.append(UserStatement(s, age))
                if len(out) >= limit:
                    return out
    return out


def _classify(question: str, signals: _Signals) -> QueryIntent:
    q = question
    if signals.hit("action", _ACTION, q):
        return QueryIntent.DOCUMENT_ACTION
    if signals.hit("comparison", _COMPARISON, q):
        return QueryIntent.DOCUMENT_COMPARISON
    if signals.hit("extraction", _EXTRACTION, q):
        return QueryIntent.DOCUMENT_EXTRACTION
    advice = signals.hit("advice", _ADVICE, q)
    profile = signals.hit("profile", _PROFILE, q)
    if advice:
        return QueryIntent.PERSONALIZED_ADVICE
    if profile:
        return QueryIntent.PERSONAL_PROFILE_QUERY
    if signals.hit("inventory", _INVENTORY, q):
        return QueryIntent.DOCUMENT_INVENTORY
    if signals.hit("metadata", _METADATA, q):
        return QueryIntent.DOCUMENT_METADATA
    if signals.hit("synthesis", _SYNTHESIS, q):
        return QueryIntent.MULTI_DOCUMENT_SYNTHESIS
    return QueryIntent.DOCUMENT_CONTENT_QA


def _needs(intent: QueryIntent, question: str, has_history: bool) -> set[KnowledgeNeed]:
    needs: set[KnowledgeNeed] = set()
    if intent == QueryIntent.PERSONALIZED_ADVICE:
        needs |= {KnowledgeNeed.USER_PROFILE, KnowledgeNeed.REFERENCE_MATERIAL}
    elif intent == QueryIntent.PERSONAL_PROFILE_QUERY:
        needs.add(KnowledgeNeed.USER_PROFILE)
        if _REFERENCE.search(question):  # "my skills, in light of this book"
            needs.add(KnowledgeNeed.REFERENCE_MATERIAL)
    elif intent in (QueryIntent.DOCUMENT_INVENTORY, QueryIntent.DOCUMENT_METADATA):
        needs.add(KnowledgeNeed.DOCUMENT_INVENTORY)
    else:
        needs.add(KnowledgeNeed.DOCUMENT_CONTENT)
    if has_history:
        needs.add(KnowledgeNeed.CONVERSATION_CONTEXT)
    return needs


def analyze_query(question: str, history: Sequence[Turn] = ()) -> QueryPlan:
    """The intent and knowledge requirements of ``question``.

    A follow-up ("based on that, what should I focus on this month?") inherits
    the requirements of the turn it builds on, so a personalized conversation
    stays personalized.
    """
    text = " ".join(question.split())
    signals = _Signals()
    intent = _classify(text, signals)
    needs = _needs(intent, text, bool(history))
    follow_up = False
    if history and signals.hit("follow_up", _FOLLOW_UP, text):
        previous = analyze_query(history[-1].question, history[:-1])
        follow_up = True
        if previous.personal or intent == QueryIntent.DOCUMENT_CONTENT_QA:
            needs |= set(previous.needs)
        if intent == QueryIntent.DOCUMENT_CONTENT_QA or (
            previous.personal and intent not in PERSONAL_INTENTS
        ):
            intent = previous.intent
        needs.add(KnowledgeNeed.CONVERSATION_CONTEXT)
        if previous.personal:
            needs.discard(KnowledgeNeed.DOCUMENT_CONTENT)
    name = stated_name(question)
    if name and intent not in PERSONAL_INTENTS and KnowledgeNeed.USER_PROFILE not in needs:
        signals.fired.append("stated_name")
    return QueryPlan(
        intent=intent,
        needs=frozenset(needs),
        follow_up=follow_up,
        stated_name=name,
        signals=tuple(signals.fired),
    )
