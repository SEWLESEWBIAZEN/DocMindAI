# ADR 0041: DocuMind Sign: sending PDFs for electronic signature

- Status: Accepted (M1: backend complete; frontend in M1.6)
- Date: 2026-12-03
- Builds on: ADR 0021 (data planes), ADR 0026 (2FA), ADR 0036 (restricted collections),
  ADR 0039 (account self-service)
- Design: `docs/documind-sign/01-architecture-discovery.md`, `02-technical-design.md`,
  `03-legal-and-compliance-considerations.md`. Decisions C1–C4 and R11 were approved on
  2026-11-28.

## Context

Customers keep contracts in DocuMind and want to send them for signature without another tool.
The feature has to fit the existing tenancy model, which has a control plane and per-workspace
data planes. Recipients are often outside the workspace, so they have no DocuMind account. The
evidence must hold up to inspection, and we must not make legal claims we can't support.

## Decision

### Scope (M1)

- PDF only. Fields: signature, initials, full name, date signed, text, checkbox and company.
- Sequential, parallel or grouped routing. Recipients are signers or approvers.
- Delivery by email link only. No SMS and no PAdES or certificate-based signatures.
- **C2:** Sign is available on Pro and above. Monthly agreements and recipients per agreement
  are entitlements with a hard server cap (`SIGNING_MAX_RECIPIENTS`, `SIGNING_MAX_FIELDS`).
- **Customer-processed infrastructure (MI-7):** Sign is unavailable there. DocuMind's workers
  build the signed PDF, so those workspaces get `sign_requires_documind_processing`.

### Data

- Agreements, recipients, fields, signatures, files, events and the notification outbox live in
  the workspace's **data plane**.
- Signing tokens live in the **control plane** (`signing_tokens`), so a token resolves to a
  workspace before any data plane is touched. Only SHA-256 hashes are stored.
- Every child row carries `(agreement_id, workspace_id)`, with a composite foreign key. A row
  can't point into another workspace's agreement.

### Evidence

- `agreement_events` is append-only, and a trigger rejects `UPDATE`. Each event stores the
  SHA-256 of the previous event, forming a hash chain.
- `POST …/verify` recomputes the chain and every stored file's SHA-256, and records that the
  check ran.
- The document being signed is a **snapshot** taken when the draft is created. Existing digital
  signatures are invalidated only with explicit confirmation. Its SHA-256 is recorded, and every
  later step works from the snapshot, never from the live document.
- The consent text is versioned, and its SHA-256 is recorded with each acceptance. The wording
  awaits counsel's review and makes no claim about legal effect.

### Recipients

- **Email links:** links carry the token in the URL fragment (`/sign#dms_…`), so it never
  reaches server logs or a `Referer`. `POST /sign/session` exchanges it for a short-lived
  session token in an HttpOnly, `SameSite=Strict` cookie scoped to `/api/v1/sign`. Exchange is
  rate-limited per client address and per token.
- **Errors:** every link failure is the same generic `invalid_or_expired_link`.
- **C3, signing in the app:** a recipient whose email is the verified email of a workspace
  member is linked to them when the agreement is sent. They can open a portal session from the
  app (`POST …/signing-session`). When the workspace requires 2FA, they need a recent 2FA check
  first. External recipients use the emailed link.
- **Every portal query** filters by workspace, agreement and recipient, all three taken from the
  token. A session can never read or change another recipient's fields.

### Who sees what (R11)

Owners and admins see every agreement in the workspace. Other members see the agreements they
created or are a recipient of; anything else is "not found". Only owners and admins may void
other people's agreements or retry a failed finalization. Public API keys can't reach agreements.

### State changes

- Every change happens in one transaction that holds the agreement's row lock. Allowed
  transitions are the tables in `domain/signing/states.py`.
- Sending, completing and declining are idempotent on retries: send and complete take an
  `Idempotency-Key`.

### Background work

- **Emails:** go through a transactional outbox. The link is minted when the email is sent, so
  a link is never stored in plain text.
- **Finalization** (stamping the signed PDF and rendering the certificate):
  - The work is claimed with `SKIP LOCKED` and a lease, then built outside any transaction and
    committed in one transaction.
  - A partial unique index allows one final PDF per agreement.
  - Failures retry with back-off; after `SIGNING_FINALIZE_MAX_ATTEMPTS` the agreement becomes
    `finalization_failed`.
  - An operator retries from the API (`POST …/finalize`) or the CLI
    (`documind-manage agreements finalize`).
- **Sweep:** a beat sweep re-sends due emails, recovers finalizations whose lease lapsed, and
  expires overdue agreements, checking each data plane separately.

### The signed document (C4)

- When an agreement completes, the signed PDF also becomes a workspace document.
- **Visibility:**
  - If the source document was in restricted collections, the signed copy goes into the same
    collections.
  - Otherwise it goes into a restricted `kind='agreement'` collection, whose members are the
    sender and the internal recipients.
- **Its own copy of the file.** The design first shared the agreement's final PDF. It was
  changed because deleting a document deletes its version files, which would silently remove
  the agreement's evidence. The signed document's version is `not_scanned`: DocuMind built the
  file, nobody uploaded it. It is processed and indexed like any other document.

### Deletion and export (C1)

- No signing data is retained after its workspace is deleted.
  - Keeping it would need a configured retention period and a recorded legal basis.
  - The setting exists, but any non-zero value refuses to start, because retention isn't built.
  - This follows C1: "define a configurable retention policy after legal review; do not
    silently retain deleted customer data".
- **What deleting a workspace removes:** an organization deletion, or the personal workspace
  removed with an account, deletes:
  - agreements, events and tokens, through cascades;
  - every agreement file: snapshots, signature images, signed PDFs and certificates.
- **Who is told:** anyone invited to sign an agreement that is still in progress is emailed
  directly that it was cancelled, because the outbox is deleted too.
- **Before deleting:** the deletion screen shows the count of completed agreements, so owners
  can download them first (M1.6).
- **Data export:** includes `agreements.json` per workspace, listing the agreements the person
  sent or was asked to sign or approve. Signed PDFs are downloaded from the app.

## Consequences

- Email delivery in production is **NOT VERIFIED**. Tests use a capturing sender and Mailpit,
  and real deliverability (SPF, DKIM, bounces) is outside M1.
- No compliance claims (ESIGN, UETA or eIDAS) are made in the product or docs. See
  `03-legal-and-compliance-considerations.md`.
- The backend image needs pikepdf, reportlab and Pillow. Images built before M1 must be rebuilt.
- Signed PDFs carry visible stamps and a separate certificate, not PAdES signatures. A PDF
  reader won't show a cryptographic signature panel.
