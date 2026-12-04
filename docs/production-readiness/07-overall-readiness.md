# 07 — Overall production readiness

- **Date:** 2026-12-04
- **Supersedes:** the decision in [06 — Release readiness](06-release-readiness.md) (2026-11-27). Report 06 is kept as the record of that engagement.
- **Brings together:**
  - production-readiness reports [01](01-current-state-audit.md)–[06](06-release-readiness.md);
  - the DocuMind Sign M1 report ([`documind-sign/05`](../documind-sign/05-m1-report.md));
  - the platform architecture audit ([`platform-audit/01`](../platform-audit/01-platform-architecture-audit.md));
  - the fixes and checks made since.

**Code assessed:**

| Branch | What it is | Assessed here |
|---|---|---|
| `ccr-ac2d5c32-hw6qxt` | Release candidate from the readiness engagement, plus Sign M1 and the audit fixes (P-1, P-8) | Yes: full test suite re-run today (§7) |
| `dev-local-snapshot` (your `dev`) | 31 further commits: web-search answers, chat redesign and streaming fixes, migrations 0025–0026 and dp0007, BYOK model defaults | **Partly.** Chat browser tests passed on it; the full suite has not passed on it (§4, B1) |

**Statuses:**

| Status | Meaning |
|---|---|
| **VERIFIED** | Tested for real in this or an earlier engagement |
| **TESTED** | Automated tests against real local infrastructure; not against the real cloud service |
| **MOCKED** | Only against a stand-in |
| **BLOCKED** | Needs accounts or access not available here |
| **OPEN** | Work still to do |

---

## 1. Decision

| Use | Ready? | Conditions |
|---|---|---|
| **Controlled launch:** invited customers, no card payments | **Yes, once the "before any customer" items in §4 are done** | B1 (merge `dev`) and B2–B4 |
| **DocuMind Sign for those customers** | **Pilot only** | B5 (production email) and B6 (legal review) first. No claims of legal validity until then |
| **Web search answers** (on `dev` only) | **No. Keep it off for customers** | B7: it scrapes DuckDuckGo's HTML page, which has no API or licence for this |
| **Paid plans** | **Not yet** | Stripe has never run against a real test-mode account (P1) |
| **General availability** | **Not yet** | Pen test, real-account connector checks, production-sized restore drill (G1–G4) |

**There are no known open defects with a security or data-loss impact on the release candidate.** The two audit findings with real impact (P-1, P-8) are fixed and covered by tests.

**The main risk now is process, not code.** The code you run locally (`dev`) and the code that went through readiness testing (`ccr-…`) have diverged. They must be merged and re-tested together before anything is deployed.

## 2. Readiness by product area

| Area | Status | Evidence | What's left |
|---|---|---|---|
| **Document management:** upload, malware scan, viewer, collections, restricted collections, archive and 2FA-protected delete, export, account and organization deletion | VERIFIED (production stack, MinIO) | doc 04, doc 05, sweep | Customer S3 and Azure happy path (BLOCKED) |
| **Document intelligence:** processing and OCR, hybrid search, cited answers, declining unanswerable questions, conversations and streaming, extraction, comparison, deadlines, summaries | VERIFIED with live OpenAI end to end | doc 02 §A16 | `LLM_MODEL` must match the production key (B2). Speech BLOCKED (key had no speech models) |
| **Web search answers** (`dev`) | OPEN | Unit and browser tests on `dev` only | B7 |
| **Electronic signing (Sign M1):** sequential and parallel routing, external email-link and in-app signing, signed PDF, certificate, hash-chained history and integrity check, next-signer progress view | TESTED (local stack) | Sign doc 04: 9 API, 7 isolation, 2 concurrency, sweep, 2 browser specs | B5, B6, S1–S3 |
| **Identity:** passwords, 2FA (TOTP, email, passkeys), step-up, sessions, recovery, invitations | VERIFIED | doc 03 §5 | Recovery-codes dialog (B8) |
| **Enterprise identity:** OIDC SSO, SCIM Users, deprovisioning that revokes keys, Drive and Slack (P-8) | TESTED (fake IdP) | `test_sso_api`, `test_member_offboarding` | Real IdP BLOCKED (G2). No SAML or SCIM Groups (P-7) |
| **Multi-tenancy and isolation** | VERIFIED (all workspace routes) | 111 + 41 route sweep, API keys and MCP, Sign isolation | Independent pen test (G1) |
| **Bring your own key** | VERIFIED: validation live; two-tenant selection and concurrency tested | doc 02 §A2, platform audit §6 | OpenAI only (P-3). Merge with `dev`'s change (B1) |
| **Infrastructure choice:** dedicated and external PostgreSQL, customer storage, customer workers, approved migrations | TESTED | `test_infrastructure*`, `test_customer_worker`, Azurite | Managed cloud databases and real AWS or Azure BLOCKED |
| **Integrations:** MCP, API keys, Google Drive, Slack | MCP VERIFIED. Drive and Slack MOCKED, error path real | doc 02 §F, H, I | G2 |
| **Billing** | MOCKED (`FakeStripe`), error path real | doc 02 §G | P1 |
| **Operations:** health, metrics, alerts, backups, restore, TLS, clean-volume deploy, Redis outage | VERIFIED on the production stack | doc 04, doc 06 §5 | Real host items (B4), images (B3) |
| **Accessibility** | Automated axe checks, light and dark, keyboard | `a11y.spec.ts` | Screen-reader testing (G4) |

## 3. Changes since report 06

| Change | Branch | Status |
|---|---|---|
| DocuMind Sign M1 (signing module, migration 0024 and dp0006) | `ccr-…` | Tested (Sign doc 04). M2 waits for your approval |
| The next signer sees who has already signed or approved | `ccr-…` | Tested (API and browser) |
| P-1: workspace AI keys were sent to `OPENAI_BASE_URL` when set; now always to OpenAI | `ccr-…` | Fixed; regression test |
| P-8: ending a membership now revokes that person's API keys, Drive connections and Slack links | `ccr-…` | Fixed; 3 integration tests |
| Two-tenant BYOK credential selection, including concurrency | `ccr-…` | New test; passes |
| Chat page crash after a merge; answers stuck "still writing" (missing `message_citations.url` in the shared database: migration 0026) | `dev` | Fixed. Chat, journey and a11y browser tests passed on `dev` |
| Backend `SyntaxError` in `orchestrator.py` after a merge | `dev` | Fixed |
| Web search answers, chat redesign, streaming reliability, BYOK model defaults when the platform uses Anthropic | `dev` | Not assessed by this engagement beyond the chat browser tests |

**Operator incident seen (not a code defect):** your local database had skipped migration 0024, so agreements returned 403. It was repaired with `alembic stamp` and `upgrade`.
- **Lesson:** always run both `alembic upgrade head` and `alembic -n dataplane upgrade head` on deploy.
- **Check after deploy:** `alembic current` shows the head revision.

## 4. Open items, in the order they must be done

### Before any customer

| # | Item | Why | Owner |
|---|---|---|---|
| **B1** | **Merge `dev-local-snapshot` with `ccr-ac2d5c32-hw6qxt`, then pass the full suite on the merged code** | `dev` has never passed the full suite. On `dev` today: `test_openapi_contract` fails; ruff (E501 in `streaming.py`, test files), mypy (`finalizer.py:152`, `mcp.py:211`) and oxlint warnings are open. Both branches changed `infrastructure/ai/factory.py` (`dev`: OpenAI model defaults; `ccr-…`: P-1 address pinning). **Keep both** | Engineering |
| **B2** | Set `LLM_MODEL` (and the speech settings) to models the production key can use; `documind-manage ai check` must exit 0 | The default model wasn't available to the tested key (doc 02 §A8) | Operator |
| **B3** | Build and scan the release images from the Dockerfiles; run `smoke/run.sh all` on them | Never built here (Docker Hub limits); this environment couldn't rebuild images | Engineering, CI |
| **B4** | On the real host: real certificate, offsite backup bucket and one confirmed offsite copy, Prometheus with one test alert to on-call | Needs the host | Operator |
| **B5** | Send real email through the production SMTP relay: invitation, 2FA code, Sign invitation and completion. Check SPF, DKIM and DMARC | **Production email delivery: NOT VERIFIED.** Only Mailpit was used | Operator |
| **B6** | Legal review of Sign wording and evidence (`documind-sign/03` §8) before any customer signs real agreements | No legal-validity claims allowed until then | Legal |
| **B7** | Web search: keep the workspace setting off for customers. Before enabling it, replace the DuckDuckGo HTML scraper with a licensed search API, disclose that the question leaves DocuMind, and confirm it is blocked where an organization uses "own AI key only" or has a data agreement | The scraper depends on an unofficial page (may break or be blocked, and likely conflicts with its terms) | Product, engineering |
| **B8** | Investigate the 2FA recovery-codes dialog that sometimes closed by itself in tests | A user could lose sight of their recovery codes | Engineering |

### Before taking payments

| # | Item |
|---|---|
| **P1** | Stripe test mode end to end: checkout, webhooks (duplicates, out of order), portal, cancellation, failed payment. Keep test and live keys separate |

### Before general availability

| # | Item |
|---|---|
| **G1** | Independent penetration test, including tenant breakout through dedicated and external data planes and the public `/sign` portal |
| **G2** | Real-account checks for everything you sell: Google sign-in and Workspace SSO, SCIM with Okta or Entra ID, Google Drive, Slack, customer AWS S3 and Azure Blob, a managed cloud PostgreSQL as an external data plane |
| **G3** | Restore drill on production-sized data, to set the customer RTO. Decide the RPO; under 24 h needs WAL archiving |
| **G4** | Manual screen-reader testing (NVDA, JAWS, VoiceOver), including the signing portal |
| **G5** | Restore CI with the integration suite, the tenant sweep and the smoke suite on built images (blocked earlier by the GitHub account's billing) |
| **G6** | Load test at expected production volume |

### Sign before wider use (after the pilot)

| # | Item |
|---|---|
| **S1** | Run a full signing flow on a dedicated and an external data plane |
| **S2** | Tests for Redis down during signing and a worker killed mid-finalization (designed and coded, not tested) |
| **S3** | M2 scope (reminders, groups, email codes, uploaded signatures, retention setting C1) — waits for your approval |

## 5. Known limitations, accepted for launch

These are product boundaries, not defects. Describe the product within them.

- **AI keys:** customers can bring OpenAI keys only. Azure OpenAI, Anthropic and compatible endpoints are listed as planned (P-3).
- **Databases:** PostgreSQL 14+ with pgvector only, with a fixed 1,536-dimension embedding column. Embedding models must produce that size (P-2).
- **Storage:** the platform's own storage is S3-compatible only. Customers can bring S3, S3-compatible or Azure Blob (P-6).
- **Enterprise identity:** OIDC only, no SAML. SCIM users only, no groups (P-7).
- **Sign:** PDF only. No SMS codes. No certificate-based (PAdES) signatures. Not available for organizations that use customer-only processing.
- **Operations:**
  - rate limits are per process during a Redis outage;
  - RPO is 24 h with the default schedule;
  - `orphans` and migration resume are deliberate operator steps.
- **Usage:** tokens are recorded per key; no money amounts.
- **Air-gapped installs:** supported but not tested end to end.

**What you can say:**
- "AI document platform: store and organize documents, get cited answers and structured data, and send them for electronic signature, in one workspace."
- "Bring your own storage, database, workers and OpenAI key."
- "Single sign-on (OIDC) and SCIM."

**Avoid until verified or reviewed:**
- "legally binding";
- "eIDAS/ESIGN compliant";
- "records management";
- "any AI provider";
- "SAML".

## 6. What has been verified for real

| Area | How |
|---|---|
| OpenAI: chat, streaming, cancellation, embeddings, vision, timeouts, key validation, model checks | Live API (doc 02 §A) |
| Grounded answers end to end with real embeddings and citations | Live (doc 02 §A16) |
| Tenant isolation across every workspace route, API keys and MCP | Automated sweep (doc 03 §4), re-run today |
| TLS, HSTS, redirects, renewal reload | Production stack, 22/22 checks |
| Backups, restore onto clean infrastructure (58.6 s), Redis outage | Production stack drills (doc 04) |
| Clean-volume deployment | Production stack (doc 06 §5) |
| Error paths against real AWS S3, Stripe, Slack, Google OIDC and Drive | Invalid-credential calls (doc 02) |
| Dependency vulnerabilities | pip-audit (284 packages) and npm audit: none known (doc 03 §5) |

## 7. Test results today (branch `ccr-ac2d5c32-hw6qxt`)

| Suite | Result |
|---|---|
| Backend unit and integration (real PostgreSQL, Redis, MinIO, Azurite), all except live-service tests | **968 passed**, 17 deselected (live, opt-in), in 13 min 15 s |
| Frontend unit (vitest) | **121 passed** (20 files) |
| Backend lint and format (ruff) | clean |
| Backend types (mypy, 276 source files) | clean |
| Frontend lint (oxlint, warnings as errors) and types (tsc) | clean |

Included in the backend run:
- the tenant isolation sweep;
- Sign API, isolation and concurrency;
- BYOK, including the new two-tenant and concurrency tests;
- member offboarding (P-8);
- SSO and SCIM;
- infrastructure and migrations.

**Not run today:**
- **Browser end to end:** last full run in Sign M1.7, 32 of 33, with the 33rd passing on re-run. The Sign specs were run again for the next-signer change.
- **The production smoke stack.**
- **Live-service tests.**

These results are for `ccr-ac2d5c32-hw6qxt` only; they don't cover `dev` (B1).

## 8. Report index

| Report | Contents |
|---|---|
| [01 Current-state audit](01-current-state-audit.md) | Inventory, dependencies, failure scenarios |
| [02 Real integration verification](02-real-integration-verification.md) | Live OpenAI; real error paths for AWS, Stripe, Slack, Google |
| [03 Security and reliability](03-security-and-reliability-findings.md) | Fixes F1–F12, tenant sweep, security controls |
| [04 Operational verification](04-operational-verification.md) | Health, metrics, backups, restore and outage drills |
| [05 Acceptance tests](05-acceptance-test-results.md) | Acceptance criteria and results |
| [06 Release readiness](06-release-readiness.md) | The 2026-11-27 decision |
| [Sign M1 report](../documind-sign/05-m1-report.md) and [test results](../documind-sign/04-test-results.md) | Signing module |
| [Platform architecture audit](../platform-audit/01-platform-architecture-audit.md) | Multi-tenancy, providers, BYOK, identity; findings P-1 to P-12 |
| [Deployment models](../DEPLOYMENT_MODELS.md), [Production checklist](../PRODUCTION_CHECKLIST.md), [runbooks](../runbooks/) | How to deploy and operate |
