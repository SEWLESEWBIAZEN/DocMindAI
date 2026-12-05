"""Conversational memory: vocabulary, invariants and lifecycles (ADR 0043).

Three kinds of things are learned from conversations, each with its own rules:

* **Personal memories** belong to one member in one workspace. Only that member
  can see, confirm, edit or forget them; workspace admins never gain access.
* **Workspace knowledge** is shared with the workspace. Only a member holding
  ``knowledge.approve`` can make it active; anyone else can only send it for review.
* **Feedback** (corrections of answers) is engineering evidence with its own
  review lifecycle. It never becomes a memory by itself.

A *suggestion* is a statement the assistant noticed and offers to remember. It is
never used in answers; only an approved memory is. The words "candidate",
"learning" and "training" are internal: the product says "remember".

Memories exist for the assistant to understand people and the workspace better,
not as notes for people to curate: each is a self-contained third-person fact
with a category and topic key. They are never edited by hand. A newer statement
on the same topic, once confirmed, updates the memory (with its history kept);
anything can be forgotten.
"""

from __future__ import annotations

import re
from enum import StrEnum
from types import MappingProxyType

from documind.domain.errors import ConflictError, ValidationFailedError


class MemoryScope(StrEnum):
    PERSONAL = "personal"
    WORKSPACE = "workspace"


#: Categories are plain strings so new ones can be added without a migration; this
#: registry is what the application accepts today (and what the UI can label).
PERSONAL_CATEGORIES: tuple[str, ...] = (
    "user_profile",
    "user_preference",
    "communication_preference",
    "career_goal",
    "technical_context",
    "active_project_context",
    "professional_context",
    "workflow_preference",
)
WORKSPACE_CATEGORIES: tuple[str, ...] = (
    "business_rule",
    "organization_policy",
    "process_definition",
    "approved_decision",
    "terminology",
    "workflow_preference",
    "operational_preference",
)
CATEGORY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


def ensure_category(scope: MemoryScope, category: str) -> str:
    allowed = PERSONAL_CATEGORIES if scope is MemoryScope.PERSONAL else WORKSPACE_CATEGORIES
    if not CATEGORY_PATTERN.match(category) or category not in allowed:
        raise ValidationFailedError(f"Unknown category '{category}'.", code="invalid_category")
    return category


class AuthorityLevel(StrEnum):
    """How much weight a piece of workspace knowledge carries (provenance, not truth)."""

    #: Something one member said; recorded for review, never active by itself.
    INDIVIDUAL_STATEMENT = "individual_statement"
    #: How the workspace works in practice, confirmed by an approver.
    OBSERVED_PRACTICE = "observed_practice"
    #: A rule an approver confirmed for the workspace.
    APPROVED_RULE = "approved_rule"
    #: Formal policy, set explicitly by an approver.
    OFFICIAL_POLICY = "official_policy"
    #: A decision recorded with its approval.
    APPROVED_DECISION = "approved_decision"


#: Levels an approver may choose when saving workspace knowledge.
APPROVED_AUTHORITY = frozenset(
    {
        AuthorityLevel.OBSERVED_PRACTICE,
        AuthorityLevel.APPROVED_RULE,
        AuthorityLevel.OFFICIAL_POLICY,
        AuthorityLevel.APPROVED_DECISION,
    }
)


class Visibility(StrEnum):
    """Who in the workspace an active memory is used for."""

    OWNER = "owner"  # personal memories: only their owner
    WORKSPACE = "workspace"  # every member who can hold conversations
    ADMINS = "admins"  # only members who can approve knowledge


class SuggestionStatus(StrEnum):
    DETECTED = "detected"
    VALIDATING = "validating"
    PENDING_CONFIRMATION = "pending_confirmation"
    APPROVED = "approved"
    REJECTED = "rejected"
    DISMISSED = "dismissed"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    DELETED = "deleted"


_S = SuggestionStatus
SUGGESTION_TRANSITIONS: MappingProxyType[SuggestionStatus, frozenset[SuggestionStatus]] = (
    MappingProxyType(
        {
            _S.DETECTED: frozenset({_S.VALIDATING, _S.PENDING_CONFIRMATION, _S.REJECTED}),
            _S.VALIDATING: frozenset({_S.PENDING_CONFIRMATION, _S.REJECTED}),
            _S.PENDING_CONFIRMATION: frozenset(
                {_S.APPROVED, _S.REJECTED, _S.DISMISSED, _S.EXPIRED, _S.SUPERSEDED, _S.DELETED}
            ),
            # Terminal states. A dismissed suggestion is not offered again.
            _S.APPROVED: frozenset(),
            _S.REJECTED: frozenset(),
            _S.DISMISSED: frozenset({_S.DELETED}),
            _S.EXPIRED: frozenset({_S.DELETED}),
            _S.SUPERSEDED: frozenset({_S.DELETED}),
            _S.DELETED: frozenset(),
        }
    )
)
OPEN_SUGGESTION_STATUSES = frozenset({_S.DETECTED, _S.VALIDATING, _S.PENDING_CONFIRMATION})


def ensure_suggestion_transition(current: str, target: SuggestionStatus) -> None:
    allowed = SUGGESTION_TRANSITIONS.get(SuggestionStatus(current), frozenset())
    if target not in allowed:
        raise ConflictError(
            "This suggestion has already been handled.", code="suggestion_not_pending"
        )


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    #: Replaced by a newer version (kept for its revision history).
    SUPERSEDED = "superseded"
    #: Its expiry date has passed; no longer used in answers.
    EXPIRED = "expired"


#: Only these memories are ever used when answering.
USABLE_MEMORY_STATUSES = frozenset({MemoryStatus.ACTIVE})


class RevisionType(StrEnum):
    """Memories are never edited by hand: they change only when the person says
    something newer and chooses to update what is remembered."""

    CREATED = "created"
    UPDATED_FROM_CONVERSATION = "updated_from_conversation"
    EXPIRED = "expired"


class SourceDeletionPolicy(StrEnum):
    """What happens to a memory when the conversation it came from is deleted."""

    #: The member chose to remember it; keep it, drop the link to the conversation.
    KEEP = "keep"
    #: Forget it together with the conversation.
    FORGET = "forget"


# --------------------------------------------------------------------------- feedback


class FailureCategory(StrEnum):
    RETRIEVAL_FAILURE = "retrieval_failure"
    ENTITY_EXTRACTION_FAILURE = "entity_extraction_failure"
    CITATION_FAILURE = "citation_failure"
    DOCUMENT_CLASSIFICATION_FAILURE = "document_classification_failure"
    ROUTING_FAILURE = "routing_failure"
    SUMMARIZATION_FAILURE = "summarization_failure"
    COMPARISON_FAILURE = "comparison_failure"
    CONTEXT_ASSEMBLY_FAILURE = "context_assembly_failure"
    PERSONALIZATION_FAILURE = "personalization_failure"
    SECURITY_FAILURE = "security_failure"
    OTHER = "other"


class Capability(StrEnum):
    """The product capability an answer (and so a failure) belongs to."""

    DOCUMENT_QA = "document_qa"
    EXTRACTION = "extraction"
    SUMMARIZATION = "summarization"
    COMPARISON = "comparison"
    GENERAL_CHAT = "general_chat"


class FeedbackStatus(StrEnum):
    """Engineering review of a correction. Deliberately separate from memory statuses."""

    NEW = "new"
    TRIAGED = "triaged"
    REGRESSION_PROPOSED = "regression_proposed"
    RESOLVED = "resolved"
    REJECTED = "rejected"
    DUPLICATE = "duplicate"


_F = FeedbackStatus
FEEDBACK_TRANSITIONS: MappingProxyType[FeedbackStatus, frozenset[FeedbackStatus]] = (
    MappingProxyType(
        {
            _F.NEW: frozenset({_F.TRIAGED, _F.REGRESSION_PROPOSED, _F.REJECTED, _F.DUPLICATE}),
            _F.TRIAGED: frozenset({_F.REGRESSION_PROPOSED, _F.RESOLVED, _F.REJECTED, _F.DUPLICATE}),
            _F.REGRESSION_PROPOSED: frozenset({_F.RESOLVED, _F.REJECTED, _F.TRIAGED}),
            _F.RESOLVED: frozenset({_F.TRIAGED}),
            _F.REJECTED: frozenset({_F.TRIAGED}),
            _F.DUPLICATE: frozenset({_F.TRIAGED}),
        }
    )
)


def ensure_feedback_transition(current: str, target: FeedbackStatus) -> None:
    if target not in FEEDBACK_TRANSITIONS.get(FeedbackStatus(current), frozenset()):
        raise ConflictError(
            f"Feedback that is '{current}' can't be marked '{target}'.",
            code="invalid_feedback_transition",
        )


class RegressionStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    RETIRED = "retired"


class RegressionResult(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"


# --------------------------------------------------------------------------- limits

MEMORY_MAX_CHARS = 500
#: A member can keep this many personal memories per workspace (and a workspace this
#: much knowledge). Plenty for preferences and context, small enough to scan per answer.
MAX_PERSONAL_MEMORIES = 200
MAX_WORKSPACE_KNOWLEDGE = 500
#: Suggestions nobody answered stop being offered after this many days.
SUGGESTION_TTL_DAYS = 30


def clean_content(text: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        raise ValidationFailedError("Write what should be remembered.", code="empty_memory")
    if len(cleaned) > MEMORY_MAX_CHARS:
        raise ValidationFailedError(
            f"Keep it under {MEMORY_MAX_CHARS} characters.", code="memory_too_long"
        )
    return cleaned
