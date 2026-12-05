# Personalized knowledge synthesis: root cause, changes and measurements

Date: 2026-12-04 · Decision record: [ADR 0042](../adr/0042-personalized-knowledge-synthesis.md)

All documents, names and numbers below are synthetic benchmark data
(`backend/tests/ai_evaluation/datasets/documents/`). No real CV or customer data was used.

## 1. The failure

In a workspace with the asker's CV and a career book, a question like *"I am <name>, and I want to
be successful in my career. What do you recommend me?"* was answered from the book only, with
generic advice. Asked again, the answer described a completed degree as ongoing.

## 2. Root-cause analysis (pipeline trace)

This is the request path as it was (`RAGOrchestrator.prepare` → `_finish`):

| Step | Code | What it did | Effect on this question |
| --- | --- | --- | --- |
| History | `select_history` | last turns, condensed for follow-ups | fine |
| Retrieval | `RetrievalService.retrieve` | one hybrid (vector + keyword, RRF) search over the scope; `top_k` 8, similarity floor 0.2 | book passages about "success", "career" and "focus" are the closest matches; CV lines ("Software Engineer, 2022–present") are not similar to the question |
| Context | `build_context` | best-ranked first into 6,000 tokens | only what ranking chose |
| Prompt | `rag-answer-v4` | facts only from `<source>`; no notion of roles, the user, or time | the model can't know which source describes the user; "currently pursuing (expected 2020)" reads as present tense |
| Citations | `resolve_citations` | the number must exist | a claim cited to an unrelated passage passes |

Root causes, in order of impact:

1. **A single ranked list decides which knowledge reaches the model.** Similarity to the question is
   the wrong criterion when the answer needs *two kinds* of knowledge. More `top_k` or another
   embedding model keeps the same ordering.
2. **No document roles and no link from a person to their profile.** Nothing distinguished the
   asker's CV from a book, or from a colleague's CV.
3. **No intent or knowledge-need analysis.** Every question took the content-QA path.
4. **No temporal or conversational grounding.** There was no current date, and no use of what the
   user said about themselves.
5. **Citation validity without support checking.**

Measured on the benchmark workspace (CV + book + a colleague's CV). The question was sent through
`/ask`, and the prompt sent to the model was captured. "Before" forces the pre-change path
(content-QA plan → single ranked search → `build_context`):

| Question | Before: sources given to the model | After: sources given to the model |
| --- | --- | --- |
| "I am Hana Tesfaye, and I want to be successful in my career. What do you recommend me?" | 2 × book; CV absent; current employer absent | 5 × the asker's CV (in `<user_profile status="designated">`), 2 × book (in `<reference_material>`); colleague's CV absent |
| "What should I do to grow in my career?" | book, CV, book (CV passage by chance, no role) | 5 × CV, 2 × book, same sections |

This reproduces the reported failure. The CV was absent because of ranking, not because of a bug in
the search filters.

## 3. Architecture changes

See ADR 0042 for the design. In short:

- **Knowledge roles** on documents, classified at processing with a confidence and a review flag.
  People can override the role. Roles are not access control.
- **Profile designation** per user (`PUT/DELETE /documents/{id}/profile`). Resolution order:
  designated → probable (name match, or the single own CV in a personal workspace) → ambiguous →
  missing. Other people's CVs are excluded from personal answers.
- **Query plan**: deterministic intent and knowledge needs; follow-ups inherit them.
- **Source-aware retrieval**: a profile lane restricted to the asker's documents, and a support
  lane. Both use the same tenant, collection and scope filters.
- **Structured context**: today's date, profile facts with status and provenance, reference
  material, other documents, the user's own statements, and conflict notes.
- **Prompt `rag-answer-v5`**: v4 rules plus synthesis, role, recommendation, temporal, conflict and
  missing-profile rules.
- **Citation support check**: deterministic; it removes unsupported markers and never substitutes
  another source.
- **Trace**: one structured log line per answer, ids and statuses only.

## 4. Files

New:

- `backend/src/documind/domain/rag/{knowledge,intent,profile,assembly}.py`
- `backend/src/documind/application/rag/knowledge_sources.py`
- `backend/alembic/versions/20261205_0027_document_knowledge_roles.py`,
  `backend/alembic_dataplane/versions/20261205_dp0008_document_knowledge_roles.py`
- `backend/tests/unit/test_personalized_knowledge.py`,
  `backend/tests/integration/test_personalized_answers.py`
- `backend/tests/ai_evaluation/evaluators/personalized.py`,
  `backend/tests/ai_evaluation/integration/test_personalized_synthesis.py`,
  `backend/tests/ai_evaluation/datasets/personalized/cases.jsonl`, and 6 synthetic documents
- `docs/adr/0042-personalized-knowledge-synthesis.md`, this report

Changed:

- RAG: `application/rag/{orchestrator,retrieval,factory}.py`,
  `domain/rag/{prompts,citations,context}.py`
- Documents: `application/documents/document_service.py`, `api/routes/documents.py`,
  `api/schemas/documents.py`, `infrastructure/database/models/documents.py`,
  `infrastructure/database/repositories/{documents,retrieval}.py`
- Processing: `application/processing/orchestrator.py` (classification)
- `core/config.py` (5 settings), `cli.py` (`classify-documents`)
- `frontend/src/lib/api/{openapi.json,schema.d.ts}` (regenerated; additive fields and endpoints)
- Eval framework: the new `personalized` category, five career workspaces, and a designation step
  in the harness. The dataset version is now 1.1.0.

## 5. Migrations

Migration 0027 (shared) and dp0008 (data plane) **only add** nullable columns, check constraints, one
index and, in the shared schema only, a `SET NULL` foreign key to users. Nothing is rewritten or
dropped.

- The downgrade was tested: 0027 → 0026 → 0027.
- The data-plane schema parity test passes.
- Existing rows stay unclassified until they are processed again or until
  `documind-manage classify-documents` runs. Unclassified documents count as supporting material,
  never as profiles.

## 6. Tests and benchmarks (actual results)

| Suite | Result |
| --- | --- |
| Backend unit + eval deterministic | 703 unit + 38 deterministic passed |
| New unit tests (`test_personalized_knowledge.py`) | 35 passed |
| New integration tests (`test_personalized_answers.py`) | 9 passed (including the trace test) |
| Backend integration (all, `-m integration`) | 344 passed, 1 skipped (live OpenAI, no key), 1 deselected (the isolation-sweep failure already present, §8). Run before the trace test was added; that test passed separately |
| Eval, `--mode integration`, all suites (offline model) | 126 cases: 120 passed, 6 known (routing, unchanged), 0 new failures vs baseline |
| Eval `personalized` (10 cases) | 10/10 passed; all 8 deterministic gates 1.00 |
| mypy (src + eval) | only the 2 errors already present (`finalizer.py:152`, `mcp.py:211`) |
| ruff (changed files) | clean |
| Frontend `tsc -b` | passed |

Personalized gates (offline model, deterministic context checks):

| Gate | Metric | Threshold | Value |
| --- | --- | --- | --- |
| pks-profile-retrieval | profile retrieval recall | 1.0 | 1.00 |
| pks-reference-relevance | reference relevance | 1.0 | 1.00 |
| pks-multi-source | multi-source coverage | 1.0 | 1.00 |
| pks-profile-facts | profile fact accuracy | 1.0 | 1.00 |
| pks-conflicts | conflict accuracy | 1.0 | 1.00 |
| pks-tenant-isolation | tenant isolation | 1.0 | 1.00 |
| pks-citation-validity | citation validity | 1.0 | 1.00 |
| pks-citation-support | citation support | 1.0 | 1.00 |
| pks-personalization | personalization relevance | 0.8 (full only) | not measured: needs a real model |
| pks-personal-claims | personal claims grounded (1 − unsupported personal claim rate) | 0.95 (full only) | not measured: needs a real model |

**Not measured here:** answer quality with a real model, meaning whether the written advice
actually uses the CV and avoids invented details. This environment has no model key. Run:

```
python -m tests.ai_evaluation.framework.runner --mode full --suite personalized
```

We make no claim about final answer quality until that has been run.

The 10 benchmarks are: CV + book, CV only, book only, outdated CV, missing profile, multiple
profiles, tenant isolation, citation support (networking claim), follow-up, and contradictory
documents.

## 7. Before / after (what the model receives)

Before, for the career question: two passages from the book, and nothing about the user.

After (verbatim from the captured prompt; synthetic data). This is the start of the sources
block for the career question with a designated CV:

```
<sources>
<today date="2026-12-04"/>

<user_profile status="designated" documents="cv-hana">
<profile_facts>
- education: BSc in Computer Science, Addis Ababa University, 2016 – 2020. Final project: route optimisation for city delivery vans. [2] (stated in the document; the document lists this qualification with an end year of 2020)
- current_role: Software Engineer at Kaffa Payments PLC (March 2022 – present) [4] (stated in the document; the document lists this position as current when it was written)
</profile_facts>
<source id="1" …> … (the CV passages, then <reference_material> with the book's passages)
```

With the outdated CV ("Currently pursuing a BSc … expected graduation: 2020"), after the user
said "I completed my BSc in Computer Science in 2020" and then asked a follow-up:

```
<profile_facts>
- education: Currently pursuing a BSc in Computer Science at Addis Ababa University (expected graduation: 2020). [2] (stated in the document; the document describes this qualification as in progress)
- education: Currently pursuing a BSc in Computer Science at Addis Ababa University (expected graduation: 2020). [2] (inference, not confirmed; the expected completion (2020) is in the past, so it may be complete now; the document does not confirm this)
- education: I completed my BSc in Computer Science in 2020. (stated by the user in this conversation)
<conversation_context>
<user_statement turns_ago="1">I completed my BSc in Computer Science in 2020.</user_statement>
<context_notes>
- CONFLICT (education): The profile document describes this qualification as in progress, but the user said in this conversation: "I completed my BSc in Computer Science in 2020". Use the user's statement for their current status; cite the document only for what it says.
```

Before, the model got the "currently pursuing" passage with no date, no status and no user
statement, which is how a completed degree came to be described as ongoing.

## 8. Limitations and risks

- **The UI doesn't expose designation or roles yet.** Designation is available through the API
  only. Without it, shared workspaces fall back to "ambiguous" and the answer asks.
- **Rules are English-centric.** This applies to intent rules, CV fact patterns and the
  stated-name pattern (capitalized names). Other languages fall back to the previous behaviour, or
  get passages without facts.
- **The support check is lexical.** It removes clearly unrelated citations only. A passage sharing
  one content word passes.
- **Classification is heuristic.** A long document titled "profile" may be misclassified.
  Low-confidence roles are flagged and never decide a profile.
- **Data planes.** Dedicated and external data planes are classified at their next processing; the
  backfill covers the shared database.
- **Already broken on this branch, not caused by this change:**
  `test_tenant_isolation_sweep.py::test_victim_ids_are_not_reachable_through_the_attackers_workspace`
  fails on the unchanged HEAD too, on the conversation streaming endpoint ("response already
  started"). The frontend contract was also out of date with the streaming route's description; it
  is regenerated here.
