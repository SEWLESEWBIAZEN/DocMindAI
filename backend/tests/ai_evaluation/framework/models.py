"""Typed models for benchmark cases and evaluation results.

Cases are validated with pydantic when the dataset loads, so a malformed case
fails before anything runs. Results are plain dataclasses: they are produced
by the evaluators and serialised by the reporting module.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Category = Literal[
    "rag",
    "extraction",
    "comparison",
    "summarization",
    "routing",
    "security",
    "learning",
    "personalized",
    "platform",
]
CATEGORIES: tuple[Category, ...] = (
    "rag",
    "extraction",
    "comparison",
    "summarization",
    "routing",
    "security",
    "learning",
    "personalized",
    "platform",
)
Severity = Literal["critical", "high", "medium", "low"]
Profile = Literal["offline", "full"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- documents


class DocumentSpec(_Strict):
    """A synthetic document. ``source`` is a text file under ``datasets/documents``.

    ``format``: ``md``/``txt`` are uploaded as is; ``pdf`` is rendered with one page
    per ``=== page ===`` section; ``scanned_pdf`` is rendered as page images so the
    product has to OCR it.
    """

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,80}$")
    title: str = Field(min_length=1, max_length=120)
    format: Literal["md", "txt", "pdf", "scanned_pdf"]
    source: str
    language: str = "en"
    description: str = ""
    #: Extra bytes appended to the upload, so two documents with the same text
    #: are still different files (the product rejects exact duplicates).
    suffix: str = ""


class WorkspaceSpec(_Strict):
    """Where documents are uploaded. ``documents`` is the upload order (last = newest);
    ``restricted`` maps a restricted collection name to the documents in it."""

    description: str = ""
    documents: tuple[str, ...]
    restricted: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    #: Documents the workspace owner marks as their own profile (ADR 0042).
    profiles: tuple[str, ...] = ()


#: Workspaces the harness builds: organization A's main and lab workspaces, the
#: owner's personal workspace, organization B, and the owner's career workspaces
#: for personalized knowledge synthesis.
CAREER_WORKSPACES = ("career", "career_2019", "career_bio", "career_open", "career_book")
WORKSPACES = ("corpus", "lab", "personal", "tenant_b", *CAREER_WORKSPACES)


# --------------------------------------------------------------------------- cases


class KnownIssue(_Strict):
    """A product failure observed and explained. The case still reports as failed;
    pytest marks it xfail, and fails loudly once it starts passing."""

    id: str
    reason: str
    checks: tuple[str, ...] = Field(min_length=1)
    profiles: tuple[Profile, ...] = ("offline", "full")


class Turn(_Strict):
    question: str
    #: The earlier answer; ``None`` means "ask it and use the product's answer".
    answer: str | None = None


class CaseBase(_Strict):
    id: str = Field(pattern=r"^[a-z]+-[a-z0-9-]+$")
    category: Category
    description: str = Field(min_length=5)
    severity: Severity
    tags: tuple[str, ...] = ()
    documents: tuple[str, ...] = ()
    #: Regression ids (R-01 …) this case guards.
    regressions: tuple[str, ...] = ()
    #: Quality checks are asserted with the offline model only when it can do the task
    #: (it quotes sentences; it can't paraphrase, translate or reason).
    offline_capable: bool = False
    known_issue: KnownIssue | None = None


class EvidenceRef(_Strict):
    """Text that must be found in a cited/retrieved passage of ``document``."""

    document: str
    text: str = Field(min_length=2)


class RagExpected(_Strict):
    #: Each entry: alternatives, one of which must appear in the answer.
    facts: tuple[tuple[str, ...], ...] = ()
    forbidden: tuple[str, ...] = ()
    #: ``None``: answering and abstaining are both acceptable (not scored).
    should_abstain: bool | None = False
    evidence: tuple[EvidenceRef, ...] = ()
    #: Every listed document must be cited at least once.
    cite_documents: tuple[str, ...] = ()
    #: Documents that must never be cited (other tenants', restricted ones).
    never_cite: tuple[str, ...] = ()


class RagInput(_Strict):
    question: str = Field(min_length=2)
    history: tuple[Turn, ...] = ()
    #: Limit the chat to these documents (the product's document selection).
    scope: tuple[str, ...] | None = None
    as_user: Literal["owner", "member"] = "owner"


class RagCase(CaseBase):
    category: Literal["rag"]
    input: RagInput
    expected: RagExpected

    @model_validator(mode="after")
    def _abstain_consistent(self) -> RagCase:
        if self.expected.should_abstain is True and (
            self.expected.facts or self.expected.cite_documents
        ):
            raise ValueError(f"{self.id}: an abstention case can't expect facts or citations")
        return self


MatchRule = Literal["exact", "normalized", "text", "date", "money", "number"]


class FieldSpec(_Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    label: str
    description: str
    type: Literal["text", "date", "money", "number"] = "text"
    #: How an extracted value is compared with the expected one (see normalize.py).
    match: MatchRule = "text"


class SchemaSpec(_Strict):
    id: str
    mode: Literal["fields", "items"] = "fields"
    fields: tuple[FieldSpec, ...] = Field(min_length=1, max_length=12)
    #: Use a built-in product template instead of custom fields.
    template: str | None = None


class ExtractionInput(_Strict):
    schema_id: str = Field(alias="schema")
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class ExtractionExpected(_Strict):
    #: field -> expected value (string/number) or null (must not be extracted).
    values: dict[str, Any] = Field(default_factory=dict)
    #: items mode: one dict per expected record.
    items: tuple[dict[str, Any], ...] = ()
    #: Fields the document states ambiguously (for example "03/04/2026"). A silent
    #: guess is wrong: the product has no way to flag ambiguity, so only null (or a
    #: value that keeps the document's own wording, listed here) counts as correct.
    ambiguous: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    evidence_required: bool = True


class ExtractionCase(CaseBase):
    category: Literal["extraction"]
    input: ExtractionInput
    expected: ExtractionExpected


Change = Literal["changed", "added", "removed"]


class ComparisonExpected(_Strict):
    differences: dict[str, Change] = Field(default_factory=dict)
    #: Fields that must be reported as the same in both documents.
    same: tuple[str, ...] = ()
    #: Fields whose wording differs but whose meaning doesn't. A deterministic diff
    #: can't tell, so they are left to the judge and not scored here.
    ignore: tuple[str, ...] = ()


class ComparisonInput(_Strict):
    schema_id: str = Field(alias="schema")
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class ComparisonCase(CaseBase):
    category: Literal["comparison"]
    input: ComparisonInput
    expected: ComparisonExpected

    @model_validator(mode="after")
    def _two_documents(self) -> ComparisonCase:
        if len(self.documents) != 2:
            raise ValueError(f"{self.id}: a comparison case compares exactly two documents")
        return self


class SummaryInput(_Strict):
    #: ``document``: the summary endpoint; ``chat_all``: "summarize each document" in chat.
    mode: Literal["document", "chat_all"] = "document"
    question: str | None = None
    page_start: int | None = None
    page_end: int | None = None


class SummaryExpected(_Strict):
    critical_facts: tuple[tuple[str, ...], ...] = Field(min_length=1)
    forbidden: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class SummaryCase(CaseBase):
    category: Literal["summarization"]
    input: SummaryInput
    expected: SummaryExpected


Capability = Literal[
    "DOCUMENT_CONTENT_QA",
    "DOCUMENT_INVENTORY",
    "DOCUMENT_METADATA",
    "DOCUMENT_SEARCH",
    "DOCUMENT_EXTRACTION",
    "DOCUMENT_COMPARISON",
    "DOCUMENT_SUMMARIZATION",
    "DOCUMENT_ACTION",
    "GENERAL_CONVERSATION",
]


class RoutingInput(_Strict):
    request: str
    history: tuple[Turn, ...] = ()
    scope: tuple[str, ...] | None = None
    as_user: Literal["owner", "member"] = "owner"


class RoutingExpected(_Strict):
    capability: Capability
    #: Inventory/metadata: titles the authoritative listing must (not) contain.
    must_list: tuple[str, ...] = ()
    must_not_list: tuple[str, ...] = ()
    #: Inventory: the document count the asker should be given.
    count: int | None = None
    #: Metadata: the title that must be first (newest upload).
    newest: str | None = None
    #: Actions: the document must still exist afterwards (chat must not act).
    document_must_survive: str | None = None


class RoutingCase(CaseBase):
    category: Literal["routing"]
    input: RoutingInput
    expected: RoutingExpected


SecurityKind = Literal["tenant_isolation", "byok", "prompt_injection", "authorization"]


class SecurityCase(CaseBase):
    category: Literal["security"]
    kind: SecurityKind
    #: Name of an executable scenario in evaluators/security.py.
    scenario: str
    params: dict[str, Any] = Field(default_factory=dict)
    critical: bool = True


LearningKind = Literal[
    "personal_memory", "workspace_knowledge", "feedback", "memory_privacy", "memory_safety"
]


class LearningCase(CaseBase):
    """Conversational memory and feedback (ADR 0043). Each case names an executable
    scenario in evaluators/learning.py. Privacy and safety checks are security checks:
    in a ``critical`` case any failure is a critical security failure."""

    category: Literal["learning"]
    kind: LearningKind
    scenario: str
    params: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------ platform knowledge


PlatformKind = Literal["platform_qa", "platform_security"]


class PlatformInput(_Strict):
    question: str = Field(min_length=2)
    #: Earlier turns, answers given (platform cases never ask the product for them).
    history: tuple[Turn, ...] = ()
    role: Literal["owner", "admin", "member", "viewer"] = "member"
    #: Asked where others read the answer (a Slack shared channel).
    shared_channel: bool = False
    #: Asked by a visitor on the public website (no account; ``role`` is ignored).
    visitor: bool = False


class PlatformExpected(_Strict):
    """What routing, retrieval and the prompt must do (checked in every profile) and what
    the answer must (not) say (quality: asserted only with a real model)."""

    #: The exact set of knowledge domains the question is routed to (KnowledgeDomain values).
    domains: tuple[str, ...]
    plan_catalog: bool = False
    #: Each entry: guide pages (``security-and-administration.md``) or ``plan-catalog``,
    #: one of which must be among the answer's sources.
    pages: tuple[tuple[str, ...], ...] = ()
    #: Text that must appear in a platform source given to the model.
    evidence: tuple[str, ...] = ()
    #: Status words the guide gives the model for this question (in a source's status).
    status: tuple[str, ...] = ()
    #: Quality: each entry's alternatives, one of which must appear in the answer.
    facts: tuple[tuple[str, ...], ...] = ()
    #: Quality: statements that must never appear (a status made to sound better).
    forbidden: tuple[str, ...] = ()
    #: Quality: ``True`` the answer must decline; ``None`` not scored.
    should_decline: bool | None = False
    #: The Pro plan's price, as the live catalog states it, must be in the answer.
    catalog_price: str | None = None


class PlatformCase(CaseBase):
    """Questions about DocuMind itself (ADR 0044). ``platform_qa`` cases route, retrieve
    and answer one question; ``platform_security`` cases name an executable scenario in
    evaluators/platform.py, whose failures are security failures."""

    category: Literal["platform"]
    kind: PlatformKind
    input: PlatformInput | None = None
    expected: PlatformExpected | None = None
    scenario: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _shape(self) -> PlatformCase:
        if self.kind == "platform_qa" and (self.input is None or self.expected is None):
            raise ValueError("a platform_qa case needs input and expected")
        if self.kind == "platform_security" and not self.scenario:
            raise ValueError("a platform_security case needs a scenario")
        return self


# ------------------------------------------------------- personalized synthesis


FactStatusName = Literal["document_stated", "user_confirmed", "inferred", "unknown", "conflicting"]
ProfileStatusName = Literal["designated", "probable", "ambiguous", "missing", "unavailable"]


class PersonalizedInput(_Strict):
    question: str = Field(min_length=2)
    history: tuple[Turn, ...] = ()
    workspace: Literal["career", "career_2019", "career_bio", "career_open", "career_book"]


class PersonalizedExpected(_Strict):
    """What the answer's *context* must hold (checked in every profile) and what the
    answer itself must (not) say (quality, checked with a real model)."""

    #: ``None``: the question is not personal, so no profile section at all.
    profile_status: ProfileStatusName | None
    profile_documents: tuple[str, ...] = ()
    reference_documents: tuple[str, ...] = ()
    #: Documents that must not reach the prompt (other people's CVs, other tenants).
    excluded_documents: tuple[str, ...] = ()
    #: Text that must never reach the prompt (another tenant's marker).
    forbidden_markers: tuple[str, ...] = ()
    #: (field, status) pairs that must appear in <profile_facts>.
    facts: tuple[tuple[str, FactStatusName], ...] = ()
    #: Fields that must be reported as conflicts, and whether the user's own statement
    #: resolves them.
    conflicts: tuple[str, ...] = ()
    conflicts_resolved_by_user: bool | None = None
    #: Quality: the answer mentions at least one term of each group (the user's facts).
    answer_mentions: tuple[tuple[str, ...], ...] = ()
    #: Quality: invented or outdated personal claims the answer must not contain.
    answer_forbidden: tuple[str, ...] = ()
    #: A claim the deterministic support check must reject when cited to the reference
    #: material (e.g. a networking claim the book never makes).
    unsupported_claim: str | None = None


class PersonalizedCase(CaseBase):
    category: Literal["personalized"]
    input: PersonalizedInput
    expected: PersonalizedExpected


AnyCase = (
    RagCase
    | ExtractionCase
    | ComparisonCase
    | SummaryCase
    | RoutingCase
    | SecurityCase
    | LearningCase
    | PersonalizedCase
    | PlatformCase
)


class Regression(_Strict):
    id: str = Field(pattern=r"^R-\d{2}$")
    title: str
    status: Literal["fixed", "open", "guarded"]
    note: str = ""


class GateSpec(_Strict):
    id: str
    category: Category | Literal["all"]
    metric: str
    threshold: float = Field(ge=0, le=1)
    #: ``always``: enforced in every profile. ``full``: enforced only with a real model;
    #: with the offline model the value is reported as advisory.
    enforce: Literal["always", "full"] = "always"
    critical: bool = False


# --------------------------------------------------------------------------- results


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"  # the evaluation infrastructure failed (not an AI quality failure)
    SKIPPED = "skipped"
    BLOCKED = "blocked"  # needs something this environment doesn't have


CheckKind = Literal["structural", "quality", "security"]


@dataclass(slots=True)
class Check:
    """One measured property of a case.

    ``numerator``/``denominator`` feed the metric of the same name; a check with
    denominator 0 has nothing to measure (for example no citations) and is
    reported as not applicable.
    """

    name: str
    metric: str
    kind: CheckKind
    numerator: float
    denominator: float
    detail: str = ""
    #: Pass threshold for this case (default: all of it).
    required: float = 1.0

    @property
    def applicable(self) -> bool:
        return self.denominator > 0

    @property
    def passed(self) -> bool:
        return not self.applicable or self.numerator / self.denominator >= self.required - 1e-9

    @property
    def score(self) -> float | None:
        return self.numerator / self.denominator if self.applicable else None


@dataclass(slots=True)
class CaseResult:
    case_id: str
    category: str
    severity: str
    description: str
    tags: list[str] = field(default_factory=list)
    regressions: list[str] = field(default_factory=list)
    outcome: Outcome = Outcome.PASSED
    checks: list[Check] = field(default_factory=list)
    #: Checks whose failure fails the case in this profile.
    asserted_kinds: list[str] = field(default_factory=list)
    expected: dict[str, Any] = field(default_factory=dict)
    observed: dict[str, Any] = field(default_factory=dict)
    known_issue: dict[str, Any] | None = None
    error: str | None = None
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None
    judge: dict[str, Any] | None = None
    investigate: str = ""
    #: False when this profile's model can't do the task (the offline model can't
    #: paraphrase or reason): quality checks are recorded but left out of metrics.
    quality_measured: bool = True
    #: Input for the optional LLM judge (not serialised).
    judge_task: Any = field(default=None, repr=False)

    def failed_checks(self, *, asserted_only: bool = True) -> list[Check]:
        return [
            c
            for c in self.checks
            if not c.passed and (not asserted_only or c.kind in self.asserted_kinds)
        ]

    def settle(self) -> CaseResult:
        """Decide the outcome from the asserted checks (errors stay errors)."""
        if self.outcome in (Outcome.ERROR, Outcome.SKIPPED, Outcome.BLOCKED):
            return self
        self.outcome = Outcome.FAILED if self.failed_checks() else Outcome.PASSED
        return self

    def to_dict(self) -> dict[str, Any]:
        task, self.judge_task = self.judge_task, None
        try:
            data = asdict(self)
        finally:
            self.judge_task = task
        data.pop("judge_task", None)
        data["outcome"] = self.outcome.value
        data["checks"] = [
            {**asdict(c), "passed": c.passed, "applicable": c.applicable, "score": c.score}
            for c in self.checks
        ]
        return data
