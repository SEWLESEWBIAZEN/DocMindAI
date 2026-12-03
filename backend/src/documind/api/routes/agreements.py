"""Agreements: send PDFs for signature and follow them (design §4.1; ADR 0041).

Who sees what (R11): owners and admins see every agreement in the workspace; other members
see the agreements they created or are a recipient of.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Response, status

from documind.api.dependencies import AgreementServiceDep, ContainerDep, WorkspaceCtx
from documind.api.routes.sign import set_sign_cookie
from documind.api.schemas.signing import (
    AgreementDetailResponse,
    AgreementEventResponse,
    AgreementPageResponse,
    AgreementSummaryResponse,
    CreateAgreementRequest,
    SetFieldsRequest,
    SetRecipientsRequest,
    SignDownloadResponse,
    SigningSessionResponse,
    UpdateAgreementRequest,
    VerificationResponse,
    VoidRequest,
)
from documind.application.signing.agreement_service import FieldInput, RecipientInput

router = APIRouter(prefix="/workspaces/{workspace_id}/agreements", tags=["agreements"])

Tab = Literal[
    "all",
    "drafts",
    "waiting_for_me",
    "waiting_for_others",
    "completed",
    "declined",
    "voided",
    "expired",
]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)]
_PDF_HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Disposition": 'inline; filename="agreement.pdf"',
    "X-Content-Type-Options": "nosniff",
}


@router.get("", response_model=AgreementPageResponse, summary="List agreements")
async def list_agreements(
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
    tab: Tab = "all",
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: Literal["updated", "created", "title"] = "updated",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AgreementPageResponse:
    views, total = await agreements.list(ctx, tab=tab, q=q, sort=sort, offset=offset, limit=limit)
    return AgreementPageResponse(
        items=[AgreementSummaryResponse.of(v) for v in views],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "",
    response_model=AgreementDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a draft agreement from a PDF in the workspace",
)
async def create_agreement(
    body: CreateAgreementRequest, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> AgreementDetailResponse:
    view = await agreements.create(
        ctx,
        title=body.title,
        document_id=body.document_id,
        message=body.message,
        routing=body.routing,
        expires_at=body.expires_at,
        confirm_invalidates_signatures=body.confirm_invalidates_signatures,
    )
    return AgreementDetailResponse.of(view)


@router.get("/{agreement_id}", response_model=AgreementDetailResponse)
async def get_agreement(
    agreement_id: uuid.UUID, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> AgreementDetailResponse:
    return AgreementDetailResponse.of(await agreements.detail(ctx, agreement_id))


@router.patch("/{agreement_id}", response_model=AgreementDetailResponse, summary="Edit a draft")
async def update_agreement(
    agreement_id: uuid.UUID,
    body: UpdateAgreementRequest,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
) -> AgreementDetailResponse:
    changes = body.model_dump(exclude_unset=True, exclude={"lock_version"})
    view = await agreements.update(
        ctx, agreement_id, lock_version=body.lock_version, changes=changes
    )
    return AgreementDetailResponse.of(view)


@router.delete("/{agreement_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a draft")
async def delete_agreement(
    agreement_id: uuid.UUID, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> Response:
    await agreements.delete(ctx, agreement_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{agreement_id}/recipients",
    response_model=AgreementDetailResponse,
    summary="Replace a draft's recipients",
)
async def set_recipients(
    agreement_id: uuid.UUID,
    body: SetRecipientsRequest,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
) -> AgreementDetailResponse:
    view = await agreements.set_recipients(
        ctx,
        agreement_id,
        lock_version=body.lock_version,
        recipients=[
            RecipientInput(name=r.name, email=r.email, role=r.role, order=r.order)
            for r in body.recipients
        ],
    )
    return AgreementDetailResponse.of(view)


@router.put(
    "/{agreement_id}/fields",
    response_model=AgreementDetailResponse,
    summary="Replace a draft's fields",
)
async def set_fields(
    agreement_id: uuid.UUID,
    body: SetFieldsRequest,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
) -> AgreementDetailResponse:
    view = await agreements.set_fields(
        ctx,
        agreement_id,
        lock_version=body.lock_version,
        fields=[
            FieldInput(
                recipient_id=f.recipient_id,
                type=f.type,
                page_index=f.page_index,
                x=f.x,
                y=f.y,
                width=f.width,
                height=f.height,
                required=f.required,
                label=f.label,
            )
            for f in body.fields
        ],
    )
    return AgreementDetailResponse.of(view)


@router.get(
    "/{agreement_id}/snapshot",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    summary="The PDF being signed (the snapshot taken when the draft was created)",
)
async def get_snapshot(
    agreement_id: uuid.UUID, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> Response:
    data = await agreements.snapshot(ctx, agreement_id)
    return Response(data, media_type="application/pdf", headers=_PDF_HEADERS)


@router.post(
    "/{agreement_id}/send",
    response_model=AgreementDetailResponse,
    summary="Send the draft for signature",
)
async def send_agreement(
    agreement_id: uuid.UUID,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
    idempotency_key: IdempotencyKey = None,
) -> AgreementDetailResponse:
    view = await agreements.send(ctx, agreement_id, idempotency_key=idempotency_key)
    return AgreementDetailResponse.of(view)


@router.post(
    "/{agreement_id}/void",
    response_model=AgreementDetailResponse,
    summary="Cancel an agreement that is out for signature",
)
async def void_agreement(
    agreement_id: uuid.UUID, body: VoidRequest, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> AgreementDetailResponse:
    return AgreementDetailResponse.of(await agreements.void(ctx, agreement_id, reason=body.reason))


@router.post(
    "/{agreement_id}/recipients/{recipient_id}/resend",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Email a recipient their signing link again",
)
async def resend_invitation(
    agreement_id: uuid.UUID,
    recipient_id: uuid.UUID,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
) -> Response:
    await agreements.resend(ctx, agreement_id, recipient_id)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.get(
    "/{agreement_id}/events",
    response_model=list[AgreementEventResponse],
    summary="The agreement's evidence trail (hash-chained)",
)
async def list_events(
    agreement_id: uuid.UUID, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> list[AgreementEventResponse]:
    return [AgreementEventResponse.of(e) for e in await agreements.events(ctx, agreement_id)]


@router.get(
    "/{agreement_id}/files/{kind}",
    response_model=SignDownloadResponse,
    summary="A short-lived link to the signed PDF or its certificate",
)
async def download_file(
    agreement_id: uuid.UUID,
    kind: Literal["final", "certificate"],
    response: Response,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
) -> SignDownloadResponse:
    response.headers["Cache-Control"] = "no-store"
    return SignDownloadResponse(
        url=await agreements.download_url(ctx, agreement_id, kind), expires_in=60
    )


@router.post(
    "/{agreement_id}/verify",
    response_model=VerificationResponse,
    summary="Recheck the stored files' fingerprints and the evidence hash chain",
)
async def verify_agreement(
    agreement_id: uuid.UUID, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> VerificationResponse:
    return VerificationResponse.of(await agreements.verify(ctx, agreement_id))


@router.post(
    "/{agreement_id}/finalize",
    response_model=AgreementDetailResponse,
    summary="Retry building the signed PDF after finalization failed",
)
async def retry_finalize(
    agreement_id: uuid.UUID, ctx: WorkspaceCtx, agreements: AgreementServiceDep
) -> AgreementDetailResponse:
    return AgreementDetailResponse.of(await agreements.retry_finalize(ctx, agreement_id))


@router.post(
    "/{agreement_id}/signing-session",
    response_model=SigningSessionResponse,
    summary="Sign in the app: open a portal session for the signed-in recipient (C3)",
)
async def start_signing_session(
    agreement_id: uuid.UUID,
    response: Response,
    ctx: WorkspaceCtx,
    agreements: AgreementServiceDep,
    container: ContainerDep,
) -> SigningSessionResponse:
    token, expires = await agreements.signing_session(ctx, agreement_id)
    set_sign_cookie(response, container.settings, token, expires)
    return SigningSessionResponse(expires_at=expires)
