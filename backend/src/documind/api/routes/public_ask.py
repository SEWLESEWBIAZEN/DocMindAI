"""Ask DocuMind from the public website, before signing up (ADR 0044).

No authentication: anyone may ask about DocuMind itself. Answers come only from
DocuMind's product guide and plan catalog; see
``application/platform_knowledge/public_qa.py`` for what is reachable and how it is
bounded. The custom CSRF header is required, so other sites can't post here from a
visitor's browser.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from documind.api.dependencies import (
    ContainerDep,
    PublicProductAssistantDep,
    require_csrf_header,
)
from documind.application.platform_knowledge.public_qa import (
    MAX_HISTORY_TURNS,
    MAX_QUESTION_CHARS,
    VisitorTurn,
    public_qa_enabled,
)

router = APIRouter(prefix="/ask-documind", tags=["public"])


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VisitorTurnRequest(_Model):
    question: str = Field(max_length=2000)
    answer: str = Field(max_length=8000)


class PublicAskRequest(_Model):
    question: str = Field(min_length=1, max_length=2000)
    #: Earlier turns of this visit (kept by the browser; nothing is stored here).
    history: list[VisitorTurnRequest] = Field(default_factory=list, max_length=10)


class PublicCitation(BaseModel):
    number: int
    label: str
    excerpt: str
    source_kind: Literal["product_guide", "plan_catalog"]


class PublicAskResponse(BaseModel):
    answer: str
    #: ``grounded``: answered from DocuMind's documentation, with citations.
    #: ``insufficient_context``: the documentation doesn't cover it (declined).
    status: Literal["grounded", "insufficient_context"]
    citations: list[PublicCitation]


class PublicAskInfo(BaseModel):
    enabled: bool
    max_question_chars: int
    max_history_turns: int


@router.get("", response_model=PublicAskInfo, summary="Whether visitors can ask about DocuMind")
async def public_ask_info(container: ContainerDep) -> PublicAskInfo:
    return PublicAskInfo(
        enabled=public_qa_enabled(container.settings),
        max_question_chars=MAX_QUESTION_CHARS,
        max_history_turns=MAX_HISTORY_TURNS,
    )


@router.post(
    "",
    response_model=PublicAskResponse,
    summary="Ask about DocuMind (public; answered from DocuMind's own documentation)",
    dependencies=[Depends(require_csrf_header)],
)
async def public_ask(
    body: PublicAskRequest, request: Request, assistant: PublicProductAssistantDep
) -> PublicAskResponse:
    client = request.client.host if request.client else "unknown"
    result = await assistant.ask(
        body.question,
        [VisitorTurn(t.question, t.answer) for t in body.history],
        client=client,
    )
    citations = [
        PublicCitation(
            number=c.number,
            label=c.label,
            excerpt=c.excerpt,
            source_kind="plan_catalog" if c.source_kind == "plan_catalog" else "product_guide",
        )
        for c in result.citations
        # Only DocuMind's own documentation exists for a visitor; anything else is dropped.
        if c.source_kind in ("product_guide", "plan_catalog")
    ]
    return PublicAskResponse(
        answer=result.answer,
        status="grounded" if result.status == "grounded" and citations else "insufficient_context",
        citations=citations,
    )
