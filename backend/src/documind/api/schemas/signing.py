"""Request and response bodies for DocuMind Sign (design §4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from documind.application.signing.agreement_service import (
    AgreementView,
    Verification,
    recipient_progress,
)
from documind.application.signing.portal_service import PortalView
from documind.domain.signing.fields import MAX_TEXT
from documind.infrastructure.database.models import (
    AgreementEvent,
    AgreementField,
    AgreementFile,
    AgreementRecipient,
)

Routing = Literal["sequential", "parallel", "groups"]
Role = Literal["signer", "approver"]
FieldKind = Literal[
    "signature", "initials", "full_name", "date_signed", "text", "checkbox", "company"
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- requests


class CreateAgreementRequest(_Strict):
    title: str = Field(min_length=1, max_length=300)
    document_id: uuid.UUID = Field(description="A PDF in this workspace; its current version.")
    message: str | None = Field(default=None, max_length=5000)
    routing: Routing = "sequential"
    expires_at: datetime | None = None
    confirm_invalidates_signatures: bool = Field(
        default=False,
        description=(
            "The PDF already carries digital signatures, which sending for signature "
            "invalidates. Set to true to go ahead anyway."
        ),
    )


class UpdateAgreementRequest(_Strict):
    lock_version: int
    title: str | None = Field(default=None, min_length=1, max_length=300)
    message: str | None = Field(default=None, max_length=5000)
    routing: Routing | None = None
    expires_at: datetime | None = None


class RecipientRequest(_Strict):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    role: Role = "signer"
    order: int = Field(default=1, ge=1, le=200)


class SetRecipientsRequest(_Strict):
    lock_version: int
    recipients: list[RecipientRequest] = Field(max_length=200)


class FieldRequest(_Strict):
    recipient_id: uuid.UUID
    type: FieldKind
    page_index: int = Field(ge=0)
    x: float = Field(description="Left edge in PDF points from the page's left (as displayed).")
    y: float = Field(description="Top edge in PDF points from the page's top (as displayed).")
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    required: bool = True
    label: str | None = Field(default=None, max_length=200)


class SetFieldsRequest(_Strict):
    lock_version: int
    fields: list[FieldRequest] = Field(max_length=5000)


class VoidRequest(_Strict):
    reason: str = Field(min_length=1, max_length=1000)


class SignSessionRequest(_Strict):
    token: str = Field(min_length=1, max_length=200)


class SetFieldValueRequest(_Strict):
    value: str | bool | None = Field(default=None, description="Text, or a checkbox's state.")


class DeclineRequest(_Strict):
    reason: str = Field(min_length=1, max_length=2000)


# --------------------------------------------------------------------------- responses


class SnapshotPageResponse(BaseModel):
    index: int
    mediabox: list[float]
    cropbox: list[float]
    rotate: int


class RecipientResponse(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: str
    order: int
    status: str
    is_member: bool = Field(description="Matched to a member of this workspace (C3).")
    invited_at: datetime | None
    viewed_at: datetime | None
    completed_at: datetime | None
    declined_at: datetime | None
    decline_reason: str | None

    @classmethod
    def of(cls, r: AgreementRecipient) -> RecipientResponse:
        return cls(
            id=r.id,
            name=r.name,
            email=r.email,
            role=r.role,
            order=r.group_order,
            status=r.status,
            is_member=r.user_id is not None,
            invited_at=r.invited_at,
            viewed_at=r.viewed_at,
            completed_at=r.completed_at,
            declined_at=r.declined_at,
            decline_reason=r.decline_reason,
        )


class FieldResponse(BaseModel):
    id: uuid.UUID
    recipient_id: uuid.UUID
    type: str
    page_index: int
    x: float
    y: float
    width: float
    height: float
    required: bool
    label: str | None
    value: str | None
    completed: bool

    @classmethod
    def of(cls, f: AgreementField) -> FieldResponse:
        return cls(
            id=f.id,
            recipient_id=f.recipient_id,
            type=f.type,
            page_index=f.page_index,
            x=f.x,
            y=f.y,
            width=f.width,
            height=f.height,
            required=f.required,
            label=f.label,
            value=f.value,
            completed=f.completed_at is not None,
        )


class FileResponse(BaseModel):
    id: uuid.UUID
    kind: str
    sha256: str
    size_bytes: int
    created_at: datetime

    @classmethod
    def of(cls, f: AgreementFile) -> FileResponse:
        return cls(
            id=f.id, kind=f.kind, sha256=f.sha256, size_bytes=f.size_bytes, created_at=f.created_at
        )


class ProgressResponse(BaseModel):
    done: int
    total: int


class MyPartResponse(BaseModel):
    """The caller's own place in the agreement, when they are a recipient (C3)."""

    recipient_id: uuid.UUID
    role: str
    status: str


class AgreementSummaryResponse(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    routing: str
    created_by_user_id: uuid.UUID | None
    progress: ProgressResponse
    recipients: list[RecipientResponse]
    me: MyPartResponse | None
    expires_at: datetime | None
    sent_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, v: AgreementView) -> AgreementSummaryResponse:
        return cls(**_summary(v))


def _summary(v: AgreementView) -> dict[str, Any]:
    a = v.agreement
    done, total = recipient_progress(v.recipients)
    return {
        "id": a.id,
        "title": a.title,
        "status": a.status,
        "routing": a.routing,
        "created_by_user_id": a.created_by_user_id,
        "progress": ProgressResponse(done=done, total=total),
        "recipients": [RecipientResponse.of(r) for r in v.recipients],
        "me": MyPartResponse(recipient_id=v.me.id, role=v.me.role, status=v.me.status)
        if v.me
        else None,
        "expires_at": a.expires_at,
        "sent_at": a.sent_at,
        "completed_at": a.completed_at,
        "created_at": a.created_at,
        "updated_at": a.updated_at,
    }


class AgreementDetailResponse(AgreementSummaryResponse):
    message: str | None
    lock_version: int
    source_document_id: uuid.UUID | None
    source_title: str | None = Field(description="Null when the caller can't see the source.")
    source_sha256: str | None
    signed_document_id: uuid.UUID | None
    declined_at: datetime | None
    voided_at: datetime | None
    void_reason: str | None
    fields: list[FieldResponse]
    files: list[FileResponse]
    pages: list[SnapshotPageResponse]
    can_edit: bool
    can_void: bool
    can_view_events: bool

    @classmethod
    def of(cls, v: AgreementView) -> AgreementDetailResponse:
        a = v.agreement
        return cls(
            **_summary(v),
            message=a.message,
            lock_version=a.lock_version,
            source_document_id=a.source_document_id,
            source_title=v.source_title,
            source_sha256=a.source_sha256,
            signed_document_id=a.signed_document_id,
            declined_at=a.declined_at,
            voided_at=a.voided_at,
            void_reason=a.void_reason,
            fields=[FieldResponse.of(f) for f in v.fields],
            files=[FileResponse.of(f) for f in v.files],
            pages=[SnapshotPageResponse(**p) for p in v.pages],
            can_edit=v.can_edit,
            can_void=v.can_void,
            can_view_events=v.can_view_events,
        )


class AgreementPageResponse(BaseModel):
    items: list[AgreementSummaryResponse]
    total: int
    offset: int
    limit: int


class AgreementEventResponse(BaseModel):
    seq: int
    type: str
    actor_type: str
    actor_user_id: uuid.UUID | None
    recipient_id: uuid.UUID | None
    occurred_at: datetime
    ip_address: str | None
    user_agent: str | None
    details: dict[str, Any]
    hash: str
    prev_hash: str | None

    @classmethod
    def of(cls, e: AgreementEvent) -> AgreementEventResponse:
        return cls(
            seq=e.seq,
            type=e.type,
            actor_type=e.actor_type,
            actor_user_id=e.actor_user_id,
            recipient_id=e.recipient_id,
            occurred_at=e.occurred_at,
            ip_address=e.ip_address,
            user_agent=e.user_agent,
            details=e.details,
            hash=e.hash,
            prev_hash=e.prev_hash,
        )


class FileCheckResponse(BaseModel):
    kind: str
    file_id: uuid.UUID
    expected_sha256: str
    actual_sha256: str | None = Field(description="Null when the stored file is missing.")
    ok: bool


class ChainCheckResponse(BaseModel):
    ok: bool
    events: int
    head: str | None
    broken_at_seq: int | None


class VerificationResponse(BaseModel):
    ok: bool
    files: list[FileCheckResponse]
    chain: ChainCheckResponse

    @classmethod
    def of(cls, v: Verification) -> VerificationResponse:
        return cls(
            ok=v.ok,
            files=[
                FileCheckResponse(
                    kind=c.kind,
                    file_id=c.file_id,
                    expected_sha256=c.expected,
                    actual_sha256=c.actual,
                    ok=c.ok,
                )
                for c in v.files
            ],
            chain=ChainCheckResponse(
                ok=v.chain.ok,
                events=v.chain.events,
                head=v.chain.head,
                broken_at_seq=v.chain.broken_at_seq,
            ),
        )


class SigningSessionResponse(BaseModel):
    expires_at: datetime


class SignDownloadResponse(BaseModel):
    url: str
    expires_in: int


# --------------------------------------------------------------------------- portal


class PortalParticipantResponse(BaseModel):
    """Other recipients, as the signer sees them: names and progress only."""

    name: str
    role: str
    order: int
    status: str
    is_you: bool
    #: When they signed, approved or declined; None while they still have to act.
    finished_at: datetime | None = None


class PortalFieldResponse(BaseModel):
    id: uuid.UUID
    type: str
    page_index: int
    x: float
    y: float
    width: float
    height: float
    required: bool
    label: str | None
    value: str | None
    has_signature: bool
    completed: bool
    max_length: int | None


class PortalAgreementResponse(BaseModel):
    title: str
    message: str | None
    status: str
    sender_name: str
    workspace_name: str
    expires_at: datetime | None
    recipient_id: uuid.UUID
    recipient_name: str
    recipient_email: str
    role: str
    recipient_status: str
    your_turn: bool
    can_download: bool
    consent_required: bool
    consent_text: str
    consent_version: str
    fields: list[PortalFieldResponse]
    participants: list[PortalParticipantResponse]
    pages: list[SnapshotPageResponse]

    @classmethod
    def of(cls, v: PortalView) -> PortalAgreementResponse:
        a, r = v.agreement, v.recipient
        return cls(
            title=a.title,
            message=a.message,
            status=a.status,
            sender_name=v.sender_name,
            workspace_name=v.workspace_name,
            expires_at=a.expires_at,
            recipient_id=r.id,
            recipient_name=r.name,
            recipient_email=r.email,
            role=r.role,
            recipient_status=r.status,
            your_turn=v.your_turn,
            can_download=v.can_download,
            consent_required=r.status in ("invited", "viewed"),
            consent_text=v.consent_text,
            consent_version=v.consent_version,
            fields=[portal_field(f, f.id in v.signed_field_ids) for f in v.fields],
            participants=[
                PortalParticipantResponse(
                    name=p.name,
                    role=p.role,
                    order=p.group_order,
                    status=p.status,
                    is_you=p.id == r.id,
                    finished_at=p.completed_at or p.declined_at,
                )
                for p in v.participants
            ],
            pages=[SnapshotPageResponse(**p) for p in v.pages],
        )


def portal_field(f: AgreementField, has_signature: bool) -> PortalFieldResponse:
    return PortalFieldResponse(
        id=f.id,
        type=f.type,
        page_index=f.page_index,
        x=f.x,
        y=f.y,
        width=f.width,
        height=f.height,
        required=f.required,
        label=f.label,
        value=f.value,
        has_signature=has_signature,
        completed=f.completed_at is not None,
        max_length=MAX_TEXT if f.type in ("text", "company") else None,
    )


class PortalSignatureResponse(BaseModel):
    field_id: uuid.UUID
    method: str
    created_at: datetime
