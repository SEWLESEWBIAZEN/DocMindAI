"""Notice statements in a member's message that may be worth remembering.

Rule-based and deliberately conservative: most messages produce nothing. A rule
fires on a stable, first-person statement (a preference, a role, a goal, the tech
someone works with, how "we" do something); questions, passing moods and
one-off remarks are ignored. Anything sensitive is dropped before it can be
offered.

What is kept is written for the assistant, not as a note for people to manage: a
self-contained third-person fact with its category and topic key, so the model can
read it out of context without mistaking it for an instruction. A configured
model may later rewrite it more clearly (``application/learning/extraction.py``);
it never adds new statements.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from documind.domain.learning.models import MemoryScope
from documind.domain.learning.sensitive import find_sensitive
from documind.domain.learning.text import (
    agent_statement,
    second_person,
    sentences,
    strip_lead_in,
    tokens,
)

#: Below this, nothing is offered.
MIN_CONFIDENCE = 0.6
MAX_STATEMENT_CHARS = 400
MAX_PER_MESSAGE = 2


@dataclass(frozen=True, slots=True)
class DetectedStatement:
    scope: MemoryScope
    category: str
    #: Identifies "the same thing" across statements, so a newer statement about it is
    #: offered as an update of the existing memory rather than as a duplicate.
    key: str
    #: What is saved and given to the assistant: a self-contained third-person fact
    #: ("The user prefers concise answers."), unambiguous out of context.
    content: str
    #: The same, addressed to the person, for the card that asks them ("You prefer…").
    display: str
    confidence: float
    explicit: bool
    #: The sentence it came from (kept only in the suggestion, never in logs).
    source_text: str


@dataclass(frozen=True, slots=True)
class _Rule:
    scope: MemoryScope
    category: str
    pattern: re.Pattern[str]
    confidence: float
    key: str  # may contain {slot}, filled from the named group "slot"


def _r(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_STYLE_WORDS = _r(
    r"\b(?:answers?|responses?|replies|explanations?|summar(?:y|ies)|examples?|tone|concise|"
    r"brief|short|detailed|verbose|bullet(?: points)?|step[- ]by[- ]step|formal|informal|"
    r"plain language|technical|language|code samples?|tables?)\b"
)
_TECH_WORDS = _r(
    r"\b(?:react|next\.js|vue|angular|svelte|\.net|c#|java|kotlin|python|django|fastapi|flask|"
    r"node(?:\.js)?|typescript|javascript|go|golang|rust|ruby|rails|php|laravel|sql|postgres(?:ql)?|"
    r"mysql|sql server|mongodb|redis|kafka|aws|azure|gcp|docker|kubernetes|terraform|swift|"
    r"flutter|spark|pandas|pytorch|tensorflow|excel|power bi|sap|salesforce)\b"
)

_PERSONAL_RULES: tuple[_Rule, ...] = (
    _Rule(
        MemoryScope.PERSONAL,
        "career_goal",
        _r(
            r"\b(?:my (?:long[- ]term |career |professional |main )?goal is|"
            r"i (?:want|hope|plan|aim) to (?:become|be) an?|"
            r"i'?m (?:aiming|working|trying|hoping|looking) to (?:become|move into|get)|"
            r"i'?m (?:preparing|studying|training|applying|interviewing) for (?:a|an|the|my) "
            r"[\w\- ]{0,40}?(?:role|position|job|career|interview|exam|certification|promotion))\b"
        ),
        0.8,
        "career_goal",
    ),
    _Rule(
        MemoryScope.PERSONAL,
        "technical_context",
        _r(
            r"\b(?:i (?:primarily |mainly |mostly |usually |generally )?(?:work|code|develop|build)"
            r" (?:with|in|on|using)|my (?:main |primary |usual )?(?:tech )?stack (?:is|includes)|"
            r"my (?:primary|main) (?:technologies|languages|tools) (?:are|include))\b"
        ),
        0.8,
        "technical_stack",
    ),
    _Rule(
        MemoryScope.PERSONAL,
        "active_project_context",
        _r(
            r"\b(?:i'?m (?:currently )?(?:working on|leading|building) (?:a|an|the|our) |"
            r"my (?:current|main) project is)\b"
        ),
        0.65,
        "active_project",
    ),
    _Rule(
        MemoryScope.PERSONAL,
        "professional_context",
        _r(
            r"^(?:i(?:'m| am) (?:a|an|the) |i work as (?:a|an|the) |my (?:job|role|title) is )"
            r"(?P<slot>[a-z][a-z\- ]{2,60}?)(?: at| in| for| who|[,.]|$)"
        ),
        0.7,
        "role",
    ),
    _Rule(
        MemoryScope.PERSONAL,
        "workflow_preference",
        _r(r"\b(?:my (?:usual )?workflow is|i (?:usually|always) (?:start|begin) (?:by|with))\b"),
        0.65,
        "workflow",
    ),
    _Rule(
        MemoryScope.PERSONAL,
        "communication_preference",
        _r(
            r"\b(?:i (?:(?:really|generally|usually|always|now|actually|still|would|'d) )*"
            r"(?:prefer|like|want)|"
            r"please (?:always|never)|(?:always|never) (?:give|answer|write|use|include|respond))\b"
        ),
        0.75,
        "communication_style",
    ),
    _Rule(
        MemoryScope.PERSONAL,
        "user_preference",
        _r(
            r"\bi (?:(?:really|generally|usually|always|now|actually|still) )*"
            r"prefer (?P<slot>[a-z][\w\- ]{1,30})"
        ),
        0.65,
        "preference:{slot}",
    ),
)

_WORKSPACE_RULES: tuple[_Rule, ...] = (
    _Rule(
        MemoryScope.WORKSPACE,
        "process_definition",
        _r(
            r"\bour (?P<slot>[a-z][a-z\- ]{1,40}?) (?:process|procedure|workflow) "
            r"(?:requires|needs|is|starts|involves|goes|mandates|has)\b"
        ),
        0.8,
        "process:{slot}",
    ),
    _Rule(
        MemoryScope.WORKSPACE,
        "organization_policy",
        _r(
            r"\b(?:our (?:company |organization(?:'s)? |team(?:'s)? )?policy (?:is|says|requires)|"
            r"(?:company|organization|team) policy (?:is|says|requires))\b"
        ),
        0.8,
        "policy",
    ),
    _Rule(
        MemoryScope.WORKSPACE,
        "approved_decision",
        _r(
            r"\b(?:we(?:'ve| have)? decided (?:to|that)|it was decided (?:to|that)|"
            r"our (?:team|company|organization|board|management|leadership) "
            r"(?:has )?(?:decided|agreed) (?:to|that))\b"
        ),
        0.7,
        "decision",
    ),
    _Rule(
        MemoryScope.WORKSPACE,
        "operational_preference",
        _r(
            r"\bwe (?:always |usually |generally )?use (?P<what>[\w.\- ]{1,40}?) as our "
            r"(?P<slot>[a-z][a-z\- ]{1,40}?)"
            r"(?=,|\.|;|$| even\b| when\b| for\b| because\b| unless\b)"
        ),
        0.8,
        "uses:{slot}",
    ),
    _Rule(
        MemoryScope.WORKSPACE,
        "terminology",
        _r(
            r"\b(?:(?:here|internally|in our (?:company|team|organization)),? [\"']?[\w\- ]{1,30}"
            r"[\"']? (?:means|refers to|stands for)|we call (?:it|them|this|that))\b"
        ),
        0.7,
        "term",
    ),
    _Rule(
        MemoryScope.WORKSPACE,
        "business_rule",
        _r(
            r"\b(?:(?:in )?our (?:company|organization|team)|we),? (?:all |every )?[\w\- ]{0,40}?"
            r"(?:must|have to|are required to|always need to|need to be)\b"
        ),
        0.65,
        "rule",
    ),
)

_EXPLICIT = _r(r"^(?:please\s+)?(?:remember|note|keep in mind)(?:\s+that)?\b")
_QUESTION = _r(
    r"^(?:what|which|who|whom|whose|when|where|why|how|is|are|do|does|did|can|could|would|"
    r"should|will|list|show|find|tell|give me|summari[sz]e|compare|explain|extract)\b"
)
#: Passing states and one-off context, not lasting facts about someone.
_TEMPORARY = _r(
    r"\b(?:today|tonight|tomorrow|yesterday|right now|at the moment|this (?:morning|afternoon|"
    r"evening|week)|for this (?:question|answer|one)|just this once|tired|hungry|sleepy|sick|"
    r"angry|annoyed|frustrated|stressed|upset|sad|bored|excited|in a hurry|busy|confused|"
    r"a (?:bit|little)|lost|stuck|curious)\b"
)
#: Statements about other people's preferences or details don't belong in a profile.
_THIRD_PARTY = _r(
    r"^(?:my (?:wife|husband|partner|son|daughter|mother|father|mom|dad|friend|boss|manager|"
    r"colleague|coworker|client)|(?:he|she|they) )"
)


#: Keys that hold one value per person or workspace: a new statement updates the old one.
#: Every other key is made specific with the statement's own words.
SINGLETON_KEYS = frozenset({"communication_style", "technical_stack", "career_goal", "role"})


def _key(rule: _Rule, match: re.Match[str], body: str) -> str:
    if "{slot}" not in rule.key:
        if rule.key in SINGLETON_KEYS:
            return rule.key
        return f"{rule.key}:{'-'.join(sorted(tokens(body))[:4])}"[:80]
    slot = match.groupdict().get("slot") or ""
    words = sorted(tokens(slot))[:4]
    return rule.key.format(slot="-".join(words) or "general")[:80]


def _match(rules: tuple[_Rule, ...], text: str) -> tuple[_Rule, re.Match[str]] | None:
    for rule in rules:
        match = rule.pattern.search(text)
        if match:
            return rule, match
    return None


def _classify(text: str) -> tuple[_Rule, re.Match[str]] | None:
    lowered = text.casefold()
    plural = re.search(r"\b(?:we|our|us)\b", lowered) is not None
    singular = re.search(r"\b(?:i|my|me|i'm)\b", lowered) is not None
    if plural and not singular:
        return _match(_WORKSPACE_RULES, text)
    found = _match(_PERSONAL_RULES, text)
    if found is None and plural:
        return _match(_WORKSPACE_RULES, text)
    if (
        found is not None
        and found[0].category == "communication_preference"
        and not _STYLE_WORDS.search(text)
    ):
        # "I prefer X" about something other than answers: a general preference.
        return _match(_PERSONAL_RULES[-1:], text)
    if (
        found is not None
        and found[0].category == "technical_context"
        and not _TECH_WORDS.search(text)
    ):
        return None  # "I work with my team" is not a tech stack
    return found


def detect(message: str) -> list[DetectedStatement]:
    """Statements in ``message`` worth offering to remember (usually none)."""
    found: list[DetectedStatement] = []
    for raw in sentences(message):
        sentence = raw.strip()
        if not sentence or len(sentence) > MAX_STATEMENT_CHARS or sentence.endswith("?"):
            continue
        explicit = bool(_EXPLICIT.search(sentence))
        body = strip_lead_in(sentence)
        if not body or (not explicit and _QUESTION.search(body)):
            continue
        if _THIRD_PARTY.search(body):
            continue
        if find_sensitive(sentence) is not None:
            continue
        if _TEMPORARY.search(body) and not explicit:
            continue
        classified = _classify(body)
        if classified is None:
            if not explicit or len(tokens(body)) < 2:
                continue
            scope = (
                MemoryScope.WORKSPACE
                if re.search(r"\b(?:we|our)\b", body, re.IGNORECASE)
                and not re.search(r"\b(?:i|my)\b", body, re.IGNORECASE)
                else MemoryScope.PERSONAL
            )
            category = "business_rule" if scope is MemoryScope.WORKSPACE else "user_preference"
            key = f"note:{'-'.join(sorted(tokens(body))[:4])}"[:80]
            confidence = 0.9
        else:
            rule, match = classified
            scope, category, key = rule.scope, rule.category, _key(rule, match, body)
            confidence = min(0.95, rule.confidence + (0.2 if explicit else 0.0))
        if confidence < MIN_CONFIDENCE:
            continue
        found.append(
            DetectedStatement(
                scope=scope,
                category=category,
                key=key,
                content=agent_statement(body, workspace=scope is MemoryScope.WORKSPACE),
                display=second_person(body),
                confidence=round(confidence, 2),
                explicit=explicit,
                source_text=sentence,
            )
        )
        if len(found) >= MAX_PER_MESSAGE:
            break
    return found
