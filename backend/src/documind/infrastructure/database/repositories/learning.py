"""Queries for conversational memory (ADR 0043). Every query is workspace-scoped."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, Select, and_, delete, false, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from documind.infrastructure.database.models import (
    Conversation,
    LearningFeedback,
    Memory,
    MemoryRevision,
    MemorySuggestion,
    RegressionCase,
)

OPEN = ("detected", "validating", "pending_confirmation")
CURRENT = ("active",)


def _search(stmt: Select[Memory], query: str | None) -> Select[Memory]:
    if query:
        like = f"%{query.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(Memory.content).like(like), Memory.category.like(like)))
    return stmt


class LearningRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # ------------------------------------------------------------- suggestions

    def add(self, row: object) -> None:
        self._s.add(row)

    async def suggestion(
        self, workspace_id: uuid.UUID, suggestion_id: uuid.UUID, *, for_update: bool = False
    ) -> MemorySuggestion | None:
        stmt = select(MemorySuggestion).where(
            MemorySuggestion.workspace_id == workspace_id, MemorySuggestion.id == suggestion_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._s.execute(stmt)).scalar_one_or_none()

    async def open_suggestions_for(
        self,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        conversation_id: uuid.UUID | None = None,
        now: datetime,
    ) -> list[MemorySuggestion]:
        """A member's own open suggestions (personal, workspace not yet sent, corrections)."""
        stmt = (
            select(MemorySuggestion)
            .where(
                MemorySuggestion.workspace_id == workspace_id,
                MemorySuggestion.user_id == user_id,
                MemorySuggestion.status.in_(OPEN),
                MemorySuggestion.review_requested_at.is_(None),
                MemorySuggestion.expires_at > now,
            )
            .order_by(MemorySuggestion.created_at.desc())
            .limit(50)
        )
        if conversation_id is not None:
            stmt = stmt.where(MemorySuggestion.source_conversation_id == conversation_id)
        return list((await self._s.execute(stmt)).scalars())

    async def review_queue(
        self, workspace_id: uuid.UUID, *, now: datetime
    ) -> list[MemorySuggestion]:
        """Workspace knowledge members sent for an approver's review."""
        stmt = (
            select(MemorySuggestion)
            .where(
                MemorySuggestion.workspace_id == workspace_id,
                MemorySuggestion.scope == "workspace",
                MemorySuggestion.status.in_(OPEN),
                MemorySuggestion.review_requested_at.is_not(None),
                MemorySuggestion.expires_at > now,
            )
            .order_by(MemorySuggestion.review_requested_at)
            .limit(100)
        )
        return list((await self._s.execute(stmt)).scalars())

    async def sent_for_review_by(
        self, workspace_id: uuid.UUID, user_id: uuid.UUID, *, now: datetime
    ) -> list[MemorySuggestion]:
        stmt = select(MemorySuggestion).where(
            MemorySuggestion.workspace_id == workspace_id,
            MemorySuggestion.user_id == user_id,
            MemorySuggestion.status.in_(OPEN),
            MemorySuggestion.review_requested_at.is_not(None),
            MemorySuggestion.expires_at > now,
        )
        return list((await self._s.execute(stmt)).scalars())

    async def recent_suggestion_texts(
        self, workspace_id: uuid.UUID, user_id: uuid.UUID, scope: str, *, since: datetime
    ) -> list[tuple[str, str, str]]:
        """(memory_key, normalized, status) of recent suggestions, open or answered, for dedup."""
        stmt = select(
            MemorySuggestion.memory_key, MemorySuggestion.normalized, MemorySuggestion.status
        ).where(
            MemorySuggestion.workspace_id == workspace_id,
            MemorySuggestion.scope == scope,
            MemorySuggestion.created_at >= since,
            or_(MemorySuggestion.user_id == user_id, MemorySuggestion.scope == "workspace"),
        )
        return [tuple(r) for r in (await self._s.execute(stmt)).all()]  # type: ignore[misc]

    async def expire_suggestions(self, workspace_id: uuid.UUID, now: datetime) -> int:
        result = await self._s.execute(
            update(MemorySuggestion)
            .where(
                MemorySuggestion.workspace_id == workspace_id,
                MemorySuggestion.status.in_(OPEN),
                MemorySuggestion.expires_at <= now,
            )
            .values(status="expired", updated_at=now)
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def supersede_open(
        self,
        workspace_id: uuid.UUID,
        scope: str,
        memory_key: str,
        *,
        owner: uuid.UUID | None,
        keep: uuid.UUID,
        now: datetime,
    ) -> None:
        """Other open suggestions about the same thing are answered by this decision."""
        stmt = (
            update(MemorySuggestion)
            .where(
                MemorySuggestion.workspace_id == workspace_id,
                MemorySuggestion.scope == scope,
                MemorySuggestion.memory_key == memory_key,
                MemorySuggestion.status.in_(OPEN),
                MemorySuggestion.id != keep,
            )
            .values(status="superseded", updated_at=now)
        )
        if owner is not None:
            stmt = stmt.where(MemorySuggestion.user_id == owner)
        await self._s.execute(stmt)

    # ------------------------------------------------------------- memories

    async def memory(
        self, workspace_id: uuid.UUID, memory_id: uuid.UUID, *, for_update: bool = False
    ) -> Memory | None:
        stmt = select(Memory).where(Memory.workspace_id == workspace_id, Memory.id == memory_id)
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._s.execute(stmt)).scalar_one_or_none()

    async def current_by_key(
        self, workspace_id: uuid.UUID, scope: str, memory_key: str, owner: uuid.UUID | None
    ) -> Memory | None:
        stmt = select(Memory).where(
            Memory.workspace_id == workspace_id,
            Memory.scope == scope,
            Memory.memory_key == memory_key,
            Memory.status.in_(CURRENT),
        )
        stmt = stmt.where(
            Memory.owner_user_id == owner if owner is not None else Memory.owner_user_id.is_(None)
        )
        return (await self._s.execute(stmt.with_for_update())).scalar_one_or_none()

    async def personal(
        self,
        workspace_id: uuid.UUID,
        owner: uuid.UUID,
        *,
        query: str | None = None,
        statuses: Sequence[str] = CURRENT,
        limit: int = 200,
    ) -> list[Memory]:
        stmt = (
            select(Memory)
            .options(defer(Memory.embedding))
            .where(
                Memory.workspace_id == workspace_id,
                Memory.scope == "personal",
                Memory.owner_user_id == owner,
                Memory.status.in_(statuses),
            )
            .order_by(Memory.updated_at.desc())
            .limit(limit)
        )
        return list((await self._s.execute(_search(stmt, query))).scalars())

    async def workspace_knowledge(
        self,
        workspace_id: uuid.UUID,
        *,
        visibilities: Sequence[str],
        query: str | None = None,
        statuses: Sequence[str] = CURRENT,
        limit: int = 500,
    ) -> list[Memory]:
        stmt = (
            select(Memory)
            .options(defer(Memory.embedding))
            .where(
                Memory.workspace_id == workspace_id,
                Memory.scope == "workspace",
                Memory.visibility.in_(visibilities),
                Memory.status.in_(statuses),
            )
            .order_by(Memory.updated_at.desc())
            .limit(limit)
        )
        return list((await self._s.execute(_search(stmt, query))).scalars())

    async def count_current(
        self, workspace_id: uuid.UUID, scope: str, owner: uuid.UUID | None
    ) -> int:
        stmt = select(func.count()).where(
            Memory.workspace_id == workspace_id,
            Memory.scope == scope,
            Memory.status.in_(CURRENT),
        )
        if owner is not None:
            stmt = stmt.where(Memory.owner_user_id == owner)
        return int((await self._s.execute(stmt)).scalar_one())

    async def expire_memories(self, workspace_id: uuid.UUID, now: datetime) -> list[Memory]:
        stmt = (
            select(Memory)
            .where(
                Memory.workspace_id == workspace_id,
                Memory.status == "active",
                Memory.expires_at.is_not(None),
                Memory.expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
        return list((await self._s.execute(stmt)).scalars())

    async def mark_used(self, ids: Sequence[uuid.UUID], now: datetime) -> None:
        if ids:
            await self._s.execute(
                update(Memory)
                .where(Memory.id.in_(list(ids)))
                # Using a memory doesn't change it: keep updated_at as it was.
                .values(
                    use_count=Memory.use_count + 1,
                    last_used_at=now,
                    updated_at=Memory.updated_at,
                )
                .execution_options(synchronize_session=False)
            )

    # ----------------------------------------------------------------- recall by meaning

    @staticmethod
    def _recallable(
        workspace_id: uuid.UUID,
        *,
        owner: uuid.UUID | None,
        visibilities: Sequence[str],
        now: datetime,
    ) -> tuple[ColumnElement[bool], ...]:
        """Active, unexpired memories this asker may have recalled: their own personal
        memories (``owner``; None in public contexts) and visible workspace knowledge."""
        personal = (
            and_(Memory.scope == "personal", Memory.owner_user_id == owner)
            if owner is not None
            else false()
        )
        knowledge = and_(Memory.scope == "workspace", Memory.visibility.in_(list(visibilities)))
        return (
            Memory.workspace_id == workspace_id,
            Memory.status == "active",
            or_(Memory.expires_at.is_(None), Memory.expires_at > now),
            or_(personal, knowledge),
        )

    async def nearest_memories(
        self,
        workspace_id: uuid.UUID,
        vector: Sequence[float],
        *,
        model: str,
        owner: uuid.UUID | None,
        visibilities: Sequence[str],
        now: datetime,
        limit: int,
    ) -> list[tuple[Memory, float]]:
        """Recallable memories closest in meaning to ``vector``, with cosine similarity.

        An exact scan: a member has at most a few hundred memories, already narrowed
        by workspace and owner, so no approximate index is needed (or wanted: a
        filtered approximate scan could silently miss rows).
        """
        distance = Memory.embedding.cosine_distance(list(vector)).label("distance")
        stmt = (
            select(Memory, distance)
            .options(defer(Memory.embedding))
            .where(
                *self._recallable(workspace_id, owner=owner, visibilities=visibilities, now=now),
                Memory.embedding.is_not(None),
                Memory.embedding_model == model,
            )
            .order_by(distance)
            .limit(limit)
        )
        return [(m, 1.0 - float(d)) for m, d in (await self._s.execute(stmt)).all()]

    async def memories_to_embed(
        self,
        workspace_id: uuid.UUID,
        *,
        model: str,
        owner: uuid.UUID | None,
        visibilities: Sequence[str],
        now: datetime,
        limit: int,
    ) -> list[Memory]:
        """Recallable memories with no vector from ``model`` yet (new, or the
        workspace's embedding model changed)."""
        stmt = (
            select(Memory)
            .options(defer(Memory.embedding))
            .where(
                *self._recallable(workspace_id, owner=owner, visibilities=visibilities, now=now),
                or_(Memory.embedding.is_(None), Memory.embedding_model.is_distinct_from(model)),
            )
            .order_by(Memory.updated_at.desc())
            .limit(limit)
        )
        return list((await self._s.execute(stmt)).scalars())

    async def recallable_by_category(
        self,
        workspace_id: uuid.UUID,
        owner: uuid.UUID,
        categories: Sequence[str],
        *,
        now: datetime,
    ) -> list[Memory]:
        """The owner's active personal memories in ``categories`` (answer preferences)."""
        stmt = (
            select(Memory)
            .options(defer(Memory.embedding))
            .where(
                *self._recallable(workspace_id, owner=owner, visibilities=(), now=now),
                Memory.scope == "personal",
                Memory.category.in_(list(categories)),
            )
            .order_by(Memory.updated_at.desc())
        )
        return list((await self._s.execute(stmt)).scalars())

    async def set_embedding(self, memory: Memory, vector: Sequence[float], model: str) -> None:
        """Store a vector for ``memory`` exactly as it is now. Not a change to the
        memory: its version and updated_at stay, and if its content changed in the
        meantime (another version), nothing is written."""
        await self._s.execute(
            update(Memory)
            .where(
                Memory.id == memory.id,
                Memory.workspace_id == memory.workspace_id,
                Memory.version == memory.version,
            )
            .values(embedding=list(vector), embedding_model=model, updated_at=Memory.updated_at)
            .execution_options(synchronize_session=False)
        )

    async def derived_from(
        self, workspace_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> list[Memory]:
        stmt = select(Memory).where(
            Memory.workspace_id == workspace_id, Memory.source_conversation_id == conversation_id
        )
        return list((await self._s.execute(stmt.with_for_update())).scalars())

    async def delete_memory(self, memory: Memory) -> None:
        await self._s.execute(
            delete(Memory).where(Memory.id == memory.id, Memory.workspace_id == memory.workspace_id)
        )

    async def revisions(
        self, workspace_id: uuid.UUID, memory_id: uuid.UUID
    ) -> list[MemoryRevision]:
        stmt = (
            select(MemoryRevision)
            .where(
                MemoryRevision.workspace_id == workspace_id, MemoryRevision.memory_id == memory_id
            )
            .order_by(MemoryRevision.created_at.desc(), MemoryRevision.version.desc())
        )
        return list((await self._s.execute(stmt)).scalars())

    async def accessible_conversations(
        self, workspace_id: uuid.UUID, user_id: uuid.UUID, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        """Titles of the given conversations that this member may open (their own)."""
        wanted = [i for i in set(ids) if i is not None]
        if not wanted:
            return {}
        stmt = select(Conversation.id, Conversation.title).where(
            Conversation.workspace_id == workspace_id,
            Conversation.created_by_user_id == user_id,
            Conversation.id.in_(wanted),
        )
        return {row[0]: row[1] for row in (await self._s.execute(stmt)).all()}

    # ------------------------------------------------------------- feedback

    async def feedback(
        self, workspace_id: uuid.UUID, feedback_id: uuid.UUID, *, for_update: bool = False
    ) -> LearningFeedback | None:
        stmt = select(LearningFeedback).where(
            LearningFeedback.workspace_id == workspace_id, LearningFeedback.id == feedback_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._s.execute(stmt)).scalar_one_or_none()

    async def feedback_for_message(
        self, workspace_id: uuid.UUID, message_id: uuid.UUID, user_id: uuid.UUID
    ) -> LearningFeedback | None:
        stmt = select(LearningFeedback).where(
            LearningFeedback.workspace_id == workspace_id,
            LearningFeedback.source_message_id == message_id,
            LearningFeedback.user_id == user_id,
        )
        return (await self._s.execute(stmt.with_for_update())).scalar_one_or_none()

    async def feedback_page(
        self,
        workspace_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None,
        status: str | None,
        offset: int,
        limit: int,
    ) -> tuple[list[LearningFeedback], int]:
        where = [LearningFeedback.workspace_id == workspace_id]
        if user_id is not None:
            where.append(LearningFeedback.user_id == user_id)
        if status:
            where.append(LearningFeedback.status == status)
        total = int((await self._s.execute(select(func.count()).where(*where))).scalar_one())
        stmt = (
            select(LearningFeedback)
            .where(*where)
            .order_by(LearningFeedback.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return list((await self._s.execute(stmt)).scalars()), total

    async def regression(
        self, workspace_id: uuid.UUID, case_id: uuid.UUID, *, for_update: bool = False
    ) -> RegressionCase | None:
        stmt = select(RegressionCase).where(
            RegressionCase.workspace_id == workspace_id, RegressionCase.id == case_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._s.execute(stmt)).scalar_one_or_none()

    async def regressions_for(
        self, workspace_id: uuid.UUID, feedback_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[RegressionCase]]:
        if not feedback_ids:
            return {}
        stmt = (
            select(RegressionCase)
            .where(
                RegressionCase.workspace_id == workspace_id,
                RegressionCase.feedback_id.in_(list(feedback_ids)),
            )
            .order_by(RegressionCase.created_at)
        )
        out: dict[uuid.UUID, list[RegressionCase]] = {}
        for row in (await self._s.execute(stmt)).scalars():
            out.setdefault(row.feedback_id, []).append(row)
        return out

    async def regressions(
        self, workspace_id: uuid.UUID, *, statuses: Sequence[str]
    ) -> list[RegressionCase]:
        stmt = (
            select(RegressionCase)
            .where(RegressionCase.workspace_id == workspace_id, RegressionCase.status.in_(statuses))
            .order_by(RegressionCase.created_at)
        )
        return list((await self._s.execute(stmt)).scalars())

    # ------------------------------------------------------------- analytics

    async def suggestion_counts(
        self, workspace_id: uuid.UUID, user_id: uuid.UUID | None
    ) -> dict[tuple[str, str], int]:
        stmt = (
            select(MemorySuggestion.scope, MemorySuggestion.status, func.count())
            .where(MemorySuggestion.workspace_id == workspace_id)
            .group_by(MemorySuggestion.scope, MemorySuggestion.status)
        )
        if user_id is not None:
            stmt = stmt.where(MemorySuggestion.user_id == user_id)
        return {(r[0], r[1]): int(r[2]) for r in (await self._s.execute(stmt)).all()}
