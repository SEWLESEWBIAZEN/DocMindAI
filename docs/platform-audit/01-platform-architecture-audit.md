# Platform Architecture and Differentiators: audit

- **Date:** 2026-12-04
- **Code:** branch `ccr-ac2d5c32-hw6qxt`
- **Scope:** sections 1–12 of "Mandatory Architectural Constraints and Platform Differentiators"
- **Method:**
  - code reading;
  - database inspection of the running development stack;
  - the existing integration and unit suites, run in this audit;
  - one new test added as instrumentation for BYOK credential selection.
- **No production code was changed during the audit** (section 10: report, don't rewrite).
- **Update:** P-1 and P-8 were fixed afterwards, at the owner's request (§11).
- **Earlier evidence reused, not re-run:**
  - real-service checks in [production-readiness/02](../production-readiness/02-real-integration-verification.md);
  - operational drills in [production-readiness/04](../production-readiness/04-operational-verification.md).

**Statuses used:**

| Status | Meaning |
|---|---|
| **Supported** | Implemented, tested here, and verified against the real service or on the production stack |
| **Implemented, tested** | Passes automated tests against real local infrastructure (PostgreSQL, Redis, MinIO, Azurite); not run against the real cloud service |
| **Mocked** | Exercised only against a fake of the external service |
| **Partial** | Works, but less configurable than the requirement asks |
| **Manual** | Needs operator steps or configuration outside the app |
| **Missing** | Not implemented |

---

## 1. Summary

DocuMind meets the platform requirements in substance. Its differentiators are real and enforced in code:

- multi-tenant workspaces and organizations;
- per-organization data planes: a shared database, a dedicated database, or the customer's own PostgreSQL;
- per-organization object storage: S3, S3-compatible or Azure Blob;
- customer-hosted processing;
- workspace-owned AI keys;
- OIDC SSO with SCIM.

They aren't only described in documentation. The checks in this audit came back clean:

- **Tenant isolation:** the route sweep found no leak.
- **Data-plane schemas:** they match the shared schema.
- **BYOK:** customer keys never fall back to the platform key.
- **New check:** two tenants with different keys, including 50 interleaved concurrent resolutions, always used their own key.

**The one finding with data-exposure risk, P-1, is now fixed:**

- **Was:** workspace keys were sent to `OPENAI_BASE_URL` when the operator set it, not to OpenAI.
- **Now:** every workspace-key client is pinned to OpenAI's own API, with a regression test.
- **No other finding is a data-exposure risk.**
- **The main gaps are configurability limits, not defects:**
  - one vector implementation (pgvector, fixed 1536 dimensions);
  - BYOK for OpenAI only;
  - SCIM for users only;
  - no SAML.

**Recommendation:**

- **With P-1 fixed, the platform architecture supports the product claims:**
  - multi-tenant;
  - bring your own storage, database, workers and AI key;
  - enterprise SSO and SCIM.
- **Say "OpenAI" for BYOK and "PostgreSQL with pgvector" for databases.** Don't say "any provider".
- **Before promising the cloud happy path to a specific customer, verify it with that customer's real accounts:**
  - AWS S3;
  - Azure Blob;
  - Google;
  - an IdP over SCIM.

## 2. Platform Architecture and Differentiators

### 2.1 Scorecard

| Architectural capability | Implemented | Tested | Operationally verified | Findings |
|---|---|---|---|---|
| Multi-tenancy (personal and organization workspaces) | Yes | Yes: `test_tenancy_api`, sweep | Yes, on the production stack (doc 04) | P-8 (fixed) |
| Workspace isolation | Yes: `workspace_id` on every tenant table, composite FKs, SQL filters | Yes: 111 + 41 route sweep, signing isolation, collection access | Sweep only. No external pen test | none open |
| Organization RBAC | Yes: owner/admin/member/viewer, permissions loaded per request | Yes | Yes | P-8 (fixed) |
| Optional storage providers | Yes: platform S3 API; customer S3, S3-compatible, MinIO, Azure Blob | Yes: MinIO, Azurite | MinIO yes. AWS and Azure error path only | P-6 |
| Optional database providers | Yes: shared, dedicated, external PostgreSQL ≥ 14 with pgvector | Yes, including schema parity | Dedicated and external on local PostgreSQL. No managed cloud DB tested | P-2 |
| Vector provider abstraction | **Partial:** pgvector inside the retrieval repository; no vector port | Yes, the pgvector path | Yes, pgvector | P-2 |
| Customer-owned AI API keys | Yes: per workspace, envelope-encrypted, no silent fallback | Yes, including the new two-tenant and concurrency test | OpenAI validation, live | P-1 (fixed), P-3, P-12 |
| AI provider abstraction | Yes: ports for LLM, embeddings, vision, speech; OpenAI, Anthropic (platform), local | Yes | OpenAI live. Anthropic blocked (no key) | P-3 |
| Enterprise SSO | Yes: generic OIDC with PKCE; domain verification by operator | Yes, against a fake IdP signing real RS256 tokens | Google discovery verified. Full login BLOCKED | P-7 |
| SCIM provisioning | **Partial:** SCIM 2.0 Users. No Groups | Yes, protocol tests | BLOCKED (no IdP tenant) | P-7, P-8 (fixed) |
| Optional external connectors | Yes: Google Drive, Slack, MCP. Each off unless configured | Mocked (Drive, Slack). MCP real | MCP yes. Drive and Slack error path only | none |
| Deployment portability | Yes: env config, four deployment models, customer worker package | Yes: smoke suite, clean-volume deploy | Yes, production stack. Air-gapped not end to end | P-1 (fixed), P-4 |

### 2.2 What is genuinely supported, and what isn't

| Category | Capabilities |
|---|---|
| **Supported** | Workspace and organization tenancy; RBAC; restricted collections; tenant-filtered vector retrieval; per-workspace BYOK (OpenAI) with no silent fallback; credential vault with key rotation; shared and dedicated PostgreSQL data planes; MinIO and S3-API storage; MCP; health, readiness and backups; 2FA (TOTP, email, passkeys) |
| **Implemented, tested, not verified on the real service** | AWS S3 and Azure Blob happy path; external customer PostgreSQL on a managed cloud; Google sign-in and Workspace SSO; SCIM with Okta or Entra ID; customer-hosted workers on customer infrastructure; Anthropic chat (platform) |
| **Partial** | Vector backend (pgvector only, fixed 1536 dimensions); BYOK providers (OpenAI only); SCIM (Users, no Groups); document-level permissions (through restricted collections, no per-document ACL); DocuMind Sign not available with customer-only processing (ADR 0041); cost tracking (tokens per credential, no money amounts) |
| **Mocked** | Google Drive sync, Slack bot, Stripe billing (fakes, plus a real error-path call each) |
| **Manual** | SSO domain approval (`documind-manage sso approve`); dedicated database admin URL; `INFRASTRUCTURE_ALLOWED_PRIVATE_HOSTS` for on-premises hosts; data-plane schema upgrades for customers who don't let DocuMind manage it; `orphans` and migration resume |
| **Missing** | SAML; SCIM Groups and group-to-role mapping; BYOK for Anthropic, Azure OpenAI, Google, Mistral or OpenAI-compatible endpoints (listed as "planned" and refused); a vector port for non-PostgreSQL stores; local-filesystem or GCS platform storage; a user-level AI key separate from the personal workspace |

## 3. Multi-tenancy and workspace isolation

**Model:**
- Every user has a personal workspace.
- Organizations are shared workspaces with members, roles and invitations.
- The workspace is the tenant boundary for data, keys, infrastructure and usage.
- Organization-level settings sit on the workspace: SSO, 2FA enforcement, AI keys, infrastructure, plan.

| # | Requirement | Result | Evidence |
|---|---|---|---|
| 1 | Every tenant resource has an owner | **Met.** In the shared DB, only identity and catalog tables lack `workspace_id`: users, tokens, MFA, roles, permissions, plans, organizations, workspaces, Slack user links | `information_schema` query on the running stack |
| 2 | Documents, chunks, embeddings, conversations, extraction and signing are tenant-scoped | **Met.** All 25 data-plane tables carry `workspace_id`. In dedicated and external databases they reference a local `tenant_workspaces` anchor | `infrastructure/database/dataplane.py`, `test_dataplane_schema_matches_the_shared_schema` |
| 3 | Queries enforce isolation | **Met.** Context resolved from membership on every request; non-members get 404 | `test_tenant_isolation_sweep` (111 + 41 + API keys + MCP) |
| 4 | Vector retrieval enforces tenant and document permissions | **Met.** `_visible()` filters chunk and document `workspace_id`, status, current version, restricted-collection visibility and the embedding model, in SQL | `repositories/retrieval.py:80` |
| 5 | Object storage goes through the app | **Met.** Private buckets (public ones refused at validation); downloads are short-lived signed URLs (`SIGNED_URL_TTL_SECONDS`, default 300 s; 60 s for agreement files) issued after authorization | `storage/factory.py` (`bucket_public`) |
| 6 | Background jobs keep tenant context | **Met.** Every task carries `workspace_id` and resolves that workspace's data plane, storage and AI. Forged job messages are refused | `worker/runtime.py`, sweep "forged processing message" |
| 7 | Cache keys are tenant-scoped | **Met.** AI config cached per `workspace_id`, adapters per `credential_id`, infrastructure per profile version. Redis keys use random state or UUIDs | `application/ai/resolver.py`, `application/ai/byok.py` |
| 8 | Integrations can't cross tenants | **Met.** API keys are bound to one workspace and capped by the creator's role. MCP is per workspace. Slack answers resolve the linked user's membership | `api/dependencies.py:300`, `test_api_keys_and_mcp` |
| 9 | Tenant secrets are isolated | **Met.** Vault AAD binds credential ID, workspace ID and kind, so a sealed value can't be decrypted under another workspace | `application/credentials/vault.py:38` |
| 10 | Audit names the tenant and actor | **Met.** `audit_logs` has workspace and actor. Data-plane writes go through an outbox. Signing has its own hash-chained events | `dataplane.py` (`AuditOutbox`), `/verify` route |

Frontend filtering is never relied on: the sweep calls the API directly.

**Gaps:**
- **P-8 (fixed):** deprovisioning used to rely only on revalidating membership on each use. It now also revokes what the membership granted.
- **P-5:** a global usage idempotency key.

## 4. Storage providers

**Abstraction:**
- `ObjectStorageProvider` (`application/ports.py`) has upload, download, delete, metadata and signed URL.
- The adapters are `S3ObjectStorage` and `AzureBlobStorage`.
- No domain or application module imports boto3 or the Azure SDK (checked by grep).
- The per-workspace adapter is chosen by `InfrastructureResolver` from an immutable, checksummed profile version.

| Provider | Where | Status |
|---|---|---|
| S3 API (MinIO, AWS, compatible) | Platform storage | Supported (MinIO, production stack). The platform has **only** this option |
| S3, S3-compatible, MinIO | Customer storage, under a prefix | Implemented, tested (MinIO). AWS error path verified |
| Azure Blob | Customer storage | Implemented, tested (Azurite, `test_azure_storage`). Real account BLOCKED |
| Local filesystem, GCS | — | Missing. GCS through its S3 interoperability API is untested |
| Google Drive | **Connector**, not storage | Files are imported into the workspace's configured storage. Drive is never the primary store |

**Behaviour:**
- **Validation** is a write, read and delete probe, a public-bucket check, and the SSRF policy at validation and before every connection.
- **Errors** are mapped to user-safe codes; no secret appears in the result.
- **Provider switching** goes through approved migrations (ADR 0025). Files and rows are copied, verified, then switched. Crash and resume are tested. Agreement files are included.
- **Temporary processing files** are local temp files in the worker; they are not a storage provider.

**Findings:**
- **P-6:** platform storage is S3-API only.
- **P-4:** the resolver lives in the application layer but builds adapters through an infrastructure factory.

## 5. Database and vector providers

| Layer | Implementation | Configurable? |
|---|---|---|
| Control plane | PostgreSQL (`postgresql+asyncpg` enforced by config) | No (by design) |
| Data plane | PostgreSQL ≥ 14 with pgvector: shared, dedicated (DocuMind-provisioned) or external (customer) | **Yes**, per organization |
| Vector search | pgvector (HNSW cosine) plus PostgreSQL full-text, inside the data plane | Location yes, engine no (P-2) |
| Jobs and queues | Celery on Redis; the job state is in the data plane (outbox, sweeper re-dispatch) | Redis URL only |
| Cache, rate limits, cancellation | Redis, with an in-process fallback for rate limits during an outage | Redis URL only |
| Audit | Control-plane `audit_logs`; data-plane outbox relayed | — |

**Verified:**
- **Isolation:** dedicated databases isolate organizations (`test_dedicated_databases_isolate_organizations`).
- **External databases and customer storage:** `test_external_database_and_customer_storage`.
- **Data-plane schema:** matches the shared one (parity test).
- **Migrations:** run separately per plane (`alembic` and `alembic_dataplane`). This audit's session hit the known trap that a shared-DB change needs both, and it is documented.
- **Connections:** checked by SSRF before each one.
- **Customer hosts:** TLS `verify-full` in production.
- **Plane failure:** a sweep failure on one plane is logged and skipped. It doesn't stop the others (`worker/runtime.py:330`).

**Not verified:** a managed cloud PostgreSQL (RDS, Azure, Cloud SQL) as an external data plane. "PostgreSQL-compatible" engines are not supported: pgvector and PostgreSQL full-text are required.

**Persistence in the application layer:**
- Application services use concrete SQLAlchemy repositories.
- This is a recorded decision (ADR 0010), not drift. Every query lives in a repository, where the tenant filters are.

**Finding:** P-2.

## 6. Bring your own AI key (BYOK)

**Design (ADR 0019, 0022):**
- **Scope:** keys belong to a workspace, set by its owners and admins with a fresh 2FA check. An organization's key serves every member. A personal workspace's key is that user's.
- **Resolution order, per capability:**
  1. the workspace key;
  2. the platform key, only if the plan allows platform AI and "use my key only" is off;
  3. otherwise a clear error.
- **Rejected keys:** marked `invalid`, admins are emailed, and the platform key is never used instead.

| # | Required property | Result | Evidence |
|---|---|---|---|
| 1 | Full key never in responses | **Met.** Only a 4-character hint | `test_adding_a_key…`, new test |
| 2 | Never in logs | **Met.** Adapters log codes, not provider messages | doc 03, `test_security_hardening` |
| 3 | Never exposed across organizations | **Met.** Another tenant's GET, PUT, validate and DELETE all return 404 | new test |
| 4 | Scope enforced | **Met.** Owner and admin only; member 403, outsider 404 | `test_only_owners_and_admins_manage_keys` |
| 5 | Encrypted at rest | **Met.** AES-256-GCM DEK wrapped by a KEK ring. AAD binds the workspace. Rewrap supported | `test_vault`, `test_vault_key_rotation_rewrap` |
| 6 | Validation doesn't leak the key | **Met** | `test_adding_a_key…` (`REJECTEDKEY` not in the response) |
| 7 | Revoked or invalid keys handled | **Met.** 503 `provider_key_invalid`; jobs fail permanently; revalidation restores | `test_rejected_key_fails_clearly_and_never_falls_back` |
| 8 | Background work uses the tenant's key | **Met** | new test (processing for both tenants, after a key change) |
| 9 | Concurrent requests never share keys | **Met.** 50 interleaved resolutions in one process | new test `test_concurrent_resolution_never_mixes_tenant_keys` |
| 10 | No silent platform fallback | **Met** for rejected keys and "key only" | `test_key_only_blocks_the_platform`. See P-12 for the plan-entitlement edge |

**Scenarios 1–10 (section 5):**
- All pass in `tests/integration/test_byok_tenant_selection.py`:
  - an organization workspace and a personal workspace in another account;
  - interleaved questions;
  - usage attributed to the right `credential_id`;
  - cross-tenant attempts;
  - key replacement, where the old ciphertext and DEK are destroyed;
  - processing jobs.
- Scenarios 7 and 8 are covered by `test_byok_api.py`.
- **Instrumentation:**
  - the fake provider records only a 12-character SHA-256 fingerprint of each key it was built with;
  - no key is printed.
- **Mutation check:** making the fake ignore its key fails both tests, so the assertions do detect a wrong key.

**Other properties:**
- **Model selection:** per key, for embedding, chat, vision, STT and TTS.
- **Changing embedding model:** forces an estimated re-index.
- **Streaming:** works with BYOK. The live check was the platform path; BYOK uses the same adapter.
- **Rate limits:** 429 maps to `llm_rate_limited`.
- **Usage:** recorded with `billed_to = workspace_key` and kept out of platform quotas.
- **Cost:** no money amounts are calculated (tokens only).

**Findings:** P-1 (fixed), P-3, P-12.

## 7. Authentication, identity and provisioning

| Capability | Status |
|---|---|
| Email and password (Argon2id, rotating refresh, reuse detection) | Supported |
| 2FA: TOTP, email code, recovery codes, passkeys (WebAuthn); step-up for sensitive actions; enforcement per organization or plan | Supported. Passkeys need the exact origin |
| Continue with Google | Implemented, tested (fake OIDC). Real login BLOCKED |
| Organization SSO: generic OIDC (Okta, Entra ID, Google Workspace, Keycloak), PKCE, nonce; SSO required option; operator-approved domains | Implemented, tested. Discovery verified on Google |
| SAML | **Missing** |
| SCIM 2.0 Users (list, get, create, put, patch, delete); bearer token shown once | Implemented, tested (protocol). Real IdP BLOCKED |
| SCIM Groups and role mapping | **Missing.** New members get the connection's default role |
| Sessions: sign out one device or everywhere, effective at once | Supported |
| Recovery: password reset, support-assisted 2FA reset | Supported |
| Invitations, membership lifecycle, last-owner protection | Supported |

**Consistency after deprovisioning:**
- Workspace context is rebuilt from membership on every request. Its effects:
  - **API keys:** a removed user's keys stop working (`api/dependencies.py:300`).
  - **Connectors:** a removed creator's connectors stop syncing (`connectors/sync.py:145`).
  - **Slack:** answers fail for an unlinked member.
  - **In-app signing:** needs membership.
  - **External email-link signing:** keeps working, as decided in C3.
- **P-8 (fixed):** nothing used to be revoked, so re-adding the person revived those keys and connectors. Now removal, leaving and SCIM deprovisioning revoke the person's API keys, stop their Drive connections (destroying the stored token) and remove their Slack links, with audit records. Re-adding brings none of it back.

## 8. Optional integrations and graceful degradation

**Mandatory infrastructure:**
- PostgreSQL with pgvector;
- Redis;
- an S3-API bucket for platform storage;
- in production, SMTP with TLS and an AI provider. Local providers are refused in production.

Readiness checks only PostgreSQL, Redis and the platform bucket. Everything below is optional and off unless configured.

| Integration | Available | Enable/disable | Credentials | Tenant-scoped | When unavailable | Fallback | Real test | Depends on it |
|---|---|---|---|---|---|---|---|---|
| OpenAI (platform) | Yes | `LLM_PROVIDER`, `EMBEDDING_PROVIDER` | env secret | Platform | Classified errors; start-up model check | None (by design) | VERIFIED live | Answers, processing |
| Anthropic (platform chat) | Yes | `LLM_PROVIDER=anthropic` | env secret | Platform | Classified errors | None | BLOCKED | Answers |
| BYOK (OpenAI) | Yes | Per workspace | Vault | **Yes** | `provider_key_invalid` | **Never** to the platform | Validation live | Answers, processing |
| Customer storage (S3, Azure) | Yes | Per organization (plan) | Vault | **Yes** | That organization gets 503. Others unaffected | None | Error path | Documents, Sign |
| Customer or dedicated database | Yes | Per organization (plan) | Vault | **Yes** | That organization gets 503; sweeps skip the plane | None | Local PostgreSQL | All data |
| Customer workers | Yes | Per organization (Enterprise) | Hashed tokens | **Yes** | Jobs wait. Validation needs a recent heartbeat | Hybrid mode | Local | Processing |
| Email (SMTP) | Yes | `SMTP_*` | env secret | Platform | Sign emails go through an outbox and are re-sent by the sweep | None | Mailpit only. **Production delivery NOT VERIFIED** | Invites, codes, Sign |
| Malware scan (ClamAV) | Yes | `MALWARE_SCANNER` | — | Platform | Fails closed when enabled | None | Local | Uploads |
| Speech (OpenAI) | Yes | `SPEECH_PROVIDER` and the workspace voice policy | env or BYOK | Yes (BYOK) | Browser voice still works | Browser voice | BLOCKED (key) | Voice |
| Google Drive | Yes | `GOOGLE_OAUTH_*` | Vault (refresh token) | **Yes** | Connection shows "reconnect" | None | Error path | Import |
| Slack | Yes | `SLACK_*` | Vault | **Yes** | Bot unavailable | None | Error path | Slack answers |
| MCP and API keys | Yes | Plan | Hashed keys | **Yes** | — | — | VERIFIED | Integrations |
| Stripe | Yes | `STRIPE_*` (all or none) | env secret | Platform | Billing pages off | Manual plans | Error path | Billing |

An unavailable optional integration doesn't affect unrelated features:
- AI providers are resolved lazily per capability;
- connectors, Slack and Stripe stay off unless their settings are complete;
- a customer plane failing affects only that organization.

## 9. Configuration and deployment portability

- **Centralized:** one `Settings` class, from the environment. Model validators:
  - reject partly configured Stripe and SMTP;
  - check provider/key pairs;
  - in production, require HTTPS, secure cookies, the vault keys, SMTP TLS and non-local AI.
- **Secrets:** `SecretStr`, and never in source. Customer secrets go to the vault, not the environment.
- **Environments:**
  - separate files for development (`docker-compose.yml`), production (`deploy/production/`), the customer worker and tests;
  - a separate smoke environment.
- **Provider changes:** a new storage or AI provider is an adapter plus a factory entry. No domain change is needed. P-4 notes that the application resolver must also be touched.
- **Deployment models:** DocuMind-managed, hybrid, customer cloud and on-premises are documented (`DEPLOYMENT_MODELS.md`).
  - The production stack, smoke tests, TLS and clean-volume deployment were verified (production-readiness doc 06).
  - Air-gapped operation hasn't been tested end to end.

**Finding:** P-1 (fixed). In a gateway-based deployment, BYOK traffic used to follow the platform's gateway setting. It now always goes to OpenAI.

## 10. Three pillars on one platform

| Shared concern | Documents | Intelligence | Signing |
|---|---|---|---|
| Identity and workspace | Same context | Same context | Same context; external signers by email link (C3) |
| Permissions | Roles plus restricted collections | Same SQL visibility rule in retrieval | `agreements.*` permissions; R11 "own and assigned"; C4 inherits collection restrictions |
| Document identity | Document, version, chunks | Chunks tied to the current version | Agreement files are separate snapshots; the signed PDF is filed back as a new document |
| Storage | Workspace's configured storage | — | Same resolver: `infra.storage` (`worker/runtime.py:297`) |
| Data plane | Workspace's plane | Same | Same: 7 agreement tables in `DATA_PLANE_TABLES` |
| AI configuration | — | Workspace's BYOK or platform | Not used |
| Audit | `audit_logs` and outbox | Same | Hash-chained agreement events, plus `audit_logs` |
| Isolation tested | sweep | sweep, `test_collection_access_api` | `test_signing_isolation`, sweep |

**Limitation:** DocuMind Sign is unavailable when an organization uses customer-only processing (ADR 0041; `worker/runtime.py:330`).

## 11. Architecture regression findings

None of these were changed in this audit.

| ID | Severity | Location | Current behaviour | Principle | Risk | Recommended correction | Affects |
|---|---|---|---|---|---|---|---|
| **P-1 — FIXED** | High, when `OPENAI_BASE_URL` is set | `infrastructure/ai/factory.py` (`build`, `validate`) | **Was:** BYOK adapters were built with `base_url=None`, so the OpenAI SDK read `OPENAI_BASE_URL` from the process environment and targeted the gateway. **Now:** all five clients (embeddings, chat, vision, speech, validation) use `OPENAI_API_URL`; `test_workspace_keys_never_follow_the_platform_gateway` fails on the old code and passes on the new | Customer keys and prompts must go only to the customer's chosen provider | A customer's OpenAI key and prompts are sent to the operator's gateway instead of OpenAI. Applies to on-premises gateways and any SaaS deployment that sets it for platform traffic | Pass an explicit `base_url="https://api.openai.com/v1"` to every BYOK client, or the provider's own URL when OpenAI-compatible BYOK is added. Add a test that sets the variable | BYOK, intelligence, processing |
| P-2 | Medium (configurability) | `infrastructure/database/repositories/retrieval.py`; `models/processing.py:160` `Vector(1536)` | Vector search is pgvector inside the retrieval repository; no vector port. Fixed 1536-dimension column | Vector provider abstraction | Can't offer another vector store. BYOK embedding models must output 1536 dimensions | Keep pgvector. Document "location configurable, engine fixed". Add a `VectorIndex` port only when a second engine is committed (ADR 0010). Consider per-model dimensions | Intelligence |
| P-3 | Medium (configurability) | `domain/ai/providers.py` | BYOK accepts only `openai`. Anthropic, Azure OpenAI, Google, Mistral and OpenAI-compatible are "planned" and refused, though the platform supports Anthropic and compatible gateways | AI provider abstraction | Customers on Azure OpenAI or a private gateway can't bring their key | Add Azure OpenAI and OpenAI-compatible with an admin host allow-list and SSRF checks (as ADR 0019 plans), then Anthropic chat | BYOK |
| P-4 | Low | `application/infrastructure/resolver.py:35-47`; also `sso_service.py`, `connectors/*`, `signing/*` | Application modules import infrastructure factories directly (storage factory, SSRF, vault, OIDC, PDF engine). No vendor SDK is imported in domain or application | Layering (ADR 0001; ADR 0010 covers only persistence) | Adding a provider touches the application layer; harder to fake in tests | Inject a `StorageFactory` port, the cipher and an OIDC port from the container | Storage, identity, signing |
| P-5 | Low | `models/billing.py:97`; `api/routes/worker_api.py:118` | `usage_records.idempotency_key` is unique globally. The customer-worker key is built from a worker-supplied `job_id` that isn't checked against the worker's workspace | Tenant-scoped keys | A worker that knows another tenant's job UUID could pre-empt that tenant's usage row. Display only; no data exposure | Unique on `(workspace_id, idempotency_key)`, or prefix the workspace | Usage |
| P-6 | Low | `core/config.py` (`S3_*`); `storage/factory.py` | Platform storage is S3-API only. Azure is customer-only. No filesystem or GCS | Optional storage providers | On-premises without MinIO isn't possible | Document it. Optionally allow Azure for platform storage through the same factory | Documents, Sign |
| P-7 | Medium (enterprise) | `api/routes/sso.py` (SCIM Users only); no SAML | No SCIM Groups or group-to-role mapping; no SAML | Enterprise provisioning | Some enterprise IdP setups need SAML or groups | Add SCIM Groups mapped to roles, then SAML if sales need it | Identity |
| P-8 — FIXED | Low | `identity/workspace_service.py` `_detach`; `identity/scim_service.py` `_deactivate`; new `identity/offboarding.py` | **Was:** removal and deprovisioning deleted the membership only; API keys and connector connections stayed active in the database. **Now:** `release_member_access` revokes the person's API keys, marks their Drive connections `owner_left` and destroys the token, and removes their Slack links, each audited with the reason. `test_member_offboarding.py` (removal and re-adding, leaving, SCIM) fails on the old code and passes on the new | Consistent deprovisioning | Re-adding the person, even by mistake, silently revives old API keys and Drive syncs | On removal, revoke that user's API keys in the workspace and pause their connectors, with an audit record | Identity, integrations |
| P-12 | Info | `application/ai/resolver.py:286` | Configured keys are used only when the plan grants `byok`. Every plan does today. A plan without it would route to platform AI unless "key only" is on | No silent fallback | A future plan change could quietly move a tenant to the platform key | Treat a configured key without the entitlement as `provider_key_required`, or block such plan changes | BYOK |

(P-9 to P-11 were checked and are not findings:
- the resolver cache scoping;
- external-signer access after removal, which is intended under C3;
- background jobs keeping the starter's authorization.)

## 12. Acceptance criteria

| # | Criterion | Evaluated | Result |
|---|---|---|---|
| 1 | Multi-tenant isolation across the three pillars | Yes | Met (§3, §10) |
| 2 | Independent document identity and chunk relationships | Yes | Met: chunks keyed to document, version and workspace; retrieval uses the current version only |
| 3 | Configurable storage architecture | Yes | Met. Platform storage S3-API only (P-6) |
| 4 | Configurable database and vector architecture | Yes | Database: met. Vector: partial (P-2) |
| 5 | Customer-owned AI keys | Yes | Met. OpenAI only (P-3); P-1 fixed |
| 6 | Tenant-aware credential selection | Yes | Met, with a new test that includes concurrency |
| 7 | Enterprise authentication and provisioning | Yes | OIDC and SCIM Users met. Groups and SAML missing (P-7) |
| 8 | Optional integrations degrade gracefully | Yes | Met (§8) |
| 9 | Deployment portability | Yes | Met. Air-gapped not end to end |
| 10 | Consistent identity and permissions across pillars | Yes | Met. Deprovisioning cleanup P-8 fixed |

## 13. Evidence run in this audit

| Run | Result |
|---|---|
| 17 integration files: tenant sweep, signing isolation and API, collection access, tenancy, BYOK, infrastructure, migrations, Azure (Azurite), customer worker, SSO and SCIM, passkeys, API keys and MCP, connectors, Slack, Google sign-in, Celery worker | **97 passed** (241 s) |
| New `test_byok_tenant_selection.py` (2 tests) plus `test_byok_api.py` (8) | **10 passed** |
| Mutation check: the fake ignores the key | Both new tests **fail**, as they should |
| 10 unit files: config, storage, infrastructure profiles, vault, LLM, Anthropic, speech, MFA policy, signing domain, signing PDF | **216 passed** |
| `OPENAI_BASE_URL` with `base_url=None` (P-1) | Client targets the gateway URL. After the fix, the factory test sees only `api.openai.com` |
| Shared DB tables without `workspace_id` | Identity and catalog tables only (§3) |

Not run here:
- live cloud services (no AWS, Azure, Google, Slack or Stripe accounts);
- an independent penetration test;
- load at production volume.
