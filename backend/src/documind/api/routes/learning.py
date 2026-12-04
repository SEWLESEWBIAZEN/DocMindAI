"""Conversational memory (ADR 0042): what the assistant remembers, and corrections.

Personal memories are private to their owner in this workspace; workspace
knowledge needs ``knowledge.approve`` to become active or be forgotten; feedback
review needs ``learning.review``. Every rule is enforced in the services.
Memories are never edited by hand: they are kept as offered, updated only from a
newer confirmed statement, and can be forgotten.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from documind.api.dependencies import (
    FeedbackServiceDep,
    MemoryServiceDep,
    RAGOrchestratorDep,
    WorkspaceAIDep,
    WorkspaceCtx,
    admit_answer,
    limit_ai_requests,
)
from documind.api.schemas.learning import (
    ActivityResponse,
    BenchmarkCase,
    DismissRequest,
    FeedbackPageResponse,
    FeedbackResponse,
    MemoryResponse,
    ProposeRegressionRequest,
    RegressionResponse,
    RememberRequest,
    ReviewFeedbackRequest,
    RevisionResponse,
    SubmitFeedbackRequest,
    SuggestionResponse,
)
from documind.domain.learning.models import FeedbackStatus, Visibility

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["memory"])


# --------------------------------------------------------------------------- suggestions


@router.get(
    "/memory/suggestions",
    response_model=list[SuggestionResponse],
    summary="Things the assistant offers to remember (yours, not yet answered)",
)
async def list_suggestions(
    ctx: WorkspaceCtx,
    memories: MemoryServiceDep,
    conversation_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[SuggestionResponse]:
    items = await memories.pending_suggestions(ctx, conversation_id=conversation_id)
    return [SuggestionResponse.of(s) for s in items]


@router.get(
    "/memory/review-queue",
    response_model=list[SuggestionResponse],
    summary="Workspace knowledge members sent for approval (approvers)",
)
async def review_queue(ctx: WorkspaceCtx, memories: MemoryServiceDep) -> list[SuggestionResponse]:
    return [SuggestionResponse.of(s) for s in await memories.review_queue(ctx)]


@router.get(
    "/memory/sent-for-review",
    response_model=list[SuggestionResponse],
    summary="Workspace knowledge you sent to approvers, still waiting",
)
async def sent_for_review(
    ctx: WorkspaceCtx, memories: MemoryServiceDep
) -> list[SuggestionResponse]:
    return [SuggestionResponse.of(s) for s in await memories.sent_for_review(ctx)]


@router.post(
    "/memory/suggestions/{suggestion_id}/remember",
    response_model=MemoryResponse,
    summary="Remember this (or update what is remembered)",
    description=(
        "Keeps the suggestion exactly as offered. Personal: only you. Workspace knowledge: "
        "members with `knowledge.approve` only (others get 403 `knowledge_approval_required` "
        "and can send it for review). Returns the saved memory only after it is stored."
    ),
)
async def remember(
    suggestion_id: uuid.UUID,
    ctx: WorkspaceCtx,
    memories: MemoryServiceDep,
    ai: WorkspaceAIDep,
    body: RememberRequest | None = None,
) -> MemoryResponse:
    body = body or RememberRequest()
    memory = await memories.remember(
        ctx,
        suggestion_id,
        authority_level=body.authority(),
        visibility=Visibility(body.visibility) if body.visibility else None,
        expires_at=body.expires_at,
        embedder=ai.embeddings,
    )
    return MemoryResponse.of(memory)


@router.post(
    "/memory/suggestions/{suggestion_id}/dismiss",
    response_model=SuggestionResponse,
    summary='"Not now" (or "Keep the existing memory")',
)
async def dismiss(
    suggestion_id: uuid.UUID,
    ctx: WorkspaceCtx,
    memories: MemoryServiceDep,
    body: DismissRequest | None = None,
) -> SuggestionResponse:
    keep = body.keep_existing if body else False
    return SuggestionResponse.of(await memories.dismiss(ctx, suggestion_id, keep_existing=keep))


@router.post(
    "/memory/suggestions/{suggestion_id}/request-review",
    response_model=SuggestionResponse,
    summary="Send workspace knowledge to an admin for approval",
)
async def request_review(
    suggestion_id: uuid.UUID, ctx: WorkspaceCtx, memories: MemoryServiceDep
) -> SuggestionResponse:
    return SuggestionResponse.of(await memories.request_review(ctx, suggestion_id))


@router.post(
    "/memory/suggestions/{suggestion_id}/send-correction",
    response_model=FeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Send a correction the assistant noticed",
)
async def send_correction(
    suggestion_id: uuid.UUID, ctx: WorkspaceCtx, feedback: FeedbackServiceDep
) -> FeedbackResponse:
    return FeedbackResponse.of(await feedback.send_detected(ctx, suggestion_id))


# --------------------------------------------------------------------------- memories


@router.get(
    "/memories",
    response_model=list[MemoryResponse],
    summary="What the assistant remembers about you in this workspace",
)
async def list_memories(
    ctx: WorkspaceCtx,
    memories: MemoryServiceDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_inactive: bool = False,
) -> list[MemoryResponse]:
    items = await memories.personal_memories(ctx, query=q, include_inactive=include_inactive)
    return [MemoryResponse.of(m) for m in items]


@router.get(
    "/knowledge",
    response_model=list[MemoryResponse],
    summary="What the assistant remembers for this workspace",
)
async def list_knowledge(
    ctx: WorkspaceCtx,
    memories: MemoryServiceDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_inactive: bool = False,
) -> list[MemoryResponse]:
    items = await memories.workspace_knowledge(ctx, query=q, include_inactive=include_inactive)
    return [MemoryResponse.of(m) for m in items]


@router.get("/memories/{memory_id}", response_model=MemoryResponse)
async def get_memory(
    memory_id: uuid.UUID, ctx: WorkspaceCtx, memories: MemoryServiceDep
) -> MemoryResponse:
    return MemoryResponse.of(await memories.get(ctx, memory_id))


@router.get(
    "/memories/{memory_id}/history",
    response_model=list[RevisionResponse],
    summary="How a memory changed, newest first",
)
async def memory_history(
    memory_id: uuid.UUID, ctx: WorkspaceCtx, memories: MemoryServiceDep
) -> list[RevisionResponse]:
    return [RevisionResponse.of(r) for r in await memories.history(ctx, memory_id)]


@router.delete(
    "/memories/{memory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Forget this",
    description=(
        "Deletes the memory and its history; it is never used again. Personal: only its "
        "owner. Workspace knowledge: `knowledge.approve` only."
    ),
)
async def forget_memory(
    memory_id: uuid.UUID, ctx: WorkspaceCtx, memories: MemoryServiceDep
) -> Response:
    await memories.forget(ctx, memory_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/memory/activity",
    response_model=ActivityResponse,
    summary="Counts: what is remembered, suggestions, corrections and checks",
)
async def activity(
    ctx: WorkspaceCtx, memories: MemoryServiceDep, feedback: FeedbackServiceDep
) -> ActivityResponse:
    summary = await memories.activity(ctx)
    by_status, by_category, results = await feedback.summary(ctx)
    response = ActivityResponse.of(summary)
    response.feedback_by_status = by_status
    response.feedback_by_category = by_category
    response.regressions_by_result = results
    return response


# --------------------------------------------------------------------------- feedback


@router.post(
    "/learning/feedback",
    response_model=FeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Report what was wrong with one of your answers",
)
async def submit_feedback(
    body: SubmitFeedbackRequest, ctx: WorkspaceCtx, feedback: FeedbackServiceDep
) -> FeedbackResponse:
    info = await feedback.submit(
        ctx,
        conversation_id=body.conversation_id,
        message_id=body.message_id,
        correction=body.correction,
        expected=body.expected,
        failure_category=body.failure_category,
    )
    return FeedbackResponse.of(info)


@router.get(
    "/learning/feedback",
    response_model=FeedbackPageResponse,
    summary="Corrections: yours, or the workspace's (reviewers)",
)
async def list_feedback(
    ctx: WorkspaceCtx,
    feedback: FeedbackServiceDep,
    status_filter: Annotated[FeedbackStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> FeedbackPageResponse:
    items, total = await feedback.page(ctx, status=status_filter, offset=offset, limit=limit)
    return FeedbackPageResponse(
        items=[FeedbackResponse.of(f) for f in items], total=total, limit=limit, offset=offset
    )


@router.get("/learning/feedback/{feedback_id}", response_model=FeedbackResponse)
async def get_feedback(
    feedback_id: uuid.UUID, ctx: WorkspaceCtx, feedback: FeedbackServiceDep
) -> FeedbackResponse:
    return FeedbackResponse.of(await feedback.get(ctx, feedback_id))


@router.post(
    "/learning/feedback/{feedback_id}/review",
    response_model=FeedbackResponse,
    summary="Triage a correction (reviewers)",
)
async def review_feedback(
    feedback_id: uuid.UUID,
    body: ReviewFeedbackRequest,
    ctx: WorkspaceCtx,
    feedback: FeedbackServiceDep,
) -> FeedbackResponse:
    info = await feedback.review(
        ctx,
        feedback_id,
        status=body.status,
        failure_category=body.failure_category,
        note=body.note,
    )
    return FeedbackResponse.of(info)


@router.post(
    "/learning/feedback/{feedback_id}/regressions",
    response_model=RegressionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Propose a regression check from a correction (reviewers)",
)
async def propose_regression(
    feedback_id: uuid.UUID,
    ctx: WorkspaceCtx,
    feedback: FeedbackServiceDep,
    body: ProposeRegressionRequest | None = None,
) -> RegressionResponse:
    body = body or ProposeRegressionRequest()
    info = await feedback.propose_regression(
        ctx, feedback_id, question=body.question, expected=body.expected
    )
    return RegressionResponse.of(info)


@router.post(
    "/learning/regressions/{case_id}/approve",
    response_model=RegressionResponse,
    summary="Approve a proposed check (reviewers)",
)
async def approve_regression(
    case_id: uuid.UUID, ctx: WorkspaceCtx, feedback: FeedbackServiceDep
) -> RegressionResponse:
    return RegressionResponse.of(await feedback.decide_regression(ctx, case_id, approve=True))


@router.post(
    "/learning/regressions/{case_id}/reject",
    response_model=RegressionResponse,
    summary="Reject a proposed check (reviewers)",
)
async def reject_regression(
    case_id: uuid.UUID, ctx: WorkspaceCtx, feedback: FeedbackServiceDep
) -> RegressionResponse:
    return RegressionResponse.of(await feedback.decide_regression(ctx, case_id, approve=False))


@router.post(
    "/learning/regressions/{case_id}/run",
    response_model=RegressionResponse,
    summary="Run an approved check against the current answer pipeline (reviewers)",
    dependencies=[Depends(limit_ai_requests), Depends(admit_answer)],
)
async def run_regression(
    case_id: uuid.UUID,
    ctx: WorkspaceCtx,
    feedback: FeedbackServiceDep,
    orchestrator: RAGOrchestratorDep,
) -> RegressionResponse:
    return RegressionResponse.of(await feedback.run_regression(ctx, case_id, orchestrator))


@router.get(
    "/learning/regressions/export",
    response_model=list[BenchmarkCase],
    summary="Approved checks in the evaluation framework's case format (reviewers)",
    description=(
        "Contains this workspace's own questions and values. Replace them with synthetic "
        "content before adding a case to the shared benchmark."
    ),
)
async def export_regressions(
    ctx: WorkspaceCtx, feedback: FeedbackServiceDep
) -> list[BenchmarkCase]:
    return [
        BenchmarkCase(
            id=f"learning-{c.case_key}",
            description=f"Regression from a reviewed correction ({c.failure_category}).",
            capability=c.capability,
            failure_category=c.failure_category,
            question=c.question,
            expected_facts=list(c.expected_facts),
        )
        for c in await feedback.approved_cases(ctx)
    ]
