"""What a question needs before anything is retrieved (ADR 0042).

``analyze_query`` turns a question (and the conversation so far) into a
``QueryPlan``: the intent, and the *knowledge requirements*, meaning which kinds of
source the answer must draw on. A personalized career question needs the
asker's own profile *and* supporting reference material; "what does this book
say" needs the book only; "list my files" needs the document inventory.

The rules are deterministic, ordered and unit-tested. They decide only the
clear cases; everything else stays ``DOCUMENT_CONTENT_QA``, which is exactly the
behaviour before this module existed (one ranked search over the scope).

The plan also names the *knowledge domains* to search (ADR 0044): a question
about DocuMind itself ("Does DocuMind support SAML?", "How do I invite a
teammate?") is answered from DocuMind's product guide and plan catalog, not from
the customer's documents; a question about the customer's content never reaches
the guide; a question that is about both searches both. Platform rules run
before the personal-advice rule, which would otherwise read "how do I upload a
document?" as a request for career advice.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Literal

from documind.domain.rag.models import KnowledgeDomain, Turn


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
    #: About DocuMind itself: answered from the product guide / plan catalog (ADR 0044).
    PLATFORM_KNOWLEDGE_QA = "platform_knowledge_qa"


class KnowledgeNeed(StrEnum):
    USER_PROFILE = "user_profile"  # the asker's own background
    REFERENCE_MATERIAL = "reference_material"  # principles / knowledge to apply
    DOCUMENT_CONTENT = "document_content"  # what the documents say (default search)
    CONVERSATION_CONTEXT = "conversation_context"  # what was established earlier
    DOCUMENT_INVENTORY = "document_inventory"  # which documents exist (database list)
    PLATFORM_KNOWLEDGE = "platform_knowledge"  # DocuMind's product guide (ADR 0044)
    PLAN_CATALOG = "plan_catalog"  # DocuMind's plans and prices, live from the catalog


#: Intents whose answer is about the asker, so their profile is looked up.
PERSONAL_INTENTS = frozenset({QueryIntent.PERSONALIZED_ADVICE, QueryIntent.PERSONAL_PROFILE_QUERY})

#: What every question searched before ADR 0044: the documents, and the approved
#: memories recall finds. Questions not about DocuMind keep exactly this.
CUSTOMER_DOMAINS = frozenset(
    {
        KnowledgeDomain.USER_DOCUMENTS,
        KnowledgeDomain.ORGANIZATION_KNOWLEDGE,
        KnowledgeDomain.PERSONAL_MEMORY,
    }
)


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
    #: The knowledge domains to search (ADR 0044). Only these are searched.
    domains: frozenset[KnowledgeDomain] = CUSTOMER_DOMAINS

    @property
    def personal(self) -> bool:
        return self.intent in PERSONAL_INTENTS or (KnowledgeNeed.USER_PROFILE in self.needs)

    def searches(self, domain: KnowledgeDomain) -> bool:
        return domain in self.domains

    @property
    def platform(self) -> bool:
        """DocuMind's own knowledge is searched."""
        return KnowledgeDomain.PLATFORM_KNOWLEDGE in self.domains

    @property
    def platform_only(self) -> bool:
        """About DocuMind and nothing of the customer's: their documents aren't searched."""
        return self.platform and KnowledgeDomain.USER_DOCUMENTS not in self.domains

    @property
    def plan_catalog(self) -> bool:
        return KnowledgeNeed.PLAN_CATALOG in self.needs

    @property
    def general_knowledge(self) -> bool:
        """Looks like a world-knowledge question. A label for the answer trace only."""
        return KnowledgeDomain.GENERAL_KNOWLEDGE in self.domains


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


# --- Platform knowledge (ADR 0044) -----------------------------------------------

# The product by name, or the assistant/app addressed as the product.
_PRODUCT_NAME = _rx(
    r"""\bdocu\s?mind(\s?ai)?\b
      | \b(this|your)\s+(app|application|platform|product|software|website|web\s+app|service)\b
      | \b(do|does|can|will)\s+you\s+(support|offer|integrate|connect\s+(to|with)|work\s+with)\b
      | \bdo\s+you\s+(have|offer)\s+(an?\s+)?(api|mobile\s+app|integration|plugin|free\s+plan)\b"""
)
# Product features and concepts: what a question about using DocuMind is about.
_PRODUCT_TOPIC = _rx(
    r"""\b(saml|sso|single\s+sign[-\s]?on|scim|mfa|2fa|two[-\s]factor|passkeys?|
          byok|bring\s+your\s+own\s+key|api\s+keys?|mcp|slack|google\s+drive|one\s?drive|
          sharepoint|dropbox|webhooks?|e[-\s]?signatures?|electronic\s+signatures?|
          signature\s+requests?|signing|signers?|ocr|workspaces?|teammates?|members?|
          collections?|extraction\s+templates?|data\s+export|audit\s+logs?|
          anthropic|openai|azure\s+openai|ai\s+providers?|embedding\s+models?|
          file\s+types?|file\s+formats?|supported\s+formats?|voice\s+mode|dictation|
          dedicated\s+database|customer[-\s]hosted|data\s+residency|storage\s+provider)\b"""
)
# Objects a product how-to acts on (uploading *documents*, inviting *members*).
_PRODUCT_OBJECT = _rx(
    r"""\b(documents?|files?|pdfs?|uploads?|folders?|my\s+account|accounts?|passwords?|
          profile\s+picture|notifications?|conversations?|chats?|answers?|citations?|
          users?|team|roles?|permissions?|invitations?|invites?)\b"""
)
_SUBJECT = r"(i|we|you|users?|members?|admins?|owners?|someone|people|my\s+team)"
_PRODUCT_ACTION = _rx(
    r"""\b(how\s+(do|can|could|would|should)\s+"""
    + _SUBJECT
    + r"""
          |(can|could)\s+"""
    + _SUBJECT
    + r"""
          |is\s+it\s+possible\s+to|am\s+i\s+able\s+to|where\s+(do|can)\s+i
          |is\s+there\s+a\s+way\s+to)\s+
        (\w+\s+){0,2}?
        (upload|import|add|invite|remove|sign|send|share|connect|integrate|link|set\s+up|
         setup|enable|disable|turn\s+on|turn\s+off|configure|export|delete|archive|
         restore|create|change|reset|switch|cancel|install|search|organi[sz]e|tag|
         move|rename|download|find|see|view|use|try|get)\b"""
)
# "Does it support SAML?", "Which file types are supported?"
_PRODUCT_FEATURE = _rx(
    r"""\b(does|do|can|will|is)\s+(it|this)\s+(support|work\s+with|integrate|connect|offer|
          handle|accept|allow|have)\b
      | \b(supported|which|what)\s+(file\s+types?|formats?|languages?|ai\s+providers?|
          providers?|integrations?|ai\s+models?)\b"""
)
# Asking whether the product exists in some form: about DocuMind on its own.
_PRODUCT_OFFERING = _rx(
    r"""\bis\s+there\s+(an?\s+)?(api|mobile\s+app|ios\s+app|android\s+app|plugin|
          browser\s+extension|desktop\s+app|free\s+(plan|version|tier))\b"""
)
# Plans and prices: answered from the live plan catalog, never from the guide.
_PLAN_PHRASE = _rx(
    r"""\b((free|pro|business|enterprise)\s+(plan|tier)s?
        |pricing(\s+(plans?|page|tiers?))?
        |plans?\s+(and|&)\s+pric(es|ing)
        |(which|what)\s+plans?\s+(are|is|do\s+you|does\s+\w+)\s+(available|there|offered|
            have|offer)
        |free\s+trial|trial\s+period
        |price\s+per\s+(seat|member|user)|per[-\s](seat|member)\s+pric
        |(upgrade|downgrade)\s+(my|our|the|this)\s+(plan|subscription|workspace)
        |what\s+plan\s+(am\s+i|are\s+we|is\s+(my|our|this)\s+workspace)\s+on
        |(my|our)\s+(current\s+)?(plan|subscription)\s+(include|includes|allow|allows|
            cover|covers|limit|limits)
        |(my|our)\s+workspace'?s?\s+plan)\b"""
)
_PRICE_WORDS = _rx(
    r"""\b(price|prices|pricing|cost|costs|how\s+much|plans?|subscriptions?|tiers?|trial|
          seats?|billing|billed|upgrade|downgrade|annual|monthly|per\s+month|limits?|quotas?)\b"""
)
# The question also asks about the customer's own content ("what does my contract say").
_DOC_CONTENT = _rx(
    r"""\bwhat\s+(does|do)\s+(my|our|this|that|the|these|those)\s+(\w+\s+){0,2}?
          (say|state|contain|mention|cover|require|specify)\b
      | \baccording\s+to\s+(my|our|this|that|the|these)\b
      | \b(in|from)\s+(my|our|this|these|those)\s+(\w+\s+)?(contracts?|agreements?|invoices?|
          documents?|files?|policies|policy|reports?|leases?|records?|cv|r[ée]sum[ée])\b
      | \bsummari[sz]e\s+(my|our|this|that|the|these)\b"""
)
# The asker's own organization ("how can DocuMind help my law firm?").
_ORG_REF = _rx(
    r"""\b(my|our)\s+(\w+\s+)?(firm|company|team|business|organi[sz]ation|practice|
          department|clients?|customers?|office|agency|startup|school|clinic|hospital)\b"""
)
# Advice that is really about the asker (career, growth, their background), as opposed
# to the bare "how do I …" / "can I …" forms the advice rule also matches.
_ADVICE_ABOUT_ME = _rx(
    r"""\b(career|future|next\s+step|growth|development|path|job\s+search|recommend|suggest|
          advise|decide|choose|improve|grow|succeed|based\s+on\s+my|given\s+my|
          someone\s+like\s+me|my\s+(skills?|experience|education|background|cv|r[ée]sum[ée]|
          goals?|role|job))\b"""
)
# A world-knowledge shape with nothing pointing at the customer's content. Recorded in
# the trace only (ADR 0044 decision 1); it changes nothing about how it is answered.
_GENERAL_SHAPE = _rx(
    r"""^\s*(what\s+(is|are|was|were)\b|what's\b|who\s+(is|was|were|invented|wrote|discovered)\b
        |when\s+(was|were|did)\b|where\s+(is|are|was)\b|why\s+(is|are|do|does|did)\b
        |how\s+(does|did)\b|define\b|explain\b|tell\s+me\s+about\b)"""
)
_CUSTOMER_POINTER = _rx(
    r"""\b(my|our|mine|this|that|these|those|attached|uploaded|above|below|document|file|
          contract|agreement|invoice|report|policy|lease|clause|section|page|paragraph)\b"""
)


@dataclass(frozen=True, slots=True)
class _Platform:
    """What the platform rules found in a question."""

    platform: bool = False
    plan_catalog: bool = False
    documents: bool = False  # also about the customer's content
    organization: bool = False  # also about the asker's organization


def _platform(text: str, signals: _Signals) -> _Platform:
    named = signals.hit("product_named", _PRODUCT_NAME, text)
    topic = bool(_PRODUCT_TOPIC.search(text))
    action = bool(_PRODUCT_ACTION.search(text)) and (topic or bool(_PRODUCT_OBJECT.search(text)))
    if action:
        signals.fired.append("product_action")
    feature = (bool(_PRODUCT_FEATURE.search(text)) and (topic or named)) or bool(
        _PRODUCT_OFFERING.search(text)
    )
    if feature:
        signals.fired.append("product_feature")
    catalog = signals.hit("plan_phrase", _PLAN_PHRASE, text) or (
        named and signals.hit("plan_words", _PRICE_WORDS, text)
    )
    platform = named or action or feature or catalog
    if not platform:
        return _Platform()
    documents = signals.hit("document_content", _DOC_CONTENT, text)
    organization = signals.hit("organization", _ORG_REF, text)
    return _Platform(True, catalog, documents, organization)


def _domains(intent: QueryIntent, found: _Platform, text: str) -> frozenset[KnowledgeDomain]:
    if not found.platform:
        domains = set(CUSTOMER_DOMAINS)
        if (
            intent == QueryIntent.DOCUMENT_CONTENT_QA
            and _GENERAL_SHAPE.search(text)
            and not _CUSTOMER_POINTER.search(text)
        ):
            domains.add(KnowledgeDomain.GENERAL_KNOWLEDGE)
        return frozenset(domains)
    domains = {KnowledgeDomain.PLATFORM_KNOWLEDGE}
    if found.documents:
        domains |= CUSTOMER_DOMAINS
    elif found.organization:
        domains |= {KnowledgeDomain.ORGANIZATION_KNOWLEDGE, KnowledgeDomain.PERSONAL_MEMORY}
    return frozenset(domains)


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
    elif intent == QueryIntent.PLATFORM_KNOWLEDGE_QA:
        needs.add(KnowledgeNeed.PLATFORM_KNOWLEDGE)
    else:
        needs.add(KnowledgeNeed.DOCUMENT_CONTENT)
    if has_history:
        needs.add(KnowledgeNeed.CONVERSATION_CONTEXT)
    return needs


def analyze_query(question: str, history: Sequence[Turn] = ()) -> QueryPlan:
    """The intent, knowledge requirements and knowledge domains of ``question``.

    A follow-up ("based on that, what should I focus on this month?") inherits
    the requirements of the turn it builds on, so a personalized conversation
    stays personalized, and a conversation about DocuMind stays about DocuMind.
    """
    text = " ".join(question.split())
    signals = _Signals()
    found = _platform(text, signals)
    if found.platform and not found.documents:
        # About DocuMind, not the customer's content: decided before the advice rule.
        intent = QueryIntent.PLATFORM_KNOWLEDGE_QA
    else:
        intent = _classify(text, signals)
    needs = _needs(intent, text, bool(history))
    if found.platform:
        needs.add(KnowledgeNeed.PLATFORM_KNOWLEDGE)
        if found.plan_catalog:
            needs.add(KnowledgeNeed.PLAN_CATALOG)
    follow_up = False
    if history and signals.hit("follow_up", _FOLLOW_UP, text):
        previous = analyze_query(history[-1].question, history[:-1])
        follow_up = True
        generic = intent == QueryIntent.DOCUMENT_CONTENT_QA or (
            intent == QueryIntent.PERSONALIZED_ADVICE and not _ADVICE_ABOUT_ME.search(text)
        )
        if previous.platform and not found.platform and generic:
            # "And how do I turn it off?" after a question about DocuMind.
            found = _Platform(True, previous.plan_catalog, False, False)
            intent = QueryIntent.PLATFORM_KNOWLEDGE_QA
            needs = (needs - {KnowledgeNeed.DOCUMENT_CONTENT}) | (
                set(previous.needs) - {KnowledgeNeed.DOCUMENT_CONTENT}
            )
            signals.fired.append("platform_follow_up")
        else:
            if previous.personal or intent == QueryIntent.DOCUMENT_CONTENT_QA:
                needs |= set(previous.needs)
            if intent == QueryIntent.DOCUMENT_CONTENT_QA or (
                previous.personal and intent not in PERSONAL_INTENTS
            ):
                intent = previous.intent
            if previous.personal:
                needs.discard(KnowledgeNeed.DOCUMENT_CONTENT)
        needs.add(KnowledgeNeed.CONVERSATION_CONTEXT)
    if intent == QueryIntent.PLATFORM_KNOWLEDGE_QA and not found.platform:
        # Inherited from a platform turn by the rule above it in the chain.
        found = _Platform(True, KnowledgeNeed.PLAN_CATALOG in needs)
    name = stated_name(question)
    if name and intent not in PERSONAL_INTENTS and KnowledgeNeed.USER_PROFILE not in needs:
        signals.fired.append("stated_name")
    domains = _domains(intent, found, text)
    if not follow_up and history and KnowledgeDomain.GENERAL_KNOWLEDGE in domains:
        domains = domains - {KnowledgeDomain.GENERAL_KNOWLEDGE}  # may refer to the conversation
    return QueryPlan(
        intent=intent,
        needs=frozenset(needs),
        follow_up=follow_up,
        stated_name=name,
        signals=tuple(signals.fired),
        domains=domains,
    )


#: Who is asking. A ``visitor`` is someone on the public website without an account:
#: every question is about DocuMind, and nothing of any customer is ever searched.
Audience = Literal["member", "visitor"]

VISITOR_DOMAINS = frozenset({KnowledgeDomain.PLATFORM_KNOWLEDGE})


def visitor_plan(question: str, plan: QueryPlan) -> QueryPlan:
    """The plan for a website visitor: platform knowledge only, whatever the question.

    A visitor has no documents, memories or workspace, so the only knowledge there is
    to search is DocuMind's own guide and plan catalog. Price and plan words count as
    a plan question even without the product's name ("how much does it cost?"): on
    the website, "it" is DocuMind.
    """
    text = " ".join(question.split())
    needs = {KnowledgeNeed.PLATFORM_KNOWLEDGE}
    if (
        KnowledgeNeed.PLAN_CATALOG in plan.needs
        or _PLAN_PHRASE.search(text)
        or _PRICE_WORDS.search(text)
    ):
        needs.add(KnowledgeNeed.PLAN_CATALOG)
    return replace(
        plan,
        intent=QueryIntent.PLATFORM_KNOWLEDGE_QA,
        needs=frozenset(needs),
        stated_name=None,
        signals=(*plan.signals, "visitor"),
        domains=VISITOR_DOMAINS,
    )
