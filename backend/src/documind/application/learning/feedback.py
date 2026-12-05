"""Corrections of answers as engineering evidence (ADR 0043, phase 3).

User correction -> feedback record -> failure classification -> regression
proposal -> reviewer approval -> run against the current pipeline -> result.

* A correction becomes a record only when the member chooses to send it (the
  card offered after they correct an answer, or the explicit endpoint). Their
  conversations stay private otherwise (ADR 0016).
* Reviewing needs ``learning.review``; members only ever see their own records.
* Nothing here changes prompts, policies or models. A record is evidence; a
  regression case is a check that runs only after a reviewer approves it, and it
  re-checks document access each time it runs.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.identity.common import (
    AuditRecorder,
    RequestMeta,
    audit_repository,
    utcnow,
)
from documind.application.learning.views import (
    FeedbackInfo,
    RegressionInfo,
    feedback_info,
    regression_info,
)
from documind.application.rag.orchestrator import RAGOrchestrator
from documind.domain.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    ValidationFailedError,
)
from documind.domain.identity.permissions import Permission
from documind.domain.identity.policies import WorkspaceContext
from documind.domain.learning.corrections import capability_of, classify, expected_facts
from documind.domain.learning.models import (
    FailureCategory,
    FeedbackStatus,
    RegressionResult,
    RegressionStatus,
    SuggestionStatus,
    ensure_feedback_transition,
    ensure_suggestion_transition,
)
from documind.domain.learning.sensitive import find_sensitive
from documind.domain.learning.text import normalize
from documind.infrastructure.database.models import (
    Conversation,
    LearningFeedback,
    Message,
    MessageCitation,
    RegressionCase,
)
from documind.infrastructure.database.repositories.learning import LearningRepository

CORRECTION_MAX = 2000
ANSWER_EXCERPT = 1500
MAX_FACTS = 10


def _clean_facts(facts: list[str] | tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for fact in facts:
        text = " ".join(str(fact).split())[:200]
        if text and text.casefold() not in {f.casefold() for f in out}:
            out.append(text)
    return out[:MAX_FACTS]


def contains_fact(answer: str, fact: str) -> bool:
    """Case- and punctuation-insensitive containment, on word boundaries."""
    hay = f" {normalize(answer)} "
    needle = normalize(fact)
    return bool(needle) and re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", hay) is not None


class FeedbackService:
    def __init__(self, session: AsyncSession, meta: RequestMeta | None = None) -> None:
        self._session = session
        self._repo = LearningRepository(session)
        self._audit = AuditRecorder(audit_repository(session), meta or RequestMeta())

    # ----------------------------------------------------------------- helpers

    def _record(self, ctx: WorkspaceContext, action: str, target: Any, **details: object) -> None:
        self._audit.record(
            action,
            actor_user_id=ctx.user_id,
            workspace_id=ctx.workspace_id,
            target_type="learning_feedback"
            if isinstance(target, LearningFeedback)
            else "regression_case",
            target_id=target.id,
            details=dict(details),
        )

    async def _info(self, ctx: WorkspaceContext, row: LearningFeedback) -> FeedbackInfo:
        regressions = (
            await self._repo.regressions_for(ctx.workspace_id, [row.id])
            if ctx.can(Permission.LEARNING_REVIEW)
            else {}
        )
        return feedback_info(row, viewer=ctx.user_id, regressions=regressions.get(row.id, []))

    async def _visible(
        self, ctx: WorkspaceContext, feedback_id: uuid.UUID, *, for_update: bool = False
    ) -> LearningFeedback:
        ctx.require(Permission.CONVERSATIONS_USE)
        row = await self._repo.feedback(ctx.workspace_id, feedback_id, for_update=for_update)
        if row is None or not (row.user_id == ctx.user_id or ctx.can(Permission.LEARNING_REVIEW)):
            raise NotFoundError("Feedback not found.")
        return row

    async def _store(
        self,
        ctx: WorkspaceContext,
        *,
        answer: Message,
        question: str,
        correction: str,
        failure_category: str,
        capability: str,
        expected_behavior: str,
        facts: list[str],
        documents: list[str],
    ) -> LearningFeedback:
        if find_sensitive(correction) is not None:
            raise ValidationFailedError(
                "Your correction looks like it contains a password or key. Remove it and "
                "try again.",
                code="sensitive_feedback",
            )
        existing = await self._repo.feedback_for_message(ctx.workspace_id, answer.id, ctx.user_id)
        row = existing or LearningFeedback(
            id=uuid.uuid4(), workspace_id=ctx.workspace_id, user_id=ctx.user_id
        )
        row.capability = capability
        row.failure_category = failure_category
        row.correction = correction[:CORRECTION_MAX]
        row.expected_behavior = expected_behavior
        row.expected_facts = facts
        row.question = question[:CORRECTION_MAX]
        row.answer_excerpt = answer.content[:ANSWER_EXCERPT]
        row.source_document_ids = documents
        row.source_conversation_id = answer.conversation_id
        row.source_message_id = answer.id
        row.prompt_version = answer.prompt_version
        row.model = answer.model
        if existing is None:
            row.status = FeedbackStatus.NEW.value
            self._repo.add(row)
        await self._session.flush()
        self._record(
            ctx,
            "feedback.submitted",
            row,
            failure_category=failure_category,
            capability=capability,
            updated=existing is not None,
        )
        return row

    async def _answer_of_member(
        self, ctx: WorkspaceContext, conversation_id: uuid.UUID, message_id: uuid.UUID
    ) -> tuple[Message, str, list[str]]:
        """A finished answer in one of the caller's own conversations, its question and sources."""
        owned = (
            await self._session.execute(
                select(Conversation.id).where(
                    Conversation.id == conversation_id,
                    Conversation.workspace_id == ctx.workspace_id,
                    Conversation.created_by_user_id == ctx.user_id,
                )
            )
        ).scalar_one_or_none()
        answer = None
        if owned is not None:
            answer = (
                await self._session.execute(
                    select(Message).where(
                        Message.id == message_id,
                        Message.conversation_id == conversation_id,
                        Message.workspace_id == ctx.workspace_id,
                        Message.role == "assistant",
                    )
                )
            ).scalar_one_or_none()
        if answer is None:
            raise NotFoundError("Answer not found.")
        question = ""
        if answer.reply_to_id is not None:
            question = (
                await self._session.execute(
                    select(Message.content).where(
                        Message.id == answer.reply_to_id,
                        Message.workspace_id == ctx.workspace_id,
                    )
                )
            ).scalar_one_or_none() or ""
        cited = (
            await self._session.execute(
                select(MessageCitation.document_id).where(
                    MessageCitation.message_id == answer.id,
                    MessageCitation.workspace_id == ctx.workspace_id,
                    MessageCitation.document_id.is_not(None),
                )
            )
        ).scalars()
        return answer, question, [str(d) for d in dict.fromkeys(cited) if d]

    # ----------------------------------------------------------------- members

    async def send_detected(self, ctx: WorkspaceContext, suggestion_id: uuid.UUID) -> FeedbackInfo:
        """The member chose "Send correction" on a correction the assistant noticed."""
        ctx.require(Permission.CONVERSATIONS_USE)
        suggestion = await self._repo.suggestion(ctx.workspace_id, suggestion_id, for_update=True)
        if (
            suggestion is None
            or suggestion.user_id != ctx.user_id
            or suggestion.scope != "feedback"
        ):
            raise NotFoundError("Suggestion not found.")
        ensure_suggestion_transition(suggestion.status, SuggestionStatus.APPROVED)
        details = suggestion.details or {}
        answer_id = uuid.UUID(str(details.get("answer_message_id")))
        answer, question, documents = await self._answer_of_member(
            ctx, suggestion.source_conversation_id, answer_id
        )
        row = await self._store(
            ctx,
            answer=answer,
            question=question,
            correction=suggestion.content,
            failure_category=str(details.get("failure_category") or FailureCategory.OTHER.value),
            capability=str(details.get("capability") or capability_of(question).value),
            expected_behavior=str(details.get("expected_behavior") or ""),
            facts=_clean_facts(list(details.get("expected_facts") or [])),
            documents=documents,
        )
        suggestion.status = SuggestionStatus.APPROVED.value
        suggestion.decided_at = utcnow()
        suggestion.decided_by_user_id = ctx.user_id
        await self._session.commit()
        return await self._info(ctx, row)

    async def submit(
        self,
        ctx: WorkspaceContext,
        *,
        conversation_id: uuid.UUID,
        message_id: uuid.UUID,
        correction: str,
        expected: list[str] | None = None,
        failure_category: FailureCategory | None = None,
    ) -> FeedbackInfo:
        """SubmitLearningFeedbackCommand: a member reports what was wrong with an answer."""
        ctx.require(Permission.CONVERSATIONS_USE)
        text = " ".join(correction.split())
        if not text:
            raise ValidationFailedError("Say what was wrong or missing.", code="empty_feedback")
        answer, question, documents = await self._answer_of_member(ctx, conversation_id, message_id)
        facts = _clean_facts(expected if expected is not None else list(expected_facts(text)))
        category = failure_category or classify(text, question, answer.content)
        row = await self._store(
            ctx,
            answer=answer,
            question=question,
            correction=text,
            failure_category=category.value,
            capability=capability_of(question).value,
            expected_behavior=(
                "The answer should include " + ", ".join(f'"{f}"' for f in facts) + "."
                if facts
                else "The answer should reflect the member's correction."
            ),
            facts=facts,
            documents=documents,
        )
        await self._session.commit()
        return await self._info(ctx, row)

    async def page(
        self,
        ctx: WorkspaceContext,
        *,
        status: FeedbackStatus | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[FeedbackInfo], int]:
        """GetLearningFeedbackQuery: reviewers see the workspace's, members their own."""
        ctx.require(Permission.CONVERSATIONS_USE)
        reviewer = ctx.can(Permission.LEARNING_REVIEW)
        rows, total = await self._repo.feedback_page(
            ctx.workspace_id,
            user_id=None if reviewer else ctx.user_id,
            status=status.value if status else None,
            offset=offset,
            limit=limit,
        )
        regressions = (
            await self._repo.regressions_for(ctx.workspace_id, [r.id for r in rows])
            if reviewer
            else {}
        )
        return [
            feedback_info(r, viewer=ctx.user_id, regressions=regressions.get(r.id, []))
            for r in rows
        ], total

    async def get(self, ctx: WorkspaceContext, feedback_id: uuid.UUID) -> FeedbackInfo:
        return await self._info(ctx, await self._visible(ctx, feedback_id))

    # ----------------------------------------------------------------- reviewers

    async def review(
        self,
        ctx: WorkspaceContext,
        feedback_id: uuid.UUID,
        *,
        status: FeedbackStatus,
        failure_category: FailureCategory | None = None,
        note: str | None = None,
    ) -> FeedbackInfo:
        """ReviewLearningFeedbackCommand."""
        ctx.require(Permission.LEARNING_REVIEW)
        row = await self._visible(ctx, feedback_id, for_update=True)
        if status.value != row.status:
            ensure_feedback_transition(row.status, status)
            row.status = status.value
        if failure_category is not None:
            row.failure_category = failure_category.value
        if note is not None:
            row.review_note = " ".join(note.split())[:2000] or None
        row.reviewed_by_user_id = ctx.user_id
        row.reviewed_at = utcnow()
        self._record(
            ctx,
            "feedback.reviewed",
            row,
            status=row.status,
            failure_category=row.failure_category,
        )
        await self._session.commit()
        return await self._info(ctx, row)

    async def propose_regression(
        self,
        ctx: WorkspaceContext,
        feedback_id: uuid.UUID,
        *,
        question: str | None = None,
        expected: list[str] | None = None,
    ) -> RegressionInfo:
        """CreateRegressionCandidateCommand: a reproducible check from the correction."""
        ctx.require(Permission.LEARNING_REVIEW)
        row = await self._visible(ctx, feedback_id, for_update=True)
        facts = _clean_facts(expected if expected is not None else list(row.expected_facts or []))
        if not facts:
            raise ValidationFailedError(
                "Name at least one thing a correct answer must contain.", code="no_expected_facts"
            )
        asked = " ".join((question or row.question).split())
        if not asked:
            raise ValidationFailedError("A regression check needs a question.", code="no_question")
        if row.status != FeedbackStatus.REGRESSION_PROPOSED.value:
            ensure_feedback_transition(row.status, FeedbackStatus.REGRESSION_PROPOSED)
            row.status = FeedbackStatus.REGRESSION_PROPOSED.value
        case = RegressionCase(
            id=uuid.uuid4(),
            workspace_id=ctx.workspace_id,
            feedback_id=row.id,
            case_key=f"fb-{row.id.hex[:8]}-{uuid.uuid4().hex[:4]}",
            capability=row.capability,
            failure_category=row.failure_category,
            question=asked[:2000],
            expected_facts=facts,
            document_ids=list(row.source_document_ids or []),
            status=RegressionStatus.PROPOSED.value,
            created_by_user_id=ctx.user_id,
        )
        self._repo.add(case)
        await self._session.flush()
        self._record(ctx, "regression.proposed", case, feedback_id=str(row.id))
        await self._session.commit()
        await self._session.refresh(case)
        return regression_info(case)

    async def decide_regression(
        self, ctx: WorkspaceContext, case_id: uuid.UUID, *, approve: bool
    ) -> RegressionInfo:
        """Human review: only approved checks ever run or are exported."""
        ctx.require(Permission.LEARNING_REVIEW)
        case = await self._repo.regression(ctx.workspace_id, case_id, for_update=True)
        if case is None:
            raise NotFoundError("Regression check not found.")
        if case.status != RegressionStatus.PROPOSED.value:
            raise ConflictError("This check has already been reviewed.", code="regression_decided")
        case.status = (RegressionStatus.APPROVED if approve else RegressionStatus.REJECTED).value
        if approve:
            case.approved_by_user_id = ctx.user_id
            case.approved_at = utcnow()
        self._record(ctx, "regression.reviewed", case, status=case.status)
        await self._session.commit()
        return regression_info(case)

    async def run_regression(
        self, ctx: WorkspaceContext, case_id: uuid.UUID, orchestrator: RAGOrchestrator
    ) -> RegressionInfo:
        """Ask the question again with the current pipeline and check the expected facts.

        Runs as the reviewer, through the normal answer path, so document access,
        tenant scope and the workspace's AI provider (BYOK) apply exactly as for any
        question. Saved memories are not used: the check measures the pipeline.
        """
        ctx.require(Permission.LEARNING_REVIEW)
        case = await self._repo.regression(ctx.workspace_id, case_id, for_update=True)
        if case is None:
            raise NotFoundError("Regression check not found.")
        if case.status != RegressionStatus.APPROVED.value:
            raise ConflictError(
                "Approve this check before running it.", code="regression_not_approved"
            )
        documents = [uuid.UUID(d) for d in case.document_ids or []]
        details: dict[str, Any] = {"prompt_version": orchestrator.prompt_version}
        try:
            answer = await orchestrator.answer(ctx, case.question, document_ids=documents or None)
        except NotFoundError:
            result = RegressionResult.ERROR
            details["error"] = "documents_unavailable"
        except DomainError as exc:
            result = RegressionResult.ERROR
            details["error"] = exc.code
        else:
            missing = [f for f in case.expected_facts or [] if not contains_fact(answer.answer, f)]
            result = RegressionResult.FAILED if missing else RegressionResult.PASSED
            details.update(
                {
                    "missing": missing,
                    "found": [f for f in case.expected_facts or [] if f not in missing],
                    "answer_status": answer.status,
                    "citations": len(answer.citations),
                    "model": answer.model,
                }
            )
        case.last_run_at = utcnow()
        case.last_result = result.value
        case.last_run_details = details
        self._record(ctx, "regression.run", case, result=result.value)
        await self._session.commit()
        return regression_info(case)

    async def approved_cases(self, ctx: WorkspaceContext) -> list[RegressionInfo]:
        ctx.require(Permission.LEARNING_REVIEW)
        rows = await self._repo.regressions(
            ctx.workspace_id, statuses=(RegressionStatus.APPROVED.value,)
        )
        return [regression_info(r) for r in rows]

    async def summary(
        self, ctx: WorkspaceContext
    ) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
        """Counts by status, by failure category and by last regression result."""
        rows, _ = await self._repo.feedback_page(
            ctx.workspace_id,
            user_id=None if ctx.can(Permission.LEARNING_REVIEW) else ctx.user_id,
            status=None,
            offset=0,
            limit=1000,
        )
        by_status: dict[str, int] = {}
        by_category: dict[str, int] = {}
        for r in rows:
            by_status[r.status] = by_status.get(r.status, 0) + 1
            by_category[r.failure_category] = by_category.get(r.failure_category, 0) + 1
        results: dict[str, int] = {}
        if ctx.can(Permission.LEARNING_REVIEW):
            for case in await self._repo.regressions(
                ctx.workspace_id, statuses=(RegressionStatus.APPROVED.value,)
            ):
                key = case.last_result or "not_run"
                results[key] = results.get(key, 0) + 1
        return by_status, by_category, results
