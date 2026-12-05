"""Request and response bodies for conversational memory (ADR 0043)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from documind.application.learning.views import (
    ActivitySummary,
    FeedbackInfo,
    MemoryInfo,
    RegressionInfo,
    RevisionInfo,
    SourceInfo,
    SuggestionInfo,
)
from documind.domain.learning.models import (
    AuthorityLevel,
    FailureCategory,
    FeedbackStatus,
)

ApprovedAuthority = Literal[
    "observed_practice", "approved_rule", "official_policy", "approved_decision"
]
KnowledgeVisibility = Literal["workspace", "admins"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- requests


class RememberRequest(_Strict):
    """Keep a suggestion exactly as offered. Workspace knowledge: approvers only."""

    authority_level: ApprovedAuthority | None = Field(
        default=None,
        description="Workspace knowledge only: how it applies. Default: approved_rule.",
    )
    visibility: KnowledgeVisibility | None = Field(
        default=None, description="Workspace knowledge only. Default: workspace."
    )
    expires_at: datetime | None = Field(
        default=None, description="Optional date after which it is no longer used."
    )

    def authority(self) -> AuthorityLevel | None:
        return AuthorityLevel(self.authority_level) if self.authority_level else None


class DismissRequest(_Strict):
    keep_existing: bool = Field(
        default=False,
        description='"Keep the existing memory" for a suggestion that would update one.',
    )


class SubmitFeedbackRequest(_Strict):
    conversation_id: uuid.UUID
    message_id: uuid.UUID = Field(description="The answer being corrected.")
    correction: str = Field(min_length=1, max_length=2000)
    expected: list[str] | None = Field(
        default=None,
        max_length=10,
        description="What a correct answer must contain (detected from the correction if omitted).",
    )
    failure_category: FailureCategory | None = None


class ReviewFeedbackRequest(_Strict):
    status: FeedbackStatus
    failure_category: FailureCategory | None = None
    note: str | None = Field(default=None, max_length=2000)


class ProposeRegressionRequest(_Strict):
    question: str | None = Field(default=None, max_length=2000)
    expected: list[str] | None = Field(default=None, max_length=10)


# --------------------------------------------------------------------------- responses


class SourceResponse(BaseModel):
    conversation_id: uuid.UUID | None
    conversation_title: str | None
    message_id: uuid.UUID | None
    unavailable: bool = Field(
        description="True when the conversation was deleted or you can't open it."
    )

    @classmethod
    def of(cls, s: SourceInfo) -> SourceResponse:
        return cls(
            conversation_id=s.conversation_id,
            conversation_title=s.conversation_title,
            message_id=s.message_id,
            unavailable=s.unavailable,
        )


class SuggestionResponse(BaseModel):
    id: uuid.UUID
    scope: Literal["personal", "workspace", "feedback"]
    category: str
    content: str = Field(description="What the assistant would keep (third person).")
    display_text: str = Field(description="The same, addressed to you, for the card.")
    status: str
    confidence: float
    updates_memory_id: uuid.UUID | None
    updates_display_text: str | None = Field(
        description="What is remembered now, when this would update it."
    )
    review_requested_at: datetime | None
    can_approve: bool
    proposed_by_you: bool
    details: dict[str, Any]
    source: SourceResponse
    created_at: datetime
    expires_at: datetime

    @classmethod
    def of(cls, s: SuggestionInfo) -> SuggestionResponse:
        return cls(
            id=s.id,
            scope=s.scope,
            category=s.category,
            content=s.content,
            display_text=s.display_text,
            status=s.status,
            confidence=s.confidence,
            updates_memory_id=s.updates_memory_id,
            updates_display_text=s.updates_display_text,
            review_requested_at=s.review_requested_at,
            can_approve=s.can_approve,
            proposed_by_you=s.proposed_by_you,
            details=s.details,
            source=SourceResponse.of(s.source),
            created_at=s.created_at,
            expires_at=s.expires_at,
        )


class MemoryResponse(BaseModel):
    id: uuid.UUID
    scope: Literal["personal", "workspace"]
    category: str
    content: str = Field(description="What the assistant reads (third person).")
    display_text: str
    status: str
    visibility: str
    authority_level: str | None
    version: int
    approved: bool
    approved_at: datetime | None
    approved_by_you: bool
    expires_at: datetime | None
    use_count: int
    last_used_at: datetime | None
    can_forget: bool
    source: SourceResponse
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, m: MemoryInfo) -> MemoryResponse:
        return cls(
            id=m.id,
            scope=m.scope,
            category=m.category,
            content=m.content,
            display_text=m.display_text,
            status=m.status,
            visibility=m.visibility,
            authority_level=m.authority_level,
            version=m.version,
            approved=m.approved,
            approved_at=m.approved_at,
            approved_by_you=m.approved_by_you,
            expires_at=m.expires_at,
            use_count=m.use_count,
            last_used_at=m.last_used_at,
            can_forget=m.can_forget,
            source=SourceResponse.of(m.source),
            created_at=m.created_at,
            updated_at=m.updated_at,
        )


class RevisionResponse(BaseModel):
    id: uuid.UUID
    version: int
    revision_type: str
    previous_content: str | None
    new_content: str
    changed_by_you: bool
    created_at: datetime

    @classmethod
    def of(cls, r: RevisionInfo) -> RevisionResponse:
        return cls(
            id=r.id,
            version=r.version,
            revision_type=r.revision_type,
            previous_content=r.previous_content,
            new_content=r.new_content,
            changed_by_you=r.changed_by_you,
            created_at=r.created_at,
        )


class RegressionResponse(BaseModel):
    id: uuid.UUID
    feedback_id: uuid.UUID
    case_key: str
    capability: str
    failure_category: str
    question: str
    expected_facts: list[str]
    document_ids: list[uuid.UUID]
    status: str
    approved_at: datetime | None
    last_run_at: datetime | None
    last_result: str | None
    last_run_details: dict[str, Any]
    created_at: datetime

    @classmethod
    def of(cls, r: RegressionInfo) -> RegressionResponse:
        return cls(
            id=r.id,
            feedback_id=r.feedback_id,
            case_key=r.case_key,
            capability=r.capability,
            failure_category=r.failure_category,
            question=r.question,
            expected_facts=list(r.expected_facts),
            document_ids=list(r.document_ids),
            status=r.status,
            approved_at=r.approved_at,
            last_run_at=r.last_run_at,
            last_result=r.last_result,
            last_run_details=r.last_run_details,
            created_at=r.created_at,
        )


class FeedbackResponse(BaseModel):
    id: uuid.UUID
    capability: str
    failure_category: str
    correction: str
    expected_behavior: str
    expected_facts: list[str]
    question: str
    answer_excerpt: str
    source_document_ids: list[uuid.UUID]
    source_message_id: uuid.UUID | None
    prompt_version: str | None
    status: str
    review_note: str | None
    reviewed_at: datetime | None
    submitted_by_you: bool
    regressions: list[RegressionResponse]
    created_at: datetime

    @classmethod
    def of(cls, f: FeedbackInfo) -> FeedbackResponse:
        return cls(
            id=f.id,
            capability=f.capability,
            failure_category=f.failure_category,
            correction=f.correction,
            expected_behavior=f.expected_behavior,
            expected_facts=list(f.expected_facts),
            question=f.question,
            answer_excerpt=f.answer_excerpt,
            source_document_ids=list(f.source_document_ids),
            source_message_id=f.source_message_id,
            prompt_version=f.prompt_version,
            status=f.status,
            review_note=f.review_note,
            reviewed_at=f.reviewed_at,
            submitted_by_you=f.submitted_by_you,
            regressions=[RegressionResponse.of(r) for r in f.regressions],
            created_at=f.created_at,
        )


class FeedbackPageResponse(BaseModel):
    items: list[FeedbackResponse]
    total: int
    limit: int
    offset: int


class ActivityResponse(BaseModel):
    personal_memories: int
    workspace_knowledge: int
    suggestions: dict[str, dict[str, int]] = Field(
        description="Your suggestions by scope and outcome."
    )
    feedback_by_status: dict[str, int]
    feedback_by_category: dict[str, int]
    regressions_by_result: dict[str, int]

    @classmethod
    def of(cls, a: ActivitySummary) -> ActivityResponse:
        return cls(
            personal_memories=a.personal_memories,
            workspace_knowledge=a.workspace_knowledge,
            suggestions=a.suggestions,
            feedback_by_status=a.feedback_by_status,
            feedback_by_category=a.feedback_by_category,
            regressions_by_result=a.regressions_by_result,
        )


class BenchmarkCase(BaseModel):
    """An approved check in the AI evaluation framework's case format.

    It contains this workspace's own question and expected values. Before adding it
    to the shared benchmark, replace them with synthetic content (no customer data
    may enter the benchmark).
    """

    id: str
    category: Literal["learning"] = "learning"
    kind: Literal["feedback_regression"] = "feedback_regression"
    description: str
    capability: str
    failure_category: str
    question: str
    expected_facts: list[str]
    contains_workspace_content: bool = True
