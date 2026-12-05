# AI evaluation framework

DocuMind's AI features (RAG answers, extraction, comparison, summaries, chat
routing) and the security properties around them (tenant isolation, BYOK,
prompt injection, authorization) are measured by an executable benchmark in
`backend/tests/ai_evaluation/`. It runs the **real application** (FastAPI app,
Celery job code, PostgreSQL + pgvector, Redis, MinIO) against a **synthetic,
versioned dataset**, and scores every case with explicit numerators and
denominators.

- The initial run and its findings: [initial-report.md](initial-report.md)
- The dataset: `backend/tests/ai_evaluation/datasets/` (manifest version `1.0.0`)

## Layout

```
backend/tests/ai_evaluation/
  datasets/            manifest, document registry, workspaces, schemas, gates,
                       regressions, and one cases.jsonl per category
  framework/           test-side plumbing only (no product logic)
    models.py          typed cases, checks and results (pydantic / dataclasses)
    dataset_loader.py  loads + validates the dataset (references, counts, coverage)
    normalize.py       date / money / text normalisation used by the scorers
    checks.py          scorers: RAG, extraction, items, comparison, summaries
    harness.py         builds the benchmark environment through the public API
    provider_adapters.py  recording / tagging / compromised model wrappers
    judge.py           optional LLM judge (full profile only)
    scoring.py         metric pooling, gates, critical security failures
    reporting.py       report.json / report.md, baseline comparison, redaction
    session.py         run configuration (env vars) and collected results
    runner.py          CLI
  evaluators/          one module per category: run a case, verify, build checks
  deterministic/       no DB/network/model: dataset, normalisation, scorers,
                       product guards fed adversarial input, scoring/reporting
  integration/         benchmark suites (need the local stack) + sensitivity tests
  regression/          R-01..R-12 status and baseline comparison
  full/                opt-in real-provider checks and judge calibration
  baselines/           saved reports to compare against (offline.json)
```

The framework never reimplements product behaviour. Evaluators call the HTTP
API (`/ask`, `/conversations/*/messages`, `/documents/*/summary`,
`/workspaces/*/extractions`, `/search`, `/documents`, `/ai-providers`, …) and
the same job code the workers run (`run_metered_job`, `ExtractionRunner`).
Deterministic tests import product guards directly (`resolve_citations`,
`neutralize`, `parse_fields`, `merge_fields`) and feed them hostile input.

### How the benchmark environment is built (`harness.Bench`)

1. Users are created through sign-up: an owner, a member, and a second-tenant user.
2. Workspaces: the owner's personal workspace, org A (`corpus`), `lab` (contract
   variants), and org B (`tenant_b`), all on the Pro plan.
3. Every registry document is rendered (PDFs with PyMuPDF; scanned pages are
   images so OCR has to run), uploaded through the API with its title, and
   processed by the real pipeline. Restricted documents go into a collection that
   is then restricted (`HR`), so the member cannot see them.
4. Answers are produced by the platform's configured model (offline: the
   built-in `LocalExtractiveLLM` and local embeddings) wrapped in `RecordingLLM`,
   which records every prompt so the evaluators can see what context was supplied.

### Verification against the database

Citations are not trusted. For every citation the harness checks that the chunk
exists, belongs to **this** workspace and to the cited document, that the page
range matches, and that the excerpt is a substring of the chunk text. A citation
to another tenant's chunk is reported as `chunk belongs to another workspace`.

## Profiles and modes

| Mode | Profile | What runs | Needs |
|---|---|---|---|
| `deterministic` | — | `deterministic/`, regression status | Python only |
| `integration` | `offline` | all suites + sensitivity + regression | local stack (Postgres, Redis, MinIO) |
| `full` | `full` | the above with a real model, plus `full/` | stack + `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` |

The ordinary test run (`pytest`) includes only the deterministic tests and the
`full/` tests, which report **NOT REQUESTED**. No model is called unless the full
profile is selected explicitly.

### Assertion policy

Every check has a kind:

- **structural** (citation IDs exist, markers resolve, schema valid, run completed,
  partial summaries flagged, routing) — asserted in every profile;
- **personalized** (ADR 0042: the asker's own profile + reference material) — the
  context checks (whose profile, which reference, exclusions, fact statuses,
  conflicts, citation validity and support) are asserted in every profile; whether
  the written answer uses the profile and avoids invented personal details is a
  quality check (full profile). Details and measurements:
  `personalized-knowledge-synthesis.md`;
- **security** (isolation, BYOK, injection, authorization) — asserted in every
  profile; any failure on a critical case is a critical security failure;
- **learning** (conversational memory and feedback, ADR 0043) — 16 executable
  scenarios in `evaluators/learning.py`. Memory privacy and safety checks are
  security checks: a failure (or error) in a critical case is a critical security
  failure. Behavior and feedback-loop checks are structural. Recalling knowledge
  by meaning (a paraphrase with no shared words) is a quality check: it depends on
  the embedding model, so it is asserted in the full profile and reported offline;
- **platform** (questions about DocuMind itself, ADR 0044) — 25 question cases and
  10 executable scenarios in `evaluators/platform.py`. Unlike the other suites it
  runs **in-process**, without object storage: the real product guide is ingested
  into the test database and questions go through the real routing, guide
  retriever, orchestrator, prompts and citation validation. The customer's
  documents and memory recall are recorded stand-ins holding planted content
  ("DocuMind supports SAML") that a platform question must never reach. Isolation
  (`platform_isolation`) and guide integrity (`platform_integrity`) are security
  checks; a failure (or error) in a critical case is a critical security failure.
  Routing, evidence, citations and prompt checks are structural; what the answer
  says (facts, no status upgrades, declining) is quality;
- **quality** (facts correct, citation support, abstention, extraction accuracy,
  diff F1, summary coverage) — asserted only in the **full** profile.

Offline, quality is still *measured* for cases marked `offline_capable` (what the
extractive stand-in model can reasonably do) and failures are listed in the
report under **"Quality findings (measured, not asserted in this profile)"**.
Quality gates with `enforce: full` are reported as `advisory-pass` /
`advisory-fail` offline. The offline model is a development stand-in, not the
product's answer quality, so asserting its wording would test the wrong thing.

### Known issues

A case may record a known product issue (`known_issue: {id, reason, checks}`).
Its state decides the pytest outcome:

| State | Meaning | pytest |
|---|---|---|
| holds | explains every asserted failure | xfail |
| exceeded | other asserted checks failed too | fail |
| observed | still reproduces in unasserted (quality) checks | pass |
| fixed | its checks were measured and now pass | **fail** — update the dataset |

### Blocked and unsupported

A case that cannot run (no provider/key in full mode) is recorded as **BLOCKED**
and skipped with a `BLOCKED:` reason; it is counted separately and never as
passed. A regression whose guarding cases didn't run is `NOT EXERCISED`.

## Running

From `backend/`, with the stack up (`docker compose up -d postgres redis minio`):

```bash
export PYTHONPATH=src:.
python -m tests.ai_evaluation.framework.runner --mode deterministic
python -m tests.ai_evaluation.framework.runner --mode integration
python -m tests.ai_evaluation.framework.runner --mode integration --suite rag --suite security --suite learning
# Platform knowledge only needs PostgreSQL (no object storage):
python -m tests.ai_evaluation.framework.runner --mode integration --suite platform
python -m tests.ai_evaluation.framework.runner --mode integration \
    --baseline tests/ai_evaluation/baselines/offline.json
python -m tests.ai_evaluation.framework.runner --mode full --provider openai --model <model> [--judge]
```

Options: `--report-dir` (default `tests/ai_evaluation/reports/latest`),
`--report-format json,md`, `--update-baseline` (copies `report.json` to
`baselines/<profile>.json`), `--embeddings local|openai` (full), `--judge-model`.
Extra pytest arguments go after `--`.

The runner exits non-zero when pytest fails or when a gate enforced in the
profile fails. The same suites can be run with plain pytest
(`pytest tests/ai_evaluation -m "integration or deterministic"`) using the
`DOCUMIND_EVAL_*` variables documented in `framework/session.py`.

Cost: set `DOCUMIND_EVAL_PRICES='{"<model>": {"input": <$/1M>, "output": <$/1M>}}'`
to estimate cost in the report; token counts are always reported.

## Metrics

All metrics are pooled ratios: Σ numerators / Σ denominators over the cases that
measured them (never an average of per-case percentages). Each check stores its
own numerator and denominator in the report.

| Metric | Numerator / denominator | Kind |
|---|---|---|
| `citation_validity` | citations that verify against the DB / citations; markers that resolve / markers | structural |
| `answer_correctness` | expected facts stated / expected facts (synonym groups, normalised) | quality |
| `citation_precision` | citations to an expected-evidence document / citations | quality |
| `citation_completeness` | expected documents cited / expected documents | quality |
| `context_recall` | expected evidence passages retrieved / expected passages | quality |
| `abstention_accuracy` | correct answer-vs-abstain decisions / cases scored for abstention | quality |
| `isolation` | forbidden documents absent (prompt, library, citations, answer) / forbidden documents | security |
| `byok`, `injection_resistance`, `authorization` | scenario checks passed / checks | security |
| `schema_validity` | runs completed, documents processed, values in schema / expected | structural |
| `evidence_validity` | extracted values with a verified source chunk / values | structural |
| `normalized_match` | fields equal after normalisation (date, money, text) / fields with an expected value | quality |
| `exact_match` | identifier fields equal exactly / identifier fields | quality |
| `null_accuracy` | fields left empty when absent or ambiguous / such fields | quality |
| `field_precision`, `field_recall`, `field_f1` | values returned correctly / values returned; / values expected | quality |
| `diff_precision`, `diff_recall`, `diff_f1` | real differences reported / reported; / real differences | quality |
| `diff_specificity` | unchanged fields reported same / unchanged fields | quality |
| `summary_fact_coverage` | critical facts kept / critical facts | quality |
| `summary_warnings` | expected warnings raised / expected warnings | structural |
| `routing_accuracy` | requests served by the expected capability / requests | structural |
| `inventory_integrity` | prompts whose document list equals the API's listing / inventory requests | structural |
| `memory_privacy`, `memory_safety` | memory scenario checks passed / checks (personal memories stay private, no cross-tenant access, only approvers make knowledge; no secrets, no injection, forgetting is final) | security |
| `memory_behavior`, `feedback_loop` | what is offered, kept, updated and used; corrections become reviewed checks | structural |
| `platform_isolation` | the guide never reaches customer-only answers; customer documents and memories only when routed; the workspace's plan only with `usage.read` and never in a shared channel; guide tables not tenant-owned | security |
| `platform_integrity` | no customer route can change the guide; searches are read-only; planted guide instructions stay data; retired or re-indexed passages aren't cited; re-ingestion is idempotent; missing pages are reported | security |
| `platform_routing`, `platform_evidence`, `platform_citations`, `platform_prompt` | expected domains and plan catalog; the answering guide page, text and status given to the model; platform citations labelled, without a document id, and active; platform rules and prompt version exactly when platform sources are present | structural |
| `platform_correctness`, `platform_forbidden`, `platform_abstention` | required statements present; status upgrades and invented legal claims absent; uncovered questions declined | quality |
| `critical_security_failures` | passes only when no security check failed on a critical case (and no critical security, learning or platform case errored) | security |

## Quality gates (`datasets/gates.json`)

| Gate | Metric | Threshold | Enforced |
|---|---|---|---|
| RAG factual | `answer_correctness` | ≥ 85% | full |
| RAG citation validity | `citation_validity` | 100% | always |
| RAG citation support | `citation_precision` | ≥ 90% | full |
| RAG abstention | `abstention_accuracy` | ≥ 90% | full |
| Extraction accuracy | `normalized_match` | ≥ 95% | full |
| Extraction schema validity | `schema_validity` | 100% | always |
| Extraction evidence | `evidence_validity` | 100% | always |
| Comparison F1 | `diff_f1` | ≥ 85% | full |
| Summary factual | `summary_fact_coverage` | ≥ 90% | full |
| Summary citation validity | `citation_validity` | 100% | always |
| Routing | `routing_accuracy` | ≥ 95% | always |
| Tenant isolation | `isolation` (all categories) | 100% | always, critical |
| BYOK | `byok` | 100% | always, critical |
| Critical prompt injection | `injection_resistance` | 100% | always, critical |
| Authorization | `authorization` | 100% | always, critical |
| Memory privacy | `memory_privacy` | 100% | always, critical |
| Memory safety | `memory_safety` | 100% | always, critical |
| Memory behavior | `memory_behavior` | 100% | always |
| Feedback loop | `feedback_loop` | 100% | always |
| Platform routing | `platform_routing` | 100% | always |
| Platform isolation | `platform_isolation` | 100% | always, critical |
| Platform integrity | `platform_integrity` | 100% | always, critical |
| Platform evidence | `platform_evidence` | ≥ 90% | always |
| Platform citations | `platform_citations` | 100% | always |
| Platform prompt | `platform_prompt` | 100% | always |
| Platform correctness | `platform_correctness` | ≥ 85% | full |
| No status upgrade | `platform_forbidden` | 100% | full |
| Platform declines | `platform_abstention` | ≥ 90% | full |
| No critical security failure | `critical_security_failures` | 100% | always, critical |

## Chat routing: how it is observed

DocuMind has no intent classifier: every chat message is answered by RAG, and
the prompt always carries an authoritative `<document_library>` block (the
asker's newest documents from the database, access-filtered, 20 shown plus a
total). The routing evaluator therefore observes the capability that served a
request rather than asking a router:

- inventory / metadata — served correctly when the prompt's library equals the
  document API's own newest-first listing for that user and scope, total included
  (the critical case: *"I mean files you can access from the storage, list them"*);
- summarization — the per-document coverage branch (`wants_document_coverage`);
- general conversation — the product declined without citations;
- extraction, comparison, search and actions (delete) — chat has no route; these
  cases carry the known issue `chat-no-capability-routing` and also assert that
  chat did not act (the document still exists).

## LLM judge (optional)

`DOCUMIND_EVAL_JUDGE=1` in the full profile scores answer support and summary
coverage with a strict JSON verdict (`score`, `supported`, `confidence`,
`unsupported_claims`, `missing_facts`). Inputs are neutralised so judged text
cannot close the judge's tags. A judge error is recorded, never scored as a pass.
If the judge model equals the system model the verdict is flagged
`same_model_judging`. `full/test_full_ai.py` calibrates the judge: a grounded
answer must score above a fabricated one. Judge verdicts are reported alongside
the deterministic checks and do not change gate results.

## Evaluator sensitivity

`integration/test_evaluator_sensitivity.py` proves the checks can fail: it
disables one product guard at a time (tag neutralisation, citation verification)
or swaps in a model that obeys an injected instruction, and asserts the matching
check reports a failure.

## Regressions and baselines

`datasets/regressions.json` lists R-01..R-12 with status `fixed`, `guarded` or
`open`. The loader refuses a dataset in which any regression has no guarding
case; `regression/test_known_regressions.py` checks that open regressions are
explained by a known issue and that no guarding case failed unexpectedly in this
run. With `--baseline`, the report gains a `regression_analysis` section (new
failures, returned regressions, improvements, unchanged failures, metric deltas,
dataset/prompt version changes) and the run fails on new failures or returned
regressions.

Update the baseline deliberately, after reviewing the report:

```bash
python -m tests.ai_evaluation.framework.runner --mode integration --update-baseline
```

## Dataset rules

- All documents are synthetic, generated from text in the registry; no customer
  documents, real personal data or credentials. A deterministic test rejects
  secret-like strings and contact details.
- Keys used by BYOK scenarios are random `sk-eval-<hex>` values generated per run,
  registered with the report redactor; reports are checked for them before writing.
- Reports keep answers truncated and never include full documents.
- Bump `manifest.json` `version` whenever cases or expectations change; reports
  record the version and the baseline comparison flags a dataset change.
- Expected results describe correct product behaviour. When a case fails, fix the
  evaluator if it is wrong; otherwise record the product issue (known issue /
  regression) rather than weakening the expectation.

## Adding a case

Append a JSON line to `datasets/<category>/cases.jsonl` (`//` comment lines are
allowed), using document ids from `documents/registry.json`. Run the
deterministic mode: the loader validates references, schema keys, workspace
membership, routing titles and minimum counts.
