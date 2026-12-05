# Product capability matrix

Audit date 2026-12-05. Labels are defined in [README.md](README.md). Paths are relative to the
repository root; `be/` stands for `backend/src/documind/`, `fe/` for `frontend/src/features/`,
`it/` for `backend/tests/integration/`, `ut/` for `backend/tests/unit/`, `e2e/` for
`frontend/e2e/`.

**How to read "Evidence":** an integration test runs the real API against real PostgreSQL,
Redis and MinIO, with fakes for AI, email and other external services. "Live" means run
against the real external service (dated report 02, 2026-11-27).

---

## Pillar 1 — Document management

| Capability | Status | Trace (UI → API → service → storage) | Evidence | Notes |
|---|---|---|---|---|
| Upload PDF, DOCX, TXT, Markdown | IMPLEMENTED_AND_VERIFIED | `fe/documents` UploadPage → `POST /workspaces/{id}/documents` → `be/application/documents` → object storage + `documents` table | `it/test_documents_api.py`, `ut/test_document_files.py`, `e2e/library.spec.ts` | Type checked by file signature, not just extension; DOCX with macros refused (`be/domain/documents/files.py`). Default max 50 MB (`MAX_UPLOAD_BYTES`). |
| Other formats (XLSX, PPTX, images, email, HTML, RTF) | UNSUPPORTED | — | `be/domain/documents/files.py` allow-list | An image can't be uploaded on its own; only images inside a scanned PDF are read (OCR). |
| Malware scanning on upload | CONFIGURATION_DEPENDENT | upload → ClamAV over its network protocol | `ut/test_document_files.py` (protocol fake) | `MALWARE_SCANNER=none` by default; `clamav` needs a ClamAV daemon. Not run against a real ClamAV in the reports. |
| Processing lifecycle (pending → processing → ready / failed) | IMPLEMENTED_AND_VERIFIED | Celery task → parse → chunk (500/60 tokens) → embed → `document_chunks` (pgvector) | `it/test_processing_pipeline.py`, `it/test_celery_worker.py`, `test_sweeper_recovers_jobs_from_crashed_workers` | Status and job history: `GET …/documents/{id}/processing`; retry: `POST …/reprocess`. |
| OCR of scanned PDFs | CONFIGURATION_DEPENDENT | PyMuPDF + Tesseract inside the worker | 45 OCR-dependent integration tests (passed only after installing `tesseract-ocr`) | English by default (`OCR_LANGUAGES`); needs Tesseract in the worker image. |
| Descriptions of figures and charts (vision) | CONFIGURATION_DEPENDENT | worker → vision model → text added to the index | `it/test_figure_pipeline.py` (fake model); OpenAI vision live in report 02 | `FIGURE_DESCRIPTIONS_ENABLED=false` by default. Vector-drawn charts and DOCX images aren't described (IMPLEMENTATION_STATUS). |
| Document versions | IMPLEMENTED_AND_VERIFIED | `GET/POST …/documents/{id}/versions` | `it/test_documents_api.py` | A new version is reprocessed; answers use the latest version. |
| Rename | IMPLEMENTED_AND_VERIFIED | `PATCH …/documents/{id}` | `it/test_documents_api.py` | |
| Collections (folders of documents) | IMPLEMENTED_AND_VERIFIED | `fe/documents` CollectionsPage → `…/collections` CRUD, add/remove document | `it/test_documents_api.py` | Deleting a collection keeps its documents. A document can be in several collections. |
| Restricted collections (only named members) | IMPLEMENTED_AND_VERIFIED | `GET/PUT …/collections/{id}/access` (admins) | `it/test_collection_access_api.py`, `e2e/access.spec.ts` | Enforced in listing, search, answers, summaries and MCP (tested); Slack answers use the same retrieval but have no restricted-collection test of their own. |
| Document viewer | IMPLEMENTED_AND_VERIFIED | DocumentViewerPage → `…/pages`, `…/chunks`, `…/download-url` | `e2e/viewer.spec.ts` | Shows extracted text page by page and citation targets; download via a short-lived signed URL. |
| Keyword and title search in the library | IMPLEMENTED_AND_VERIFIED | `GET …/documents?q=` | `it/test_documents_api.py` | PostgreSQL full text with the `english` configuration. |
| Semantic (hybrid) search | IMPLEMENTED_AND_VERIFIED | `POST …/search` → vector + keyword fusion | `it/test_rag_api.py`; live in `test_openai_end_to_end_live.py` | Only `ready` documents the user may see. |
| Archive and restore | IMPLEMENTED_AND_VERIFIED | `POST …/archive`, `…/restore` | `it/test_archive_and_mfa_api.py` | Members archive their own uploads; admins any. Archived = read-only and hidden by default. |
| Permanent delete | IMPLEMENTED_AND_VERIFIED | `DELETE …/documents/{id}` (admins/owners, 2FA step-up) | `it/test_archive_and_mfa_api.py`, `it/test_orphaned_objects.py` | Removes the file, chunks and vectors. |
| Sharing a document with a person or by public link | UNSUPPORTED | — | No route exists | Access is by workspace membership and restricted collections only. |
| Per-document permissions | UNSUPPORTED | — | — | Use a restricted collection instead. |
| Sample documents for new workspaces | IMPLEMENTED_AND_VERIFIED | `GET/POST/DELETE …/samples` | `it/test_onboarding_api.py`, `e2e/onboarding.spec.ts` | Count towards quotas. |
| Import from Google Drive | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | `fe/connectors` → `…/connectors/google-drive/authorize`, folders, sync → `be/infrastructure/connectors/google_drive.py` | `ut/test_google_drive.py`, `it/test_connectors_api.py`, `e2e/connectors.spec.ts` (all with fakes); real Google: error path only (report 02) | Needs Google OAuth client set by the operator. One-way import; disconnecting keeps imported documents. |
| Other connectors (SharePoint, OneDrive, Dropbox, Box, email inbox) | UNSUPPORTED | — | — | |
| Customer-owned storage (S3, S3-compatible, MinIO, Azure Blob) | see [integrations](product-integrations.md) | `fe/saas` InfrastructurePage → `…/infrastructure/versions` | | MinIO verified; AWS S3 error path only; Azure via Azurite only. |
| Data export ("download my data") | IMPLEMENTED_AND_VERIFIED | `fe/account` → `POST /me/exports` → archive in storage | `it/test_account_self_service.py`, `e2e/account.spec.ts` | |

## Pillar 2 — Document intelligence

| Capability | Status | Trace | Evidence | Notes |
|---|---|---|---|---|
| Conversations with documents (chat) | IMPLEMENTED_AND_VERIFIED | `fe/chat` ChatPage → `…/conversations/{id}/messages` (streamed via `…/events`) → `be/application/rag/orchestrator.py` | `it/test_conversations_api.py`, `it/test_conversation_streaming_live.py`, `e2e/chat-reliability.spec.ts`; live OpenAI end to end | Stop, regenerate, rename, delete. Conversations are private to their creator. |
| Choosing the sources of a conversation | IMPLEMENTED_AND_VERIFIED | `PUT …/conversations/{id}/sources` | `it/test_conversations_api.py` | Selected documents and collections. |
| Retrieval-augmented answers (RAG) | IMPLEMENTED_AND_VERIFIED | `be/application/rag/retrieval.py` (hybrid search) → prompt `rag-answer-v5` → LLM | live: `test_openai_end_to_end_live.py`; deterministic evaluation suite `backend/tests/ai_evaluation` | Declines when the documents don't contain the answer. |
| Citations to page and passage | IMPLEMENTED_AND_VERIFIED | `…/messages/{id}/citations` → viewer | `it/test_rag_api.py`, `e2e/viewer.spec.ts` | Citation markers are removed from declined answers (fixed defect, report 06). |
| One-off question API (no conversation) | IMPLEMENTED_AND_VERIFIED | `POST …/ask` | `it/test_rag_api.py` | Also used by MCP and Slack. |
| Summaries of a document or page range, with citations | IMPLEMENTED_AND_VERIFIED | `fe/voice` ReadingMode → `POST …/documents/{id}/summary` | `it/test_voice_api.py`, `it/test_collection_access_api.py` | Verified with fakes; summary quality on a real model isn't measured separately. |
| Structured extraction (templates and custom fields) | IMPLEMENTED_AND_VERIFIED | `fe/extraction` → `POST …/extractions` → `be/application/extraction` | `it/test_extraction_api.py`, `e2e/extraction.spec.ts` | Built-in templates: *Obligations and deadlines*, *Contract key terms*, *Invoice details* (`be/domain/extraction/templates.py`), plus custom fields. Every value has a source. CSV export. Accuracy on a real model isn't measured in the reports. |
| Document comparison | PARTIALLY_IMPLEMENTED | Extraction run over several documents → "Compare side by side" view (`fe/extraction/pages.tsx`) | `e2e/extraction.spec.ts` | Compares extracted **fields** across documents. No text diff, redline or clause-by-clause comparison. |
| Entity extraction (people, companies, places) | UNSUPPORTED as a feature | — | — | Can be approximated with custom extraction fields; no named-entity feature or index. |
| Invoice intelligence | PARTIALLY_IMPLEMENTED | *Invoice details* template | `it/test_extraction_api.py` | Vendor, number, invoice date, due date, total only. No line items, tax breakdown, validation, duplicate detection, approval flow or accounting export. |
| Deadlines and reminders, calendar file | IMPLEMENTED_AND_VERIFIED | `fe/extraction` DeadlinesPage → `…/deadlines`, `…/deadlines/calendar.ics` | `it/test_extraction_api.py` | Reminder email depends on SMTP. |
| Voice input (speech to text) | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | `fe/voice` → `POST …/voice/transcribe` → `be/infrastructure/speech/openai_provider.py` | `it/test_voice_api.py`, `e2e/voice.spec.ts`, `ut/test_speech_provider.py` (fakes). Live: BLOCKED (key lacked speech models, report 02) | Push-to-talk only. Audio isn't stored. `SPEECH_PROVIDER=openai`; admins can turn voice off (`…/voice`). |
| Read aloud (text to speech) | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | `POST …/voice/speech` (streamed MP3) | same as above | |
| Web search when documents lack the answer | CONFIGURATION_DEPENDENT | `…/web-search` (admin toggle) → `be/infrastructure/websearch/duckduckgo.py` | `ut/test_web_search.py` (fake) | DuckDuckGo only; off unless the admin allows it. Not checked live. |
| Conversational memory (offer → user confirms → recalled by meaning) | IMPLEMENTED_NOT_FULLY_VERIFIED | `fe/memory` SuggestionCards / MemoryPage → `…/memory/suggestions/*`, `…/memories` → `be/application/learning` → `memories` table with its own vector | `it/test_learning_api.py`, `fe/memory/memory.test.tsx`, unit tests in `ut/` (deterministic concept embedder) | Never saved without the user's click; workspace knowledge needs an approver. Detection and recall quality on a real model is **not measured**. Not yet listed in IMPLEMENTATION_STATUS (ADR 0043). |
| Corrections and regression checks from feedback | IMPLEMENTED_NOT_FULLY_VERIFIED | `…/learning/feedback`, `…/learning/regressions/*` | `it/test_learning_api.py` | Reviewer workflow; checks export to the evaluation framework. |
| Answer ratings and quality dashboard | IMPLEMENTED_AND_VERIFIED | thumbs → `…/feedback`; `fe/quality` → `…/answer-quality` | `it/test_answer_feedback.py`, `e2e/feedback.spec.ts` | |
| Personalized answers (knowledge roles, "my profile" document) | PARTIALLY_IMPLEMENTED | `PUT …/documents/{id}/knowledge-role`, `PUT/DELETE …/profile` → orchestrator lanes | `it/test_personalized_answers.py` | **API only**: no screen to set roles or mark a profile (IMPLEMENTATION_STATUS). Real-model quality NOT MEASURED. |
| AI answer quality on a real model (measured) | IMPLEMENTED_NOT_FULLY_VERIFIED | `documind-manage eval` | deterministic suite passes; live: one end-to-end run (report 02) | No published accuracy benchmark on customer-like data. |

## Pillar 3 — Document signing (DocuMind Sign, milestone M1)

| Capability | Status | Trace | Evidence | Notes |
|---|---|---|---|---|
| Create an agreement from a workspace PDF | IMPLEMENTED_AND_VERIFIED | `fe/sign` NewAgreementPage → `POST …/agreements` → `be/application/signing/agreement_service.py` → snapshot (pikepdf) in storage | `it/test_signing_api.py`, `e2e/sign.spec.ts` | PDF only, max 25 MB (`SIGNING_MAX_PDF_BYTES`). Encrypted PDFs refused; forms flattened; active content removed. Plan-gated: Pro and above. |
| Place fields on pages | IMPLEMENTED_AND_VERIFIED | FieldEditor (PDF.js) → `PUT …/fields` | `e2e/sign.spec.ts`, `be/domain/signing/fields.py` tests | Signature, initials, full name, date signed, text, checkbox, company. Placing on rotated pages not browser-tested. |
| External signers (by email link) | IMPLEMENTED_AND_VERIFIED (local) | `POST …/send` → email outbox → `/sign` portal → `POST /sign/session` | `it/test_signing_api.py`, `it/test_signing_isolation.py` | Email delivered to Mailpit only (see email row). |
| Internal signers (sign inside the app) | IMPLEMENTED_AND_VERIFIED | `POST …/signing-session` with 2FA step-up | `test_visibility_plan_gate_and_in_app_signing` | Matched to the member by verified email at send. |
| Signers and approvers | IMPLEMENTED_AND_VERIFIED | recipient `role` | `it/test_signing_api.py` | |
| Sequential, parallel and grouped order | IMPLEMENTED_AND_VERIFIED | `be/domain/signing/routing.py` (`group_order`) | domain tests; sequential and parallel integration tests; `it/test_signing_concurrency.py` | |
| Signer authentication: emailed link | IMPLEMENTED_AND_VERIFIED | hashed single-purpose tokens → session cookie (120 min) | `it/test_signing_isolation.py` | Links valid 30 days by default. |
| Signer authentication: email code, SMS, ID check | PLANNED (email code, M2) / UNSUPPORTED (SMS, KYC) | `auth_method` column exists, only `link` is used | design `02-technical-design.md` §1, §18 | |
| Drawn and typed signatures | IMPLEMENTED_AND_VERIFIED | `POST /sign/signature` | `e2e/sign.spec.ts` | |
| Uploaded signature image | PLANNED (M2) | — | design §18 | |
| Consent, complete, decline | IMPLEMENTED_AND_VERIFIED | `/sign/consent`, `/sign/complete`, `/sign/decline` | `it/test_signing_api.py` | |
| Signed PDF generation | IMPLEMENTED_AND_VERIFIED | `be/application/signing/finalizer.py` → `be/infrastructure/signing/stamp.py` | `it/test_signing_concurrency.py` (exactly one finalization) | Flattened PDF with stamped fields; SHA-256 recorded. Retry: `POST …/finalize`. |
| Completion certificate | IMPLEMENTED_AND_VERIFIED | `be/infrastructure/signing/certificate.py` (ReportLab PDF) | finalization tests | An **evidence summary** generated by DocuMind, not a certificate from a trust-service provider. |
| Cryptographic (PKI/PAdES), advanced or qualified signatures | UNSUPPORTED | — | design §1 "out of scope" | |
| Audit trail and integrity check | IMPLEMENTED_AND_VERIFIED | `GET …/events` (hash-chained), `POST …/verify` | `it/test_signing_api.py` | |
| Void, resend, expiry | IMPLEMENTED_AND_VERIFIED | `…/void`, `…/recipients/{id}/resend`, expiry sweep | `it/test_signing_api.py` | |
| Signing emails | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | outbox → `be/infrastructure/email/smtp.py` | Mailpit only; "Production email delivery: NOT VERIFIED" (M1 report §5) | Retries with back-off. |
| Reminder schedule | PLANNED (M2) | — | design §10 | |
| Signing templates, AI field and signer suggestions | PLANNED (M3) | — | design §18 | |
| Word (DOCX) documents for signing, bulk send | UNSUPPORTED | — | design §1 | |
| Full signing flow on a dedicated or external database | IMPLEMENTED_NOT_FULLY_VERIFIED | | M1 report §5 | Tables migrate; flow not run there. |
| Legal validity | Not claimed | | `docs/documind-sign/03-legal-and-compliance-considerations.md` | No legal review yet. |

## Identity and organization

| Capability | Status | Trace | Evidence | Notes |
|---|---|---|---|---|
| Sign-up, email verification, sign-in, password reset | IMPLEMENTED_AND_VERIFIED | `fe/auth` → `/auth/*` → `be/application/identity/auth_service.py` | `it/test_auth_api.py`, `e2e/journey.spec.ts` | Sign-up always answers 202 (no account enumeration). Rate-limited. |
| Personal and organization workspaces | IMPLEMENTED_AND_VERIFIED | `/me/workspaces`, `/workspaces/*` (`be/domain/identity/policies.py`) | `it/test_tenancy_api.py`, `it/test_tenant_isolation_sweep.py` | Every workspace route covered by the isolation sweep. |
| Roles: owner, admin, member, viewer | IMPLEMENTED_AND_VERIFIED | `be/domain/identity/permissions.py` | `it/test_tenancy_api.py` | Permission checks on the server for every route. Custom roles: UNSUPPORTED. |
| Invitations | IMPLEMENTED_AND_VERIFIED | `…/invitations`, `/me/invitations/*` | `it/test_tenancy_api.py` | Invitation email depends on SMTP. |
| 2FA: authenticator app, email codes, recovery codes | IMPLEMENTED_AND_VERIFIED | `/me/mfa/*`, `/auth/login/mfa*` | `it/test_mfa_*.py`, `e2e/mfa-email.spec.ts` | Step-up 2FA guards sensitive actions. |
| Passkeys as a second factor | IMPLEMENTED_AND_VERIFIED | `/me/mfa/passkeys*`, `/auth/login/mfa/passkey-options` | `it/test_passkeys.py`, `e2e/passkeys.spec.ts` | |
| Passwordless sign-in with a passkey | PLANNED | — | IMPLEMENTATION_STATUS "not done" | Passkeys are a second step only. |
| Organization-wide 2FA requirement | IMPLEMENTED_AND_VERIFIED | `PUT …/mfa-requirement` | `it/test_mfa_enforcement.py` | |
| Lost-2FA reset by support | IMPLEMENTED_AND_VERIFIED | `/auth/login/mfa/reset-request` | `it/test_mfa_support_reset.py` | Reviewed, then delayed. |
| "Continue with Google" | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | `/auth/google*` | `it/test_google_signin.py`, `e2e/google.spec.ts` (fakes); real Google error path only | |
| Organization SSO (OpenID Connect) — incl. Google Workspace, Okta, Entra ID as OIDC providers | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | `…/sso`, `/sso/discover|start|callback` → `be/infrastructure/sso/oidc.py` | `it/test_sso_api.py` (fake IdP) | Works only after an operator approves the email domains (`documind-manage sso approve`). Not run against a real IdP. |
| SAML SSO | UNSUPPORTED | — | no SAML code | |
| SCIM 2.0 user provisioning | IMPLEMENTED_NOT_FULLY_VERIFIED | `/scim/v2/Users` (+ `ServiceProviderConfig`), token from `…/sso/scim-token` | `it/test_sso_api.py` (protocol tests) | Users only; **SCIM Groups unsupported**. Google Workspace doesn't offer SCIM for custom apps; verify with Okta or Entra ID. |
| Account self-service (email change, password, sign out everywhere, delete account) | IMPLEMENTED_AND_VERIFIED | `/me*`, `/auth/logout-all` | `it/test_account_self_service.py`, `e2e/account.spec.ts` | |
| Audit log | IMPLEMENTED_AND_VERIFIED | `GET …/audit-logs` | `it/test_account_self_service.py`, `it/test_api_keys_and_mcp.py` | |
| Delete an organization | IMPLEMENTED_AND_VERIFIED | `DELETE /workspaces/{id}` (owner, 2FA) | `it/test_account_self_service.py` | |

## Configuration and integrations (summary; detail in [product-integrations.md](product-integrations.md))

| Capability | Status | Notes |
|---|---|---|
| BYOK with OpenAI | IMPLEMENTED_AND_VERIFIED (live) | Key validated live; "use my key only" setting. |
| BYOK with Azure OpenAI, Anthropic, Google, Mistral, OpenAI-compatible | PLANNED | Listed as "planned" in `be/domain/ai/providers.py`; the screen shows them as planned. |
| Platform AI: OpenAI | IMPLEMENTED_AND_VERIFIED (live) | |
| Platform AI: Anthropic (chat and vision) | IMPLEMENTED_NOT_FULLY_VERIFIED | Unit tests with fakes; live run BLOCKED (no key). |
| Platform AI: "local" provider | MOCKED_OR_PLACEHOLDER | Deterministic offline stand-in for development and tests; refused in production. |
| Embeddings: OpenAI | IMPLEMENTED_AND_VERIFIED (live) | `local` is a development stand-in. |
| Relational database: PostgreSQL (shared, dedicated, customer-hosted external) | IMPLEMENTED_AND_VERIFIED (shared); IMPLEMENTED_NOT_FULLY_VERIFIED (dedicated, external) | Other engines UNSUPPORTED. |
| Vector database: pgvector inside PostgreSQL | IMPLEMENTED_AND_VERIFIED | Other vector stores (Pinecone, Qdrant, Weaviate, …) UNSUPPORTED. |
| Object storage: MinIO / S3 API | IMPLEMENTED_AND_VERIFIED | |
| Object storage: AWS S3 (customer bucket) | IMPLEMENTED_NOT_FULLY_VERIFIED | Real AWS error path only. |
| Object storage: Azure Blob | IMPLEMENTED_NOT_FULLY_VERIFIED | Azurite emulator only; account key only (no Entra ID). |
| Moving a workspace's data between stores | IMPLEMENTED_AND_VERIFIED | `it/test_infrastructure_migration.py`; S3 to Azure in `it/test_azure_storage.py` (emulator). |
| Customer-hosted processing worker | IMPLEMENTED_NOT_FULLY_VERIFIED | `it/test_customer_worker.py`; package in `deploy/customer-worker/`. |
| Email: SMTP | IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT | Mailpit only. No SendGrid/SES API adapters (SMTP relays of those work in principle). |
| Google Drive | IMPLEMENTED_NOT_FULLY_VERIFIED | |
| Slack app | IMPLEMENTED_NOT_FULLY_VERIFIED | |
| MCP server and API keys | IMPLEMENTED_AND_VERIFIED | Official MCP SDK, locally. |
| Stripe billing | IMPLEMENTED_NOT_FULLY_VERIFIED | `FakeStripe` only; real test mode BLOCKED. |
| Deployment: Docker Compose with Nginx and TLS, backups, restore | IMPLEMENTED_AND_VERIFIED (smoke stack) | Release images from Dockerfiles not yet built; real Let's Encrypt BLOCKED. |
| Kubernetes / Helm | UNSUPPORTED | No manifests in the repository. |
