"""Conversational memory (ADR 0042): suggestions, memories, revisions, feedback.

Every table is workspace data and lives in the workspace's data plane, next to
the conversations it is learned from. Children reference their parents through
composite ``(id, workspace_id)`` keys, so nothing can point into another workspace.

* ``memory_suggestions``: things the assistant noticed and offered to remember,
  plus corrections it offered to pass on. Never used in answers. They go with the
  conversation they came from.
* ``memories``: what a member (personal) or an approver (workspace knowledge)
  chose to keep, written for the assistant to read. The only rows ever used in
  answers, and only while ``active``. Never edited by hand.
* ``memory_revisions``: how a memory changed (a newer confirmed statement).
  Forgetting a memory deletes it and its history; the audit log keeps who
  forgot what and when, never the text.
* ``learning_feedback`` / ``regression_cases``: corrections a member chose to
  send, their engineering review and the checks proposed from them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from documind.domain.processing.vectors import VECTOR_DIMENSIONS
from documind.infrastructure.database.base import Base

TZ = DateTime(timezone=True)
SUGGESTION_STATUSES = (
    "detected",
    "validating",
    "pending_confirmation",
    "approved",
    "rejected",
    "dismissed",
    "expired",
    "superseded",
    "deleted",
)
SUGGESTION_SCOPES = ("personal", "workspace", "feedback")
MEMORY_STATUSES = ("active", "superseded", "expired")
AUTHORITY_LEVELS = (
    "individual_statement",
    "observed_practice",
    "approved_rule",
    "official_policy",
    "approved_decision",
)
VISIBILITIES = ("owner", "workspace", "admins")
REVISION_TYPES = ("created", "updated_from_conversation", "expired")
FEEDBACK_STATUSES = (
    "new",
    "triaged",
    "regression_proposed",
    "resolved",
    "rejected",
    "duplicate",
)
FAILURE_CATEGORIES = (
    "retrieval_failure",
    "entity_extraction_failure",
    "citation_failure",
    "document_classification_failure",
    "routing_failure",
    "summarization_failure",
    "comparison_failure",
    "context_assembly_failure",
    "personalization_failure",
    "security_failure",
    "other",
)
CAPABILITIES = ("document_qa", "extraction", "summarization", "comparison", "general_chat")
REGRESSION_STATUSES = ("proposed", "approved", "rejected", "retired")
REGRESSION_RESULTS = ("passed", "failed", "error")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN {values}"


def _conversation(columns: str, *, name: str, ondelete: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        [columns, "workspace_id"],
        ["conversations.id", "conversations.workspace_id"],
        ondelete=ondelete,
        name=name,
    )


def _message(columns: str, *, name: str, ondelete: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        [columns, "workspace_id"],
        ["messages.id", "messages.workspace_id"],
        ondelete=ondelete,
        name=name,
    )


class MemorySuggestion(Base):
    __tablename__ = "memory_suggestions"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_memory_suggestions_id_workspace_id"),
        # Re-running detection on the same message never offers the same thing twice.
        UniqueConstraint(
            "source_message_id",
            "scope",
            "memory_key",
            name="uq_memory_suggestions_source_message_scope_key",
        ),
        CheckConstraint(_in("scope", SUGGESTION_SCOPES), name="scope_valid"),
        CheckConstraint(_in("status", SUGGESTION_STATUSES), name="status_valid"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        _conversation(
            "source_conversation_id",
            name="fk_memory_suggestions_conversation_workspace",
            ondelete="CASCADE",
        ),
        _message(
            "source_message_id", name="fk_memory_suggestions_message_workspace", ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["updates_memory_id", "workspace_id"],
            ["memories.id", "memories.workspace_id"],
            ondelete="SET NULL (updates_memory_id)",
            name="fk_memory_suggestions_updates_memory_workspace",
        ),
        Index(
            "ix_memory_suggestions_workspace_id_user_id_status", "workspace_id", "user_id", "status"
        ),
        Index("ix_memory_suggestions_workspace_id_scope_status", "workspace_id", "scope", "status"),
        Index("ix_memory_suggestions_source_conversation_id", "source_conversation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    #: Who said it (and, for a personal suggestion, the only person who sees it).
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(40))
    memory_key: Mapped[str] = mapped_column(String(80))
    #: Saved and given to the assistant: a self-contained third-person fact.
    content: Mapped[str] = mapped_column(Text)
    #: The same addressed to the person ("You prefer…"), for the card that asks them.
    display_text: Mapped[str] = mapped_column(Text)
    normalized: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(24))
    #: "detected" (rules), "model" (rewritten by the workspace's model) or "explicit".
    origin: Mapped[str] = mapped_column(String(16), default="detected", server_default="detected")
    #: The memory this would replace, when it updates something already remembered.
    updates_memory_id: Mapped[uuid.UUID | None] = mapped_column()
    #: Set when a member without approval rights sends workspace knowledge for review.
    review_requested_at: Mapped[datetime | None] = mapped_column(TZ)
    #: Correction details for scope "feedback" (failure category, expected facts…).
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    source_conversation_id: Mapped[uuid.UUID] = mapped_column()
    source_message_id: Mapped[uuid.UUID] = mapped_column()
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(TZ)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), onupdate=func.now())


class Memory(Base):
    __tablename__ = "memories"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_memories_id_workspace_id"),
        CheckConstraint("scope IN ('personal', 'workspace')", name="scope_valid"),
        CheckConstraint(_in("status", MEMORY_STATUSES), name="status_valid"),
        CheckConstraint(_in("visibility", VISIBILITIES), name="visibility_valid"),
        CheckConstraint(
            "(scope = 'personal' AND owner_user_id IS NOT NULL AND authority_level IS NULL "
            "AND visibility = 'owner') OR (scope = 'workspace' AND owner_user_id IS NULL "
            f"AND authority_level IN {AUTHORITY_LEVELS} AND visibility <> 'owner')",
            name="scope_shape",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        _conversation(
            "source_conversation_id",
            name="fk_memories_conversation_workspace",
            ondelete="SET NULL (source_conversation_id)",
        ),
        _message(
            "source_message_id",
            name="fk_memories_message_workspace",
            ondelete="SET NULL (source_message_id)",
        ),
        # One current memory per key: a newer statement updates it instead.
        Index(
            "uq_memories_personal_key",
            "workspace_id",
            "owner_user_id",
            "memory_key",
            unique=True,
            postgresql_where=sql_text("scope = 'personal' AND status = 'active'"),
        ),
        Index(
            "uq_memories_workspace_key",
            "workspace_id",
            "memory_key",
            unique=True,
            postgresql_where=sql_text("scope = 'workspace' AND status = 'active'"),
        ),
        Index(
            "ix_memories_workspace_id_owner_user_id_status",
            "workspace_id",
            "owner_user_id",
            "status",
        ),
        Index("ix_memories_workspace_id_scope_status", "workspace_id", "scope", "status"),
        Index("ix_memories_source_conversation_id", "source_conversation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(16))
    #: Personal memories only: the member they belong to (and go with).
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    category: Mapped[str] = mapped_column(String(40))
    memory_key: Mapped[str] = mapped_column(String(80))
    #: What the assistant reads: a self-contained third-person fact.
    content: Mapped[str] = mapped_column(Text)
    #: How it is shown to people ("You prefer…", "Your workspace…").
    display_text: Mapped[str] = mapped_column(Text)
    normalized: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    visibility: Mapped[str] = mapped_column(String(16))
    #: Workspace knowledge only: how much weight it carries (provenance, not truth).
    authority_level: Mapped[str | None] = mapped_column(String(32))
    #: The suggestion it was confirmed from (provenance only; suggestions are short-lived).
    source_suggestion_id: Mapped[uuid.UUID | None] = mapped_column()
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column()
    source_message_id: Mapped[uuid.UUID | None] = mapped_column()
    #: The member whose statement it came from (workspace knowledge: the proposer).
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(TZ)
    #: Optimistic concurrency: edits name the version they change.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=sql_text("1"))
    expires_at: Mapped[datetime | None] = mapped_column(TZ)
    use_count: Mapped[int] = mapped_column(Integer, default=0, server_default=sql_text("0"))
    last_used_at: Mapped[datetime | None] = mapped_column(TZ)
    #: ``content`` embedded with the workspace's embedding model, so memories are
    #: recalled by meaning. Empty until embedded; re-embedded when the model changes.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(VECTOR_DIMENSIONS))
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), onupdate=func.now())

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012


class MemoryRevision(Base):
    __tablename__ = "memory_revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["memory_id", "workspace_id"],
            ["memories.id", "memories.workspace_id"],
            ondelete="CASCADE",
            name="fk_memory_revisions_memory_workspace",
        ),
        CheckConstraint(_in("revision_type", REVISION_TYPES), name="revision_type_valid"),
        Index("ix_memory_revisions_memory_id_created_at", "memory_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column()
    memory_id: Mapped[uuid.UUID] = mapped_column()
    version: Mapped[int] = mapped_column(Integer)
    revision_type: Mapped[str] = mapped_column(String(32))
    previous_content: Mapped[str | None] = mapped_column(Text)
    new_content: Mapped[str] = mapped_column(Text)
    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class LearningFeedback(Base):
    """A correction a member chose to send. Engineering evidence, not a memory."""

    __tablename__ = "learning_feedback"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_learning_feedback_id_workspace_id"),
        CheckConstraint(_in("status", FEEDBACK_STATUSES), name="status_valid"),
        CheckConstraint(_in("failure_category", FAILURE_CATEGORIES), name="failure_category_valid"),
        CheckConstraint(_in("capability", CAPABILITIES), name="capability_valid"),
        _conversation(
            "source_conversation_id",
            name="fk_learning_feedback_conversation_workspace",
            ondelete="SET NULL (source_conversation_id)",
        ),
        _message(
            "source_message_id",
            name="fk_learning_feedback_message_workspace",
            ondelete="SET NULL (source_message_id)",
        ),
        # One record per corrected answer and member: sending again updates it.
        Index(
            "uq_learning_feedback_message_user",
            "source_message_id",
            "user_id",
            unique=True,
            postgresql_where=sql_text("source_message_id IS NOT NULL"),
        ),
        Index(
            "ix_learning_feedback_workspace_id_status_created_at",
            "workspace_id",
            "status",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    capability: Mapped[str] = mapped_column(String(24))
    failure_category: Mapped[str] = mapped_column(String(40))
    #: The member's own words.
    correction: Mapped[str] = mapped_column(Text)
    expected_behavior: Mapped[str] = mapped_column(Text)
    expected_facts: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
    #: Snapshot of the question and the start of the answer, so the record still makes
    #: sense if the conversation is later deleted (the member agreed to send them).
    question: Mapped[str] = mapped_column(Text)
    answer_excerpt: Mapped[str] = mapped_column(Text)
    #: Documents the corrected answer cited (ids only; access is re-checked on use).
    source_document_ids: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column()
    source_message_id: Mapped[uuid.UUID | None] = mapped_column()
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(24), default="new", server_default="new")
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), onupdate=func.now())


class RegressionCase(Base):
    """A reproducible check proposed from feedback; runs only after a reviewer approves it."""

    __tablename__ = "regression_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["feedback_id", "workspace_id"],
            ["learning_feedback.id", "learning_feedback.workspace_id"],
            ondelete="CASCADE",
            name="fk_regression_cases_feedback_workspace",
        ),
        CheckConstraint(_in("status", REGRESSION_STATUSES), name="status_valid"),
        CheckConstraint(
            f"last_result IS NULL OR {_in('last_result', REGRESSION_RESULTS)}",
            name="last_result_valid",
        ),
        Index("ix_regression_cases_workspace_id_status", "workspace_id", "status"),
        Index("ix_regression_cases_feedback_id", "feedback_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    feedback_id: Mapped[uuid.UUID] = mapped_column()
    case_key: Mapped[str] = mapped_column(String(80))
    capability: Mapped[str] = mapped_column(String(24))
    failure_category: Mapped[str] = mapped_column(String(40))
    question: Mapped[str] = mapped_column(Text)
    expected_facts: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
    document_ids: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), default="proposed", server_default="proposed")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(TZ)
    last_run_at: Mapped[datetime | None] = mapped_column(TZ)
    last_result: Mapped[str | None] = mapped_column(String(8))
    last_run_details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), onupdate=func.now())
