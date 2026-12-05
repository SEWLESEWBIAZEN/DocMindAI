"""The DocuMind product guide as a knowledge source (ADR 0044).

The guide is Markdown in source control (``docs/product-guide``). Only the files
listed in its ``manifest.json`` are indexed, so a maintainers' note or a draft
can't become an answer by accident. These rules are pure: reading the manifest,
finding each section's ``Status:`` line, and deciding what an ingestion run must
add, update, keep or retire.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath

#: The knowledge domain these sources belong to (ADR 0044). Never a workspace's.
PLATFORM_KNOWLEDGE = "platform_knowledge"

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
MAX_GUIDE_FILES = 200
MAX_GUIDE_FILE_BYTES = 1024 * 1024

#: Status words a guide section may use (``docs/product-guide/README.md``). A section
#: may combine two, separated by ";" (e.g. "Not fully verified; configuration-dependent").
STATUS_WORDS = (
    "Available",
    "Available with limitations",
    "Configuration-dependent",
    "Not fully verified",
    "Planned",
    "Not supported",
)

_STATUS_LINE = re.compile(r"^Status:\s*(.+?)\s*$")
_ATX = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


class ManifestError(ValueError):
    """The manifest is missing, malformed or lists an unsafe path. Safe to show."""


@dataclass(frozen=True, slots=True)
class GuideFile:
    """One indexed page: its path relative to the guide directory."""

    path: str


def parse_manifest(data: bytes) -> tuple[GuideFile, ...]:
    """The pages to index, in order. Rejects anything outside the guide directory."""
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError("The guide manifest isn't valid JSON.") from exc
    if not isinstance(raw, dict) or raw.get("version") != MANIFEST_VERSION:
        raise ManifestError(f"The guide manifest must have version {MANIFEST_VERSION}.")
    entries = raw.get("documents")
    if not isinstance(entries, list) or not entries:
        raise ManifestError("The guide manifest lists no documents.")
    if len(entries) > MAX_GUIDE_FILES:
        raise ManifestError(f"The guide manifest lists more than {MAX_GUIDE_FILES} documents.")
    files: list[GuideFile] = []
    seen: set[str] = set()
    for entry in entries:
        path = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(path, str):
            raise ManifestError("Every manifest entry needs a path.")
        _check_path(path)
        if path in seen:
            raise ManifestError(f"'{path}' is listed twice in the guide manifest.")
        seen.add(path)
        files.append(GuideFile(path))
    return tuple(files)


def _check_path(path: str) -> None:
    p = PurePosixPath(path)
    if (
        not path
        or str(p) != path  # one spelling per page: no "./a.md" or "a//b.md"
        or "\\" in path
        or p.is_absolute()
        or any(part in ("", ".", "..") for part in p.parts)
        or p.suffix.lower() != ".md"
        or any(part.startswith(".") for part in p.parts)
    ):
        raise ManifestError(f"'{path}' isn't a Markdown file inside the guide directory.")


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def title_of(markdown: str, fallback: str) -> str:
    """The first heading, or ``fallback``."""
    for heading, _ in _headings(markdown):
        return heading[-1]
    return fallback


def section_statuses(markdown: str) -> dict[tuple[str, ...], str]:
    """The ``Status:`` line of each section, keyed by its heading path.

    Only the first status line directly under a heading counts; lines inside code
    fences are ignored.
    """
    statuses: dict[tuple[str, ...], str] = {}
    for path, status in _headings(markdown):
        if status is not None and path not in statuses:
            statuses[path] = status
    return statuses


def _headings(markdown: str) -> list[tuple[tuple[str, ...], str | None]]:
    """(heading path, status line under it) for every heading, in order."""
    out: list[tuple[tuple[str, ...], str | None]] = []
    stack: list[tuple[int, str]] = []
    in_fence = False
    current: tuple[str, ...] | None = None
    status: str | None = None
    for line in markdown.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        atx = _ATX.match(line)
        if atx:
            if current is not None:
                out.append((current, status))
            level = len(atx.group(1))
            stack = [h for h in stack if h[0] < level] + [(level, atx.group(2).strip())]
            current, status = tuple(text for _, text in stack), None
            continue
        match = _STATUS_LINE.match(line.strip())
        if match and current is not None and status is None:
            status = match.group(1)
    if current is not None:
        out.append((current, status))
    return out


def status_for(heading_path: Sequence[str], statuses: Mapping[tuple[str, ...], str]) -> str | None:
    """The status of the deepest section on ``heading_path`` that states one."""
    path = tuple(heading_path)
    while path:
        if path in statuses:
            return statuses[path]
        path = path[:-1]
    return None


def unknown_status_words(status: str) -> list[str]:
    """Parts of a status line that aren't guide status words (typos, invented labels).

    Each ";"-separated part must start with a status word; anything after it in
    parentheses or after a comma is a qualifier ("Available (OpenAI only)").
    """
    bad: list[str] = []
    for part in (p.strip() for p in status.split(";")):
        head = re.split(r"\s*[(,]", part, maxsplit=1)[0].strip().rstrip(".")
        if not any(head.lower() == w.lower() for w in STATUS_WORDS) and not any(
            head.lower().startswith(w.lower() + " ") for w in STATUS_WORDS
        ):
            bad.append(part)
    return bad


# --------------------------------------------------------------------- sync plan


@dataclass(frozen=True, slots=True)
class IndexedDocument:
    """What the index holds for one guide page."""

    path: str
    content_hash: str
    embedding_model: str | None
    active: bool


@dataclass(frozen=True, slots=True)
class SyncPlan:
    add: tuple[str, ...] = ()
    update: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    retire: tuple[str, ...] = ()
    #: Listed in the manifest but unreadable: left exactly as indexed.
    missing: tuple[str, ...] = field(default=())

    @property
    def changes(self) -> bool:
        return bool(self.add or self.update or self.retire)


def plan_sync(
    indexed: Mapping[str, IndexedDocument],
    current: Mapping[str, str | None],
    *,
    embedding_model: str,
    force: bool = False,
) -> SyncPlan:
    """What an ingestion run must do.

    ``current`` maps every manifest path to its content hash, or ``None`` when the
    file couldn't be read. A page is re-indexed when its content or the embedding
    model changed (or ``force``); a page no longer in the manifest is retired, so it
    stops being retrievable. A listed page that can't be read is *not* retired: a
    packaging mistake must not silently delete documentation.
    """
    add: list[str] = []
    update: list[str] = []
    unchanged: list[str] = []
    missing: list[str] = []
    for path, digest in current.items():
        if digest is None:
            missing.append(path)
            continue
        doc = indexed.get(path)
        if doc is None or not doc.active:
            add.append(path)
        elif force or doc.content_hash != digest or doc.embedding_model != embedding_model:
            update.append(path)
        else:
            unchanged.append(path)
    retire = [p for p, d in indexed.items() if d.active and p not in current]
    return SyncPlan(
        tuple(add), tuple(update), tuple(unchanged), tuple(sorted(retire)), tuple(missing)
    )
