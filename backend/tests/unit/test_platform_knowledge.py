"""Platform knowledge (ADR 0044): the guide's manifest, status lines and sync plan,
and checks that the repository's product guide is fit to be indexed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from documind.application.platform_knowledge.ingestion import (
    IngestionReport,
    Outcome,
    resolve_guide_dir,
)
from documind.domain.platform_knowledge.guide import (
    MANIFEST_NAME,
    STATUS_WORDS,
    IndexedDocument,
    ManifestError,
    content_hash,
    parse_manifest,
    plan_sync,
    section_statuses,
    status_for,
    title_of,
    unknown_status_words,
)
from documind.infrastructure.database.dataplane import DATA_PLANE_TABLES
from documind.infrastructure.database.models.platform_knowledge import (
    PlatformKnowledgeChunk,
    PlatformKnowledgeDocument,
    PlatformKnowledgeRun,
)

REPO_GUIDE = Path(__file__).resolve().parents[3] / "docs" / "product-guide"
PK_TABLES = (PlatformKnowledgeDocument, PlatformKnowledgeChunk, PlatformKnowledgeRun)


def manifest(*paths: object, version: int = 1) -> bytes:
    return json.dumps({"version": version, "documents": [{"path": p} for p in paths]}).encode()


# ------------------------------------------------------------------- manifest


def test_manifest_lists_pages_in_order() -> None:
    files = parse_manifest(manifest("a.md", "sub/b.md"))
    assert [f.path for f in files] == ["a.md", "sub/b.md"]


@pytest.mark.parametrize(
    "path",
    [
        "../secrets.md",
        "/etc/passwd.md",
        "sub/../../x.md",
        "notes.txt",
        ".hidden.md",
        "drafts/.wip.md",
        "a\\b.md",
        "",
        "./a.md",
        "sub//a.md",
    ],
)
def test_manifest_rejects_paths_outside_the_guide(path: str) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(manifest(path))


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        manifest("a.md", version=2),
        json.dumps({"version": 1, "documents": []}).encode(),
        json.dumps({"version": 1}).encode(),
        json.dumps({"version": 1, "documents": [{"nopath": "a.md"}]}).encode(),
        manifest("a.md", "a.md"),
        json.dumps([1, 2]).encode(),
    ],
)
def test_manifest_rejects_malformed_input(data: bytes) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_manifest_limits_the_number_of_pages() -> None:
    with pytest.raises(ManifestError):
        parse_manifest(manifest(*(f"p{i}.md" for i in range(201))))


# --------------------------------------------------------------- status lines

PAGE = """# Signing

Intro.

## Signing a PDF

Status: Not fully verified; Configuration-dependent

Text.

### Certificates

More text.

```
## Not a heading
Status: Planned
```

## Reminders

Some words first.
Status: Planned
Status: Available

# Other
"""


def test_title_is_the_first_heading() -> None:
    assert title_of(PAGE, "x.md") == "Signing"
    assert title_of("no headings", "x.md") == "x.md"


def test_section_statuses_take_the_first_line_and_ignore_code() -> None:
    statuses = section_statuses(PAGE)
    assert statuses == {
        ("Signing", "Signing a PDF"): "Not fully verified; Configuration-dependent",
        ("Signing", "Reminders"): "Planned",
    }


def test_status_is_inherited_from_the_nearest_section() -> None:
    statuses = section_statuses(PAGE)
    assert status_for(("Signing", "Signing a PDF", "Certificates"), statuses) == (
        "Not fully verified; Configuration-dependent"
    )
    assert status_for(("Signing",), statuses) is None
    assert status_for(("Other",), statuses) is None
    assert status_for((), statuses) is None


@pytest.mark.parametrize(
    "status",
    [
        "Available",
        "Available with limitations",
        "Not fully verified; configuration-dependent",
        "Available (OpenAI only)",
        "Available, for owners",
        "Planned.",
    ],
)
def test_known_status_words_pass(status: str) -> None:
    assert unknown_status_words(status) == []


@pytest.mark.parametrize("status", ["Production ready", "Beta", "Availble", "Verified"])
def test_unknown_status_words_are_reported(status: str) -> None:
    assert unknown_status_words(status) == [status]


# ------------------------------------------------------------------ sync plan


def doc(
    path: str, digest: str, model: str | None = "m1", *, active: bool = True
) -> IndexedDocument:
    return IndexedDocument(path, digest, model, active)


def test_plan_adds_updates_keeps_and_retires() -> None:
    indexed = {
        "same.md": doc("same.md", "h1"),
        "edited.md": doc("edited.md", "old"),
        "dropped.md": doc("dropped.md", "h3"),
        "gone-before.md": doc("gone-before.md", "h4", active=False),
    }
    plan = plan_sync(
        indexed,
        {"same.md": "h1", "edited.md": "new", "new.md": "h5"},
        embedding_model="m1",
    )
    assert plan.add == ("new.md",)
    assert plan.update == ("edited.md",)
    assert plan.unchanged == ("same.md",)
    assert plan.retire == ("dropped.md",)  # already-retired pages aren't retired again
    assert plan.changes


def test_plan_with_nothing_to_do() -> None:
    plan = plan_sync({"a.md": doc("a.md", "h")}, {"a.md": "h"}, embedding_model="m1")
    assert not plan.changes
    assert plan.unchanged == ("a.md",)


def test_a_missing_file_is_kept_not_retired() -> None:
    plan = plan_sync({"a.md": doc("a.md", "h")}, {"a.md": None}, embedding_model="m1")
    assert plan.missing == ("a.md",)
    assert not plan.changes


def test_a_new_embedding_model_reindexes_everything() -> None:
    plan = plan_sync({"a.md": doc("a.md", "h", "m1")}, {"a.md": "h"}, embedding_model="m2")
    assert plan.update == ("a.md",)


def test_force_reindexes_unchanged_pages() -> None:
    plan = plan_sync({"a.md": doc("a.md", "h")}, {"a.md": "h"}, embedding_model="m1", force=True)
    assert plan.update == ("a.md",)


def test_a_retired_page_listed_again_is_added() -> None:
    plan = plan_sync({"a.md": doc("a.md", "h", active=False)}, {"a.md": "h"}, embedding_model="m1")
    assert plan.add == ("a.md",)


def test_content_hash_is_sha256() -> None:
    assert content_hash(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        ("succeeded", 0),
        ("unchanged", 0),
        ("dry_run", 0),
        ("partial", 1),
        ("failed", 2),
        ("busy", 2),
    ],
)
def test_report_exit_codes(outcome: Outcome, code: int) -> None:
    report = IngestionReport(outcome=outcome, guide_dir=None, embedding_model="m")
    assert report.exit_code == code


# ------------------------------------------------- the repository's own guide


def test_the_repository_guide_is_found_without_configuration() -> None:
    found = resolve_guide_dir(None)
    assert found is not None
    assert (found / MANIFEST_NAME).is_file()


def test_the_repository_guide_manifest_is_valid_and_complete() -> None:
    files = parse_manifest((REPO_GUIDE / MANIFEST_NAME).read_bytes())
    listed = {f.path for f in files}
    for path in listed:
        assert (REPO_GUIDE / path).is_file(), path
    # The maintainers' README is never indexed; every other page is.
    assert "README.md" not in listed
    on_disk = {p.name for p in REPO_GUIDE.glob("*.md")} - {"README.md"}
    assert on_disk == listed


def test_every_status_line_in_the_guide_uses_the_status_words() -> None:
    files = parse_manifest((REPO_GUIDE / MANIFEST_NAME).read_bytes())
    problems: list[str] = []
    for f in files:
        for heading, status in section_statuses((REPO_GUIDE / f.path).read_text()).items():
            for bad in unknown_status_words(status):
                problems.append(f"{f.path} {' > '.join(heading)}: {bad!r}")
    assert problems == [], f"use one of {STATUS_WORDS}"


def test_the_guide_states_no_prices() -> None:
    """Prices come from the plan catalog at answer time (ADR 0044), never the guide."""
    files = parse_manifest((REPO_GUIDE / MANIFEST_NAME).read_bytes())
    for f in files:
        text = (REPO_GUIDE / f.path).read_text()
        for currency in ("$", "€", "£"):
            assert currency not in text, f.path


# ---------------------------------------------------------- isolation by design


def test_platform_knowledge_tables_have_no_workspace_column() -> None:
    for model in PK_TABLES:
        columns = set(model.__table__.columns.keys())
        assert not {"workspace_id", "organization_id", "owner_id", "user_id"} & columns, (
            model.__tablename__
        )


def test_platform_knowledge_is_never_part_of_a_data_plane() -> None:
    assert not {m.__tablename__ for m in PK_TABLES} & set(DATA_PLANE_TABLES)


def test_no_http_route_administers_platform_knowledge() -> None:
    """Ingestion is an operator command only: no API route can reach it."""
    from documind.main import create_app

    app = create_app()
    paths = [getattr(r, "path", "") for r in app.routes]
    assert not [p for p in paths if "platform-knowledge" in p or "platform_knowledge" in p]
