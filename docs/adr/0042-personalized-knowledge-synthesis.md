# ADR 0042: Personalized knowledge synthesis

- Status: Accepted
- Date: 2026-12-04
- Builds on: ADR 0021 (data planes), ADR 0036 (restricted collections), ADR 0038 (answer
  quality checks)
- Report: `docs/ai-evaluation/personalized-knowledge-synthesis.md` (root cause, measurements,
  before/after)

## Context

A user asked, in a workspace holding their CV and a career book, "I am <name>, and I want to be
successful in my career. What do you recommend me?". The answer quoted only the book and gave
advice that could fit anyone. Asked again, it described their finished degree as ongoing.

The pipeline had a single path for every question. It ran one hybrid search over the scope, packed
the best-ranked passages best-first into the token budget, and used a prompt (`rag-answer-v4`) that
allowed only facts from the passages. As a result:

1. **Ranking decides the sources.** Every book passage about "success" outranks a CV that says
   "Software Engineer, 2022–present". The CV never reached the model. Raising `top_k` or changing
   the embedding model doesn't change which passages are most similar to the question.
2. **Nothing knew what a document is for.** There was no difference between "a document about the
   asker", "a document of principles" and "someone else's CV".
3. **Nothing knew what the question needs.** "What should I do?" needs the asker's background *and*
   the principles; "what does the book say?" needs only the book.
4. **No sense of time.** "Currently pursuing a BSc (expected 2020)" was read in the present tense,
   and the user's own correction in the chat was not treated as a fact about them.
5. **Citations were checked for existence, not support.**

## Decision

### Knowledge roles (classification is not authorization)

`documents` gains `knowledge_role` (user_profile, reference_material, organization_knowledge,
business_document, legal_document, technical_document, policy_document, other),
`knowledge_role_source` (`auto` | `user`), `knowledge_role_confidence` and `profile_user_id`.
These come from migration 0027 and data-plane migration dp0008, which only add nullable columns.

- Processing classifies each document deterministically from its title and opening text
  (`domain/rag/knowledge.py`), with a confidence. Below 0.6 it is flagged for review and never used
  to decide whose profile a document is. A role set by a person is never overwritten.
  `documind-manage classify-documents` backfills existing documents.
- `PUT /documents/{id}/knowledge-role` (needs `documents.write`) sets a role, or `null` returns the
  document to automatic classification.
- `PUT /documents/{id}/profile` marks a document as **the caller's own** profile. It is allowed for
  documents they uploaded or may edit. If another member already marked it, the call returns 409.
  `DELETE` removes the mark; the caller may remove their own, and admins may remove anyone's. All
  three calls are audited.
- Roles and designations never change who can read a document. Every query keeps the workspace,
  restricted-collection and scope filters. There is no global profile index.

### Query plan (`domain/rag/intent.py`)

Deterministic, ordered rules map a question to an intent and its *knowledge needs*. For example,
personalized advice needs `user_profile` and `reference_material`, and a profile question needs
`user_profile`. A follow-up inherits the previous turn's plan. Unclear questions stay
`document_content_qa`, which keeps the previous single-search behaviour exactly. Inventory,
comparison and content routing are unchanged.

### Whose profile (`application/rag/knowledge_sources.py`)

The profile is resolved in this order:

1. **designated**: the asker's own marked documents.
2. **probable**: exactly one confident, unmarked profile-like document that either names the person
   the asker says they are, or, in a *personal* workspace, is the only one they uploaded. The answer
   says it is assuming this.
3. **ambiguous**: several candidates; none is used.
4. **missing**.

Every other profile-like document is excluded from the supporting material, so a colleague's CV is
never treated as the asker's history. Shared channels (`public_only`) never use profiles.

### Source-aware retrieval and assembly

For personal plans, retrieval runs separate lanes over the same filtered scope:

- **Profile lane**: the asker's profile documents only, via `SearchScope.only(ids)`. It takes the
  ranked hits plus the documents' opening chunks, up to `RETRIEVAL_PROFILE_TOP_K`.
- **Support lane**: everything else except excluded profiles, up to `RETRIEVAL_REFERENCE_TOP_K`.
  Its results are split into reference material and other documents.

`assemble_context` (`domain/rag/assembly.py`) gives each section its own share of the token budget
(`RAG_PROFILE_CONTEXT_SHARE`, `RAG_REFERENCE_CONTEXT_SHARE`); unused budget flows on. Sources are
numbered once across sections, so citation handling is unchanged. The context adds:

- `<today>`;
- `<profile_facts>`: education and current role, each with a status (`document_stated`,
  `user_confirmed`, `inferred`, `conflicting`, `unknown`) and its source. An expected graduation
  date in the past is an *inference*, never a fact;
- `<conversation_context>`: the asker's own first-person statements, read from user turns only;
- `<context_notes>`: missing knowledge and conflicts. A user's statement in the chat is newer than
  the document and resolves a conflict for their current situation.

All document text is neutralized, as before.

### Prompt `rag-answer-v5`

Rules 1–11 from v4 are kept. The new rules cover:

- source roles;
- the four-step synthesis: user facts, then principles, then how they apply, then concrete
  recommendations;
- recommendations stated as recommendations, citing the facts and principles they rest on;
- document statements as snapshots, and inferences labelled as inferences;
- the user's statements, and conflicts;
- missing or ambiguous profiles: no invented details, and one focused question;
- no internal labels in replies.

When no document at all is available for a personal question, the fixed answer
`PROFILE_MISSING_ANSWER` asks for the user's background.

### Citation support (`domain/rag/citations.py`)

`verify_support` runs before citations are resolved. It removes a citation marker only when the
cited passage shares no content word and no number with the claim. The sentence stays, now uncited.
A marker is never replaced by another source. Text that isn't English-like is not judged. This is
deterministic and does not use an LLM judge.

### Observability

Each answer writes one `documind.rag.trace` log line with:

- intent and needs;
- profile status and document ids;
- per source: document and chunk ids, score and section;
- fact statuses and conflict fields;
- prompt version and model;
- citation numbers, invalid and unsupported counts;
- tokens and latency.

It contains no document text and no prompts. `RAG_TRACE_DEBUG` adds short excerpts for synthetic
data and is refused in production.

## Alternatives considered

- **Larger `top_k` or a different embedding model.** This doesn't change relative ranking, so the
  book still wins, and the extra passages cost more tokens. Rejected.
- **An LLM classifier or router for every question.** This adds latency, cost and non-determinism to
  every answer and needs a key at classification time (BYOK). The deterministic rules cover the
  clear cases; an LLM step can be added later behind the same `QueryPlan`.
- **Treating every CV in the workspace as the user's.** This is wrong in any shared workspace and
  leaks a colleague's data into someone else's advice. Rejected.
- **A per-user profile store outside documents.** That is a new global index of personal data.
  Rejected: profiles stay documents, under the same access rules.

## Consequences

- Personal questions put the asker's own profile and the reference material in front of the model.
  This was measured on the synthetic benchmark; see the report.
- Profile resolution needs a designation, or a name or personal-workspace match. In shared
  workspaces without designations, the answer asks instead of guessing. The UI does not yet expose
  designation; this is API-only in this change.
- The fact extractor is pattern-based (English CV conventions: degree lines, "Role, Company (…
  present)", "is a … at …"). Other formats yield no facts. The passages are still provided, and the
  prompt rules still apply.
- The support check is lexical and lenient by design: it catches clearly unrelated citations, not
  subtle misreadings.
- Dedicated and external data planes are classified at their next processing; the backfill command
  covers the shared database.
