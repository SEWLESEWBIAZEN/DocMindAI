# Integrations

Which outside services DocuMind works with, and how far each has been proven. "Not fully
verified" means the integration is built and tested against a simulated service, or against
the real service only with deliberately invalid credentials, but not yet with a real account.

## AI providers

### OpenAI

Status: Available

DocuMind's answers, search, summaries, extraction and figure descriptions run on OpenAI by
default. Chat, streaming answers, search embeddings, image descriptions and checking a
customer's own key have been verified against the real OpenAI service, including a full
question-and-answer run.

### OpenAI speech (voice)

Status: Not fully verified; configuration-dependent

Speech-to-text and read-aloud use OpenAI's speech service. They have not yet been verified
against the live service.

### Anthropic

Status: Not fully verified

DocuMind's operator can run DocuMind's own answers on Anthropic models. This has been tested
only against a simulated service, not with a real Anthropic account. Customers can't yet add
their own Anthropic key (planned).

### Your own AI key (BYOK)

Status: Available (OpenAI only)

An admin can add the workspace's own **OpenAI** key in **AI providers**, after confirming their
second step. DocuMind checks the key with OpenAI, stores it encrypted and never shows it again;
the workspace's AI use is then charged to that key. **Use my key only** stops DocuMind's own key
from ever being used for the workspace. If the workspace's embedding model changes, DocuMind
offers to re-index documents.

Your own key for **Anthropic, Azure OpenAI, Google, Mistral or an OpenAI-compatible service** is
planned, not available.

### Private AI gateway

Status: Not fully verified; configuration-dependent

For self-hosted installations, DocuMind's operator can point DocuMind at an OpenAI-compatible
gateway inside their network. No such gateway has been tested.

## Where data is stored

Organization owners choose this in **Infrastructure**, after confirming their second step.
Which options you can use depends on your plan.

### Storage for files

| Option | Status |
|---|---|
| DocuMind-managed storage (default) | Available |
| Your own MinIO | Available |
| Your own S3-compatible service (such as Cloudflare R2, Wasabi or Ceph) | Not fully verified |
| Your own Amazon S3 bucket | Not fully verified |
| Your own Azure Blob Storage (account key) | Not fully verified (tested with Microsoft's emulator only) |
| Azure with Entra ID or managed identity; Google Cloud Storage | Not supported |

### Database

| Option | Status |
|---|---|
| DocuMind's shared PostgreSQL database (default) | Available |
| A dedicated PostgreSQL database for your organization | Not fully verified (tested on a local database, not a managed cloud database) |
| Your own PostgreSQL database | Not fully verified |
| MySQL, SQL Server, Oracle, MongoDB or other databases | Not supported |

DocuMind needs PostgreSQL with the pgvector extension, which it uses for search by meaning.
Other vector databases (Pinecone, Qdrant, Weaviate, Milvus, Chroma, Elasticsearch, OpenSearch)
are not supported.

Accounts, organizations and billing always stay in DocuMind's own database; documents,
conversations, memories and agreements go where you choose.

### Moving existing data

Status: Available

If a workspace already has data, changing where it is stored is a planned move: an owner
approves it after confirming their second step, DocuMind copies and checks the data, then
switches. The workspace is unavailable while the move runs.

### Processing on your own servers

Status: Not fully verified

Organizations can run DocuMind's processing worker on their own infrastructure. It has been
tested, but not yet on a customer's own network.

## Sign-in providers

| Provider | Status |
|---|---|
| "Continue with Google" | Not fully verified; configuration-dependent |
| Single sign-on with OpenID Connect (for example Google Workspace, Okta or Microsoft Entra ID) | Not fully verified; configuration-dependent |
| SAML single sign-on | Not supported |
| SCIM user provisioning | Not fully verified |
| SCIM group provisioning | Not supported |

Google Workspace can be your single sign-on provider, but it doesn't offer SCIM provisioning for
apps like DocuMind; automatic provisioning needs a provider such as Okta or Microsoft Entra ID.
See [security and administration](security-and-administration.md).

## Content and collaboration

| Integration | Status |
|---|---|
| Google Drive (import chosen folders) | Not fully verified; configuration-dependent |
| Slack app (`/documind` command and mentions) | Not fully verified |
| MCP server for AI tools | Available |
| Workspace API keys (with chosen permissions, expiry and revocation) | Available |
| Web search through DuckDuckGo when documents lack the answer | Configuration-dependent (admin setting); not fully verified |
| Microsoft 365, SharePoint, Teams, Dropbox, Box, Zapier, outgoing webhooks | Not supported |

## Email

Status: Not fully verified; configuration-dependent

DocuMind sends email through a standard mail server (SMTP) chosen by its operator: account
verification, password resets, invitations, sign-in codes, deadline reminders and signing
invitations. So far it has been tested only with a test mail server. Email services' own
programming interfaces (such as SendGrid, Amazon SES or Postmark) aren't used directly, though
their SMTP relays can be.

## Payments

Status: Not fully verified

Paid plans use Stripe for checkout, plan changes and the customer portal. This has been tested
only against a simulated Stripe service so far. Plans and prices themselves come from DocuMind's
plan catalog.

## Summary

- **Proven with real services:** OpenAI (answers, search, image descriptions, your own OpenAI
  key), PostgreSQL with pgvector, MinIO/S3-style storage managed by DocuMind, the MCP server.
- **Built but not yet proven with real accounts:** Amazon S3, Azure Blob Storage, Google
  sign-in, Google Drive, single sign-on, SCIM, Slack, Stripe, email delivery, OpenAI speech,
  Anthropic, web search, processing on your own servers.
