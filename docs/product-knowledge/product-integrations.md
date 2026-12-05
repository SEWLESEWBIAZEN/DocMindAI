# Product integrations

Every external service DocuMind talks to, what code backs it, and what was actually proven.
"Configuration fields exist" is never counted as proof.

Evidence levels:
- **Live:** run against the real service with valid credentials (report 02, 2026-11-27).
- **Live, error path:** run against the real service with invalid credentials only; proves the
  wiring and error handling, not the happy path.
- **Emulator / fake:** run against a stand-in (Azurite, Mailpit, fake IdP, `FakeStripe`, …).

Configuration names refer to `backend/src/documind/core/config.py` and `docs/CONFIGURATION.md`.
No values are recorded here.

## 1. AI providers

| Service | Use | Code | Config | Evidence | Status |
|---|---|---|---|---|---|
| OpenAI | chat (streaming, cancel), embeddings, vision, BYOK key validation | `infrastructure/llm/openai_provider.py`, `infrastructure/embeddings/openai_provider.py`, `infrastructure/llm/vision.py` | `LLM_PROVIDER=openai`, `EMBEDDING_PROVIDER=openai`, `LLM_MODEL` | **Live** (15 live tests, end-to-end RAG run) | IMPLEMENTED_AND_VERIFIED |
| OpenAI speech (STT, TTS) | voice input, read aloud | `infrastructure/speech/openai_provider.py` | `SPEECH_PROVIDER=openai` | fakes; live BLOCKED (the key lacked the speech models) | IMPLEMENTED_NOT_FULLY_VERIFIED |
| Anthropic | chat and vision (platform level only) | `infrastructure/llm/anthropic_provider.py` | `LLM_PROVIDER=anthropic` | `tests/unit/test_anthropic_provider.py` (fake); live BLOCKED (no key) | IMPLEMENTED_NOT_FULLY_VERIFIED |
| "local" LLM and embeddings | development and tests | `infrastructure/llm/local_provider.py`, `infrastructure/embeddings/local_provider.py` | `…=local` | refused by production configuration validation | MOCKED_OR_PLACEHOLDER (by design) |
| OpenAI-compatible gateway at platform level (operator sets `OPENAI_BASE_URL`) | same OpenAI adapters | `OPENAI_BASE_URL` | documented for on-premises (`docs/DEPLOYMENT_MODELS.md` §4); no gateway tested in the reports | CONFIGURATION_DEPENDENT, IMPLEMENTED_NOT_FULLY_VERIFIED |
| Azure OpenAI, Google, Mistral, OpenAI-compatible; Anthropic for BYOK | — | catalog entries in `domain/ai/providers.py` with status "planned" | — | — | PLANNED |

**BYOK** (`api/routes/ai_providers.py`, `application/credentials`): a workspace adds its own
key for an *available* provider (today OpenAI only). Keys are validated, encrypted at rest,
never returned, and each capability (chat, embeddings, vision, speech) shows which key it uses.
"Use my key only" forbids falling back to DocuMind's key. Usage is metered per workspace and
per source. Status: IMPLEMENTED_AND_VERIFIED (live validation in report 02; `it/test_byok_api.py`).

**Model check:** `documind-manage ai check` and a start-up check report a configured model the
key can't use (report 06, F10).

## 2. Databases

| Option | Code | Evidence | Status |
|---|---|---|---|
| Shared PostgreSQL (default) | `infrastructure/database`, Alembic `alembic/versions` | every integration test; production smoke stack | IMPLEMENTED_AND_VERIFIED |
| Dedicated PostgreSQL per organization | `domain/infrastructure/profiles.py` `DatabaseMode="dedicated"`, data-plane migrations `alembic_dataplane/` | `it/test_infrastructure.py`, `it/test_infrastructure_migration.py` (local PostgreSQL) | IMPLEMENTED_AND_VERIFIED locally; not on a managed cloud database |
| Customer-hosted PostgreSQL ("external") | `DatabaseMode="external"`, SSL modes `disable…verify-full` | same tests, local PostgreSQL | IMPLEMENTED_NOT_FULLY_VERIFIED |
| MySQL, SQL Server, Oracle, MongoDB, … | — | — | UNSUPPORTED |

The control plane (users, organizations, billing) always stays in DocuMind's database; the
data plane (documents, chunks, conversations, memories, agreements) can move.

## 3. Vector search

| Option | Evidence | Status |
|---|---|---|
| pgvector in the same PostgreSQL (1536 dimensions, HNSW index) | all retrieval tests; live RAG run | IMPLEMENTED_AND_VERIFIED |
| Pinecone, Qdrant, Weaviate, Milvus, Chroma, Elasticsearch, OpenSearch | no adapter in `infrastructure/` | UNSUPPORTED |

Vectors live next to their rows, so deleting a document or forgetting a memory removes its
vector in the same transaction. Memories carry their own vector column (migration 0029 /
dp0010).

## 4. Object storage

| Provider key | Code | Evidence | Status |
|---|---|---|---|
| `documind` (DocuMind-managed, MinIO/S3 API) | `infrastructure/storage/s3_provider.py` | dev and production smoke stack (report 04) | IMPLEMENTED_AND_VERIFIED |
| `minio` (customer MinIO) | same | MinIO in tests | IMPLEMENTED_AND_VERIFIED |
| `s3_compatible` (R2, Wasabi, Ceph, …) | same | MinIO only | IMPLEMENTED_NOT_FULLY_VERIFIED |
| `aws_s3` (customer bucket) | same | **live, error path** | IMPLEMENTED_NOT_FULLY_VERIFIED |
| `azure_blob` (account key) | `infrastructure/storage/azure_provider.py` | Azurite emulator (`it/test_azure_storage.py`) | IMPLEMENTED_NOT_FULLY_VERIFIED |
| Azure with Entra ID / managed identity; Google Cloud Storage | — | — | UNSUPPORTED |

Custom storage is a plan entitlement (the Infrastructure page shows "not in your plan").

## 5. Identity providers

| Service | Code | Evidence | Status |
|---|---|---|---|
| Google sign-in ("Continue with Google") | `application/identity/google_signin.py`, `api/routes/google.py` | fakes; **live, error path** | IMPLEMENTED_NOT_FULLY_VERIFIED |
| OpenID Connect SSO per organization (any OIDC provider: Google Workspace, Okta, Entra ID, …) | `infrastructure/sso/oidc.py`, `application/identity/sso_service.py` | fake IdP (`it/test_sso_api.py`) | IMPLEMENTED_NOT_FULLY_VERIFIED |
| SCIM 2.0 Users | `application/identity/scim_service.py`, `/scim/v2` | protocol tests | IMPLEMENTED_NOT_FULLY_VERIFIED |
| SAML 2.0; SCIM Groups | — | — | UNSUPPORTED |

**Google Workspace note:** Google Workspace can act as the OIDC provider for SSO, but it does
not provision custom apps over SCIM. Automatic provisioning needs Okta, Entra ID or another
SCIM-capable provider (report 02).

## 6. Content sources and collaboration

| Service | Code | Evidence | Status |
|---|---|---|---|
| Google Drive (import folders) | `infrastructure/connectors/google_drive.py`, `application/connectors` | fakes; **live, error path** | IMPLEMENTED_NOT_FULLY_VERIFIED |
| Slack app (slash command, @mentions, replies) | `infrastructure/integrations/slack.py` | `it/test_slack_api.py` (fake); **live, error path** | IMPLEMENTED_NOT_FULLY_VERIFIED |
| MCP server (search, ask, list, read documents; list collections) | `application/integrations/mcp.py` | official MCP SDK locally; cross-tenant sweep | IMPLEMENTED_AND_VERIFIED |
| Workspace API keys (scoped, expiring, revocable) | `application/integrations/api_keys.py` | `it/test_api_keys_and_mcp.py` | IMPLEMENTED_AND_VERIFIED |
| DuckDuckGo web search | `infrastructure/websearch/duckduckgo.py` | unit test with a fake | CONFIGURATION_DEPENDENT, IMPLEMENTED_NOT_FULLY_VERIFIED |
| Microsoft 365 / SharePoint / Teams, Dropbox, Box, Zapier, webhooks out | — | — | UNSUPPORTED |

## 7. Email

| Service | Code | Evidence | Status |
|---|---|---|---|
| SMTP (any relay) | `infrastructure/email/smtp.py` | Mailpit only; "Production email delivery: NOT VERIFIED" (Sign M1 report) | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT |
| Provider APIs (SendGrid, SES, Postmark) | — | — | UNSUPPORTED (their SMTP relays can be used) |

Used for verification, password reset, invitations, 2FA codes, deadline reminders and signing
notifications (signing uses an outbox with retries).

## 8. Billing

| Service | Code | Evidence | Status |
|---|---|---|---|
| Stripe Checkout, plan change, customer portal, webhooks | `infrastructure/billing`, `api/routes/billing.py` | `FakeStripe` (`it/test_billing_api.py`); **live, error path**; real test mode BLOCKED | IMPLEMENTED_NOT_FULLY_VERIFIED |

## 9. Processing and operations

| Component | Evidence | Status |
|---|---|---|
| Celery workers on Redis | `it/test_celery_worker.py`, crash recovery sweep | IMPLEMENTED_AND_VERIFIED |
| Redis outage behaviour (rate-limit fallback, metrics) | report 03/04 drills | IMPLEMENTED_AND_VERIFIED |
| Tesseract OCR | 45 integration tests (needs the package) | CONFIGURATION_DEPENDENT |
| ClamAV | protocol fake | CONFIGURATION_DEPENDENT |
| Customer-hosted worker (`documind-worker`, `deploy/customer-worker/`) | `it/test_customer_worker.py` | IMPLEMENTED_NOT_FULLY_VERIFIED (never run on a customer's network) |
| Docker Compose production stack, Nginx, TLS, backups, restore | smoke 5/5, TLS 22/22, restore drill (report 04/05) | IMPLEMENTED_AND_VERIFIED; real Let's Encrypt and offsite bucket BLOCKED |
| Prometheus metrics and alert rules | `/metrics` verified; rules syntax-tested | CONFIGURATION_DEPENDENT (no Prometheus server ran) |
| CI (GitHub Actions) | blocked by account billing | not running |

## Verified-integration summary

Proven with real services: **OpenAI** (chat, embeddings, vision, BYOK), **PostgreSQL +
pgvector**, **MinIO/S3 API storage**, **Redis/Celery**, **MCP**, **TLS on the production
stack**.

Proven only on error paths or with stand-ins: AWS S3, Azure Blob, Google sign-in, Google
Drive, OIDC SSO, SCIM, Slack, Stripe, SMTP delivery, OpenAI speech, Anthropic, ClamAV,
DuckDuckGo, the customer worker.
