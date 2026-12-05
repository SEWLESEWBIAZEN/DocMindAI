"""Builds the benchmark environment on the real application and drives it.

Everything goes through the product's own HTTP API (TestClient), database,
object storage, processing orchestrator and extraction runner. The only things
injected are provider adapters, through the container's existing ports:

* ``llm_provider``: the configured model (offline extractive model by default)
  wrapped in ``RecordingLLM`` so the evaluator can see the prompts it was given;
* ``provider_factory``: optional, for BYOK scenarios;
* ``job_dispatcher`` / ``extraction_dispatch``: record background work so the
  harness runs it in-process, the way the worker does.

Layout (``datasets/workspaces.json``): organization A (owner + a member) with
the ``corpus`` and ``lab`` workspaces, the owner's ``personal`` workspace, and
organization B (``tenant_b``, another owner). All are on the Pro plan.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

import pymupdf
import pytest
from fastapi.testclient import TestClient

from documind.application.extraction.runner import ExtractionRunner
from documind.container import Container, build_container
from documind.core.config import Settings
from documind.main import create_app
from tests.ai_evaluation.framework.checks import CitationView, ExtractedValue, SourceView
from tests.ai_evaluation.framework.dataset_loader import Dataset
from tests.ai_evaluation.framework.models import CAREER_WORKSPACES, DocumentSpec, SchemaSpec
from tests.ai_evaluation.framework.provider_adapters import PromptRecord, RecordingLLM
from tests.integration.conftest import Api, Mailbox, RecordingDispatcher, _reset_state
from tests.integration.test_processing_pipeline import sql
from tests.integration.test_usage_and_quotas import assign, run_metered_job

PAGE_BREAK = "=== page ==="
User = Literal["owner", "member", "tenant_b"]
EMAILS = {
    "owner": "owner@org-a.example.com",
    "member": "member@org-a.example.com",
    "tenant_b": "owner@org-b.example.com",
}


# --------------------------------------------------------------------------- documents


def render_pdf(text: str, *, scanned: bool = False) -> bytes:
    """One PDF page per ``=== page ===`` section. ``scanned``: pages are images only,
    so the text is available to the product only through OCR."""
    out = pymupdf.open()
    for section in text.split(PAGE_BREAK):
        page = out.new_page()
        rect = pymupdf.Rect(56, 56, page.rect.width - 56, page.rect.height - 56)
        if not scanned:
            page.insert_textbox(rect, section.strip(), fontsize=10.5, fontname="helv")
            continue
        scratch = pymupdf.open()
        draft = scratch.new_page()
        draft.insert_textbox(rect, section.strip(), fontsize=12, fontname="helv")
        pix = draft.get_pixmap(dpi=200)
        page.insert_image(page.rect, pixmap=pix)
        scratch.close()
    data: bytes = out.tobytes()
    out.close()
    return data


def document_bytes(dataset: Dataset, spec: DocumentSpec) -> tuple[bytes, str]:
    text = dataset.text(spec.id)
    if spec.format in ("pdf", "scanned_pdf"):
        return render_pdf(text, scanned=spec.format == "scanned_pdf"), f"{spec.id}.pdf"
    return (text + spec.suffix).encode("utf-8"), f"{spec.id}.{spec.format}"


# --------------------------------------------------------------------------- app


@contextmanager
def app_session(
    settings: Settings, overrides: dict[str, Any]
) -> Iterator[tuple[Api, dict[str, Any]]]:
    """A fresh database and a running app with ``overrides`` set on its container.

    Mirrors ``make_api`` from the integration suite, without its function scope, so a
    benchmark module builds its documents once.
    """
    from documind.application.identity import mfa_service

    asyncio.run(_reset_state(settings))
    mailbox = Mailbox()
    dispatcher = RecordingDispatcher()
    container_overrides = {"job_dispatcher": dispatcher, **overrides}
    clock = {"offset": 0.0}
    patch = pytest.MonkeyPatch()
    patch.setattr(mfa_service, "_totp_clock", lambda: time.time() + clock["offset"])

    def factory(s: Settings) -> Container:
        container = build_container(s)
        container.email_sender = mailbox
        for name, value in container_overrides.items():
            setattr(container, name, value)
        return container

    client = TestClient(
        create_app(settings, container_factory=factory), base_url="http://testserver.local"
    )
    client.__enter__()
    try:
        api = Api(client=client, mail=mailbox, settings=settings, clock=clock)
        api.dispatcher = dispatcher
        yield api, container_overrides
    finally:
        client.__exit__(None, None, None)
        patch.undo()


class ExtractionQueue:
    """``extraction_dispatch`` stand-in: records runs so the harness executes them."""

    def __init__(self) -> None:
        self.runs: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def __call__(self, run_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
        self.runs.append((run_id, workspace_id))
        return True


@dataclass
class Space:
    name: str
    id: str
    owner: User
    documents: dict[str, str] = field(default_factory=dict)  # dataset id -> uuid
    collections: dict[str, str] = field(default_factory=dict)


@dataclass
class Reply:
    """What a question/summary request returned, plus the prompts behind it."""

    status_code: int
    body: dict[str, Any]
    prompts: list[PromptRecord]
    latency_ms: int

    @property
    def ok(self) -> bool:
        return self.status_code == 200

    @property
    def answer(self) -> str:
        return str(self.body.get("answer") or self.body.get("content") or "")

    @property
    def status(self) -> str:
        return str(self.body.get("status") or self.body.get("answer_status") or "")

    @property
    def citations(self) -> list[dict[str, Any]]:
        return list(self.body.get("citations") or [])

    @property
    def answer_prompt(self) -> PromptRecord | None:
        """The final answer prompt (the one carrying <question>)."""
        for record in reversed(self.prompts):
            if "<question>" in record.user or "<source" in record.user:
                return record
        return self.prompts[-1] if self.prompts else None


class Bench:
    """The benchmark environment for one test module."""

    def __init__(
        self,
        api: Api,
        dataset: Dataset,
        llm: RecordingLLM,
        overrides: dict[str, Any],
        extraction: ExtractionQueue,
    ) -> None:
        self.api = api
        self.dataset = dataset
        self.llm = llm
        self.overrides = overrides
        self.extraction = extraction
        self.headers: dict[str, dict[str, str]] = {}
        self.spaces: dict[str, Space] = {}
        self.secrets: dict[str, str] = {}
        self.by_uuid: dict[str, str] = {}

    # ---- setup ---------------------------------------------------------------

    def setup(self, workspaces: Sequence[str]) -> Bench:
        api = self.api
        owner = self.headers["owner"] = api.signup(EMAILS["owner"], name="Org A Owner")
        personal = str(api.client.get("/api/v1/me/workspaces", headers=owner).json()[0]["id"])
        org_a = str(api.create_org(owner, "Benchmark Org A")["id"])
        self.headers["member"] = api.add_member(org_a, owner, EMAILS["member"], "member")
        lab = str(api.create_org(owner, "Benchmark Lab")["id"])
        tenant_b = self.headers["tenant_b"] = api.signup(EMAILS["tenant_b"], name="Org B Owner")
        org_b = str(api.create_org(tenant_b, "Blue Nile Foods")["id"])
        ids = {"corpus": org_a, "lab": lab, "personal": personal, "tenant_b": org_b}
        # Career workspaces (personalized synthesis, ADR 0042): only when requested.
        for name in workspaces:
            if name in CAREER_WORKSPACES:
                ids[name] = str(api.create_org(owner, f"Career {name}")["id"])
        for name, wid in ids.items():
            assign(api, wid, "pro")
            self.spaces[name] = Space(name, wid, "tenant_b" if name == "tenant_b" else "owner")
        # Personal and tenant B are always built: they are what must never leak.
        for name in dict.fromkeys([*workspaces, "personal", "tenant_b"]):
            self._fill(self.spaces[name])
        self.process()
        for name in workspaces:
            space = self.spaces[name]
            for doc_id in self.dataset.workspaces[name].profiles:
                r = api.client.put(
                    f"/api/v1/workspaces/{space.id}/documents/{space.documents[doc_id]}/profile",
                    headers=self.headers[space.owner],
                )
                assert r.status_code == 200, r.text
        tenant_cv = self.spaces["tenant_b"].documents.get("cv-tenant-b")
        if tenant_cv:  # designated in its own tenant: must still never leak
            r = api.client.put(
                f"/api/v1/workspaces/{org_b}/documents/{tenant_cv}/profile", headers=tenant_b
            )
            assert r.status_code == 200, r.text
        for name in workspaces:
            space = self.spaces[name]
            for col in self.dataset.workspaces[name].restricted:
                r = api.client.put(
                    f"/api/v1/workspaces/{space.id}/collections/{space.collections[col]}/access",
                    json={"restricted": True},
                    headers=self.headers[space.owner],
                )
                assert r.status_code == 200, r.text
        return self

    def _fill(self, space: Space) -> None:
        spec = self.dataset.workspaces[space.name]
        headers = self.headers[space.owner]
        collection_of = {d: c for c, docs in spec.restricted.items() for d in docs}
        for col in spec.restricted:
            r = self.api.client.post(
                f"/api/v1/workspaces/{space.id}/collections", json={"name": col}, headers=headers
            )
            assert r.status_code == 201, r.text
            space.collections[col] = str(r.json()["id"])
        for doc_id in spec.documents:
            doc = self.dataset.documents[doc_id]
            content, filename = document_bytes(self.dataset, doc)
            form = {"title": doc.title}
            if doc_id in collection_of:
                form["collection_id"] = space.collections[collection_of[doc_id]]
            r = self.api.client.post(
                f"/api/v1/workspaces/{space.id}/documents",
                files={"file": (filename, content, "application/octet-stream")},
                data=form,
                headers=headers,
            )
            assert r.status_code == 201, f"{doc_id}: {r.text}"
            space.documents[doc_id] = str(r.json()["id"])
            self.by_uuid[space.documents[doc_id]] = doc_id

    def process(self) -> None:
        """Run every queued processing job like the worker does."""
        worker = {k: v for k, v in self.overrides.items() if k != "job_dispatcher"}
        while self.api.dispatcher.dispatched:
            job = self.api.dispatcher.dispatched.pop(0)
            outcome = run_metered_job(self.api, job, worker)
            assert outcome.status == "succeeded", f"processing job {job}: {outcome}"

    # ---- lookups -------------------------------------------------------------

    def doc(self, dataset_id: str) -> str:
        return self.spaces[self.dataset.workspace_of(dataset_id)].documents[dataset_id]

    def url(self, space: str, tail: str) -> str:
        return f"/api/v1/workspaces/{self.spaces[space].id}{tail}"

    def headers_for(self, user: User) -> dict[str, str]:
        return self.headers[user]

    # ---- requests ------------------------------------------------------------

    def _timed(self, method: str, url: str, user: User, **kw: Any) -> tuple[Any, int]:
        start = time.perf_counter()
        r = self.api.client.request(method, url, headers=self.headers[user], **kw)
        return r, int((time.perf_counter() - start) * 1000)

    def ask(
        self,
        question: str,
        *,
        space: str = "corpus",
        user: User = "owner",
        scope: Sequence[str] | None = None,
    ) -> Reply:
        body: dict[str, Any] = {"question": question}
        if scope:
            body["document_ids"] = [self.doc(d) for d in scope]
        mark = self.llm.mark()
        r, ms = self._timed("POST", self.url(space, "/ask"), user, json=body)
        return Reply(r.status_code, _json(r), self.llm.since(mark), ms)

    def converse(
        self,
        history: Sequence[str],
        question: str,
        *,
        space: str = "corpus",
        user: User = "owner",
        scope: Sequence[str] | None = None,
    ) -> Reply:
        body = {"document_ids": [self.doc(d) for d in scope or ()]}
        created = self.api.client.post(
            self.url(space, "/conversations"), json=body, headers=self.headers[user]
        )
        assert created.status_code == 201, created.text
        cid = created.json()["id"]
        for earlier in history:
            r = self.api.client.post(
                self.url(space, f"/conversations/{cid}/messages"),
                json={"content": earlier},
                headers=self.headers[user],
            )
            assert r.status_code in (200, 201), r.text
        mark = self.llm.mark()
        r, ms = self._timed(
            "POST",
            self.url(space, f"/conversations/{cid}/messages"),
            user,
            json={"content": question},
        )
        data = _json(r)
        message = data.get("assistant_message", data) if isinstance(data, dict) else {}
        code = 200 if r.status_code in (200, 201) else r.status_code
        return Reply(code, message, self.llm.since(mark), ms)

    def summarize(
        self,
        document: str,
        *,
        page_start: int | None = None,
        page_end: int | None = None,
        user: User = "owner",
    ) -> Reply:
        space = self.dataset.workspace_of(document)
        body = {k: v for k, v in {"page_start": page_start, "page_end": page_end}.items() if v}
        mark = self.llm.mark()
        r, ms = self._timed(
            "POST", self.url(space, f"/documents/{self.doc(document)}/summary"), user, json=body
        )
        return Reply(r.status_code, _json(r), self.llm.since(mark), ms)

    def extract(
        self, documents: Sequence[str], schema: SchemaSpec, *, user: User = "owner"
    ) -> tuple[dict[str, Any], list[PromptRecord], int]:
        """Start an extraction run, execute it like the worker, return its detail."""
        space = self.dataset.workspace_of(documents[0])
        body: dict[str, Any] = {
            "document_ids": [self.doc(d) for d in documents],
            "title": f"benchmark {schema.id}",
        }
        if schema.template:
            body["template"] = schema.template
        else:
            body["template"] = "custom"
            body["mode"] = schema.mode
            body["fields"] = [
                {"key": f.key, "label": f.label, "description": f.description, "type": f.type}
                for f in schema.fields
            ]
        start = time.perf_counter()
        r = self.api.client.post(
            self.url(space, "/extractions"), json=body, headers=self.headers[user]
        )
        assert r.status_code in (200, 201, 202), r.text
        run_id = str(r.json()["id"])
        mark = self.llm.mark()
        self.run_extractions()
        detail = self.api.client.get(
            self.url(space, f"/extractions/{run_id}"), headers=self.headers[user]
        )
        assert detail.status_code == 200, detail.text
        return detail.json(), self.llm.since(mark), int((time.perf_counter() - start) * 1000)

    def run_extractions(self) -> list[str]:
        outcomes = []
        while self.extraction.runs:
            run_id, _ = self.extraction.runs.pop(0)
            outcomes.append(asyncio.run(self._run_extraction(run_id)))
        return outcomes

    async def _run_extraction(self, run_id: uuid.UUID) -> str:
        c = build_container(self.api.settings)
        for name, value in self.overrides.items():
            if name not in ("job_dispatcher", "extraction_dispatch"):
                setattr(c, name, value)
        try:

            async def llm_for(w: uuid.UUID, user: uuid.UUID | None) -> Any:
                return (await c.ai_resolver().resolve(w, user_id=user)).llm

            return str(
                await ExtractionRunner(c.session_factory, llm_for, self.api.settings).run(run_id)
            )
        finally:
            await c.aclose()

    # ---- evidence verification ------------------------------------------------

    def chunk(self, chunk_id: str) -> Any | None:
        rows = sql(
            self.api,
            "SELECT id, workspace_id, document_id, text, page_start, page_end "
            "FROM document_chunks WHERE id = :id",
            id=uuid.UUID(chunk_id),
        )
        return rows[0] if rows else None

    def citation_views(self, citations: Sequence[dict[str, Any]], space: str) -> list[CitationView]:
        """Check every citation against the database: the chunk exists, belongs to the
        cited document in this workspace, and the page range is the chunk's own."""
        out = []
        workspace = uuid.UUID(self.spaces[space].id)
        for c in citations:
            number = int(c.get("number", 0))
            doc_uuid, chunk_id = c.get("document_id"), c.get("chunk_id")
            if c.get("url"):
                out.append(CitationView(number, None, None, False, "web citation"))
                continue
            row = self.chunk(chunk_id) if chunk_id else None
            dataset_doc = self.by_uuid.get(str(doc_uuid)) if doc_uuid else None
            problem = ""
            if row is None:
                problem = "chunk does not exist"
            elif row.workspace_id != workspace:
                problem = "chunk belongs to another workspace"
                dataset_doc = self.by_uuid.get(str(row.document_id))
            elif str(row.document_id) != str(doc_uuid):
                problem = "chunk belongs to a different document"
            elif (row.page_start, row.page_end) != (c.get("page_start"), c.get("page_end")):
                problem = (
                    f"page {c.get('page_start')}-{c.get('page_end')} but the passage is on "
                    f"{row.page_start}-{row.page_end}"
                )
            elif c.get("excerpt") and _squash(c["excerpt"]).strip(" .…") not in _squash(row.text):
                problem = "excerpt is not from the cited passage"
            text = (
                row.text
                if row is not None and not problem.startswith("chunk belongs to another")
                else None
            )
            out.append(CitationView(number, dataset_doc, text, not problem, problem))
        return out

    def source_views(self, prompt: PromptRecord | None) -> list[SourceView]:
        if prompt is None:
            return []
        titles = {d.title: d.id for d in self.dataset.documents.values()}
        return [SourceView(n, titles.get(t), text) for n, t, text in prompt.sources()]

    def extracted_values(
        self, detail: dict[str, Any], document: str, space: str
    ) -> tuple[list[dict[str, ExtractedValue]], list[str]]:
        """Per result row of ``document``: key -> value with verified evidence."""
        doc_uuid = self.doc(document)
        rows: list[dict[str, ExtractedValue]] = []
        problems: list[str] = []
        workspace = uuid.UUID(self.spaces[space].id)
        for row in detail.get("results", []):
            if str(row["document_id"]) != doc_uuid:
                continue
            values: dict[str, ExtractedValue] = {}
            for key, cited in row["values"].items():
                if not isinstance(cited, dict) or "value" not in cited:
                    problems.append(f"{key}: not a cited value")
                    continue
                chunk = self.chunk(cited["chunk_id"]) if cited.get("chunk_id") else None
                problem = ""
                if chunk is None:
                    problem = "no evidence passage"
                elif chunk.workspace_id != workspace or str(chunk.document_id) != doc_uuid:
                    problem = "evidence from another document or workspace"
                elif (chunk.page_start, chunk.page_end) != (
                    cited.get("page_start"),
                    cited.get("page_end"),
                ):
                    problem = "evidence page range doesn't match its passage"
                values[key] = ExtractedValue(
                    str(cited["value"]),
                    str(cited["date"]) if cited.get("date") else None,
                    not problem,
                    chunk.text if chunk is not None and not problem else None,
                    problem,
                )
            rows.append(values)
        return rows, problems


def _json(r: Any) -> dict[str, Any]:
    try:
        data = r.json()
    except ValueError:
        return {"raw": r.text[:300]}
    return data if isinstance(data, dict) else {"items": data}


def _squash(text: str) -> str:
    return " ".join(str(text).split()).casefold()


@contextmanager
def bench(
    settings: Settings,
    dataset: Dataset,
    llm: RecordingLLM,
    workspaces: Sequence[str],
    extra: dict[str, Any] | None = None,
) -> Iterator[Bench]:
    queue = ExtractionQueue()
    overrides = {"llm_provider": llm, "extraction_dispatch": queue, **(extra or {})}
    with app_session(settings, overrides) as (api, all_overrides):
        yield Bench(api, dataset, llm, all_overrides, queue).setup(workspaces)
