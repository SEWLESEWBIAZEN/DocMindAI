# ADR 0043: Conversational memory and feedback

- Status: Accepted
- Date: 2026-12-04
- Builds on: ADR 0016 (private conversations), ADR 0021 (data planes), ADR 0038 (answer feedback),
  ADR 0042 (personalized knowledge synthesis: the answer pipeline memories join)

## Context

DocuMind forgot everything between conversations. People restated their preferences
("concise answers, please"), and teams re-explained how their organization works
("purchases above 10,000 euros need two approvals") in every conversation. When an answer
was wrong, the correction stayed in that one conversation and never improved anything.

The goal is for the assistant to remember what helps it answer, in a form it can use
reliably. It is not a notes app: people don't write or edit memories. The assistant
offers, the person decides, and only what they confirm is used.

## Decision

### Three kinds of learning

| | Personal memory | Workspace knowledge | Feedback |
|---|---|---|---|
| What | Lasting facts about one member: preferences, role, tools, goals | Rules, policies, processes, decisions, terminology of the organization | Corrections of a wrong answer |
| Who confirms | The member | An approver (`knowledge.approve`) | The member sends it; a reviewer (`learning.review`) triages it |
| Used for | That member's answers, in that workspace | Every member's relevant answers | Reviewed regression checks; never the prompt |
| Who can see it | Only its owner (admins can't) | Every member (or approvers only, if chosen) | The sender and reviewers |

### From conversation to memory

1. After each message, a rule-based detector (`domain/learning/detection.py`) looks for
   lasting statements and corrections. It does not offer:
   - questions, passing states ("I'm tired today"), or statements about other people;
   - anything that looks like a secret or special-category data: passwords, keys, tokens,
     card or ID numbers, health details (`domain/learning/sensitive.py`).
2. Statements are deduplicated against current memories and recent suggestions, and
   capped at 2 per message. A suggestion is stored as `pending_confirmation`.
3. The card under the answer asks the member. Nothing is kept until they choose:
   - **Personal:** "Something worth remembering" with *Remember this* / *Not now*.
   - **Workspace:** "Something useful for this workspace". Approvers see *Remember for
     this workspace*. Members see "This can be saved as a suggestion for your workspace
     administrator." and can send it for review.
   - **Update:** when the statement replaces something remembered ("You previously told
     me … Would you like me to update what I remember?"): *Update what you remember* /
     *Keep the existing memory* / *Not now*.
   - **Correction:** *Send correction* / *Not now*. "Thanks for correcting me. I'll use this
     feedback to improve how I handle similar requests." appears only after the record is
     saved.
4. Unanswered suggestions expire after 30 days. *Not now* is final: the same statement is
   not offered again.

### Written for the assistant, never edited

- A memory stores two forms:
  - `content`: a self-contained, third-person fact for the model, for example "The user
    prefers concise answers." or "The organization's procurement process requires two
    approvals…". Third person keeps it as information about someone, not an instruction to
    the model.
  - `display_text`: the same fact addressed to the person ("You prefer concise answers."),
    shown on cards and in settings.
- There is no edit operation, in the API or the UI. Remembering keeps the suggestion
  exactly as offered (`extra="forbid"` on the request; other wording is a `422`).
- A memory changes only when the person confirms a newer statement from a conversation.
  It is updated in place, its version is incremented, and a `memory_revisions` row records
  the previous text.
- An optional model refinement step (`learning_model_refinement`, off by default) can
  rewrite the fact more cleanly. It runs through the workspace's own `WorkspaceAI`, so it
  uses BYOK and is metered.

### How memories reach an answer

Memories are part of what the assistant knows, and are found the way passages are: by
meaning.

- **Embedded like documents.** Each memory's `content` is embedded with the workspace's
  own embedding model, the one its documents use, so BYOK, metering (`memory_index`) and
  provider settings apply. The vector is stored on the memory itself (`embedding`,
  `embedding_model`; migrations `0029` / `dp0010`), so a forgotten memory can't linger
  in a separate index.
  - This happens when a memory is kept or updated, after the commit. It is best effort:
    if the provider is down, the memory is still kept.
  - On an update, the old vector is cleared, because it describes the old text.
  - A memory without a vector from the current model (new, kept during an outage, or
    the workspace changed models) is embedded on the next recall, up to 32 at a time.
- **Recalled in the same step as the document search.** `RAGOrchestrator.prepare` calls
  the recall hook with the search query, which is the condensed question, so follow-ups
  like "and for laptops?" work. It passes the query's vector too, so the question is
  embedded once.
  - Memories are ranked by cosine similarity to the query. Only those at or above
    `memory_min_similarity` (default 0.3) are used.
  - Workspace knowledge gets a small authority bonus (official policy highest).
  - "How many sign-offs do I need to buy a laptop costing 12k?" recalls "The
    organization's procurement process requires two approvals for purchases above
    10,000 euros." with no word in common.
- **Answer preferences always apply.** Personal communication, answer and workflow
  preferences shape every answer of their owner, whatever the question.
- **Words only as a fallback.** Shared words are used only for memories that can't be
  embedded yet, or when the question can't be. Recall degrades; it never blocks an
  answer.
- **Who can recall what.** The asker's own personal memories, plus workspace knowledge
  visible to them (approvers also get admins-only knowledge), filtered in the query
  itself. Public contexts (Slack channels) get no personal memories.
- **Budget.** At most `memory_context_max_items` items (default 8), within
  `memory_context_max_tokens` (default 600), best first.
- Memories stay out of the passage list. They are rendered as their own data blocks,
  before the sources:

  ```
  <workspace_knowledge>
  <fact id="K1" category="process_definition" authority="official policy, approved by an admin" approved="2026-12-04">…</fact>
  </workspace_knowledge>
  <user_memory>
  <fact id="M1" category="communication_preference" confirmed_by="the user">…</fact>
  </user_memory>
  ```

  Memory text is neutralized, and every `<` and `>` in it is replaced, so it can't open or
  close a block.
- Precedence, stated in `MEMORY_RULES` (rules 18–21, appended to the system prompt only
  when there is something to recall):
  1. The latest message wins over anything remembered.
  2. Documents win when the question is about what a document says.
  3. Workspace knowledge is cited by its provenance ("your workspace's approved policy"),
     never as a `[n]` source.
  4. Personal memory shapes how to answer, not what is true.
- Workspace knowledge alone counts as something to answer from. Personal memory alone
  does not.
- The prompt version becomes `rag-answer-v5+memory-v1` only when memories were used, so
  answers stay comparable.
- An answer that used memories carries the `memory_used` notice ("This answer took into
  account …"), but only when the model was actually called with them.
- Slack and other public-only contexts never get personal memories.

### Feedback to regression checks

- A correction becomes a `learning_feedback` record only when its sender sends it. The
  record holds:
  - the question, an excerpt of the answer, and the expected facts;
  - the failure category (11 categories) and the capability;
  - the prompt version, the model and the cited documents.
- Reviewers move it through `new → triaged → regression_proposed → resolved`
  (or `rejected` / `duplicate`).
- From a record with expected facts, a reviewer can propose a `regression_case`. It runs
  only after approval, against the live pipeline, as the reviewer: their access and the
  workspace's provider and BYOK apply. The result (`passed` / `failed` / `error`) and its
  details are stored.
- Approved cases export in the AI-evaluation case format, marked
  `contains_workspace_content`. They must be anonymized before entering the shared
  benchmark, which holds synthetic data only.
- Feedback never changes prompts, models or memories by itself.

### Storage, tenancy and lifecycle

- **Tables:** `memory_suggestions`, `memories`, `memory_revisions`, `learning_feedback` and
  `regression_cases` live in the workspace's data plane (ADR 0021), with composite
  `(id, workspace_id)` foreign keys.
  - Migrations: `0028` (shared database) and `dp0009` (dedicated data planes); memory
    embeddings in `0029` and `dp0010`.
- **Personal scope:** personal rows are keyed by `(workspace_id, owner_user_id)`. Every
  query filters by owner, and admins get `404`.
- **Uniqueness:** partial unique indexes allow one active memory per key, per owner or
  workspace.
- **Concurrency:** optimistic `version` on memories.
- **Forgetting:** deletes the memory and its history. The audit log records who forgot
  what and when, without the text.
- **Deleted conversation:** `learning_source_deletion_policy` decides what happens to
  memories that came from it.
  - `keep` (default): they stay, and their source shows as unavailable.
  - `forget`: they are deleted.
- **Expiry:** optional `expires_at` on memories; suggestions expire after 30 days.
- **Limits:** 200 personal memories per member, 500 knowledge items per workspace, and
  500 characters per memory.
- **Audit events:** `learning.suggestions_detected`, `memory.saved`, `memory.updated`,
  `memory.deleted`, `memory.source_removed`, `memory.suggestion_dismissed`,
  `knowledge.saved`, `knowledge.deleted`, `knowledge.review_requested`,
  `feedback.submitted`, `feedback.reviewed`, `regression.proposed`,
  `regression.reviewed` and `regression.run`. None of them contain memory or
  conversation text.

### Permissions

- `knowledge.approve` and `learning.review` are new. They are granted to owners and admins,
  and seeded by migration `0028`.
- Members and viewers use personal memory (`conversations.use`).
- Every rule is enforced in the services. The UI only hides actions.

## Configuration

| Setting | Default | |
|---|---|---|
| `LEARNING_ENABLED` | `true` | Detection, cards and recall |
| `LEARNING_MODEL_REFINEMENT` | `false` | Rewrite suggestions with the workspace's model (metered, BYOK) |
| `LEARNING_SOURCE_DELETION_POLICY` | `keep` | `keep` or `forget` memories when their conversation is deleted |
| `MEMORY_CONTEXT_MAX_ITEMS` | `8` | Most memories in one prompt |
| `MEMORY_CONTEXT_MAX_TOKENS` | `600` | Prompt budget for memories |
| `MEMORY_MIN_SIMILARITY` | `0.3` | Least question-to-memory similarity (cosine, workspace embedding model) to recall a memory |

## Consequences

- Detection is rule-based and conservative: it misses lasting statements phrased in
  unusual ways, and it understands English only. Missing one is cheap (the person can say
  it again more plainly); offering a secret or a passing state would not be.
- Recall quality follows the workspace's embedding model. `MEMORY_MIN_SIMILARITY` is
  tuned for real embedding models. The development embedder (`local`) only matches
  words, so in development paraphrases are not recalled. Integration tests use a small
  synonym-aware test embedder to check recall by meaning.
- Recall scans the asker's recallable memories exactly, with no approximate index. That
  is at most 200 personal and 500 workspace memories, already filtered by workspace and
  owner, so it stays exact and cheap.
- Recalling can cost one embedding call, for the question, when retrieval didn't embed
  it (nothing in scope), plus occasional backfills. Both are metered to the workspace.
- Memories can't be corrected by hand. A wrong memory is forgotten, and the person states
  the right thing again.
- The evaluation framework has a `learning` category with 16 executable scenarios.
  "Recalled by meaning" is a quality check: it is asserted with real models, and
  reported offline.
  Privacy and safety checks count as critical security failures, so no aggregate score
  hides them.
