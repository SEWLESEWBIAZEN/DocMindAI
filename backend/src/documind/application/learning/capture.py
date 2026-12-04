"""Notice what a member says that may be worth remembering, or that corrects an answer.

Runs after a question is saved (the answer is already being generated in the
background, so this never delays it). Detection is rule-based and cheap; a
configured model may afterwards rewrite what was noticed more concisely, in the
background, with the workspace's own AI provider (BYOK). Anything that fails
here is logged and skipped: the conversation is never affected.

Pipeline: detect -> filter sensitive -> skip duplicates and things already
remembered or turned down -> link updates of existing memories -> save as a
suggestion awaiting the member's choice. Nothing here makes a memory: only the
member (or, for the workspace, an approver) does, by choosing "Remember".
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import AuditRecorder, audit_repository, utcnow
from documind.application.learning.extraction import StatementRefiner
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.learning.corrections import DetectedCorrection, detect_correction
from documind.domain.learning.detection import DetectedStatement, detect
from documind.domain.learning.models import (
    MAX_PERSONAL_MEMORIES,
    MAX_WORKSPACE_KNOWLEDGE,
    SUGGESTION_TTL_DAYS,
    MemoryScope,
    SuggestionStatus,
)
from documind.domain.learning.sensitive import find_sensitive
from documind.domain.learning.text import normalize, similarity
from documind.infrastructure.database.models import (
    Conversation,
    Memory,
    MemorySuggestion,
    Message,
    MessageCitation,
)
from documind.infrastructure.database.repositories.learning import LearningRepository

logger = logging.getLogger(__name__)

#: Above this similarity two statements say the same thing.
DUPLICATE_SIMILARITY = 0.8
#: Turned-down suggestions are not offered again for this long.
DEDUP_WINDOW_DAYS = 180
CORRECTION_MAX_CHARS = 2000
ANSWER_EXCERPT_CHARS = 1500
#: Background rewording tasks, held so they aren't garbage-collected mid-run.
_BACKGROUND: set[asyncio.Task[None]] = set()


@dataclass(frozen=True, slots=True)
class PreviousAnswer:
    message: Message
    question: str
    cited_document_ids: tuple[uuid.UUID, ...]


class LearningCapture:
    def __init__(
        self,
        session: AsyncSession,
        *,
        enabled: bool = True,
        refiner: StatementRefiner | None = None,
        session_factory: Callable[[], AsyncSession] | None = None,
    ) -> None:
        self._session = session
        self._repo = LearningRepository(session)
        self._audit = AuditRecorder(audit_repository(session))
        self._enabled = enabled
        self._refiner = refiner
        self._sessions = session_factory

    async def previous_answer(self, conversation: Conversation) -> PreviousAnswer | None:
        """The latest finished answer in the conversation, before the new question."""
        answer = (
            await self._session.execute(
                select(Message)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.workspace_id == conversation.workspace_id,
                    Message.role == "assistant",
                    Message.status == "completed",
                    Message.superseded_at.is_(None),
                )
                .order_by(Message.sequence.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if answer is None or answer.reply_to_id is None:
            return None
        question = (
            await self._session.execute(
                select(Message.content).where(
                    Message.id == answer.reply_to_id,
                    Message.workspace_id == conversation.workspace_id,
                )
            )
        ).scalar_one_or_none()
        cited = (
            await self._session.execute(
                select(MessageCitation.document_id).where(
                    MessageCitation.message_id == answer.id,
                    MessageCitation.workspace_id == conversation.workspace_id,
                    MessageCitation.document_id.is_not(None),
                )
            )
        ).scalars()
        return PreviousAnswer(answer, question or "", tuple(dict.fromkeys(d for d in cited if d)))

    async def capture(
        self,
        ctx: WorkspaceContext,
        conversation: Conversation,
        message: Message,
        previous: PreviousAnswer | None,
    ) -> list[uuid.UUID]:
        """Save suggestions noticed in ``message``. Never raises."""
        if not self._enabled or ctx.public_only or message.role != "user":
            return []
        try:
            created = await self._capture(ctx, conversation, message, previous)
            await self._session.commit()
        except Exception:
            logger.exception("noticing what to remember failed; skipped")
            await self._session.rollback()
            return []
        if created and self._refiner is not None and self._sessions is not None:
            refiner, sessions = self._refiner, self._sessions
            task = asyncio.create_task(
                _refine_in_background(refiner, sessions, ctx.workspace_id, created),
                name=f"memory-refine-{message.id}",
            )
            _BACKGROUND.add(task)
            task.add_done_callback(_BACKGROUND.discard)
        return created

    async def _capture(
        self,
        ctx: WorkspaceContext,
        conversation: Conversation,
        message: Message,
        previous: PreviousAnswer | None,
    ) -> list[uuid.UUID]:
        created: list[uuid.UUID] = []
        for statement in detect(message.content):
            row = await self._validated(ctx, statement, conversation, message)
            if row is None:
                continue
            if await self._save(row):
                created.append(row.id)
        if previous is not None:
            correction = detect_correction(
                message.content, previous.question, previous.message.content
            )
            if correction is not None and find_sensitive(message.content) is None:
                row = self._correction(ctx, correction, conversation, message, previous)
                if await self._save(row):
                    created.append(row.id)
        if created:
            self._audit.record(
                "learning.suggestions_detected",
                actor_user_id=ctx.user_id,
                workspace_id=ctx.workspace_id,
                target_type="conversation",
                target_id=conversation.id,
                details={"count": len(created), "message_id": str(message.id)},
            )
        return created

    async def _save(self, row: MemorySuggestion) -> bool:
        try:
            async with self._session.begin_nested():
                self._repo.add(row)
                await self._session.flush()
        except IntegrityError:
            return False  # already noticed for this message (idempotent re-run)
        return True

    async def _validated(
        self,
        ctx: WorkspaceContext,
        statement: DetectedStatement,
        conversation: Conversation,
        message: Message,
    ) -> MemorySuggestion | None:
        if find_sensitive(statement.content) is not None:
            return None
        personal = statement.scope is MemoryScope.PERSONAL
        owner = ctx.user_id if personal else None
        normalized = normalize(statement.content)
        now = utcnow()

        # Already remembered (or nearly word for word): nothing to offer.
        existing = await self._current(ctx, statement.scope, owner)
        for memory in existing:
            if memory.normalized == normalized or (
                similarity(memory.content, statement.content) >= DUPLICATE_SIMILARITY
            ):
                return None
        limit = MAX_PERSONAL_MEMORIES if personal else MAX_WORKSPACE_KNOWLEDGE
        if len(existing) >= limit:
            return None

        # Offered recently (open, turned down or already answered): don't ask again.
        since = now - timedelta(days=DEDUP_WINDOW_DAYS)
        for key, text, _status in await self._repo.recent_suggestion_texts(
            ctx.workspace_id, ctx.user_id, statement.scope.value, since=since
        ):
            if text == normalized or (
                key == statement.key and similarity(text, normalized) >= DUPLICATE_SIMILARITY
            ):
                return None

        updates = next((m for m in existing if m.memory_key == statement.key), None)
        return MemorySuggestion(
            id=uuid.uuid4(),
            workspace_id=ctx.workspace_id,
            user_id=ctx.user_id,
            scope=statement.scope.value,
            category=statement.category,
            memory_key=statement.key,
            content=statement.content,
            display_text=statement.display,
            normalized=normalized,
            confidence=statement.confidence,
            status=SuggestionStatus.PENDING_CONFIRMATION.value,
            origin="explicit" if statement.explicit else "detected",
            updates_memory_id=updates.id if updates is not None else None,
            source_conversation_id=conversation.id,
            source_message_id=message.id,
            expires_at=now + timedelta(days=SUGGESTION_TTL_DAYS),
        )

    async def _current(
        self, ctx: WorkspaceContext, scope: MemoryScope, owner: uuid.UUID | None
    ) -> list[Memory]:
        if scope is MemoryScope.PERSONAL and owner is not None:
            return await self._repo.personal(ctx.workspace_id, owner)
        return await self._repo.workspace_knowledge(
            ctx.workspace_id, visibilities=("workspace", "admins")
        )

    def _correction(
        self,
        ctx: WorkspaceContext,
        correction: DetectedCorrection,
        conversation: Conversation,
        message: Message,
        previous: PreviousAnswer,
    ) -> MemorySuggestion:
        text = " ".join(message.content.split())[:CORRECTION_MAX_CHARS]
        return MemorySuggestion(
            id=uuid.uuid4(),
            workspace_id=ctx.workspace_id,
            user_id=ctx.user_id,
            scope="feedback",
            category=correction.failure_category.value,
            memory_key="correction",
            content=text,
            display_text=text,
            normalized=normalize(text),
            confidence=correction.confidence,
            status=SuggestionStatus.PENDING_CONFIRMATION.value,
            origin="detected",
            source_conversation_id=conversation.id,
            source_message_id=message.id,
            details={
                "failure_category": correction.failure_category.value,
                "capability": correction.capability.value,
                "expected_behavior": correction.expected_behavior,
                "expected_facts": list(correction.expected_facts),
                "answer_message_id": str(previous.message.id),
                "question": previous.question[:CORRECTION_MAX_CHARS],
                "answer_excerpt": previous.message.content[:ANSWER_EXCERPT_CHARS],
                "document_ids": [str(d) for d in previous.cited_document_ids],
                "prompt_version": previous.message.prompt_version,
                "model": previous.message.model,
            },
            expires_at=utcnow() + timedelta(days=SUGGESTION_TTL_DAYS),
        )


async def _refine_in_background(
    refiner: StatementRefiner,
    sessions: Callable[[], AsyncSession],
    workspace_id: uuid.UUID,
    suggestion_ids: list[uuid.UUID],
) -> None:
    """Ask the workspace's model to tighten the wording. Best effort, never required."""
    try:
        async with sessions() as session:
            repo = LearningRepository(session)
            for sid in suggestion_ids:
                row = await repo.suggestion(workspace_id, sid, for_update=True)
                if row is None or row.scope == "feedback" or row.status != "pending_confirmation":
                    continue
                better = await refiner.refine(
                    row.content, scope=row.scope, category=row.category, source_id=row.id
                )
                if better and find_sensitive(better) is None and better != row.content:
                    row.content = better
                    row.normalized = normalize(better)
                    row.origin = "model"
            await session.commit()
    except Exception:
        logger.warning("rewording a suggestion failed; kept the original", exc_info=True)
