# DocuMind product knowledge

An audit of what the product does today, made from the code, the tests and the dated
verification reports. It is for writing user documentation, sales material and support
answers, and for deciding which claims are safe to make.

- Audit date: 2026-12-05
- Branch: `claude/affectionate-brahmagupta-o2h5em`
- Method: every capability was traced from the screen (`frontend/src/features/*`) to the API
  route (`backend/src/documind/api/routes/*`), the application service
  (`backend/src/documind/application/*`), the domain rules (`backend/src/documind/domain/*`)
  and storage or the external service (`backend/src/documind/infrastructure/*`). A button or a
  configuration field alone was never counted as evidence.
- No production code, schema or behaviour was changed for this audit.

| Document | What it answers |
|---|---|
| [product-capability-matrix.md](product-capability-matrix.md) | Every capability, its status and its evidence |
| [product-workflows.md](product-workflows.md) | What an ordinary user does, step by step, and what happens |
| [product-integrations.md](product-integrations.md) | External services, AI providers, databases, storage: what is real and what was proven |
| [product-limitations.md](product-limitations.md) | Limits, unsupported cases and claims not to make |
| [product-architecture-overview.md](product-architecture-overview.md) | How the system is built, in plain terms |

## Status labels

| Label | Meaning |
|---|---|
| **IMPLEMENTED_AND_VERIFIED** | Code is complete end to end, and automated tests (or a dated live run) exercise the real path. |
| **IMPLEMENTED_NOT_FULLY_VERIFIED** | Code is complete, but the decisive part was tested only against a fake, a stand-in or an error path. |
| **PARTIALLY_IMPLEMENTED** | Some of the capability exists; a part a customer would expect is missing. |
| **MOCKED_OR_PLACEHOLDER** | Only a stub, fake, sample or UI placeholder exists. |
| **CONFIGURATION_DEPENDENT** | Works only when the operator or admin turns it on or supplies a service (and is off or absent by default). |
| **PLANNED** | Designed or listed as future work; not built. |
| **UNSUPPORTED** | Not built and not planned in the repository. |

A capability can carry two labels, for example *IMPLEMENTED_NOT_FULLY_VERIFIED,
CONFIGURATION_DEPENDENT*.

## Sources of evidence

- **Tests run on this branch on 2026-12-05** (during the merge earlier in this session):
  - backend unit and deterministic evaluation: 805 passed;
  - backend integration: 456 passed, plus the tenant-isolation sweep and 45 OCR-dependent
    tests once Tesseract was installed;
  - frontend unit: 141 passed; `tsc` clean.
  These use PostgreSQL, Redis and MinIO for real, and fakes for every paid or external
  service. They prove behaviour, not answer quality.
- **Dated reports in the repository** (not re-run in this audit):
  - [`docs/production-readiness/02-real-integration-verification.md`](../production-readiness/02-real-integration-verification.md):
    live provider checks, 2026-11-27.
  - [`05-acceptance-test-results.md`](../production-readiness/05-acceptance-test-results.md):
    Playwright 24/24, production smoke 5/5, TLS 22/22, restore drill.
  - [`06-release-readiness.md`](../production-readiness/06-release-readiness.md): the release
    decision and the "before launch" list.
  - [`docs/documind-sign/05-m1-report.md`](../documind-sign/05-m1-report.md): signing milestone M1.
  - [`docs/IMPLEMENTATION_STATUS.md`](../IMPLEMENTATION_STATUS.md): phase-by-phase status.
- **API contract:** `frontend/src/lib/api/openapi.json` (217 public operations), plus routes
  kept out of the schema: SCIM (`/scim/v2`), SSO and connector callbacks, the Slack and
  Stripe webhooks, MCP and `/metrics`.

No secrets, credentials, customer documents or account identifiers appear in these
documents.

## Discrepancies found between documents and code

- `docs/IMPLEMENTATION_STATUS.md` doesn't list conversational memory (ADR 0043, migrations
  0028–0029 / dp0009–dp0010), which is in the code and tested.
- Its Phase 6 note says a disconnect cancels an answer; the code
  (`backend/src/documind/application/conversations/streaming.py`) now finishes it in the
  background and lets the page follow it again.
- Its Phase 8 rows for MI-7 and MI-8 say "foundations only"; later Phase 10 rows in the same
  file record both as built. Read the Phase 10 rows.
