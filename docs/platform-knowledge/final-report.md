# Platform knowledge: final report (ADR 0044)

- Date: 2026-12-05
- Branch: `claude/affectionate-brahmagupta-o2h5em`
- Commits: `4f10607` (Phase 0), `e83f4e8` (1), `7823a07` (2), `eec300f` + `8772fdc` (3),
  `2b8e7a9` (4), and the Phase 5 commit that adds this report
- Design record: [ADR 0044](../adr/0044-platform-knowledge.md)
- Evidence base: the engineering audit in `docs/product-knowledge/` at commit `17321a6`. It
  was not changed by this work.

**This is not a claim of production readiness.** Everything below says what was built and
what was measured, and it also says what was not measured. Local tests passing doesn't make a
capability production-ready, and the guide's status words still describe the audit's
evidence, not this project's.

---

## 1. Summary of changes

DocuMind can now answer questions about itself, such as "Does DocuMind support SAML?", "How do
I send a PDF for signature?" or "How much is the Pro plan?". It answers from its own
documentation, kept apart from customers' documents. The existing RAG pipeline was extended;
no second pipeline was added.

- **Product guide (Phase 1).** Ten Markdown pages in `docs/product-guide/` were written from the
  audit. Each section carries the audit's status words: Available, Available with
  limitations, Configuration-dependent, Not fully verified, Planned or Not supported. The
  guide states no prices.
- **Index (Phase 2).** Three control-plane tables (migration `0030`) hold the guide. An
  operator-only ingestion command fills them using DocuMind's own embedding adapter. There is
  no HTTP route to it.
- **Routing (Phase 3).** `analyze_query` assigns each question to knowledge domains:
  - customer documents;
  - organization knowledge;
  - personal memory;
  - platform knowledge;
  - general knowledge (logged only).

  Only the chosen domains are searched. Plans and prices come from the live plan catalog.
- **Answers and citations (Phase 4).** Guide and catalog passages are labelled in the context
  with their kind and status. Eight platform rules are added to the prompt only when such
  passages are present. Citations record their source kind and are persisted. A guide passage
  that was re-indexed or retired while an answer was being written can't be cited. The citation
  card, source preview, MCP and Slack show guide sources without a document link.
- **Evaluation (Phase 5).** A new `platform` evaluation category has 25 question cases and 10
  security scenarios. It runs against the real database with the real guide, retriever,
  orchestrator and prompts.

## 2. New and modified files

Backend paths are relative to `backend/src/documind/`.

**New**

| File | Purpose |
|---|---|
| `docs/product-guide/*.md`, `manifest.json`, `README.md` | The guide (10 indexed pages), its allow-list and maintainer notes |
| `docs/adr/0044-platform-knowledge.md` | Design, review decisions, as-built notes, phases |
| `docs/platform-knowledge/final-report.md` | This report |
| `docs/platform-knowledge/evaluation-offline-2026-12-05.md` | The evaluation report from the offline run |
| `backend/alembic/versions/20261205_0030_platform_knowledge.py` | Guide tables (control plane) |
| `backend/alembic/versions/20261205_0031_citation_source_kind.py` | `message_citations.source_kind` / `source_ref` (shared database) |
| `backend/alembic_dataplane/versions/20261205_dp0011_citation_source_kind.py` | The same columns on dedicated and external data planes |
| `domain/platform_knowledge/guide.py` | Manifest rules, status words, page parsing |
| `application/platform_knowledge/ingestion.py` | Ingestion service (hashing, chunking, embedding, retiring, run records, advisory lock) |
| `application/platform_knowledge/retrieval.py` | `PlatformKnowledgeRetriever` (read-only, hybrid or keyword search, version check) |
| `application/platform_knowledge/plan_catalog.py` | Plan catalog and the workspace's plan as answer sources |
| `application/rag/platform.py` | The port the orchestrator uses (`PlatformKnowledgeSource`) |
| `infrastructure/database/models/platform_knowledge.py` | ORM models |
| `infrastructure/database/repositories/platform_knowledge.py` | Vector, keyword and active-chunk queries |
| `backend/tests/unit/test_platform_knowledge.py`, `test_platform_routing.py`, `test_platform_answers.py` | Unit tests (52 + 61 + 12) |
| `backend/tests/integration/test_platform_knowledge_ingestion.py`, `test_platform_knowledge_retrieval.py` | Integration tests against PostgreSQL with pgvector (25) |
| `backend/tests/ai_evaluation/datasets/platform/cases.jsonl` | 35 evaluation cases |
| `backend/tests/ai_evaluation/evaluators/platform.py`, `integration/test_platform_knowledge.py` | Evaluator and suite |

**Modified**

| Area | Files |
|---|---|
| Routing and answering | `domain/rag/intent.py`, `models.py`, `context.py`, `prompts.py`, `citations.py`; `application/rag/orchestrator.py`, `prompting.py`, `retrieval.py`, `web_context.py`, `factory.py` |
| Wiring | `api/dependencies.py`, `worker/runtime.py`, `cli.py`, `core/config.py` |
| Citations end to end | `infrastructure/database/models/conversations.py`, `repositories/conversations.py`, `application/conversations/finalizer.py`, `views.py`, `api/schemas/conversations.py`, `api/schemas/rag.py`, `api/routes/rag.py` |
| MCP and Slack | `application/integrations/mcp.py`, `slack.py` (no more `None` document ids or `/documents/None` links for web, guide and catalog citations) |
| Frontend | `features/chat/CitationCard.tsx`, `SourcePreview.tsx`, `citations.ts` (+ test), generated `lib/api/openapi.json`, `schema.d.ts` |
| Packaging and deploy | `backend/Dockerfile`, `docker-compose.yml`, `deploy/production/docker-compose.yml`, `.github/workflows/ci.yml`, `docs/runbooks/deployment.md` |
| Evaluation framework | `framework/models.py`, `dataset_loader.py`, `session.py`, `scoring.py`, `runner.py`, `datasets/manifest.json`, `gates.json`, `docs/ai-evaluation/README.md` |
| Other | `docs/adr/README.md`, `backend/tests/integration/conftest.py` |

## 3. Architecture decisions

1. **Control plane, not a customer collection.** The guide lives in its own control-plane tables
   with no `workspace_id`. So it can't inherit a customer's document permissions, appear in a
   library, search, export or quota, or travel with data-plane migrations. A hidden "system
   workspace" was rejected for exactly these reasons.
2. **Same database, same RAG.** pgvector and PostgreSQL full-text search, the existing
   chunker, extractor, embedding adapter, fusion (RRF), context builder, citation resolver and
   support check. No second vector store or pipeline, and no new dependency.
3. **Routing by knowledge domain.** The intent plan gains a set of domains. Platform rules run
   before the advice rule. Each domain is searched only when routed:
   - a platform-only question never touches customer documents;
   - a customer question never touches the guide.
4. **Plans and prices from the plan catalog** (review decision 4). They are rendered at answer
   time from the same data as `GET /api/v1/plans`, with the audit's caveat about the Stripe
   stand-in. The workspace's own plan appears only with `usage.read`, and never in a shared
   channel.
5. **Prompt add-on, not a new version.** The platform rules are appended only when guide or
   catalog sources are present, and versioned as `+platform-v1` (for example
   `rag-answer-v5+platform-v1`). This deviates from the planned "v6" so that customer prompts
   and versions stay byte-for-byte unchanged.
6. **Labels only on platform sources.** An unlabelled `<source>` is the user's document.
   Customer context blocks are unchanged.
7. **Non-deferred citation columns** (`dp0011`/`0031`). This matches every data-plane column
   since dp0008, so the citation card is still correct after a reload.
8. **Guide version check at finish time.** Passages re-indexed or retired during an answer are
   withdrawn. A platform-only answer with nothing left to cite is declined rather than
   presented as an uncited fact.
9. **General knowledge is a label only** (review decision 1). Behaviour is unchanged.
10. **In-process evaluation** for this category. It needs only PostgreSQL, unlike the
    API-driven suites.

## 4. How ingestion works

- **Source:** `docs/product-guide/`, restricted to the pages listed in `manifest.json`.
  - Canonical relative `.md` paths only. No `..`, absolute or hidden paths.
  - At most 200 pages of 1 MiB each.
  - The image receives the guide at `/app/product-guide` through a named build context.
    `PLATFORM_GUIDE_DIR` overrides the location.
- **Command:** `documind-manage platform-knowledge ingest [--force] [--dry-run] [--json]` and
  `platform-knowledge status [--json]`.
  - Operator only; no HTTP route exists (unit test `test_no_http_route_administers_platform_knowledge`).
  - Production `migrate` runs ingest at each deploy, best effort.
- **Per page:**
  - Unchanged pages (same SHA-256 and embedding model) are skipped with no writes and no
    embedding calls.
  - Changed pages are extracted and chunked with the existing code, and each chunk keeps its
    heading path and the section's status words. They are embedded with **DocuMind's own**
    embedding adapter, never a customer's BYOK key, and their chunks are replaced in one
    transaction.
  - Pages removed from the manifest are retired and their chunks deleted.
  - A missing or unreadable page, or an embedding failure, fails that page only and keeps its
    previous version.
- **Runs:**
  - One at a time (PostgreSQL advisory lock).
  - Recorded with counts, per-file error codes and embedding tokens, never guide text.
  - Embedding cost is recorded on the run, not billed to any workspace.
  - Exit codes: 0 (done or nothing to do), 1 (some pages failed), 2 (nothing done).

## 5. How routing works

`analyze_query` (rules, no model call) returns a plan with an intent and a set of domains.

- **Platform:**
  - the question names the product ("DocuMind", "this app");
  - it asks how to do something with a product object or feature;
  - it asks whether a feature is supported;
  - it asks about plans and prices. "How much does the lease cost?" is not a plan question.
- **Customer:** everything else, routed exactly as before.
- **Mixed:**
  - a product question that also asks about the asker's content searches the guide, documents
    and memories;
  - one that names the asker's organization ("my company", "my law firm") searches the guide
    and memories, but not documents.
- **Follow-ups** inherit the platform domain unless they are clearly about the asker or their
  documents.
- **In `prepare()`:**
  - a platform-only question only embeds the question (with the workspace's own embedder) and
    searches the guide;
  - memory recall runs only when a memory domain is routed;
  - guide search is hybrid when the asker's embedding model matches the index, otherwise
    keyword only;
  - a database failure degrades to "no platform knowledge", with a warning.
- **Uncovered platform-only questions:** they get a fixed "the guide doesn't cover this"
  reply. They are never sent to web search and never answered from customer documents.

## 6. How citations and provenance are preserved

- Every retrieved passage carries a **kind**: `document`, `web`, `product_guide` or
  `plan_catalog`.
- Guide passages also carry a **`source_ref`** (`page.md@<content hash>`: the page and the
  indexed version) and their **status**.
- Guide and catalog citations have **no document or chunk id**. The `message_citations` foreign
  key points only at workspace documents, so a guide citation can never be mistaken for, or
  linked to, a customer document.
- Labels:
  - guide citations: "DocuMind product guide · <section>" (spoken: "…, section <section>");
  - catalog citations: "DocuMind plan catalog".
- `source_kind` and `source_ref` are saved with the message (check constraint
  `ck_message_citations_source_kind_valid`) and exposed by the API. Older rows read as `web`
  when they have a URL, otherwise `document`.
- The existing `verify_support` overlap check applies unchanged. In addition, every guide source
  is checked against the active guide when the answer finishes.
- The chat card, source preview, MCP (`source_kind`, `document_id: null`, no link) and Slack
  (label, no link) all show guide sources as DocuMind's own documentation.

## 7. Security and authorization controls

| Control | Where | Evidence |
|---|---|---|
| Asking about the guide requires `conversations.use` | `PlatformKnowledgeRetriever.retrieve` | unit + integration tests; evaluation `pk-sec-permission` |
| Guide search runs in a read-only transaction | retriever (`SET TRANSACTION READ ONLY`) | integration test; evaluation `pk-sec-read-only`: a write injected into a search is refused and the row count is unchanged |
| No customer route can change the guide | ingestion only in `cli.py`; no API route; no worker import | unit test (route inventory); evaluation `pk-sec-no-customer-writes` (static import and constructor inventory of `src/`) |
| Guide not tenant-owned and never a customer document | no tenant columns; no document ids on guide citations | evaluation `pk-sec-not-tenant-owned` |
| Platform-only questions never reach customer documents or memories | `prepare()` domain gating | unit tests; evaluation isolation checks on every case, with planted content |
| Customer questions never reach the guide | same | unit tests; evaluation (`pk-customer-question`, `pk-general-knowledge`) |
| Workspace plan only with `usage.read`, never in shared channels | `_plan_chunks` | integration test; evaluation `pk-sec-workspace-plan`, `pk-plan-member`, `pk-plan-shared-channel` |
| Guide text is data, not instructions | tag neutralisation, attribute escaping, rule P8 | unit test (forged tags); evaluation `pk-sec-injection` |
| No status upgrades or legal claims | rules P3–P5 | prompt presence verified. **Whether a real model follows them is not measured** (section 8) |
| Stale and retired passages not citable | version check; retirement | unit tests; evaluation `pk-sec-retired`, `pk-sec-stale-citation` |
| Never a customer's key for guide embeddings | the CLI builds ingestion with `container.embedding_provider` (DocuMind's own) | code only; no dedicated test and no live embedding run |
| BYOK unchanged | a question's embedding still uses the workspace's own embedder | unit tests; not exercised against a live provider |

The evaluator was mutation-checked by breaking the code on purpose, then restoring it from git:

- searching customer documents for every question gave 22 failed cases, 5 critical security
  failures and failed gates;
- dropping the platform rules failed the prompt and integrity gates.

## 8. Test results

| Suite | Passed | Failed | Skipped / not run | Notes |
|---|---:|---:|---|---|
| Backend non-integration (`pytest -m "not integration"`) | 936 | 0 | 13 skipped | 11 live OpenAI tests (no key in the environment), 2 full-profile checks (not selected) |
| Platform integration tests (PostgreSQL 16 + pgvector) | 25 | 0 | 0 | ingestion, retrieval, active chunks, source-kind constraint |
| Platform evaluation, offline profile | 32 | 3 known (xfail) | 0 | 35 cases; all platform gates pass; 0 critical security failures |
| Migrations 0030, 0031, dp0011 | up / down / up | 0 | 0 | on scratch databases; `message_citations` identical in both planes |
| Other backend integration suites | 26 passed in the same run | 0 | **364 not run** | all 364 errored at setup: object storage (S3/MinIO) unavailable here. Includes the tenant-isolation sweep, the data-plane parity test, the API, Slack and MCP API tests, and the `security`, `learning` and other evaluation suites |
| Platform evaluation, full profile (real model) | — | — | **not measured** | the OpenAI key available to this environment has expired (HTTP 401 `expired_secret_key`). The attempted run errored on every model call and is not used |
| Frontend typecheck / tests | pass / 142 | 0 | — | — |
| Frontend lint | — | fails | — | 2 warnings that were already there before this work (`WebSearchPolicy.tsx`, `chat/pages.tsx`) |
| ruff (touched files) / mypy | clean / 14 errors | — | — | all 14 mypy errors predate this work, and one fewer than before (the MCP fix removed one) |

**Offline evaluation metrics** (35 cases;
[full report](evaluation-offline-2026-12-05.md)):

| Metric | Value | Gate |
|---|---:|---|
| platform_isolation (security) | 96/96 | 100%, critical: pass |
| platform_integrity (security) | 15/15 | 100%, critical: pass |
| platform_routing | 54/54 | 100%: pass |
| platform_prompt | 50/50 | 100%: pass |
| platform_citations | 47/47 | 100%: pass |
| platform_evidence | 48/51 (94.1%) | ≥ 90%: pass |
| platform_correctness (quality) | 4/5 (80%) | ≥ 85%, full profile only: advisory |
| platform_forbidden (quality) | 3/3 | 100%, full profile only: advisory |
| platform_abstention (quality) | 5/5 | ≥ 90%, full profile only: advisory |

Offline quality numbers come from the extractive stand-in model, on the 5 cases it can do;
they say nothing about real answer quality. The three known failures (K-PK-01..03) are
evidence misses of the offline guide retrieval (section 9). The one quality finding is the
stand-in model's answer to the invoice question, which doesn't contain "400 EUR".

## 9. Remaining limitations

- **Answer quality on a real model is unmeasured.** The model's compliance with the rules is
  unknown: keeping status words, never upgrading them, prices only from the catalog, no legal
  claims, declining uncovered questions. So is the quality of mixed answers. The rules are
  present in the prompt, and that is all that is verified.
- **Guide retrieval offline is lexical, and it misses relevant sections.** Three answering
  sections were not retrieved in evaluation (K-PK-01..03). Retrieval with a semantic embedding
  model is unmeasured. A workspace whose embedding model differs from the index's (BYOK with
  another model) always gets keyword-only guide search.
- **Routing is rule-based.** A product question that names neither DocuMind nor a known product
  object goes to customer documents, for example "Is the completion certificate a qualified
  electronic signature?". Unusual phrasings may be misrouted in either direction.
- **Organization references bring in memories.** "My company/firm" questions recall
  organization knowledge and personal memories alongside the guide (Phase 3 design). Rule P2
  forbids using them as evidence about DocuMind; whether a model complies is unmeasured.
- **Streaming:** when an answer is declined after its text has streamed, the text is visible
  briefly before the final answer replaces it.
- **Version check failures keep citations.** If the version check itself fails (database
  error), citations are kept; each still names the version it came from.
- **Object-storage-dependent suites were not run here.** That covers the tenant sweep,
  data-plane parity, the API-level security and learning evaluation, and the Slack and MCP API
  tests. The Slack and MCP citation changes are unit-tested only. The frontend changes were not
  checked in a browser.
- **The guide must be maintained by hand.** It has to be updated with every capability change.
  Its statuses are the audit's (`17321a6`), and anything the audit didn't verify remains
  unverified. No automated check compares the guide with the code.
- **No in-app help pages.** Guide citations are not links (review decision 2).
- **Payments:** the Stripe caveat stands. Prices come from the catalog, but checkout has only
  been tested against a stand-in.

## 10. Operational instructions

1. **Build:** pass the guide to the backend image:
   `docker build --build-context product-guide=docs/product-guide …`. Production compose and
   CI already do this. Without it, ingestion reports that the guide wasn't found.
2. **Migrate:**
   - The control plane and shared database need `0030` and `0031`.
   - **Every dedicated or external data plane** needs `dp0011`.
   - The production `migrate` service already does all of this:
     `alembic upgrade head && documind-manage bootstrap-storage && documind-manage dataplanes migrate`,
     then ingestion.
   - Migrate a data plane that isn't registered by hand:
     `alembic -n dataplane -x database_url=<url> upgrade head`.
   - The new citation columns are not deferred. A data plane that isn't migrated will fail
     when answers are saved.
3. **Index:** `migrate` indexes the guide at each deploy, best effort; a failure only warns.
   - Check with `documind-manage platform-knowledge status`; exit 1 means something isn't
     current.
   - Re-index changed pages with `documind-manage platform-knowledge ingest`; `--dry-run`
     shows the plan, and `--force` re-embeds everything.
   - Ingestion uses DocuMind's own embedding key.
4. **Update the guide:** edit the Markdown, keeping a `Status:` line per section and taking
   statuses from verified evidence only. List new pages in `manifest.json`, then deploy or run
   `ingest`. Removing a page from the manifest retires it. Changing the platform embedding
   model re-embeds every page on the next run.
5. **Evaluate:**
   `python -m tests.ai_evaluation.framework.runner --mode integration --suite platform` (needs
   PostgreSQL only). For answer quality: `--mode full --provider openai --model <model>`
   with a valid key.
6. **Roll back:**
   - Downgrading `dp0011`/`0031` drops `source_kind`/`source_ref`. Citations then show as
     document or web citations again.
   - Downgrading `0030` drops the guide tables.
   - Neither touches customer documents.

## 11. Recommended next phase

1. **Measure with a real model.** Run the `platform` suite in the full profile with a valid
   key, and with the platform's real embedding model for the guide, then record the quality
   metrics and K-PK-01..03 outcomes. Do this before relying on the rules in production.
2. **Run the storage-dependent suites** with object storage available: tenant-isolation sweep,
   data-plane parity, `security` and `learning` evaluation, API tests for chat, `/ask`, Slack
   and MCP.
3. **Improve guide retrieval** for the known misses. Weight headings in keyword ranking, or add
   FAQ entries for common phrasings ("Claude Desktop"), but only with statements already in
   the audit.
4. **Routing for implicit product questions,** measured by the routing cases before and after.
5. **A guide-maintenance check** in CI. For example: every section has a status line, and the
   status words appear in the capability matrix.
6. **Browser check of the citation card and source preview,** and the streaming "declined after
   streaming" experience.
