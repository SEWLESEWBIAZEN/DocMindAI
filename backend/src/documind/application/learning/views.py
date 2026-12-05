"""What the memory services hand to the API: plain, immutable views."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from documind.infrastructure.database.models import (
    LearningFeedback,
    Memory,
    MemoryRevision,
    MemorySuggestion,
    RegressionCase,
)


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """Where something came from, shown only to people allowed to open the conversation."""

    conversation_id: uuid.UUID | None
    conversation_title: str | None
    message_id: uuid.UUID | None
    #: True when the original conversation was deleted (or can't be opened by the viewer).
    unavailable: bool


@dataclass(frozen=True, slots=True)
class SuggestionInfo:
    id: uuid.UUID
    scope: str
    category: str
    #: What the assistant would keep (third person, self-contained).
    content: str
    #: The same, addressed to the person.
    display_text: str
    status: str
    confidence: float
    #: The memory this would update, when it changes something already remembered.
    updates_memory_id: uuid.UUID | None
    updates_display_text: str | None
    review_requested_at: datetime | None
    #: Workspace knowledge: whether this member can make it active themselves.
    can_approve: bool
    proposed_by_you: bool
    details: dict[str, Any]
    source: SourceInfo
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryInfo:
    id: uuid.UUID
    scope: str
    category: str
    content: str
    display_text: str
    status: str
    visibility: str
    authority_level: str | None
    version: int
    approved_at: datetime | None
    approved_by_you: bool
    approved: bool
    expires_at: datetime | None
    use_count: int
    last_used_at: datetime | None
    #: Whether this viewer may make the assistant forget it.
    can_forget: bool
    source: SourceInfo
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RevisionInfo:
    id: uuid.UUID
    version: int
    revision_type: str
    previous_content: str | None
    new_content: str
    changed_by_you: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RegressionInfo:
    id: uuid.UUID
    feedback_id: uuid.UUID
    case_key: str
    capability: str
    failure_category: str
    question: str
    expected_facts: tuple[str, ...]
    document_ids: tuple[uuid.UUID, ...]
    status: str
    approved_at: datetime | None
    last_run_at: datetime | None
    last_result: str | None
    last_run_details: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class FeedbackInfo:
    id: uuid.UUID
    capability: str
    failure_category: str
    correction: str
    expected_behavior: str
    expected_facts: tuple[str, ...]
    question: str
    answer_excerpt: str
    source_document_ids: tuple[uuid.UUID, ...]
    source_message_id: uuid.UUID | None
    prompt_version: str | None
    status: str
    review_note: str | None
    reviewed_at: datetime | None
    submitted_by_you: bool
    regressions: tuple[RegressionInfo, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ActivitySummary:
    personal_memories: int
    workspace_knowledge: int
    suggestions: dict[str, dict[str, int]]
    feedback_by_status: dict[str, int]
    feedback_by_category: dict[str, int]
    regressions_by_result: dict[str, int]


def source_of(
    conversation_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    titles: dict[uuid.UUID, str],
) -> SourceInfo:
    if conversation_id is None or conversation_id not in titles:
        # Deleted, or someone else's private conversation: never reveal it.
        return SourceInfo(None, None, None, unavailable=True)
    return SourceInfo(conversation_id, titles[conversation_id], message_id, unavailable=False)


def suggestion_info(
    s: MemorySuggestion,
    *,
    viewer: uuid.UUID,
    can_approve: bool,
    titles: dict[uuid.UUID, str],
    updates: Memory | None = None,
) -> SuggestionInfo:
    return SuggestionInfo(
        id=s.id,
        scope=s.scope,
        category=s.category,
        content=s.content,
        display_text=s.display_text,
        status=s.status,
        confidence=s.confidence,
        updates_memory_id=updates.id if updates is not None else None,
        updates_display_text=updates.display_text if updates is not None else None,
        review_requested_at=s.review_requested_at,
        can_approve=can_approve,
        proposed_by_you=s.user_id == viewer,
        details=dict(s.details or {}),
        source=source_of(s.source_conversation_id, s.source_message_id, titles),
        created_at=s.created_at,
        expires_at=s.expires_at,
    )


def memory_info(
    m: Memory, *, viewer: uuid.UUID, can_forget: bool, titles: dict[uuid.UUID, str]
) -> MemoryInfo:
    return MemoryInfo(
        id=m.id,
        scope=m.scope,
        category=m.category,
        content=m.content,
        display_text=m.display_text,
        status=m.status,
        visibility=m.visibility,
        authority_level=m.authority_level,
        version=m.version,
        approved_at=m.approved_at,
        approved_by_you=m.approved_by_user_id == viewer,
        approved=m.approved_at is not None,
        expires_at=m.expires_at,
        use_count=m.use_count,
        last_used_at=m.last_used_at,
        can_forget=can_forget,
        source=source_of(m.source_conversation_id, m.source_message_id, titles),
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


def revision_info(r: MemoryRevision, *, viewer: uuid.UUID) -> RevisionInfo:
    return RevisionInfo(
        id=r.id,
        version=r.version,
        revision_type=r.revision_type,
        previous_content=r.previous_content,
        new_content=r.new_content,
        changed_by_you=r.changed_by_user_id == viewer,
        created_at=r.created_at,
    )


def regression_info(r: RegressionCase) -> RegressionInfo:
    return RegressionInfo(
        id=r.id,
        feedback_id=r.feedback_id,
        case_key=r.case_key,
        capability=r.capability,
        failure_category=r.failure_category,
        question=r.question,
        expected_facts=tuple(r.expected_facts or ()),
        document_ids=tuple(uuid.UUID(d) for d in r.document_ids or ()),
        status=r.status,
        approved_at=r.approved_at,
        last_run_at=r.last_run_at,
        last_result=r.last_result,
        last_run_details=dict(r.last_run_details or {}),
        created_at=r.created_at,
    )


def feedback_info(
    f: LearningFeedback, *, viewer: uuid.UUID, regressions: list[RegressionCase] | None = None
) -> FeedbackInfo:
    return FeedbackInfo(
        id=f.id,
        capability=f.capability,
        failure_category=f.failure_category,
        correction=f.correction,
        expected_behavior=f.expected_behavior,
        expected_facts=tuple(f.expected_facts or ()),
        question=f.question,
        answer_excerpt=f.answer_excerpt,
        source_document_ids=tuple(uuid.UUID(d) for d in f.source_document_ids or ()),
        source_message_id=f.source_message_id,
        prompt_version=f.prompt_version,
        status=f.status,
        review_note=f.review_note,
        reviewed_at=f.reviewed_at,
        submitted_by_you=f.user_id == viewer,
        regressions=tuple(regression_info(r) for r in regressions or ()),
        created_at=f.created_at,
    )
