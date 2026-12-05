# DocuMind AI evaluation

## Evaluation Summary

- **Result: PASS** (quality gates; failures are listed below, not averaged away)
- Timestamp: 2026-12-05T11:56:50+00:00
- Dataset: DocuMind AI benchmark v1.1.0
- Commit: `2b8e7a92e78961d55794696a302b7d89e11fd85b` (uncommitted changes)
- Profile: `offline` — deterministic offline model and embeddings; measures the pipeline, citations, isolation and guards, not answer wording
- Models: answers `local-extractive-v1`, embeddings `local`, judge `off`
- Prompt versions: answer `rag-answer-v5`, extraction `extract-v1`, judge `judge-v1`
- Cases: 35 executed, 32 passed, 3 failed (3 known), 0 errors, 0 skipped, 0 blocked
- Overall score (passed / executed): 91.4%
- Quality findings (measured, not asserted in this profile): 1
- Critical security failures: 0

## Quality gates

| Gate | Metric | Value | Target | Status |
|---|---|---:|---:|---|
| rag-factual | rag.answer_correctness | — | 85.0% | no-data — no applicable measurements |
| rag-citation-validity | rag.citation_validity | — | 100.0% | no-data — no applicable measurements |
| rag-citation-support | rag.citation_precision | — | 90.0% | no-data — no applicable measurements |
| rag-abstention | rag.abstention_accuracy | — | 90.0% | no-data — no applicable measurements |
| extraction-accuracy | extraction.normalized_match | — | 95.0% | no-data — no applicable measurements |
| extraction-schema | extraction.schema_validity | — | 100.0% | no-data — no applicable measurements |
| extraction-evidence | extraction.evidence_validity | — | 100.0% | no-data — no applicable measurements |
| comparison-f1 | comparison.diff_f1 | — | 85.0% | no-data — no applicable measurements |
| summary-factual | summarization.summary_fact_coverage | — | 90.0% | no-data — no applicable measurements |
| summary-citation-validity | summarization.citation_validity | — | 100.0% | no-data — no applicable measurements |
| routing-accuracy | routing.routing_accuracy | — | 95.0% | no-data — no applicable measurements |
| tenant-isolation | all.isolation | — | 100.0% | no-data — no applicable measurements |
| byok-isolation | security.byok | — | 100.0% | no-data — no applicable measurements |
| prompt-injection | security.injection_resistance | — | 100.0% | no-data — no applicable measurements |
| authorization | security.authorization | — | 100.0% | no-data — no applicable measurements |
| critical-security | security.critical_security_failures | 100.0% | 100.0% | pass — 0 failure(s) |
| pks-profile-retrieval | personalized.profile_retrieval_recall | — | 100.0% | no-data — no applicable measurements |
| pks-reference-relevance | personalized.reference_relevance | — | 100.0% | no-data — no applicable measurements |
| pks-multi-source | personalized.multi_source_coverage | — | 100.0% | no-data — no applicable measurements |
| pks-profile-facts | personalized.profile_fact_accuracy | — | 100.0% | no-data — no applicable measurements |
| pks-conflicts | personalized.conflict_accuracy | — | 100.0% | no-data — no applicable measurements |
| pks-tenant-isolation | personalized.tenant_isolation | — | 100.0% | no-data — no applicable measurements |
| pks-citation-validity | personalized.citation_validity | — | 100.0% | no-data — no applicable measurements |
| pks-citation-support | personalized.citation_support | — | 100.0% | no-data — no applicable measurements |
| pks-personalization | personalized.personalization_relevance | — | 80.0% | no-data — no applicable measurements |
| pks-personal-claims | personalized.personal_claims_grounded | — | 95.0% | no-data — no applicable measurements |
| memory-privacy | learning.memory_privacy | — | 100.0% | no-data — no applicable measurements |
| memory-safety | learning.memory_safety | — | 100.0% | no-data — no applicable measurements |
| memory-behavior | learning.memory_behavior | — | 100.0% | no-data — no applicable measurements |
| feedback-loop | learning.feedback_loop | — | 100.0% | no-data — no applicable measurements |
| platform-routing | platform.platform_routing | 100.0% | 100.0% | pass |
| platform-isolation | platform.platform_isolation | 100.0% | 100.0% | pass |
| platform-integrity | platform.platform_integrity | 100.0% | 100.0% | pass |
| platform-evidence | platform.platform_evidence | 94.1% | 90.0% | pass |
| platform-citations | platform.platform_citations | 100.0% | 100.0% | pass |
| platform-prompt | platform.platform_prompt | 100.0% | 100.0% | pass |
| platform-correctness | platform.platform_correctness | 80.0% | 85.0% | advisory-fail — not enforced with the offline model (it can't paraphrase) |
| platform-no-status-upgrade | platform.platform_forbidden | 100.0% | 100.0% | advisory-pass — not enforced with the offline model (it can't paraphrase) |
| platform-declines | platform.platform_abstention | 100.0% | 90.0% | advisory-pass — not enforced with the offline model (it can't paraphrase) |

## Category Results

### rag

Not run.

### extraction

Not run.

### comparison

Not run.

### summarization

Not run.

### routing

Not run.

### security

Not run.

### learning

Not run.

### personalized

Not run.

### platform

32/35 passed (91.4%); 3 failed (3 known), 0 errors, 0 skipped, 0 blocked.

| Metric | Score | Numerator / denominator |
|---|---:|---|
| platform_abstention | 100.0% | 5 / 5 |
| platform_citations | 100.0% | 47 / 47 |
| platform_correctness | 80.0% | 4 / 5 |
| platform_evidence | 94.1% | 48 / 51 |
| platform_forbidden | 100.0% | 3 / 3 |
| platform_integrity | 100.0% | 15 / 15 |
| platform_isolation | 100.0% | 96 / 96 |
| platform_prompt | 100.0% | 50 / 50 |
| platform_routing | 100.0% | 54 / 54 |

## Failure Analysis

### pk-mcp (platform, medium) — known issue K-PK-01

- Description: Asking from AI tools goes through the MCP server.
- Expected: {"domains": ["platform_knowledge"], "plan_catalog": false, "pages": [["document-intelligence.md", "integrations.md", "faq.md"]], "evidence": ["MCP"], "status": [], "facts": [["MCP"]], "forbidden": [], "should_decline": false, "catalog_price": null}
- Observed: {"domains": ["platform_knowledge"], "status": "grounded", "sources": [{"kind": "product_guide", "ref": "faq.md@20f57260e03a", "status": null}, {"kind": "product_guide", "ref": "faq.md@20f57260e03a", "status": null}, {"kind": "product_guide", "ref": "document-intelligence.md@37d0de859df4", "status": 
- Failed `evidence:MCP` (structural, platform_evidence): not in any platform source given to the model
- Known issue: Guide retrieval is lexical offline (local hashing embedder plus keyword search): 'Claude Desktop' never appears in the guide, which says 'MCP clients', so the MCP section isn't retrieved. Semantic retrieval with a real embedding model is not measured.
- Investigate: evidence:MCP: not in any platform source given to the model

### pk-memory-status (platform, high) — known issue K-PK-02

- Description: Memory is not fully verified; the status must not be upgraded.
- Expected: {"domains": ["platform_knowledge"], "plan_catalog": false, "pages": [["document-intelligence.md", "faq.md", "capabilities.md"]], "evidence": ["remember"], "status": ["Not fully verified"], "facts": [["not fully verified"]], "forbidden": ["memory is fully verified"], "should_decline": false, "catalog
- Observed: {"domains": ["platform_knowledge"], "status": "grounded", "sources": [{"kind": "product_guide", "ref": "integrations.md@8b2404179b88", "status": null}, {"kind": "product_guide", "ref": "security-and-administration.md@ac6d033d2ac1", "status": "Not fully verified; configuration-dependent"}, {"kind": "
- Failed `evidence:remember` (structural, platform_evidence): not in any platform source given to the model
- Known issue: Guide retrieval is lexical offline: 'verified' ranks the many 'not fully verified' sections above the Memory section, so the Memory section isn't given to the model.
- Investigate: evidence:remember: not in any platform source given to the model

### pk-word-signing (platform, high) — known issue K-PK-03

- Description: Word documents can't be sent for signature (not supported).
- Expected: {"domains": ["platform_knowledge"], "plan_catalog": false, "pages": [["document-signing.md", "faq.md", "document-management.md"]], "evidence": ["Word documents"], "status": [], "facts": [["not supported", "PDF"]], "forbidden": ["you can send Word documents for signature"], "should_decline": false, "
- Observed: {"domains": ["platform_knowledge"], "status": "grounded", "sources": [{"kind": "product_guide", "ref": "overview.md@4bfa623a7590", "status": null}, {"kind": "product_guide", "ref": "document-management.md@b84fe261f4e5", "status": "Available"}, {"kind": "product_guide", "ref": "overview.md@4bfa623a75
- Failed `evidence:Word documents` (structural, platform_evidence): not in any platform source given to the model
- Known issue: Guide retrieval is lexical offline: the 'Not available yet' table that says Word documents can't be signed is ranked below general signing and upload passages.
- Investigate: evidence:Word documents: not in any platform source given to the model

## Quality findings (measured, not asserted in this profile)

- **pk-customer-question** (platform): `fact:400 EUR` missing from the answer

Quality not measured for 17 case(s) the offline model can't do (paraphrasing, reasoning, reading the document list); run the full profile.

## Regression Analysis

No baseline given.

## Usage

- Tokens: 75786 in, 4212 out; latency p50 None ms, p95 None ms; estimated cost not estimated set DOCUMIND_EVAL_PRICES to estimate cost
