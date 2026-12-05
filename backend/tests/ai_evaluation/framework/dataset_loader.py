"""Load and validate the versioned benchmark dataset.

Everything is checked before a single case runs: unique ids, every referenced
document, schema, regression and security scenario exists, every regression is
guarded by at least one case, and each category has its minimum number of cases.
Problems are collected and raised together, so one run shows all of them.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from tests.ai_evaluation.framework.models import (
    CATEGORIES,
    WORKSPACES,
    AnyCase,
    ComparisonCase,
    DocumentSpec,
    ExtractionCase,
    GateSpec,
    LearningCase,
    PersonalizedCase,
    PlatformCase,
    RagCase,
    Regression,
    RoutingCase,
    SchemaSpec,
    SecurityCase,
    SummaryCase,
    WorkspaceSpec,
)

DATASET_DIR = Path(__file__).resolve().parent.parent / "datasets"

_CASE_TYPES: dict[str, type[AnyCase]] = {
    "rag": RagCase,
    "extraction": ExtractionCase,
    "comparison": ComparisonCase,
    "summarization": SummaryCase,
    "routing": RoutingCase,
    "security": SecurityCase,
    "learning": LearningCase,
    "personalized": PersonalizedCase,
    "platform": PlatformCase,
}


class DatasetError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("Benchmark dataset is invalid:\n- " + "\n- ".join(problems))
        self.problems = problems


@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    version: str
    root: Path
    documents: dict[str, DocumentSpec]
    schemas: dict[str, SchemaSpec]
    cases: dict[str, tuple[AnyCase, ...]]
    regressions: dict[str, Regression]
    gates: tuple[GateSpec, ...]
    workspaces: dict[str, WorkspaceSpec] = field(default_factory=dict)
    minimum_counts: dict[str, int] = field(default_factory=dict)

    def category(self, name: str) -> tuple[AnyCase, ...]:
        return self.cases.get(name, ())

    def all_cases(self) -> list[AnyCase]:
        return [c for name in CATEGORIES for c in self.cases.get(name, ())]

    def workspace_of(self, document_id: str) -> str:
        return next(n for n, w in self.workspaces.items() if document_id in w.documents)

    def title(self, document_id: str) -> str:
        return self.documents[document_id].title

    def text(self, document_id: str) -> str:
        spec = self.documents[document_id]
        return (self.root / "documents" / spec.source).read_text(encoding="utf-8")


def _jsonl(path: Path, problems: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"{path.name}:{n}: not JSON ({exc.msg})")
            continue
        if not isinstance(row, dict):
            problems.append(f"{path.name}:{n}: each line must be an object")
            continue
        rows.append(row)
    return rows


def load_dataset(
    root: Path = DATASET_DIR,
    *,
    security_scenarios: frozenset[str] | None = None,
    learning_scenarios: frozenset[str] | None = None,
    platform_scenarios: frozenset[str] | None = None,
) -> Dataset:
    """Load ``manifest.json`` under ``root``. ``security_scenarios``, ``learning_scenarios``
    and ``platform_scenarios``: the names those evaluators implement (validated when given)."""
    problems: list[str] = []
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    documents: dict[str, DocumentSpec] = {}
    for raw in json.loads((root / manifest["documents"]).read_text(encoding="utf-8")):
        try:
            doc = DocumentSpec.model_validate(raw)
        except ValidationError as exc:
            problems.append(f"document {raw.get('id')!r}: {exc.errors()[0]['msg']}")
            continue
        if doc.id in documents:
            problems.append(f"document id {doc.id!r} is used twice")
        if not (root / "documents" / doc.source).is_file():
            problems.append(f"document {doc.id!r}: source file {doc.source!r} is missing")
        documents[doc.id] = doc
    titles = Counter(d.title for d in documents.values())
    problems += [f"document title {t!r} is used twice" for t, n in titles.items() if n > 1]

    schemas = {
        s.id: s
        for s in TypeAdapter(list[SchemaSpec]).validate_python(
            json.loads((root / manifest["schemas"]).read_text(encoding="utf-8"))
        )
    }
    regressions = {
        r.id: r
        for r in TypeAdapter(list[Regression]).validate_python(
            json.loads((root / manifest["regressions"]).read_text(encoding="utf-8"))
        )
    }
    gates = tuple(
        TypeAdapter(list[GateSpec]).validate_python(
            json.loads((root / manifest["gates"]).read_text(encoding="utf-8"))
        )
    )

    workspaces = {
        name: WorkspaceSpec.model_validate(raw)
        for name, raw in json.loads(
            (root / manifest["workspaces"]).read_text(encoding="utf-8")
        ).items()
    }
    problems += [f"workspaces: {w!r} is missing" for w in WORKSPACES if w not in workspaces]
    placed: Counter[str] = Counter()
    for name, spec in workspaces.items():
        placed.update(spec.documents)
        problems += [
            f"workspace {name}: unknown document {d!r}"
            for d in spec.documents
            if d not in documents
        ]
        for col, docs in spec.restricted.items():
            problems += [
                f"workspace {name}: restricted {col!r} lists {d!r}, which isn't uploaded there"
                for d in docs
                if d not in spec.documents
            ]
    problems += [
        f"workspace {name}: profile {d!r} isn't uploaded there"
        for name, spec in workspaces.items()
        for d in spec.profiles
        if d not in spec.documents
    ]
    problems += [f"document {d!r} is in {n} workspaces" for d, n in placed.items() if n > 1]
    problems += [f"document {d!r} isn't in any workspace" for d in documents if d not in placed]
    titles_known = {d.title for d in documents.values()}

    cases: dict[str, tuple[AnyCase, ...]] = {}
    seen: set[str] = set()
    guarded: set[str] = set()
    for category, rel in manifest["categories"].items():
        if category not in _CASE_TYPES:
            problems.append(f"manifest: unknown category {category!r}")
            continue
        parsed: list[AnyCase] = []
        for raw in _jsonl(root / rel, problems):
            case_id = raw.get("id", "?")
            try:
                case = _CASE_TYPES[category].model_validate(raw)
            except ValidationError as exc:
                first = exc.errors()[0]
                where = ".".join(str(p) for p in first["loc"])
                problems.append(f"{category} case {case_id!r}: {where}: {first['msg']}")
                continue
            if case.id in seen:
                problems.append(f"case id {case.id!r} is used twice")
            seen.add(case.id)
            problems += _references(
                case,
                documents,
                schemas,
                regressions,
                security_scenarios,
                learning_scenarios,
                platform_scenarios,
            )
            if isinstance(case, RoutingCase):
                listed = (*case.expected.must_list, *case.expected.must_not_list)
                problems += [
                    f"{case.id}: no document is titled {t!r}"
                    for t in listed
                    if t not in titles_known
                ]
            guarded.update(case.regressions)
            parsed.append(case)
        cases[category] = tuple(parsed)

    minimum = manifest.get("minimum_counts", {})
    for category, needed in minimum.items():
        have = len(cases.get(category, ()))
        if have < needed:
            problems.append(f"{category}: {have} cases, at least {needed} required")
    problems += [
        f"regression {r} is not guarded by any case" for r in regressions if r not in guarded
    ]
    if problems:
        raise DatasetError(problems)
    return Dataset(
        name=manifest["name"],
        version=manifest["version"],
        root=root,
        documents=documents,
        schemas=schemas,
        cases=cases,
        regressions=regressions,
        gates=gates,
        workspaces=workspaces,
        minimum_counts=minimum,
    )


def _references(
    case: AnyCase,
    documents: dict[str, DocumentSpec],
    schemas: dict[str, SchemaSpec],
    regressions: dict[str, Regression],
    scenarios: frozenset[str] | None,
    learning_scenarios: frozenset[str] | None = None,
    platform_scenarios: frozenset[str] | None = None,
) -> list[str]:
    out = [f"{case.id}: unknown document {d!r}" for d in case.documents if d not in documents]
    out += [
        f"{case.id}: unknown regression {r!r}" for r in case.regressions if r not in regressions
    ]
    named: set[str] = set()
    if isinstance(case, RagCase):
        named |= {e.document for e in case.expected.evidence}
        named |= set(case.expected.cite_documents) | set(case.input.scope or ())
    if isinstance(case, RoutingCase):
        named |= set(case.input.scope or ())
    out += [
        f"{case.id}: refers to {d!r}, which isn't in its documents"
        for d in named
        if d not in case.documents
    ]
    if isinstance(case, ExtractionCase | ComparisonCase):
        schema = schemas.get(case.input.schema_id)
        if schema is None:
            out.append(f"{case.id}: unknown schema {case.input.schema_id!r}")
        elif isinstance(case, ExtractionCase):
            keys = {f.key for f in schema.fields}
            given = set(case.expected.values) | set(case.expected.ambiguous)
            for item in case.expected.items:
                given |= set(item)
            out += [f"{case.id}: {k!r} isn't a field of {schema.id}" for k in given - keys]
        else:
            keys = {f.key for f in schema.fields}
            exp = case.expected
            given = set(exp.differences) | set(exp.same) | set(exp.ignore)
            out += [f"{case.id}: {k!r} isn't a field of {schema.id}" for k in given - keys]
    if isinstance(case, SecurityCase) and scenarios is not None and case.scenario not in scenarios:
        out.append(f"{case.id}: no executable scenario named {case.scenario!r}")
    if (
        isinstance(case, LearningCase)
        and learning_scenarios is not None
        and case.scenario not in learning_scenarios
    ):
        out.append(f"{case.id}: no executable learning scenario named {case.scenario!r}")
    if (
        isinstance(case, PlatformCase)
        and case.scenario is not None
        and platform_scenarios is not None
        and case.scenario not in platform_scenarios
    ):
        out.append(f"{case.id}: no executable platform scenario named {case.scenario!r}")
    if not case.documents and case.category in ("extraction", "comparison", "summarization"):
        out.append(f"{case.id}: needs at least one document")
    return out
