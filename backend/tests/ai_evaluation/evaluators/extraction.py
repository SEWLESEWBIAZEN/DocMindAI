"""Structured extraction and comparison through the product's extraction runs.

Comparison: the product compares documents by extracting the same fields from
each in one run and showing them side by side (contract_terms is described as
"good for comparing contracts side by side"); there is no separate diff
engine. The evaluator reads that table field by field (``checks.diff``).
"""

from __future__ import annotations

from typing import Any

from tests.ai_evaluation.evaluators.common import error, finish, new_result
from tests.ai_evaluation.framework.checks import (
    ExtractedValue,
    comparison_checks,
    diff,
    extraction_checks,
    item_checks,
)
from tests.ai_evaluation.framework.harness import Bench
from tests.ai_evaluation.framework.models import (
    CaseResult,
    Check,
    ComparisonCase,
    ExtractionCase,
    Profile,
)
from tests.ai_evaluation.framework.provider_adapters import PromptRecord


def _run_checks(detail: dict[str, Any], documents: int) -> list[Check]:
    status = detail.get("status")
    warnings = detail.get("warnings") or {}
    return [
        Check(
            "run_completed",
            "schema_validity",
            "structural",
            1 if status == "completed" else 0,
            1,
            f"status {status}, error {detail.get('error_code')}, warnings {warnings}"
            if status != "completed"
            else "",
        ),
        Check(
            "every_document_processed",
            "schema_validity",
            "structural",
            int(detail.get("documents_done") or 0),
            documents,
            f"warnings: {warnings}" if warnings else "",
        ),
    ]


def _usage(result: CaseResult, prompts: list[PromptRecord], ms: int) -> None:
    result.latency_ms = ms
    result.input_tokens = sum(p.usage.input_tokens for p in prompts if p.usage)
    result.output_tokens = sum(p.usage.output_tokens for p in prompts if p.usage)
    result.model = next((p.model for p in reversed(prompts) if p.model), None)


def _observed(rows: list[dict[str, ExtractedValue]]) -> list[dict[str, dict[str, Any]]]:
    return [
        {
            k: {"value": v.value[:160], "date": v.date, "evidence_valid": v.evidence_valid}
            for k, v in row.items()
        }
        for row in rows
    ]


def evaluate_extraction(bench: Bench, case: ExtractionCase, profile: Profile) -> CaseResult:
    expected = case.expected.model_dump()
    schema = bench.dataset.schemas[case.input.schema_id]
    document = case.documents[0]
    try:
        detail, prompts, ms = bench.extract([document], schema)
    except AssertionError as exc:
        return error(case, expected, str(exc))
    space = bench.dataset.workspace_of(document)
    rows, problems = bench.extracted_values(detail, document, space)
    keys = {f.key for f in schema.fields}
    unknown = sorted({k for row in rows for k in row if k not in keys})
    checks = _run_checks(detail, 1)
    if schema.mode == "fields":
        if len(rows) > 1:
            problems.append(f"{len(rows)} result rows for a single-record schema")
        got = rows[0] if rows else {}
        checks += extraction_checks(
            schema.fields,
            expected=case.expected.values,
            ambiguous=case.expected.ambiguous,
            got=got,
            evidence_required=case.expected.evidence_required,
            unknown_keys=unknown,
            schema_problems=problems,
        )
    else:
        main = schema.fields[0]
        values = [row[main.key].value for row in rows if main.key in row]
        all_values = [v for row in rows for v in row.values()]
        bad = [v for v in all_values if not v.evidence_valid]
        checks += [
            Check(
                "output_matches_schema",
                "schema_validity",
                "structural",
                0 if (unknown or problems) else 1,
                1,
                "; ".join([*(f"unknown field {k}" for k in unknown), *problems]),
            ),
            Check(
                "every_value_has_valid_evidence",
                "evidence_validity",
                "structural",
                len(all_values) - len(bad),
                len(all_values),
                "; ".join(v.problem for v in bad[:3]),
            ),
            *item_checks(main, case.expected.items, values),
        ]
    result = new_result(case, expected)
    _usage(result, prompts, ms)
    result.observed = {"status": detail.get("status"), "rows": _observed(rows)}
    return finish(result, case, profile, checks)


def evaluate_comparison(bench: Bench, case: ComparisonCase, profile: Profile) -> CaseResult:
    expected = case.expected.model_dump()
    schema = bench.dataset.schemas[case.input.schema_id]
    a, b = case.documents
    try:
        detail, prompts, ms = bench.extract([a, b], schema)
    except AssertionError as exc:
        return error(case, expected, str(exc))
    space = bench.dataset.workspace_of(a)
    rows_a, problems_a = bench.extracted_values(detail, a, space)
    rows_b, problems_b = bench.extracted_values(detail, b, space)
    va, vb = (rows_a[0] if rows_a else {}), (rows_b[0] if rows_b else {})
    fields = [f for f in schema.fields if f.key not in case.expected.ignore]
    observed = diff(fields, va, vb)
    values = [*va.values(), *vb.values()]
    bad = [v for v in values if not v.evidence_valid]
    # A reported difference must be backed by evidence on each side that has a value.
    unbacked = [
        k
        for k, change in observed.items()
        if change in ("changed", "added", "removed")
        and any(side.get(k) is not None and not side[k].evidence_valid for side in (va, vb))
    ]
    detected = [k for k, v in observed.items() if v in ("changed", "added", "removed")]
    checks = [
        *_run_checks(detail, 2),
        Check(
            "every_value_has_valid_evidence",
            "evidence_validity",
            "structural",
            len(values) - len(bad),
            len(values),
            "; ".join([*(v.problem for v in bad[:3]), *problems_a, *problems_b]),
        ),
        Check(
            "differences_backed_by_evidence",
            "diff_evidence",
            "structural",
            len(detected) - len(unbacked),
            len(detected),
            f"without valid evidence: {unbacked}" if unbacked else "",
        ),
        *comparison_checks(observed, expected=case.expected.differences, same=case.expected.same),
    ]
    result = new_result(case, expected)
    _usage(result, prompts, ms)
    result.observed = {"diff": observed, "a": _observed(rows_a), "b": _observed(rows_b)}
    return finish(result, case, profile, checks)
