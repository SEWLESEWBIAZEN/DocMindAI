# ADR 0042: Conversational memory and feedback

- Status: Accepted
- Date: 2026-12-04
- Builds on: ADR 0016 (private conversations), ADR 0021 (data planes), ADR 0038 (answer feedback)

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

- `MemoryRetriever` picks at most `memory_context_max_items` items (default 8), within
  `memory_context_max_tokens` (default 600):
  - preference-like personal memories always apply;
  - everything else needs word overlap with the question;
  - workspace knowledge is weighted by its authority.
- They are rendered as data blocks before the sources:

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
- Precedence, stated in `MEMORY_RULES` (rules 12–15, appended to the system prompt only
  when there is something to recall):
  1. The latest message wins over anything remembered.
  2. Documents win when the question is about what a document says.
  3. Workspace knowledge is cited by its provenance ("your workspace's approved policy"),
     never as a `[n]` source.
  4. Personal memory shapes how to answer, not what is true.
- Workspace knowledge alone counts as something to answer from. Personal memory alone
  does not.
- The prompt version becomes `rag-answer-v4+memory-v1` only when memories were used, so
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
  - Migrations: `0027` (shared database) and `dp0008` (dedicated data planes).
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
  and seeded by migration `0027`.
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

## Consequences

- Detection is rule-based and conservative: it misses lasting statements phrased in
  unusual ways, and it understands English only. Missing one is cheap (the person can say
  it again more plainly); offering a secret or a passing state would not be.
- Recall uses word overlap, not embeddings, so a question phrased very differently from
  a stored fact may not recall it. Embedding recall can replace it behind
  `MemoryRetriever` without changing the API.
- Memories can't be corrected by hand. A wrong memory is forgotten, and the person states
  the right thing again.
- The evaluation framework has a `learning` category with 15 executable scenarios.
  Privacy and safety checks count as critical security failures, so no aggregate score
  hides them.
