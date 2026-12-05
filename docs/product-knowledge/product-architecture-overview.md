# Product architecture overview

A plain-language map of how DocuMind is built, for people writing documentation or answering
customer questions. The engineering reference is [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md);
decisions are in [`docs/adr/`](../adr/README.md); deployment options in
[`docs/DEPLOYMENT_MODELS.md`](../DEPLOYMENT_MODELS.md).

## 1. The pieces

```
Browser (React app)                Slack · MCP clients · API keys
        │  HTTPS (Nginx, TLS)                │
        ▼                                    ▼
   ┌─────────────────────  API (FastAPI)  ─────────────────────┐
   │ routes → application services → domain rules              │
   └───┬──────────────┬───────────────┬───────────────┬────────┘
       │              │               │               │
  PostgreSQL       Redis          Object storage   AI providers
  (+ pgvector)  (queue, limits,   (files, signed   (chat, embeddings,
                 sessions)         PDFs, exports)   vision, speech)
                      │
               Celery workers ── process documents, extraction, signing
               (DocuMind's, or the customer's own)       finalization, emails, sweeps
```

- **Frontend:** React + Vite, one folder per product area in `frontend/src/features/`
  (documents, chat, extraction, sign, memory, admin, saas, …). It talks only to the API; the
  typed client is generated from `frontend/src/lib/api/openapi.json`.
- **API:** FastAPI in `backend/src/documind/`, layered:
  - `api/routes` — HTTP, request checking, nothing else;
  - `application` — use cases (upload, ask, extract, send for signature, remember);
  - `domain` — rules with no I/O (permissions, file types, routing order, prompts);
  - `infrastructure` — databases, storage, AI, email, SSO, Stripe, Slack adapters.
  Adapters plug into interfaces (`application/ports.py`), which is how AI, storage and
  database choices stay swappable.
- **Workers:** Celery on Redis run everything slow: document processing, extraction runs,
  signed-PDF building, email outbox, reminders, expiry and recovery sweeps.
- **Database:** PostgreSQL with pgvector. Migrations with Alembic, in two sets: the control
  plane (`alembic/versions`) and the data plane (`alembic_dataplane/versions`).

## 2. Tenancy

- Every user has a **personal workspace** and may belong to **organizations**. Everything
  (documents, conversations, memories, agreements, keys) belongs to exactly one workspace.
- Each request resolves a workspace context with the caller's role; every route checks a
  permission (`domain/identity/permissions.py`). The screens only hide what a role can't do.
- An automated sweep (`backend/tests/integration/test_tenant_isolation_sweep.py`) calls every
  workspace route as a member of another workspace and expects refusal; new routes are covered
  automatically.

## 3. Control plane and data plane

- **Control plane** (always DocuMind's database): users, organizations, memberships, billing,
  SSO, API keys, infrastructure settings.
- **Data plane** (per organization): documents, chunks and vectors, conversations, memories,
  extraction runs, agreements. It can be DocuMind's shared database, a dedicated database, or
  the customer's own PostgreSQL; files can go to DocuMind's bucket or the customer's storage;
  processing can run on DocuMind's workers or the customer's (`deploy/customer-worker/`).
- Changing location is a **planned migration**: an owner approves with 2FA, data is copied and
  verified, then the workspace switches.

## 4. How a document becomes answerable

1. Upload → type and size checks (optional malware scan) → file stored → status *pending*.
2. Worker: extract text (PyMuPDF; Tesseract OCR for scanned pages; optional figure
   descriptions) → split into ~500-token passages → embed with the workspace's embedding
   model → store vectors in pgvector → *ready*.
3. If the embedding model changes later, documents are flagged for re-indexing.

## 5. How a question is answered

1. The question is embedded; **hybrid retrieval** combines vector and keyword search over the
   documents the asker may see (restricted collections and selected sources respected).
2. Relevant **memories** are recalled by meaning (personal ones only for their owner; workspace
   knowledge only when approved).
3. A versioned prompt (`domain/rag/prompts.py`, `rag-answer-v5`) tells the model to answer only
   from the sources, cite them, treat document and memory text as data rather than
   instructions, and decline when the answer isn't there.
4. The answer streams to the browser; citations are stored with the message. Usage is metered
   against the workspace's or DocuMind's key.

## 6. Signing

- An agreement takes a **snapshot** of a workspace PDF, so later edits can't change what is
  signed.
- Recipients are ordered in **groups** (sequential = one per group, parallel = everyone in group
  1). Each gets a hashed, single-purpose link; members can sign in the app with a 2FA check.
- Every step is an **append-only event** linked to the previous one by hash.
- When all have signed, a worker (with a lock, so it runs exactly once) stamps the fields into a
  flattened PDF and generates a completion certificate; fingerprints of both are recorded and
  can be re-checked.

## 7. AI provider abstraction and BYOK

- Capabilities (chat, embeddings, vision, speech, web search) are separate interfaces with
  adapters per provider. The platform default is set by the operator (`LLM_PROVIDER`,
  `EMBEDDING_PROVIDER`, `SPEECH_PROVIDER`, `WEB_SEARCH_PROVIDER`).
- A workspace can add its own key per provider (OpenAI today); keys are encrypted, never shown
  again, and "use my key only" forbids fallback.
- No provider is hard-coded in the answer pipeline.

## 8. Security features in the design

- Short-lived access tokens with rotating refresh cookies; CSRF protection on refresh.
- 2FA (authenticator, email codes, passkeys) and step-up checks for sensitive actions.
- Secrets (BYOK keys, storage and database credentials, SCIM and API tokens) are encrypted or
  hashed; log redaction covers keys and tokens.
- Outbound calls to customer infrastructure go through an SSRF policy; private addresses need an
  explicit allow-list.
- Rate limits on authentication and AI routes.

## 9. Operations

- Health (`/api/v1/health`, `/health/live`), Prometheus metrics (`/metrics`, token-protected)
  and alert rules with runbooks (`docs/runbooks/`).
- Backups with a restore tool; a timed restore drill reached healthy in 58.6 s on test data.
- `documind-manage` CLI: AI checks, evaluation, SSO approval, orphan clean-up, migration resume.
- Deployment: Docker Compose for development and production (`deploy/production/`), with
  Nginx and Let's Encrypt.
