# DocuMind product guide (maintainers' notes)

The user-facing guide to DocuMind (also called DocuMindAI). The assistant answers questions
about the product from these pages (ADR 0044). This README is for the people who maintain
them; it is not shown to users and is not indexed.

## Pages

| Page | Covers | Written from (audit, `docs/product-knowledge/`) |
|---|---|---|
| [overview.md](overview.md) | What DocuMind is, the three pillars, what it helps with | capability matrix (all pillars), architecture overview §1 |
| [capabilities.md](capabilities.md) | Every capability with its status, at a glance | capability matrix |
| [getting-started.md](getting-started.md) | Account, workspaces, first upload, first question | workflows A1–A4, B1, C1 |
| [document-management.md](document-management.md) | Upload, processing, versions, collections, viewer, search, archive, delete, export, Google Drive | capability matrix pillar 1; workflows B1–B6; limitations §2 |
| [document-intelligence.md](document-intelligence.md) | Questions, citations, summaries, extraction, deadlines, comparison, invoices, voice, memory, personalized answers, ratings | capability matrix pillar 2; workflows C1–C6; limitations §3 |
| [document-signing.md](document-signing.md) | Agreements, signing order, signers, signatures, signed PDF, certificate, audit trail | capability matrix pillar 3; workflows D1–D4; limitations §4 |
| [integrations.md](integrations.md) | AI providers, storage, databases, sign-in providers, Drive, Slack, MCP, email | integrations (all sections) |
| [security-and-administration.md](security-and-administration.md) | Roles, 2FA, passkeys, SSO, SCIM, audit log, BYOK, data location, account and data controls | capability matrix (identity), workflows A3–A4 and E1–E6, architecture overview §2, §3, §8 |
| [limitations.md](limitations.md) | What DocuMind doesn't do, or hasn't proven | limitations (all), integrations summary |
| [faq.md](faq.md) | Short answers to common questions | all of the above |

## Status words

Every capability section starts with a line `Status: …` using one of these words. The audit's
labels map to them as follows; never use a stronger word than the audit allows.

| Guide status | Audit label | Meaning for users |
|---|---|---|
| **Available** | IMPLEMENTED_AND_VERIFIED | Works and has been tested end to end. |
| **Available with limitations** | IMPLEMENTED_AND_VERIFIED with stated limits, or PARTIALLY_IMPLEMENTED | Works, but only part of what people may expect. The section says which part. |
| **Configuration-dependent** | CONFIGURATION_DEPENDENT | Works only when the operator or an admin turns it on or provides a service. |
| **Not fully verified** | IMPLEMENTED_NOT_FULLY_VERIFIED | Built, but not yet proven with the real external service or account. |
| **Planned** | PLANNED | Designed or listed for a later release; not available. |
| **Not supported** | UNSUPPORTED | Not built and not planned. |

A section may carry two words, for example "Not fully verified; configuration-dependent".

## Rules for editing

1. Every statement must be backed by the audit (`docs/product-knowledge/`) or by a newer,
   recorded verification. When a capability changes, update the audit first, then the guide.
2. A button, an endpoint, a configuration field, a passing test against a fake, or a test with
   invalid credentials never makes something "Available".
3. **No prices and no plan limits in the guide.** The assistant answers those from the live plan
   catalog (`backend/src/documind/domain/billing/plans.py`, ADR 0044 decision 4). The guide may
   say that a feature depends on the plan.
4. No legal, regulatory or compliance claims (eIDAS, ESIGN, GDPR certification, "legally
   binding", "qualified").
5. Plain language; no internal file paths, class names or environment variables in the pages
   (this README may have them).
6. Only pages listed in `manifest.json` are indexed. Add a new page there, or it will never be
   answered from; remove it there to retire it.
7. Every capability section starts with a `Status:` line using the status words above (two may
   be combined with ";"; a qualifier goes in parentheses). A unit test rejects any other word,
   and any currency sign.
8. After editing, re-index: `documind-manage platform-knowledge ingest` (deploys do it
   automatically; `platform-knowledge status` shows what is indexed).

## Facts checked in the code while writing the guide (2026-12-05)

A few statements are more specific than the audit. Each was checked in the code, not inferred
from a screen:

| Statement | Checked in |
|---|---|
| Which role can do what (owner, admin, member, viewer) | `backend/src/documind/domain/identity/permissions.py` (`ROLE_PERMISSIONS`) |
| Completion certificate contents (sender, order, role, authentication, consent and action times, IP address, three fingerprints, chain head) and its disclaimer | `backend/src/documind/infrastructure/signing/certificate.py` |
| Audit-trail event types | event names in `backend/src/documind/application/signing/*.py` |
| Signing link 30 days, session up to 120 minutes, ended on leaving the portal | `core/config.py` (`signing_link_ttl_days`, `signing_session_minutes`); Sign M1 report §3 |
| Signing included from the Pro plan | `domain/billing/plans.py` (`signing` entitlement); message in `application/signing/agreement_service.py` |
| Voice needs a plan that includes it | `application/ai/resolver.py` (`server_voice` entitlement) |
| Admins see a rated question and answer only if the member shared it | `MessageFeedback.shared` in `infrastructure/database/models/conversations.py` (ADR 0038) |
| Citation check is word overlap ("shares nothing with the claim") | `domain/rag/citations.py` (`verify_support`) |
| Answers continue after the page is closed | `application/conversations/streaming.py` |
| Colleagues' CVs are never used as your profile | `application/rag/knowledge_sources.py` |
| SSO token checks; operator domain approval | `application/identity/sso_service.py` |
| SCIM: only the organization's domains; removal affects that organization only | `application/identity/scim_service.py` |
| Second-step confirmation for Drive, Slack, infrastructure changes | route summaries in `frontend/src/lib/api/openapi.json` |
| Extraction template fields | `domain/extraction/templates.py` |
| Slack command `/documind <question>` | `application/integrations/slack.py` |
