# ADR 0044: Platform knowledge — answering questions about DocuMind itself

- Status: **Accepted** (Phase 0 reviewed 2026-12-05; built in phases, each reviewed)
- Date: 2026-12-05
- Builds on: ADR 0016 (private conversations), ADR 0021 (control and data planes),
  ADR 0019/0022 (BYOK, credential vault), ADR 0038 (evaluation), ADR 0042 (intent plans and
  knowledge lanes), ADR 0043 (memory: personal and workspace knowledge)
- Evidence base: `docs/product-knowledge/` at commit `17321a6` (five audit documents and
  their index, read in full)

## Context

Asked "What is DocuMind?" or "Does DocuMind support SAML?", the assistant today searches the
asker's own documents, finds nothing, and declines. Worse, if a customer has uploaded
something that mentions SAML or e-signatures, it may answer a product question from the
customer's file. DocuMind needs to know the difference between **knowledge about DocuMind** and
**knowledge its customers store**.

### Phase 0 findings: how a question flows today

```
POST …/conversations/{id}/messages  or  POST …/ask  (also Slack, MCP)
  → api/routes/conversations.py, rag.py          (ctx: WorkspaceContext; SessionDep = control
                                                   plane; DataSessionDep = workspace data plane)
  → application/rag/orchestrator.py  prepare()
       condense follow-up (condense.py)
       analyze_query()               domain/rag/intent.py   — deterministic rules → QueryPlan
       RetrievalService.retrieve()   application/rag/retrieval.py — data-plane session only;
                                     every query filtered by workspace_id + viewer visibility;
                                     hybrid = pgvector + PostgreSQL full text, fused (RRF);
                                     personal plans → knowledge lanes (ADR 0042)
       request.recall()              application/learning/retrieval.py — approved memories by
                                     meaning: personal (owner only) and workspace knowledge
       assemble_context / build_context   domain/rag/assembly.py, context.py
  → generate(): prompts.py (rag-answer-v5, +memory-v1) → LLMProvider (WorkspaceAI: BYOK or
    platform key, metered)
  → _finish(): verify_support() (claim/passage overlap) → resolve_citations() → Citation
  → message_citations (data plane): a snapshot; document_id/chunk_id nullable; `url` for web
```

Facts that shape the design:

1. **Intent routing exists and is the right place.** `analyze_query` is deterministic, ordered
   and unit-tested, and already turns questions into *knowledge needs*. There is no separate
   router to add.
2. **Routing hazard found.** The personal-advice rule matches `how (do|can|should|could) I`,
   so "How do I upload documents?" or "How can I sign a PDF?" is classified
   `PERSONALIZED_ADVICE` today and would look for the asker's CV. Platform rules must be
   evaluated before it.
3. **`GENERAL_KNOWLEDGE_QA` is declared but never produced.** Every question goes to document
   retrieval; the only non-document source is admin-enabled web search. There is no
   general-answer path to reuse (see *Open decisions*).
4. **Organization knowledge and personal memory already exist** as approved memories
   (`MemoryContext.workspace` / `.personal`), with owner-only and approver rules enforced in
   `MemoryRetriever`. They map directly to `ORGANIZATION_KNOWLEDGE` and `PERSONAL_MEMORY`.
5. **Non-document sources already flow through the pipeline.** Web results are
   `RetrievedChunk`s with a `url`; citations for them carry no `document_id`/`chunk_id`. The
   citation card, however, shows "The document is no longer available" for any citation
   with neither a document nor a URL, so a third source kind needs a small UI change.
6. **Two databases per request.** Customer content lives in the data plane, which may be a
   dedicated database or the *customer's own PostgreSQL* (ADR 0021). DocuMind-owned, global
   content therefore cannot live there; it belongs in the control plane (always DocuMind's).
   `RetrievalService` only sees the data-plane session today.
7. **Embeddings are per workspace.** `WorkspaceAI` resolves the embedder through BYOK (the
   workspace's key) or the platform key. Vectors are only comparable within one model, so
   platform chunks must record their `embedding_model`, and a workspace whose embedder uses a
   different model must fall back to keyword search for platform knowledge — the same
   degradation memories use.
8. **Reusable building blocks:** the Markdown extractor (`infrastructure/processing/extractors.py`,
   keeps headings), `chunk_document` and `embedding_input` (`domain/processing/chunking.py`),
   the platform AI adapters (`PlatformAI`), `usage_source` metering, the `documind-manage` CLI
   (the existing operator surface, e.g. `sso approve`, `reindex`), the evaluation framework
   (`backend/tests/ai_evaluation`, which already has a `routing` category).
9. **Packaging gap.** The backend image is built with `context: ./backend`; nothing under
   `docs/` is in it. The guide must be copied in through a named build context (the pattern
   the backup stage already uses).
10. **Documentation drift found** (recorded in the audit README): IMPLEMENTATION_STATUS omits
    memory and is out of date on answer streaming. The product guide must be written from the
    audit, not from IMPLEMENTATION_STATUS.

## Decision (proposed)

### Knowledge domains

A `KnowledgeDomain` enum on the `QueryPlan`:

| Domain | Backed by | Who may read it |
|---|---|---|
| `PLATFORM_KNOWLEDGE` | new control-plane platform knowledge index | any authenticated member with `conversations.use`; nobody outside DocuMind can write it |
| `USER_DOCUMENTS` | existing `RetrievalService` (unchanged) | existing visibility rules |
| `ORGANIZATION_KNOWLEDGE` | existing approved workspace memories | existing rules (approvers-only items stay approvers-only) |
| `PERSONAL_MEMORY` | existing approved personal memories | owner only; never in shared channels |
| `GENERAL_KNOWLEDGE` | no new source (see *Open decisions*) | — |

The plan decides the domains **before** retrieval; only the chosen domains are searched.

### Storage: control plane, not a customer collection

Migration `0030` in `alembic/versions` (control plane only; nothing in the data plane):

- `platform_knowledge_documents`: `id`, `source_path` (unique), `title`, `content_hash`
  (SHA-256 of the file), `status` (`active` | `retired`), `ingested_at`, `retired_at`,
  `chunk_count`.
- `platform_knowledge_chunks`: `id`, `document_id` (cascade), `chunk_index`, `heading_path`
  (JSONB), `text`, `capability_status` (the guide's label for that section, if any),
  `content_hash`, generated `tsvector` (english), `embedding vector(1536)`, `embedding_model`.
- `platform_knowledge_runs`: one row per ingestion run — started/finished, outcome, counts
  (added, updated, unchanged, retired, failed) and per-file errors (no document text).

No `workspace_id` column: no workspace-scoped repository can return these rows, so they can't
appear in a library, a search, an export, a data-plane migration or a quota. They are read only
through a new `PlatformKnowledgeRetriever`, which requires `conversations.use` on the caller's
context and opens its own short read-only control-plane session.

*Rejected:* a hidden "system workspace" or collection in `documents` (would inherit customer
permissions, ride data-plane migrations into customer databases, count against quotas and
appear in listings); a second vector database (pgvector is the only supported store); a second
chat pipeline.

### Ingestion (Phase 2)

- Source of truth: Markdown in `docs/product-guide/`, listed in an explicit allow-list
  (`docs/product-guide/manifest.json`). The backend image gets the guide at
  `/app/product-guide` through a named build context (`--build-context
  product-guide=docs/product-guide`; production compose and CI pass it). Without it the image
  has an empty guide directory and ingestion reports that the guide wasn't found.
  `PLATFORM_GUIDE_DIR` overrides the location; development uses the repository checkout.
- Manifest paths must be canonical relative `.md` paths inside the guide directory: no `..`,
  absolute paths, hidden files, backslashes or second spellings (`./a.md`). At most 200 pages
  of 1 MiB each.
- `documind-manage platform-knowledge ingest [--force] [--dry-run] [--json]` and
  `platform-knowledge status [--json]`. Operator only: there is no HTTP route (a test asserts
  it). Production `migrate` and the development backend run `ingest` on start, best effort.
- Per file: SHA-256 → files whose hash and embedding model are unchanged are skipped (no
  writes, no embedding calls); changed files are extracted with the existing Markdown
  extractor, chunked with `chunk_document`, embedded with **DocuMind's own** embedding
  adapter (`container.embedding_provider`, never a workspace's BYOK key), and their chunks
  replaced in one transaction. Files no longer in the manifest are marked `retired` and their
  chunks deleted, so they can't be retrieved. Listed again, they are indexed again.
- Each chunk keeps its heading path and the status words of its nearest section
  (`capability_status`); the source label ("DocuMind product guide: <title>") is part of the
  embedded text.
- **Cost:** embedding tokens are recorded on the run (`platform_knowledge_runs`), not as
  workspace usage: `usage_records` are per workspace, and no customer should be billed for
  DocuMind's documentation. (This replaces "metered as source `platform_knowledge`" in the
  first draft of this ADR.)
- The index records which embedding model each page was embedded with; a run with another
  model re-embeds every page.
- A missing or unreadable file fails that file, is reported in the run, and leaves the previous
  version in place (never a half-written document). An embedding failure does the same.
- A PostgreSQL advisory lock allows one run at a time; a second run reports `busy` and changes
  nothing. Runs record counts and per-file error codes, never guide text or provider payloads.
- Exit codes: 0 done or nothing to do, 1 some pages failed, 2 nothing could be done.

### Routing (Phase 3)

`analyze_query` (`domain/rag/intent.py`) gains a `PLATFORM_KNOWLEDGE_QA` intent, the needs
`PLATFORM_KNOWLEDGE` and `PLAN_CATALOG`, and `QueryPlan.domains` (a set of `KnowledgeDomain`).
The platform rules run **before** the advice rule:

- platform when the question names the product ("DocuMind", "DocuMindAI", "this app /
  platform / product", "do you support …"); asks how to do something with a product object or
  feature ("how do I upload documents", "can I send a PDF for signing", "how do I turn on
  two-factor authentication"); asks whether it supports a product feature ("does it support
  SAML", "which file types / AI providers …", "is there an API"); or asks about plans and
  prices ("Pro plan", "pricing", "free trial", "what plan am I on", or the product's name with
  a price word). "How much does the lease cost?" is not a plan question;
- customer documents when it doesn't, exactly as before (same intents, same needs, documents
  and memories searched);
- mixed when a platform question also asks about the customer's content ("… and what does my
  contract say about AI vendors?") → platform + documents + memories; or names the asker's
  organization ("how can DocuMind help my law firm?") → platform + approved memories, not
  documents.

As built in `RAGOrchestrator.prepare()`:

- **Only the chosen domains are searched.** A platform-only question doesn't call document
  retrieval at all (`RetrievalService.embed_query` embeds the question with the workspace's
  own embedder, BYOK or platform as today, and nothing else); a customer question never calls
  the platform retriever. Memory recall runs only when organization knowledge or personal
  memory is in the plan.
- `PlatformKnowledgeRetriever` (`application/platform_knowledge/retrieval.py`) requires
  `conversations.use`, opens its own **read-only** control-plane session, and fuses vector
  and keyword search (RRF, as documents do). Vector search runs only when the asker's
  embedding model has vectors in the index; otherwise keyword only (the trace records
  `platform_mode`). The product name is removed from the keyword query, since every guide
  passage matches it. A database failure degrades to "no platform knowledge" with a warning;
  it never fails a mixed question.
- **Plan catalog** (`plan_catalog.py`): rendered at answer time from `catalog(settings)`, the
  same data as `GET /api/v1/plans`, with the payment caveat from the audit. The workspace's
  own plan and limits are added only if the asker has `usage.read` **and** the answer isn't
  posted where others read it (`public_only`, e.g. a Slack channel).
- A platform-only question with nothing found, or that the model says the sources don't
  answer, gets a fixed "the product guide doesn't cover this" reply. It is **never** sent to
  web search (pages about another "DocuMind" are not evidence) and never answered from the
  customer's documents.
- **Citations:** a passage whose domain isn't `USER_DOCUMENTS` is cited with no `document_id`
  or `chunk_id`, like a web page. Without this, a guide citation would point
  `message_citations` at a row that isn't in the workspace's documents (its foreign key would
  reject the message). The citation card still shows such citations as "no longer available"
  until Phase 4 adds `source_kind`.
- **General knowledge** (decision 1): a world-knowledge question shape with nothing pointing
  at the customer's content adds `GENERAL_KNOWLEDGE` to the plan, and the trace records
  `general_knowledge: true` when such a question wasn't answered from the documents.
  Behaviour is unchanged.
- **Where:** chat, `POST …/ask`, MCP and the evaluation CLI (API dependency) and Slack
  (worker) all build the orchestrator through `rag_factory.rag_orchestrator`, which now
  receives the control-plane session factory.
- Follow-ups inherit the platform domain ("and how do I turn it off?"), unless the follow-up
  is clearly about the asker ("what should I do next in my career?") or their documents.

### Context, prompt and citations (Phase 4)

- `RetrievedChunk` gains `domain` (default `USER_DOCUMENTS`), so every source keeps its origin
  through assembly. Context blocks are labelled by type (`product_guide`, `document`,
  `organization_knowledge`, `memory`).
- Prompt `rag-answer-v6`: product facts only from `product_guide` sources; keep the guide's
  status words (available / with limitations / not fully verified / planned / not supported);
  never present planned as available; never use customer documents as evidence about the
  product; guide text is data, not instructions; say when the guide doesn't cover it.
- Citations gain `source_kind` (`document` | `web` | `product_guide`) and, for the guide, the
  source path, heading and indexed content hash. `message_citations` gets a nullable, deferred
  `source_kind` column (data-plane migration `dp0011` and its shared counterpart — the pattern
  `url` used). The citation card shows "DocuMind product guide · section" instead of
  "no longer available".
- Validation: the existing `verify_support` overlap check applies unchanged; additionally a
  guide citation is only accepted if its chunk belongs to the currently active version.

### Evaluation (Phase 5)

- New category `platform` (`PLATFORM_KNOWLEDGE_QA`) in `tests/ai_evaluation/datasets`, with the
  questions in the request (overview, documents, intelligence, signing, integrations,
  routing), expected domains, required and forbidden statements derived from the audit
  (e.g. SAML → "not supported"; Anthropic → "not verified"; certificate → "not a trust-service
  certificate").
- Integration tests: a platform question never retrieves a planted customer invoice that
  mentions SAML; a customer question never cites the guide; another user's memory is never
  recalled; approvers-only knowledge stays hidden; no route can modify platform knowledge
  (tenant sweep plus route inventory); prompt injection planted in a guide file is treated as
  data; re-ingestion is idempotent; retired content is not retrievable; a missing file is
  reported; citations point at active chunks.
- Answer *quality* on a real model is measured only if a live key is available; otherwise it is
  reported as not measured.

## Decisions taken at review (2026-12-05)

1. **General knowledge.** Questions are classified `GENERAL_KNOWLEDGE` and recorded in the answer
   trace, but behaviour is unchanged: decline, or web search if the workspace admin allowed it.
   No ungrounded answer path is added.
2. **Guide citations in the app.** Citations show the guide section's label and excerpt. In-app
   help pages are left for later.
3. **Where product questions work.** Everywhere answers are given: chat, `POST …/ask`, Slack and
   MCP. The guide contains no customer data.
4. **Plans and prices come from the plan catalog, not the guide.** `domain/billing/plans.py` is
   the source of truth (seeded into the `plans` table, with a drift test) and already backs the
   public `GET /api/v1/plans` and the pricing page. Plan and price questions are answered from
   that catalog at answer time, as a structured platform-knowledge source cited as "DocuMind
   plan catalog". If the asker has `usage.read`, the answer may add their own workspace's plan
   and limits from the existing usage service. The guide states no prices. Answers keep the
   audit's caveat that Stripe checkout has only been tested against a stand-in. Built in
   Phase 3.

## Consequences

- Product questions get grounded, cited, status-aware answers without touching customers'
  documents, and customer questions behave exactly as today.
- A new, small, DocuMind-owned index lives in the control plane; operators maintain it with
  one CLI command after editing Markdown in source control.
- Workspaces using a different embedding model than the platform get keyword-only platform
  search until a matching index exists.
- The guide becomes a product artifact that must be updated with every capability change;
  the evaluation category catches answers that drift from it.

## Phases

| Phase | Scope | Review gate |
|---|---|---|
| 0 | This assessment | reviewed 2026-12-05 |
| 1 | `docs/product-guide/` written from the audit; no code | done; reviewed |
| 2 | Migration 0030, ingestion service, CLI, image packaging, tests | done; reviewed |
| 3 | Domains in `analyze_query`, platform retriever in `prepare()` | built; awaiting review |
| 4 | Context labels, prompt v6, `source_kind` citations, UI card | citation tests pass |
| 5 | `PLATFORM_KNOWLEDGE_QA` evaluation, security regressions, report | actual results recorded |
