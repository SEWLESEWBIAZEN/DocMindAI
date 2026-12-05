# Product workflows

What an ordinary user does, and what the system does in response. Each workflow lists who
may do it, where it starts, what happens, what the user sees at the end and its limits.
Statuses come from the [capability matrix](product-capability-matrix.md).

Roles: **owner**, **admin**, **member**, **viewer** (`backend/src/documind/domain/identity/permissions.py`).
Every permission is checked on the server; the screens only hide what a role can't do.

---

## A. Getting started

### A1. Create an account — IMPLEMENTED_AND_VERIFIED
- **Start:** `/register`.
- **Who:** anyone (rate-limited per IP).
- **Steps:** enter name, email, password → open the verification email → sign in.
- **System:** `POST /auth/register` always answers 202 so it can't reveal existing accounts;
  `POST /auth/verify-email` activates the account. A personal workspace is created.
- **Result:** the user lands in `/app` with their workspace.
- **Limits:** needs working SMTP for the email (Mailpit in development). "Continue with Google"
  is available only if the operator configured it.

### A2. Join an organization — IMPLEMENTED_AND_VERIFIED
- **Start:** invitation email, or *Profile → Invitations*.
- **Who:** an admin invites (`members.invite`); the invitee accepts.
- **System:** `POST …/invitations` → `POST /me/invitations/{id}/accept` adds a membership with
  the chosen role.
- **Result:** the organization appears in the workspace switcher.
- **Limits:** if the organization requires 2FA, the new member must set it up first.
  With SCIM, the identity provider adds and removes people instead.

### A3. Sign in with company SSO — IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT
- **Start:** `/login`, enter work email.
- **System:** `/sso/discover` finds the organization by email domain → `/sso/start` → the
  company's OpenID Connect provider → `/sso/callback` checks the token, then signs the person
  in, creating the account on first use.
- **Limits:** OpenID Connect only (no SAML). An operator must approve the organization's email
  domains first. Tested only against a fake provider.

### A4. Turn on two-step verification — IMPLEMENTED_AND_VERIFIED
- **Start:** *Profile → Security*.
- **Options:** authenticator app, email codes, passkey (as the second step). Recovery codes are
  shown once.
- **Later:** sensitive actions (deleting documents, API keys, SSO set-up, BYOK keys, signing in
  the app) ask for a fresh 2FA check ("step-up").
- **Limits:** a passkey can't replace the password.

---

## B. Document management

### B1. Upload a document — IMPLEMENTED_AND_VERIFIED
- **Start:** *Upload* (`/w/{workspace}/upload`) or drag and drop.
- **Who:** member and above (`documents.write`); viewers can't upload.
- **Steps:** choose PDF, DOCX, TXT or Markdown files.
- **System:** checks the real file type and size (50 MB default), optionally scans for malware,
  stores the file, then a background worker extracts text (OCR for scanned pages), splits it
  into passages, embeds them and marks the document *ready*.
- **Result:** the document appears in the library as *processing*, then *ready*. A *failed*
  document shows the reason and a *Reprocess* action.
- **Limits:** other formats are refused. OCR is English by default and needs Tesseract on the
  worker. Charts are described only if the operator turned on figure descriptions.

### B2. Organize with collections — IMPLEMENTED_AND_VERIFIED
- **Start:** *Collections*.
- **Steps:** create a collection, add documents (a document may be in several).
- **Admins only:** restrict a collection to named members (*Access*). Documents in a
  restricted collection are then invisible to everyone else, in the library, search, answers,
  summaries and MCP (tested); Slack uses the same retrieval.
- **Limits:** no per-document sharing, no sharing links, no guests outside the workspace.

### B3. Read a document — IMPLEMENTED_AND_VERIFIED
- **Start:** click a document in the library.
- **System:** shows extracted text page by page; citations from answers open the exact passage;
  *Download* uses a short-lived signed link.

### B4. New version, rename, archive, restore, delete — IMPLEMENTED_AND_VERIFIED
- **New version:** reprocessed; answers use the latest version.
- **Archive:** members their own uploads, admins any; archived documents are read-only and
  hidden by default; *Restore* brings them back.
- **Delete permanently:** admins and owners, with a 2FA check; removes the file and its index.

### B5. Search — IMPLEMENTED_AND_VERIFIED
- **Library filter:** by title and words (English stemming).
- **Semantic search:** by meaning, across ready documents the user may see.

### B6. Import from Google Drive — IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT
- **Start:** *Connectors* (admins, with 2FA).
- **Steps:** connect a Google account → choose folders → *Sync*.
- **System:** copies supported files into the workspace and processes them.
- **Limits:** one-way import; changes in DocuMind don't go back to Drive. The operator must set
  up a Google OAuth client. Not yet tested with a real Google account.

---

## C. Document intelligence

### C1. Ask questions in a conversation — IMPLEMENTED_AND_VERIFIED
- **Start:** *Chat* (`/w/{workspace}/chat`).
- **Who:** member and viewer (`conversations.use`).
- **Steps:** type (or speak) a question; optionally choose which documents or collections to use.
- **System:** finds the most relevant passages by meaning and keywords, writes an answer only
  from them, with numbered citations; if they don't contain the answer, it says so.
  Answers stream; the user can stop or regenerate.
- **Result:** an answer with citations that open the source page. Copy, Listen, Regenerate,
  thumbs up/down.
- **Limits:** conversations are private to their creator (no sharing). Web search is used
  only if an admin allowed it. Refreshing or leaving the page doesn't stop an answer: it
  finishes in the background and the page picks it up again (`…/messages/{id}/events`).

### C2. Have the assistant remember something — IMPLEMENTED_NOT_FULLY_VERIFIED
- **Start:** in chat, say something worth keeping ("I prefer short answers", "our travel policy
  is…").
- **System:** after the answer, a card offers to remember it. Nothing is stored until the user
  clicks **Remember**. Workspace-wide knowledge goes to an approver first.
- **Later:** relevant memories are recalled by meaning and shape answers; *Memory* lists them,
  with *Forget*. Memories are never edited, only replaced or forgotten.
- **Limits:** an offer appears only when the message states something to remember; a plain
  question gets no card. There's no "Remember this answer" button. Detection quality on a
  real model hasn't been measured. Admins don't see members' personal memories.

### C3. Summarize a document — IMPLEMENTED_AND_VERIFIED
- **Start:** *Reading mode* in the viewer.
- **System:** summarizes the document or a page range, with citations; can be read aloud.

### C4. Extract fields into a table — IMPLEMENTED_AND_VERIFIED
- **Start:** *Extract*.
- **Steps:** pick documents → pick a template (*Obligations and deadlines*, *Contract key
  terms*, *Invoice details*) or define custom fields → run.
- **System:** a background job reads each document and fills the fields; every value links
  to its source.
- **Result:** a table, a side-by-side comparison when several documents are chosen, and a CSV
  export. Dates found can become **deadlines** (with reminder emails and a calendar file).
- **Limits:** invoices yield five header fields only; no line items or accounting export.
  Comparison is of extracted fields, not a text diff.

### C5. Talk and listen — IMPLEMENTED_NOT_FULLY_VERIFIED, CONFIGURATION_DEPENDENT
- **Push-to-talk** for questions; **Listen** reads answers aloud. Audio isn't stored.
- **Limits:** needs the operator's speech provider (OpenAI) and the admin's voice policy; not
  verified with a live speech model.

### C6. Ask from Slack or an AI tool — IMPLEMENTED_NOT_FULLY_VERIFIED (Slack), IMPLEMENTED_AND_VERIFIED (MCP)
- **Slack:** an admin adds the app; each person links their Slack account with a code;
  then `/documind <question>` or an @mention answers with citations. Answers in channels never use
  personal memories.
- **MCP:** an admin creates an API key with scopes; an MCP client can search, ask, list and read
  documents and collections, within that workspace and its restricted collections.

---

## D. Signing (DocuMind Sign, Pro plan and above)

### D1. Send a PDF for signature — IMPLEMENTED_AND_VERIFIED (local, email via Mailpit only)
- **Start:** *Signatures → New*.
- **Who:** a member with `agreements.create`, on a plan that includes signing.
- **Steps:**
  1. choose a PDF from the workspace (max 25 MB);
  2. add recipients (signers or approvers) and their order: one after another, all at once,
     or in groups;
  3. place fields (signature, initials, name, date, text, checkbox, company);
  4. set an expiry date (30 days by default) and send.
- **System:** takes a fixed snapshot of the PDF (encrypted PDFs refused, forms flattened,
  active content removed), emails each recipient when it is their turn, records every step in a
  hash-chained trail.
- **Result:** the agreement page shows each recipient's status; *Resend* and *Cancel* are
  available.

### D2. Sign as an external recipient — IMPLEMENTED_AND_VERIFIED (local)
- **Start:** the emailed link opens `/sign`.
- **Steps:** agree to sign electronically → fill fields → draw or type a signature →
  *Complete*, or *Decline*.
- **Limits:** the link is the only check of identity (no email code, SMS or ID check yet). No
  uploaded signature image yet.

### D3. Sign as a workspace member — IMPLEMENTED_AND_VERIFIED
- **Start:** *Sign now* on the agreement page; asks for a 2FA check.

### D4. Get the signed copy — IMPLEMENTED_AND_VERIFIED
- **System:** when the last person finishes, the server builds the flattened signed PDF and a
  completion certificate (evidence summary), records their fingerprints, and notifies
  recipients.
- **Result:** both files are downloadable from the agreement page and the portal;
  *Check integrity* re-verifies the files and the trail.
- **Limits:** not a PKI digital signature; no legal-validity claim.

---

## E. Administration

### E1. Manage members and roles — IMPLEMENTED_AND_VERIFIED
*Members*: invite, change role, remove; *Organization*: require 2FA for everyone, audit log.

### E2. Bring your own AI key — IMPLEMENTED_AND_VERIFIED (OpenAI only)
- **Start:** *AI providers* (`ai_providers.manage`, with 2FA).
- **System:** validates the key with the provider and stores it encrypted; usage then bills to
  that key. *Use my key only* stops DocuMind's key from ever being used.
- **Limits:** only OpenAI keys today; others are shown as planned. Changing the embedding
  model asks to re-index documents.

### E3. Choose where data lives — IMPLEMENTED_NOT_FULLY_VERIFIED, plan-dependent
- **Start:** *Infrastructure* (owners, with 2FA).
- **Steps:** create a draft (database: shared, dedicated or your own PostgreSQL; storage:
  DocuMind, Amazon S3, S3-compatible, MinIO, Azure Blob) → *Validate* → *Activate*. If the
  workspace already has data, an owner approves a planned migration, which copies, verifies
  and switches.
- **Limits:** PostgreSQL with pgvector only. AWS and Azure haven't been tested with real
  accounts.

### E4. Billing — IMPLEMENTED_NOT_FULLY_VERIFIED
Owners start Stripe Checkout, change plan, open the Stripe portal. Tested only against a
Stripe stand-in.

### E5. Usage and quotas — IMPLEMENTED_AND_VERIFIED
*Usage*: the plan, quotas and metered AI usage for the month.

### E6. Leave, export, delete — IMPLEMENTED_AND_VERIFIED
Leave a workspace; download all my data; delete my account; owners delete an organization
(with 2FA).

---

## Workflow inventory

| # | Workflow | Who | Status |
|---|---|---|---|
| A1 | Create account | anyone | IMPLEMENTED_AND_VERIFIED |
| A2 | Join organization | invitee | IMPLEMENTED_AND_VERIFIED |
| A3 | Sign in with SSO | org members | IMPLEMENTED_NOT_FULLY_VERIFIED |
| A4 | Two-step verification | any user | IMPLEMENTED_AND_VERIFIED |
| B1 | Upload | member+ | IMPLEMENTED_AND_VERIFIED |
| B2 | Collections, restricted collections | member+ / admin | IMPLEMENTED_AND_VERIFIED |
| B3 | Read | viewer+ | IMPLEMENTED_AND_VERIFIED |
| B4 | Versions, archive, delete | member+ / admin | IMPLEMENTED_AND_VERIFIED |
| B5 | Search | viewer+ | IMPLEMENTED_AND_VERIFIED |
| B6 | Google Drive import | admin | IMPLEMENTED_NOT_FULLY_VERIFIED |
| C1 | Chat with documents | viewer+ | IMPLEMENTED_AND_VERIFIED |
| C2 | Memory | viewer+ (approve: approvers) | IMPLEMENTED_NOT_FULLY_VERIFIED |
| C3 | Summaries | viewer+ | IMPLEMENTED_AND_VERIFIED |
| C4 | Extraction, comparison, deadlines | member+ | IMPLEMENTED_AND_VERIFIED (comparison partial) |
| C5 | Voice | viewer+ | IMPLEMENTED_NOT_FULLY_VERIFIED |
| C6 | Slack, MCP | linked users / API keys | mixed |
| D1–D4 | Signing | creator; external and internal signers | IMPLEMENTED_AND_VERIFIED locally; email unverified |
| E1–E6 | Administration | admin / owner | see each |
