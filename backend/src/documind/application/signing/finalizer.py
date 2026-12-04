"""Finalization: the signed PDF, the completion certificate and the signed document (§6.4).

Runs in the worker, once every recipient has finished (the agreement is FINALIZING).

1. **Claim** — lock the agreement row (``SKIP LOCKED``), check it is FINALIZING with no
   final file and no live lease, take a lease and count the attempt.
2. **Build** (no transaction open) — stamp every completed field onto the snapshot, render
   the certificate, write both under attempt-numbered keys.
3. **Commit** (one transaction, row locked again) — the final and certificate file rows,
   the signed DocuMind document (C4), the evidence, COMPLETED, the completion emails.

Exactly once: the row lock, the "no final file" check and the unique index on
``(agreement_id, kind='final')``. Files written by an attempt that lost or failed are
deleted here, and anything left behind is found by the orphan reconciler.

The signed document gets **its own copy** of the final PDF: deleting or replacing a
document removes its stored files, and that must never remove signing evidence.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from documind.application.identity.common import utcnow
from documind.application.ports import ObjectStorageProvider
from documind.application.processing.jobs import new_job
from documind.application.signing import evidence, notifications, workflow
from documind.application.signing.agreement_service import collection_name
from documind.application.signing.common import (
    discard,
    file_key,
    get_bytes,
    put_bytes,
    recipients_of,
)
from documind.core.config import Settings
from documind.domain.documents.files import DocumentFormat
from documind.domain.signing.fields import SIGNATURE_TYPES, FieldBox, FieldType
from documind.domain.signing.states import (
    RECIPIENT_DONE,
    AgreementEvent,
    AgreementStatus,
    RecipientStatus,
    next_agreement_status,
)
from documind.infrastructure.database.models import (
    Agreement,
    AgreementField,
    AgreementFile,
    AgreementRecipient,
    AgreementSignature,
    CollectionMember,
    Document,
    DocumentCollection,
    DocumentCollectionItem,
    DocumentVersion,
    User,
)
from documind.infrastructure.signing.certificate import (
    CertificateData,
    CertificateRecipient,
    render_certificate,
)
from documind.infrastructure.signing.snapshot import SnapshotPage
from documind.infrastructure.signing.stamp import StampItem, StampKind, stamp

logger = logging.getLogger(__name__)

#: Back-off before a failed attempt is retried by the sweep (attempt 1, 2, …).
RETRY_DELAYS = (60, 300, 900, 1800, 3600)


class FinalizeError(Exception):
    """A problem with the agreement itself (not a passing outage)."""


@dataclass(frozen=True, slots=True)
class _Built:
    final: bytes
    final_sha256: str
    certificate: bytes
    certificate_sha256: str
    final_key: str
    certificate_key: str


class Finalizer:
    def __init__(
        self,
        data: async_sessionmaker[AsyncSession],
        control: async_sessionmaker[AsyncSession],
        storage: ObjectStorageProvider,
        settings: Settings,
        *,
        #: Hands the signed document's processing job (job id, workspace id) to the queue.
        dispatch_processing: Callable[[uuid.UUID, uuid.UUID], Awaitable[bool]],
        notify: Callable[[uuid.UUID], Awaitable[Any]],
    ) -> None:
        self._data = data
        self._control = control
        self._storage = storage
        self._settings = settings
        self._dispatch_processing = dispatch_processing
        self._notify = notify

    # ------------------------------------------------------------------ claim

    async def _claim(self, agreement_id: uuid.UUID, workspace_id: uuid.UUID) -> int | None:
        """Take the lease; returns the attempt number, or None if there's nothing to do."""
        now = utcnow()
        async with self._data() as s:
            a = (
                await s.execute(
                    select(Agreement)
                    .where(Agreement.id == agreement_id, Agreement.workspace_id == workspace_id)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if a is None or a.status != AgreementStatus.FINALIZING.value:
                return None
            if a.finalize_lease_until is not None and a.finalize_lease_until > now:
                return None  # another worker has it
            if await _final_file(s, a) is not None:
                return None
            a.finalize_attempts += 1
            a.finalize_lease_until = now + timedelta(
                seconds=self._settings.signing_finalize_lease_seconds
            )
            attempt = a.finalize_attempts
            await s.commit()
            return attempt

    # ------------------------------------------------------------------ run

    async def run(self, agreement_id: uuid.UUID, workspace_id: uuid.UUID) -> str:
        attempt = await self._claim(agreement_id, workspace_id)
        if attempt is None:
            return "skipped"
        built: _Built | None = None
        try:
            built = await self._build(agreement_id, workspace_id, attempt)
            job_id = await self._commit(agreement_id, workspace_id, built)
        except Exception as exc:
            if built is not None:
                await discard(self._storage, built.final_key)
                await discard(self._storage, built.certificate_key)
            logger.warning(
                "agreement finalization failed",
                extra={"agreement_id": str(agreement_id), "error": type(exc).__name__},
                exc_info=not isinstance(exc, FinalizeError),
            )
            return await self._failed(agreement_id, workspace_id, exc)
        if job_id is None:  # lost the race at commit: another attempt finished it
            await discard(self._storage, built.final_key)
            await discard(self._storage, built.certificate_key)
            return "skipped"
        await self._dispatch_processing(job_id, workspace_id)
        await self._notify(workspace_id)
        return "completed"

    async def _failed(
        self, agreement_id: uuid.UUID, workspace_id: uuid.UUID, exc: Exception
    ) -> str:
        message = str(exc)[:280] if isinstance(exc, FinalizeError) else type(exc).__name__
        async with self._data() as s:
            a = (
                await s.execute(
                    select(Agreement)
                    .where(Agreement.id == agreement_id, Agreement.workspace_id == workspace_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if a is None or a.status != AgreementStatus.FINALIZING.value:
                return "skipped"
            a.finalize_error = message
            if a.finalize_attempts >= self._settings.signing_finalize_max_attempts:
                a.status = next_agreement_status(
                    AgreementStatus.FINALIZING, AgreementEvent.FINALIZE_FAILED
                ).value
                a.finalize_lease_until = None
                await evidence.append(
                    s,
                    a,
                    "finalization.failed",
                    evidence.Actor.system(),
                    {"attempts": a.finalize_attempts, "error": message},
                )
                outcome = "failed"
            else:
                delay = RETRY_DELAYS[min(a.finalize_attempts, len(RETRY_DELAYS)) - 1]
                a.finalize_lease_until = utcnow() + timedelta(seconds=delay)  # the sweep retries
                outcome = "retry"
            await s.commit()
        return outcome

    # ------------------------------------------------------------------ build

    async def _build(
        self, agreement_id: uuid.UUID, workspace_id: uuid.UUID, attempt: int
    ) -> _Built:
        async with self._data() as s:
            a = (
                await s.execute(
                    select(Agreement).where(
                        Agreement.id == agreement_id, Agreement.workspace_id == workspace_id
                    )
                )
            ).scalar_one()
            snapshot = (
                await s.execute(
                    select(AgreementFile).where(
                        AgreementFile.agreement_id == a.id,
                        AgreementFile.workspace_id == a.workspace_id,
                        AgreementFile.kind == "snapshot",
                    )
                )
            ).scalar_one_or_none()
            if snapshot is None:
                raise FinalizeError("The agreement has no snapshot.")
            recipients = await recipients_of(s, a)
            fields = list(
                (
                    await s.execute(
                        select(AgreementField).where(
                            AgreementField.agreement_id == a.id,
                            AgreementField.workspace_id == a.workspace_id,
                        )
                    )
                ).scalars()
            )
            signatures = {
                sig.field_id: sig
                for sig in (
                    await s.execute(
                        select(AgreementSignature).where(
                            AgreementSignature.agreement_id == a.id,
                            AgreementSignature.workspace_id == a.workspace_id,
                        )
                    )
                ).scalars()
            }
            files = {
                f.id: f
                for f in (
                    await s.execute(
                        select(AgreementFile).where(
                            AgreementFile.agreement_id == a.id,
                            AgreementFile.workspace_id == a.workspace_id,
                            AgreementFile.kind == "signature",
                        )
                    )
                ).scalars()
            }
            chain = await evidence.events(s, a)
        if not chain or not evidence.verify_chain(chain).ok:
            raise FinalizeError("The agreement's evidence log doesn't verify.")
        if any(RecipientStatus(r.status) not in RECIPIENT_DONE for r in recipients):
            raise FinalizeError("Not every recipient has finished.")

        items: list[StampItem] = []
        for f in fields:
            box = FieldBox(f.page_index, f.x, f.y, f.width, f.height)
            kind = FieldType(f.type)
            if kind in SIGNATURE_TYPES:
                sig = signatures.get(f.id)
                if sig is None:
                    raise FinalizeError(f"Signature field {f.id} has no signature.")
                image_file = files.get(sig.file_id)
                if image_file is None:
                    raise FinalizeError(f"The signature image for field {f.id} is missing.")
                image = await get_bytes(self._storage, image_file.storage_key)
                items.append(StampItem(box, StampKind.IMAGE, image=image))
            elif kind is FieldType.CHECKBOX:
                if f.value == "true":
                    items.append(StampItem(box, StampKind.CHECK))
                elif f.required:
                    raise FinalizeError(f"Required checkbox {f.id} isn't ticked.")
            elif f.value:
                items.append(StampItem(box, StampKind.TEXT, text=f.value))
            elif f.required:
                raise FinalizeError(f"Required field {f.id} is empty.")

        source = await get_bytes(self._storage, snapshot.storage_key)
        pages = [SnapshotPage.from_json(p) for p in snapshot.page_geometry or []]
        stamped = await asyncio.to_thread(stamp, source, pages, items)

        sender_name, sender_email = await self._sender(a)
        completions = {
            e.recipient_id: e for e in chain if e.type in ("recipient.signed", "recipient.approved")
        }
        cert = await asyncio.to_thread(
            render_certificate,
            CertificateData(
                agreement_id=str(a.id),
                title=a.title,
                sender_name=sender_name,
                sender_email=sender_email,
                routing=a.routing,
                source_sha256=a.source_sha256 or "",
                snapshot_sha256=snapshot.sha256,
                final_sha256=stamped.sha256,
                sent_at=a.sent_at,
                completed_at=utcnow(),
                chain_head=chain[-1].hash,
                recipients=[
                    CertificateRecipient(
                        name=r.name,
                        email=r.email,
                        role=r.role,
                        order=r.group_order,
                        auth_method=str(
                            (completions[r.id].details or {}).get("auth_method", r.auth_method)
                        )
                        if r.id in completions
                        else r.auth_method,
                        action="approved" if r.role == "approver" else "signed",
                        acted_at=r.completed_at,
                        consented_at=r.consented_at,
                        ip_address=completions[r.id].ip_address if r.id in completions else None,
                    )
                    for r in recipients
                ],
            ),
        )
        final_key = file_key(workspace_id, agreement_id, f"final-{attempt}.pdf")
        certificate_key = file_key(workspace_id, agreement_id, f"certificate-{attempt}.pdf")
        await put_bytes(self._storage, final_key, stamped.data, "application/pdf", stamped.sha256)
        try:
            await put_bytes(
                self._storage, certificate_key, cert.data, "application/pdf", cert.sha256
            )
        except BaseException:
            await discard(self._storage, final_key)
            raise
        return _Built(
            stamped.data, stamped.sha256, cert.data, cert.sha256, final_key, certificate_key
        )

    async def _sender(self, a: Agreement) -> tuple[str, str]:
        if a.created_by_user_id is None:
            return "Former member", ""
        async with self._control() as c:
            user = await c.get(User, a.created_by_user_id)
        return (user.display_name, user.email) if user else ("Former member", "")

    # ------------------------------------------------------------------ commit

    async def _commit(
        self, agreement_id: uuid.UUID, workspace_id: uuid.UUID, built: _Built
    ) -> uuid.UUID | None:
        doc_key: str | None = None
        async with self._data() as s:
            a = (
                await s.execute(
                    select(Agreement)
                    .where(Agreement.id == agreement_id, Agreement.workspace_id == workspace_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if (
                a is None
                or a.status != AgreementStatus.FINALIZING.value
                or await _final_file(s, a) is not None
            ):
                return None
            try:
                for kind, key, data, digest in (
                    ("final", built.final_key, built.final, built.final_sha256),
                    (
                        "certificate",
                        built.certificate_key,
                        built.certificate,
                        built.certificate_sha256,
                    ),
                ):
                    s.add(
                        AgreementFile(
                            agreement_id=a.id,
                            workspace_id=a.workspace_id,
                            kind=kind,
                            storage_key=key,
                            sha256=digest,
                            size_bytes=len(data),
                            media_type="application/pdf",
                        )
                    )
                await s.flush()
                recipients = await recipients_of(s, a)
                document_id, job_id, doc_key = await self._signed_document(s, a, recipients, built)
                now = utcnow()
                a.status = next_agreement_status(
                    AgreementStatus.FINALIZING, AgreementEvent.FINALIZED
                ).value
                a.completed_at = now
                a.finalize_lease_until = None
                a.finalize_error = None
                a.signed_document_id = document_id
                a.lock_version += 1
                await evidence.append(
                    s,
                    a,
                    "agreement.completed",
                    evidence.Actor.system(),
                    {
                        "final_sha256": built.final_sha256,
                        "certificate_sha256": built.certificate_sha256,
                        "signed_document_id": str(document_id),
                        "attempts": a.finalize_attempts,
                    },
                )
                sender = await self._sender_email(a)
                await workflow.notify_participants(
                    s, a, recipients, notifications.COMPLETED, sender_email=sender
                )
                await s.commit()
            except BaseException:
                await s.rollback()
                if doc_key:
                    await discard(self._storage, doc_key)
                raise
        return job_id

    async def _sender_email(self, a: Agreement) -> str | None:
        if a.created_by_user_id is None:
            return None
        async with self._control() as c:
            user = await c.get(User, a.created_by_user_id)
        return user.email if user else None

    async def _signed_document(
        self,
        s: AsyncSession,
        a: Agreement,
        recipients: list[AgreementRecipient],
        built: _Built,
    ) -> tuple[uuid.UUID, uuid.UUID, str]:
        """The signed PDF as a DocuMind document, placed per C4 (design §15)."""
        collections = await self._collections_for(s, a, recipients)
        document_id, version_id = uuid.uuid4(), uuid.uuid4()
        key = f"workspaces/{a.workspace_id}/documents/{document_id}/versions/{version_id}"
        await put_bytes(self._storage, key, built.final, "application/pdf", built.final_sha256)
        title = f"{a.title.strip()[:240]} (signed)"
        safe = "".join(ch for ch in a.title if ch.isalnum() or ch in " -_.,()")[:80].strip()
        filename = f"{safe or 'agreement'} (signed).pdf"
        doc = Document(
            id=document_id,
            workspace_id=a.workspace_id,
            title=title,
            original_filename=filename,
            format=DocumentFormat.PDF.value,
            media_type="application/pdf",
            size_bytes=len(built.final),
            checksum_sha256=built.final_sha256,
            status="pending",
            uploaded_by_user_id=a.created_by_user_id,
        )
        s.add(doc)
        await s.flush()
        s.add(
            DocumentVersion(
                id=version_id,
                document_id=document_id,
                workspace_id=a.workspace_id,
                version_number=1,
                storage_key=key,
                original_filename=filename,
                format=DocumentFormat.PDF.value,
                media_type="application/pdf",
                size_bytes=len(built.final),
                checksum_sha256=built.final_sha256,
                # Generated by DocuMind from the already-scanned snapshot.
                scan_status="not_scanned",
                uploaded_by_user_id=a.created_by_user_id,
            )
        )
        await s.flush()
        doc.current_version_id = version_id
        for collection_id in collections:
            s.add(
                DocumentCollectionItem(
                    collection_id=collection_id,
                    document_id=document_id,
                    workspace_id=a.workspace_id,
                    added_by_user_id=a.created_by_user_id,
                )
            )
        job = new_job(doc, self._settings, now=utcnow(), requested_by=None, dispatched=True)
        s.add(job)
        await s.flush()
        return document_id, job.id, key

    async def _collections_for(
        self, s: AsyncSession, a: Agreement, recipients: list[AgreementRecipient]
    ) -> list[uuid.UUID]:
        """C4: the source's restricted collections, otherwise one for the participants."""
        if a.source_document_id is not None:
            inherited = list(
                (
                    await s.execute(
                        select(DocumentCollection.id)
                        .join(
                            DocumentCollectionItem,
                            DocumentCollectionItem.collection_id == DocumentCollection.id,
                        )
                        .where(
                            DocumentCollectionItem.document_id == a.source_document_id,
                            DocumentCollectionItem.workspace_id == a.workspace_id,
                            DocumentCollection.workspace_id == a.workspace_id,
                            DocumentCollection.restricted.is_(True),
                        )
                        .order_by(DocumentCollection.id)
                    )
                ).scalars()
            )
            if inherited:
                return inherited
        people = {r.user_id for r in recipients if r.user_id is not None}
        if a.created_by_user_id is not None:
            people.add(a.created_by_user_id)
        collection_id = a.collection_id
        existing = (
            await s.get(DocumentCollection, collection_id) if collection_id is not None else None
        )
        if existing is None or existing.workspace_id != a.workspace_id or not existing.restricted:
            collection_id = uuid.uuid4()
            s.add(
                DocumentCollection(
                    id=collection_id,
                    workspace_id=a.workspace_id,
                    name=collection_name(a.title, collection_id),
                    description="Created by DocuMind Sign for one agreement's participants.",
                    restricted=True,
                    kind="agreement",
                    created_by_user_id=a.created_by_user_id,
                )
            )
            await s.flush()
            a.collection_id = collection_id
            members: set[uuid.UUID] = set()
        else:
            members = set(
                (
                    await s.execute(
                        select(CollectionMember.user_id).where(
                            CollectionMember.collection_id == collection_id,
                            CollectionMember.workspace_id == a.workspace_id,
                        )
                    )
                ).scalars()
            )
        target = a.collection_id
        if target is None:  # pragma: no cover - set above
            raise FinalizeError("No collection for the signed document.")
        for user_id in sorted(people - members, key=str):
            s.add(
                CollectionMember(collection_id=target, user_id=user_id, workspace_id=a.workspace_id)
            )
        await s.flush()
        return [target]


async def _final_file(s: AsyncSession, a: Agreement) -> AgreementFile | None:
    return (
        await s.execute(
            select(AgreementFile).where(
                AgreementFile.agreement_id == a.id,
                AgreementFile.workspace_id == a.workspace_id,
                AgreementFile.kind == "final",
            )
        )
    ).scalar_one_or_none()
