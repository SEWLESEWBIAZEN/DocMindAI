# Capabilities at a glance

The status of every DocuMind capability. Status words are explained at the end of this page.
Details are on the linked pages.

## Document management

See [document management](document-management.md).

| Capability | Status |
|---|---|
| Upload PDF, Word (DOCX), plain text and Markdown files | Available |
| Upload spreadsheets, presentations, images, email files, HTML or RTF | Not supported |
| Automatic processing (text extraction, indexing) | Available |
| Reading scanned PDFs (OCR) | Configuration-dependent |
| Descriptions of charts and figures | Configuration-dependent |
| Malware scanning on upload | Configuration-dependent |
| Document versions | Available |
| Collections | Available |
| Restricted collections (only named members) | Available |
| Document viewer and download | Available |
| Search by title and words | Available with limitations (English word matching) |
| Search by meaning | Available |
| Archive and restore | Available |
| Permanent deletion | Available |
| Sharing a single document with a person, or by link | Not supported |
| Import from Google Drive | Not fully verified; configuration-dependent |
| Other connectors (SharePoint, OneDrive, Dropbox, Box, email inbox) | Not supported |
| Download all my data | Available |

## Document intelligence

See [document intelligence](document-intelligence.md).

| Capability | Status |
|---|---|
| Conversations with your documents | Available |
| Answers with citations | Available |
| Choosing which documents a conversation uses | Available |
| Summaries of a document or page range | Available |
| Extraction templates and custom fields, CSV export | Available |
| Deadlines, reminders and calendar file | Available (reminder emails need email delivery) |
| Comparing documents | Available with limitations (extracted fields side by side) |
| Invoice extraction | Available with limitations (five header fields) |
| Named-entity extraction as a feature | Not supported |
| Answer ratings and answer-quality dashboard | Available |
| Voice questions and reading answers aloud | Not fully verified; configuration-dependent |
| Web search when documents lack the answer | Configuration-dependent |
| Memory (the assistant remembers what you confirm) | Not fully verified |
| Personalized answers (knowledge roles, "my profile") | Available with limitations (no screen yet) |
| Corrections and regression checks | Not fully verified |

## Document signing

See [document signing](document-signing.md).

| Capability | Status |
|---|---|
| Agreements from workspace PDFs | Available |
| Signing order: one after another, all at once, or in groups | Available |
| Signers and approvers | Available |
| External signers by emailed link | Available (email delivery not fully verified) |
| Workspace members signing inside the app | Available |
| Drawn and typed signatures | Available |
| Signed PDF and completion certificate | Available |
| Hash-chained audit trail and integrity check | Available |
| Cancel, resend, expiry | Available |
| Signer email codes, uploaded signature images, reminder schedule | Planned |
| Signing templates and AI suggestions | Planned |
| SMS or ID verification of signers | Not supported |
| Qualified, advanced or certificate-based (PKI) signatures | Not supported |
| Word documents for signing, bulk send | Not supported |

## Security, administration and integrations

See [security and administration](security-and-administration.md) and
[integrations](integrations.md).

| Capability | Status |
|---|---|
| Personal and organization workspaces | Available |
| Roles: owner, admin, member, viewer | Available |
| Custom roles | Not supported |
| Invitations | Available |
| Two-step verification (authenticator app, email codes, recovery codes) | Available |
| Passkeys as a second step | Available |
| Passwordless sign-in with a passkey | Planned |
| Require two-step verification for a whole organization | Available |
| "Continue with Google" | Not fully verified; configuration-dependent |
| Organization single sign-on with OpenID Connect | Not fully verified; configuration-dependent |
| SAML single sign-on | Not supported |
| SCIM user provisioning | Not fully verified |
| SCIM group provisioning | Not supported |
| Audit log | Available |
| Your own OpenAI key (BYOK) | Available |
| Your own key for Anthropic, Azure OpenAI, Google, Mistral or OpenAI-compatible services | Planned |
| Storage in your own MinIO | Available |
| Storage in your own Amazon S3, S3-compatible service or Azure Blob Storage | Not fully verified |
| A dedicated database, or your own PostgreSQL database | Not fully verified |
| Databases other than PostgreSQL; vector databases other than pgvector | Not supported |
| Slack app | Not fully verified |
| MCP server and API keys | Available |
| Card payments for paid plans | Not fully verified |

## Status words

| Status | Meaning |
|---|---|
| **Available** | Works and has been tested end to end. |
| **Available with limitations** | Works, but only part of what you may expect; the linked page says which part. |
| **Configuration-dependent** | Works only when DocuMind's operator or your admin turns it on or provides a service. |
| **Not fully verified** | Built, but not yet proven with the real external service or account. |
| **Planned** | Intended for a later release; not available today. |
| **Not supported** | Not built and not planned. |

Some features also depend on your plan. Plans, prices and limits come from DocuMind's plan
catalog; ask the assistant or see the pricing page.
