"""The public signing portal: ``/api/v1/sign`` (design §4.2, C3).

No workspace in the URL and no DocuMind login. The recipient is identified by a session
token in an HttpOnly cookie, scoped to this path. The token resolves to
``(workspace, agreement, recipient)`` in the control plane; the workspace's data plane is then
resolved from that, never from anything the client sends. Every mutation needs the CSRF header.

Failures about links are deliberately generic (``invalid_or_expired_link``), so a guessed or
stolen token learns nothing about which agreements exist.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile, status
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from documind.api.dependencies import (
    ContainerDep,
    MetaDep,
    SessionDep,
    require_csrf_header,
    signing_dispatch,
)
from documind.api.schemas.signing import (
    DeclineRequest,
    PortalAgreementResponse,
    PortalFieldResponse,
    PortalSignatureResponse,
    SetFieldValueRequest,
    SignDownloadResponse,
    SigningSessionResponse,
    SignSessionRequest,
    portal_field,
)
from documind.application.ports import ObjectStorageProvider
from documind.application.signing.portal_service import (
    PortalAccess,
    PortalService,
    end_portal_session,
    invalid_link,
    invite_access,
    limit_exchange,
    session_access,
)
from documind.container import Container
from documind.core.config import Settings
from documind.domain.errors import ServiceUnavailableError
from documind.infrastructure.database.dataplane_runtime import relay_outbox
from documind.infrastructure.signing.images import MAX_BYTES as MAX_SIGNATURE_BYTES

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sign", tags=["signing portal"])

SIGN_COOKIE = "documind_sign"
SIGN_COOKIE_PATH = "/api/v1/sign"
_PDF_HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Disposition": 'inline; filename="agreement.pdf"',
    "X-Content-Type-Options": "nosniff",
}


def set_sign_cookie(response: Response, settings: Settings, token: str, expires: datetime) -> None:
    response.set_cookie(
        key=SIGN_COOKIE,
        value=token,
        expires=expires,
        path=SIGN_COOKIE_PATH,  # only ever sent to the portal
        secure=settings.auth_cookie_secure,
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"


@asynccontextmanager
async def _data_plane(
    container: Container, control: AsyncSession, access: PortalAccess
) -> AsyncIterator[tuple[AsyncSession, ObjectStorageProvider]]:
    """The agreement's data-plane session, resolved from the token's workspace only."""
    infra = await container.infrastructure().resolve(access.workspace_id)
    if infra.config.processing.mode == "customer":
        raise invalid_link()  # Sign is unavailable there; nothing to reveal
    if not infra.isolated:
        yield control, infra.storage
        return
    async with infra.data_plane.sessions() as data:
        try:
            await data.connection()
        except (OSError, TimeoutError, DBAPIError) as exc:
            raise ServiceUnavailableError(
                "Signing is temporarily unavailable. Try again shortly.",
                code="data_plane_unavailable",
            ) from exc
        yield data, infra.storage
    try:
        await relay_outbox(infra.data_plane.sessions, container.session_factory)
    except Exception:  # the beat sweep relays anything left behind
        logger.exception("audit outbox relay failed")


async def get_portal(
    request: Request, container: ContainerDep, control: SessionDep, meta: MetaDep
) -> AsyncIterator[PortalService]:
    access = await session_access(control, request.cookies.get(SIGN_COOKIE))
    async with _data_plane(container, control, access) as (data, storage):
        yield PortalService(
            data,
            control,
            access,
            settings=container.settings,
            storage=storage,
            dispatch=signing_dispatch(container),
            meta=meta,
        )


PortalDep = Annotated[PortalService, Depends(get_portal)]
_csrf = [Depends(require_csrf_header)]


@router.post(
    "/session",
    response_model=SigningSessionResponse,
    summary="Exchange an emailed signing link for a portal session",
    dependencies=_csrf,
)
async def start_session(
    body: SignSessionRequest,
    response: Response,
    container: ContainerDep,
    control: SessionDep,
    meta: MetaDep,
) -> SigningSessionResponse:
    await limit_exchange(container.rate_limiter, container.settings, meta, body.token)
    invite, access = await invite_access(control, body.token)
    async with _data_plane(container, control, access) as (data, _storage):
        started = await PortalService.start(data, control, invite, access, container.settings)
    set_sign_cookie(response, container.settings, started.token, started.expires_at)
    return SigningSessionResponse(expires_at=started.expires_at)


@router.delete(
    "/session",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Leave the portal (end the session and forget its cookie)",
    dependencies=_csrf,
)
async def end_session(request: Request, container: ContainerDep, control: SessionDep) -> Response:
    # Ended on the server too: a copied cookie stops working once the recipient leaves.
    await end_portal_session(control, request.cookies.get(SIGN_COOKIE))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        key=SIGN_COOKIE,
        path=SIGN_COOKIE_PATH,
        secure=container.settings.auth_cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/agreement", response_model=PortalAgreementResponse)
async def get_agreement(portal: PortalDep, response: Response) -> PortalAgreementResponse:
    response.headers["Cache-Control"] = "no-store"
    return PortalAgreementResponse.of(await portal.view())


@router.get(
    "/agreement/document",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    summary="The document to sign (PDF)",
)
async def get_document(portal: PortalDep) -> Response:
    return Response(await portal.document(), media_type="application/pdf", headers=_PDF_HEADERS)


@router.post("/consent", response_model=PortalAgreementResponse, dependencies=_csrf)
async def consent(portal: PortalDep) -> PortalAgreementResponse:
    return PortalAgreementResponse.of(await portal.consent())


@router.put("/fields/{field_id}", response_model=PortalFieldResponse, dependencies=_csrf)
async def set_field(
    field_id: uuid.UUID, body: SetFieldValueRequest, portal: PortalDep
) -> PortalFieldResponse:
    f = await portal.set_field(field_id, body.value)
    return portal_field(f, has_signature=False)


@router.post(
    "/signature",
    response_model=PortalSignatureResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=_csrf,
    summary="Add a drawn or typed signature to a signature or initials field",
)
async def add_signature(
    portal: PortalDep,
    field_id: Annotated[uuid.UUID, Form()],
    method: Annotated[Literal["drawn", "typed"], Form()],
    text: Annotated[str | None, Form(max_length=100)] = None,
    image: Annotated[UploadFile | None, File(description="PNG or JPEG, up to 1 MB.")] = None,
) -> PortalSignatureResponse:
    data: bytes | None = None
    if image is not None:
        data = await image.read(MAX_SIGNATURE_BYTES + 1)
    sig = await portal.add_signature(field_id, method=method, image=data, text=text)
    return PortalSignatureResponse(
        field_id=sig.field_id, method=sig.method, created_at=sig.created_at
    )


@router.post("/complete", response_model=PortalAgreementResponse, dependencies=_csrf)
async def complete(
    portal: PortalDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)] = None,
) -> PortalAgreementResponse:
    return PortalAgreementResponse.of(await portal.complete(idempotency_key=idempotency_key))


@router.post("/decline", response_model=PortalAgreementResponse, dependencies=_csrf)
async def decline(body: DeclineRequest, portal: PortalDep) -> PortalAgreementResponse:
    return PortalAgreementResponse.of(await portal.decline(body.reason))


@router.get(
    "/download",
    response_model=SignDownloadResponse,
    summary="A short-lived link to the signed PDF or its certificate",
)
async def download(
    portal: PortalDep, response: Response, kind: Literal["final", "certificate"] = "final"
) -> SignDownloadResponse:
    response.headers["Cache-Control"] = "no-store"
    return SignDownloadResponse(url=await portal.download_url(kind), expires_in=60)
