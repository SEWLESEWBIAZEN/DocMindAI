"""What a member (and an approver) can do with memories (ADR 0042).

Use cases, named as in the design: Get pending suggestions, Save (remember) a
personal memory, Save workspace knowledge, Dismiss a suggestion, Update a memory
from a newer statement, Delete (forget) a memory, Get memories, Get memory
history, Get learning activity.

Memories are written for the assistant to understand people and the workspace,
not as notes to curate, so nobody edits them by hand: what is kept is exactly the
statement that was confirmed. A newer statement on the same topic, once
confirmed ("Update what you remember"), replaces it and the change is kept in
its history. Anything can be forgotten.

Access rules (enforced here, never only in the UI):

* personal memories and suggestions: only their owner, in that workspace. Admins
  get 404 like anyone else;
* workspace knowledge: members who can hold conversations see what is visible
  to the workspace; only ``knowledge.approve`` holders make it active or remove
  it, and see knowledge limited to approvers;
* a suggestion is answered once; every transition is validated.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import (
    AuditRecorder,
    RequestMeta,
    audit_repository,
    utcnow,
)
from documind.application.learning.retrieval import embed_memories
from documind.application.learning.views import (
    ActivitySummary,
    MemoryInfo,
    RevisionInfo,
    SuggestionInfo,
    memory_info,
    revision_info,
    suggestion_info,
)
from documind.application.ports import EmbeddingProvider
from documind.domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.learning.models import (
    APPROVED_AUTHORITY,
    MAX_PERSONAL_MEMORIES,
    MAX_WORKSPACE_KNOWLEDGE,
    AuthorityLevel,
    MemoryScope,
    MemoryStatus,
    RevisionType,
    SourceDeletionPolicy,
    SuggestionStatus,
    Visibility,
    clean_content,
    ensure_category,
    ensure_suggestion_transition,
)
from documind.domain.learning.sensitive import find_sensitive
from documind.domain.learning.text import normalize
from documind.infrastructure.database.models import Memory, MemoryRevision, MemorySuggestion
from documind.infrastructure.database.repositories.learning import CURRENT, LearningRepository


def _ensure_not_sensitive(content: str) -> None:
    finding = find_sensitive(content)
    if finding is not None:
        raise ValidationFailedError(
            "This looks like a password, key or other sensitive detail, so it can't be "
            "remembered. Remove it and try again.",
            code="sensitive_memory",
        )


def _visibilities(ctx: WorkspaceContext) -> tuple[str, ...]:
    if ctx.can(Permission.KNOWLEDGE_APPROVE):
        return (Visibility.WORKSPACE.value, Visibility.ADMINS.value)
    return (Visibility.WORKSPACE.value,)


class MemoryService:
    def __init__(
        self,
        session: AsyncSession,
        meta: RequestMeta | None = None,
        *,
        source_deletion_policy: SourceDeletionPolicy = SourceDeletionPolicy.KEEP,
    ) -> None:
        self._session = session
        self._repo = LearningRepository(session)
        self._audit = AuditRecorder(audit_repository(session), meta or RequestMeta())
        self._policy = source_deletion_policy

    # ----------------------------------------------------------------- helpers

    async def _titles(
        self, ctx: WorkspaceContext, ids: Sequence[uuid.UUID | None]
    ) -> dict[uuid.UUID, str]:
        return await self._repo.accessible_conversations(
            ctx.workspace_id, ctx.user_id, [i for i in ids if i is not None]
        )

    async def _suggestion_infos(
        self, ctx: WorkspaceContext, rows: list[MemorySuggestion]
    ) -> list[SuggestionInfo]:
        titles = await self._titles(ctx, [r.source_conversation_id for r in rows])
        out: list[SuggestionInfo] = []
        for row in rows:
            updates = None
            if row.updates_memory_id is not None:
                candidate = await self._repo.memory(ctx.workspace_id, row.updates_memory_id)
                if candidate is not None and self._may_view(ctx, candidate):
                    updates = candidate
            out.append(
                suggestion_info(
                    row,
                    viewer=ctx.user_id,
                    can_approve=row.scope != "workspace" or ctx.can(Permission.KNOWLEDGE_APPROVE),
                    titles=titles,
                    updates=updates,
                )
            )
        return out

    def _may_view(self, ctx: WorkspaceContext, memory: Memory) -> bool:
        if memory.scope == MemoryScope.PERSONAL:
            return memory.owner_user_id == ctx.user_id
        return memory.visibility in _visibilities(ctx)

    def _may_forget(self, ctx: WorkspaceContext, memory: Memory) -> bool:
        if memory.scope == MemoryScope.PERSONAL:
            return memory.owner_user_id == ctx.user_id
        return ctx.can(Permission.KNOWLEDGE_APPROVE)

    async def _info(self, ctx: WorkspaceContext, memory: Memory) -> MemoryInfo:
        titles = await self._titles(ctx, [memory.source_conversation_id])
        return memory_info(
            memory, viewer=ctx.user_id, can_forget=self._may_forget(ctx, memory), titles=titles
        )

    async def _owned_suggestion(
        self, ctx: WorkspaceContext, suggestion_id: uuid.UUID
    ) -> MemorySuggestion:
        """A suggestion the caller may answer: their own, or one sent to them for review."""
        ctx.require(Permission.CONVERSATIONS_USE)
        row = await self._repo.suggestion(ctx.workspace_id, suggestion_id, for_update=True)
        if row is None:
            raise NotFoundError("Suggestion not found.")
        if row.user_id == ctx.user_id:
            return row
        reviewable = (
            row.scope == "workspace"
            and row.review_requested_at is not None
            and ctx.can(Permission.KNOWLEDGE_APPROVE)
        )
        if not reviewable:
            raise NotFoundError("Suggestion not found.")
        return row

    async def _memory(
        self, ctx: WorkspaceContext, memory_id: uuid.UUID, *, for_update: bool = False
    ) -> Memory:
        ctx.require(Permission.CONVERSATIONS_USE)
        memory = await self._repo.memory(ctx.workspace_id, memory_id, for_update=for_update)
        if memory is None or not self._may_view(ctx, memory):
            raise NotFoundError("Memory not found.")
        return memory

    def _revision(
        self,
        memory: Memory,
        kind: RevisionType,
        previous: str | None,
        actor: uuid.UUID | None,
    ) -> None:
        self._repo.add(
            MemoryRevision(
                id=uuid.uuid4(),
                workspace_id=memory.workspace_id,
                memory_id=memory.id,
                version=memory.version,
                revision_type=kind.value,
                previous_content=previous,
                new_content=memory.content,
                changed_by_user_id=actor,
            )
        )

    def _record(
        self,
        ctx: WorkspaceContext,
        action: str,
        memory: Memory | MemorySuggestion,
        **details: object,
    ) -> None:
        target_type = "memory" if isinstance(memory, Memory) else "memory_suggestion"
        self._audit.record(
            action,
            actor_user_id=ctx.user_id,
            workspace_id=ctx.workspace_id,
            target_type=target_type,
            target_id=memory.id,
            # Never the content: conversations stay private (ADR 0016).
            details={"scope": memory.scope, "category": memory.category, **details},
        )

    async def _housekeeping(self, ctx: WorkspaceContext) -> None:
        """Expire old suggestions and memories past their date (cheap, indexed)."""
        now = utcnow()
        await self._repo.expire_suggestions(ctx.workspace_id, now)
        for memory in await self._repo.expire_memories(ctx.workspace_id, now):
            memory.status = MemoryStatus.EXPIRED.value
            self._revision(memory, RevisionType.EXPIRED, memory.content, None)

    # ------------------------------------------------------------- suggestions

    async def pending_suggestions(
        self, ctx: WorkspaceContext, *, conversation_id: uuid.UUID | None = None
    ) -> list[SuggestionInfo]:
        """The caller's own open suggestions (GetPendingMemorySuggestionsQuery)."""
        ctx.require(Permission.CONVERSATIONS_USE)
        await self._housekeeping(ctx)
        await self._session.commit()
        rows = await self._repo.open_suggestions_for(
            ctx.workspace_id, ctx.user_id, conversation_id=conversation_id, now=utcnow()
        )
        return await self._suggestion_infos(ctx, rows)

    async def review_queue(self, ctx: WorkspaceContext) -> list[SuggestionInfo]:
        """Workspace knowledge waiting for an approver (GetPendingOrganizationSuggestionsQuery)."""
        ctx.require(Permission.KNOWLEDGE_APPROVE)
        rows = await self._repo.review_queue(ctx.workspace_id, now=utcnow())
        return await self._suggestion_infos(ctx, rows)

    async def sent_for_review(self, ctx: WorkspaceContext) -> list[SuggestionInfo]:
        ctx.require(Permission.CONVERSATIONS_USE)
        rows = await self._repo.sent_for_review_by(ctx.workspace_id, ctx.user_id, now=utcnow())
        return await self._suggestion_infos(ctx, rows)

    async def remember(
        self,
        ctx: WorkspaceContext,
        suggestion_id: uuid.UUID,
        *,
        authority_level: AuthorityLevel | None = None,
        visibility: Visibility | None = None,
        expires_at: datetime | None = None,
        embedder: EmbeddingProvider | None = None,
    ) -> MemoryInfo:
        """Keep a suggestion as a memory (Save/Update User Memory, Save Organization Knowledge).

        What is kept is the suggestion exactly as offered (no hand edits). A
        suggestion that updates an existing memory replaces its text and keeps its
        history.

        Once stored, the memory is embedded with ``embedder`` (the workspace's
        embedding model) so it is recalled by meaning. That is best effort: if it
        fails, the next recall embeds it.
        """
        row = await self._owned_suggestion(ctx, suggestion_id)
        if row.scope == "feedback":
            raise ConflictError("Send corrections with the feedback endpoint.", code="not_a_memory")
        scope = MemoryScope(row.scope)
        if scope is MemoryScope.WORKSPACE and not ctx.can(Permission.KNOWLEDGE_APPROVE):
            raise PermissionDeniedError(
                "Only workspace admins can save knowledge for the whole workspace. "
                "You can send it to them for review instead.",
                code="knowledge_approval_required",
            )
        if row.expires_at <= utcnow():
            raise ConflictError("This suggestion has expired.", code="suggestion_expired")
        ensure_suggestion_transition(row.status, SuggestionStatus.APPROVED)
        text = clean_content(row.content)
        _ensure_not_sensitive(text)
        if expires_at is not None and expires_at <= utcnow():
            raise ValidationFailedError("Choose a date in the future.", code="invalid_expiry")

        owner = row.user_id if scope is MemoryScope.PERSONAL else None
        now = utcnow()
        target = None
        if row.updates_memory_id is not None:
            target = await self._repo.memory(
                ctx.workspace_id, row.updates_memory_id, for_update=True
            )
            if target is not None and target.status not in CURRENT:
                target = None
        if target is None:
            target = await self._repo.current_by_key(
                ctx.workspace_id, scope.value, row.memory_key, owner
            )

        if target is not None:
            previous = target.content
            target.content = text
            target.embedding = None  # the old text's meaning; re-embedded below
            target.embedding_model = None
            target.display_text = row.display_text
            target.normalized = normalize(text)
            target.status = MemoryStatus.ACTIVE.value
            target.category = row.category
            target.source_suggestion_id = row.id
            target.source_conversation_id = row.source_conversation_id
            target.source_message_id = row.source_message_id
            if scope is MemoryScope.WORKSPACE:
                target.approved_by_user_id = ctx.user_id
                target.approved_at = now
                if authority_level is not None:
                    target.authority_level = self._authority(authority_level).value
                if visibility is not None:
                    target.visibility = self._visibility(visibility).value
            if expires_at is not None:
                target.expires_at = expires_at
            await self._session.flush()  # bumps the version
            self._revision(target, RevisionType.UPDATED_FROM_CONVERSATION, previous, ctx.user_id)
            memory = target
            action = "memory.updated"
        else:
            limit = (
                MAX_PERSONAL_MEMORIES if scope is MemoryScope.PERSONAL else MAX_WORKSPACE_KNOWLEDGE
            )
            if await self._repo.count_current(ctx.workspace_id, scope.value, owner) >= limit:
                raise ConflictError(
                    "There's no room to remember more. Remove something you no longer need first.",
                    code="memory_limit_reached",
                )
            memory = Memory(
                id=uuid.uuid4(),
                workspace_id=ctx.workspace_id,
                scope=scope.value,
                owner_user_id=owner,
                category=ensure_category(scope, row.category),
                memory_key=row.memory_key,
                content=text,
                display_text=row.display_text,
                normalized=normalize(text),
                status=MemoryStatus.ACTIVE.value,
                visibility=(
                    Visibility.OWNER.value
                    if scope is MemoryScope.PERSONAL
                    else self._visibility(visibility or Visibility.WORKSPACE).value
                ),
                authority_level=(
                    None
                    if scope is MemoryScope.PERSONAL
                    else self._authority(authority_level or AuthorityLevel.APPROVED_RULE).value
                ),
                source_suggestion_id=row.id,
                source_conversation_id=row.source_conversation_id,
                source_message_id=row.source_message_id,
                created_by_user_id=row.user_id,
                approved_by_user_id=ctx.user_id,
                approved_at=now,
                expires_at=expires_at,
            )
            self._repo.add(memory)
            await self._session.flush()
            self._revision(memory, RevisionType.CREATED, None, ctx.user_id)
            action = "memory.saved" if scope is MemoryScope.PERSONAL else "knowledge.saved"

        row.status = SuggestionStatus.APPROVED.value
        row.decided_at = now
        row.decided_by_user_id = ctx.user_id
        await self._repo.supersede_open(
            ctx.workspace_id, row.scope, row.memory_key, owner=owner, keep=row.id, now=now
        )
        self._record(
            ctx,
            action,
            memory,
            version=memory.version,
            authority_level=memory.authority_level,
            proposed_by_other=row.user_id != ctx.user_id,
        )
        await self._session.commit()
        await self._session.refresh(memory)
        # After the commit, so no row lock is held during the provider call.
        if await embed_memories(self._repo, embedder, [memory]):
            await self._session.commit()
            await self._session.refresh(memory)
        return await self._info(ctx, memory)

    @staticmethod
    def _authority(level: AuthorityLevel) -> AuthorityLevel:
        if level not in APPROVED_AUTHORITY:
            raise ValidationFailedError(
                "Choose how this applies to the workspace.", code="invalid_authority"
            )
        return level

    @staticmethod
    def _visibility(visibility: Visibility) -> Visibility:
        if visibility is Visibility.OWNER:
            raise ValidationFailedError(
                "Workspace knowledge is shared with the workspace or its admins.",
                code="invalid_visibility",
            )
        return visibility

    async def dismiss(
        self, ctx: WorkspaceContext, suggestion_id: uuid.UUID, *, keep_existing: bool = False
    ) -> SuggestionInfo:
        """'Not now' (or 'Keep the existing memory', or an approver declining)."""
        row = await self._owned_suggestion(ctx, suggestion_id)
        declined = keep_existing or row.user_id != ctx.user_id
        target = SuggestionStatus.REJECTED if declined else SuggestionStatus.DISMISSED
        ensure_suggestion_transition(row.status, target)
        row.status = target.value
        row.decided_at = utcnow()
        row.decided_by_user_id = ctx.user_id
        self._record(ctx, "memory.suggestion_dismissed", row, outcome=target.value)
        await self._session.commit()
        return (await self._suggestion_infos(ctx, [row]))[0]

    async def request_review(
        self, ctx: WorkspaceContext, suggestion_id: uuid.UUID
    ) -> SuggestionInfo:
        """A member without approval rights sends workspace knowledge to approvers."""
        row = await self._owned_suggestion(ctx, suggestion_id)
        if row.user_id != ctx.user_id or row.scope != "workspace":
            raise NotFoundError("Suggestion not found.")
        if row.review_requested_at is None:
            if row.status != SuggestionStatus.PENDING_CONFIRMATION.value:
                raise ConflictError(
                    "This suggestion has already been handled.", code="suggestion_not_pending"
                )
            row.review_requested_at = utcnow()
            self._record(ctx, "knowledge.review_requested", row)
            await self._session.commit()
        return (await self._suggestion_infos(ctx, [row]))[0]

    # ----------------------------------------------------------------- memories

    async def personal_memories(
        self, ctx: WorkspaceContext, *, query: str | None = None, include_inactive: bool = False
    ) -> list[MemoryInfo]:
        """GetUserMemoriesQuery: only the caller's own, never anyone else's."""
        ctx.require(Permission.CONVERSATIONS_USE)
        await self._housekeeping(ctx)
        await self._session.commit()
        statuses = ("active", "expired") if include_inactive else CURRENT
        rows = await self._repo.personal(
            ctx.workspace_id, ctx.user_id, query=query, statuses=statuses
        )
        titles = await self._titles(ctx, [r.source_conversation_id for r in rows])
        return [memory_info(r, viewer=ctx.user_id, can_forget=True, titles=titles) for r in rows]

    async def workspace_knowledge(
        self, ctx: WorkspaceContext, *, query: str | None = None, include_inactive: bool = False
    ) -> list[MemoryInfo]:
        """GetOrganizationKnowledgeQuery: what this member may see of the workspace's knowledge."""
        ctx.require(Permission.CONVERSATIONS_USE)
        await self._housekeeping(ctx)
        await self._session.commit()
        statuses = ("active", "expired") if include_inactive else CURRENT
        rows = await self._repo.workspace_knowledge(
            ctx.workspace_id, visibilities=_visibilities(ctx), query=query, statuses=statuses
        )
        titles = await self._titles(ctx, [r.source_conversation_id for r in rows])
        can_forget = ctx.can(Permission.KNOWLEDGE_APPROVE)
        return [
            memory_info(r, viewer=ctx.user_id, can_forget=can_forget, titles=titles) for r in rows
        ]

    async def get(self, ctx: WorkspaceContext, memory_id: uuid.UUID) -> MemoryInfo:
        return await self._info(ctx, await self._memory(ctx, memory_id))

    async def forget(self, ctx: WorkspaceContext, memory_id: uuid.UUID) -> None:
        """DeleteUserMemoryCommand / DeleteOrganizationKnowledgeCommand.

        The memory and its revisions are deleted, so nothing about it can reach an
        answer again. The audit log keeps that it was forgotten, never the text.
        """
        memory = await self._memory(ctx, memory_id, for_update=True)
        if not self._may_forget(ctx, memory):
            raise PermissionDeniedError(
                "Only workspace admins can remove workspace knowledge.",
                code="knowledge_approval_required",
            )
        self._record(
            ctx,
            "memory.deleted" if memory.scope == "personal" else "knowledge.deleted",
            memory,
            version=memory.version,
        )
        await self._repo.delete_memory(memory)
        await self._session.commit()

    async def history(self, ctx: WorkspaceContext, memory_id: uuid.UUID) -> list[RevisionInfo]:
        """GetMemoryHistoryQuery."""
        memory = await self._memory(ctx, memory_id)
        rows = await self._repo.revisions(ctx.workspace_id, memory.id)
        return [revision_info(r, viewer=ctx.user_id) for r in rows]

    # ------------------------------------------------------------- lifecycle

    async def on_conversation_deleted(
        self, ctx: WorkspaceContext, conversation_id: uuid.UUID
    ) -> int:
        """Apply the retention rule to memories derived from a conversation being deleted.

        Runs inside the caller's transaction, before the conversation row goes. Open
        suggestions from it are deleted with it (foreign key). Returns how many
        memories were affected.
        """
        affected = 0
        for memory in await self._repo.derived_from(ctx.workspace_id, conversation_id):
            affected += 1
            if self._policy is SourceDeletionPolicy.FORGET:
                self._record(ctx, "memory.deleted", memory, reason="source_deleted")
                await self._repo.delete_memory(memory)
                continue
            # Kept: the member chose to remember it. Only the link to the conversation goes.
            memory.source_conversation_id = None
            memory.source_message_id = None
            self._record(ctx, "memory.source_removed", memory, policy=self._policy.value)
        return affected

    # ------------------------------------------------------------- activity

    async def activity(self, ctx: WorkspaceContext) -> ActivitySummary:
        """GetLearningActivityQuery: counts only, scoped to what the caller may see."""
        ctx.require(Permission.CONVERSATIONS_USE)
        personal = await self._repo.count_current(ctx.workspace_id, "personal", ctx.user_id)
        knowledge = len(
            await self._repo.workspace_knowledge(ctx.workspace_id, visibilities=_visibilities(ctx))
        )
        counts = await self._repo.suggestion_counts(ctx.workspace_id, ctx.user_id)
        suggestions: dict[str, dict[str, int]] = {}
        for (scope, status), n in counts.items():
            suggestions.setdefault(scope, {})[status] = n
        return ActivitySummary(
            personal_memories=personal,
            workspace_knowledge=knowledge,
            suggestions=suggestions,
            feedback_by_status={},
            feedback_by_category={},
            regressions_by_result={},
        )
