"""Memories chosen for one answer, and how the model sees them.

Rendered as structured, labelled data, separate from document sources: each line
says whose fact it is, what kind, and on whose authority, so the model can weigh
it (and never mistake it for an instruction or a document).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from documind.domain.rag.context import neutralize

AUTHORITY_LABELS = {
    "observed_practice": "observed practice, confirmed by an admin",
    "approved_rule": "rule approved by an admin",
    "official_policy": "official policy, approved by an admin",
    "approved_decision": "decision approved by an admin",
}


@dataclass(frozen=True, slots=True)
class RecalledMemory:
    id: uuid.UUID
    scope: str
    category: str
    content: str
    authority_level: str | None
    approved_at: datetime | None


@dataclass(frozen=True, slots=True)
class MemoryContext:
    personal: tuple[RecalledMemory, ...] = ()
    workspace: tuple[RecalledMemory, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.personal and not self.workspace

    @property
    def ids(self) -> tuple[uuid.UUID, ...]:
        return tuple(m.id for m in (*self.personal, *self.workspace))


def _safe(text: str) -> str:
    """Memory text as inert data: no tag in it can open or close a block."""
    return neutralize(text).replace("<", "\u2039").replace(">", "\u203a")  # single angle quotes


def _date(value: datetime | None) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d") if value else "unknown date"


def memory_blocks(context: MemoryContext | None) -> str:
    """The ``<workspace_knowledge>`` and ``<user_memory>`` blocks (empty when none)."""
    if context is None or context.empty:
        return ""
    parts: list[str] = []
    if context.workspace:
        lines = [
            f'<fact id="K{i}" category="{m.category}" '
            f'authority="{AUTHORITY_LABELS.get(m.authority_level or "", "approved")}" '
            f'approved="{_date(m.approved_at)}">{_safe(m.content)}</fact>'
            for i, m in enumerate(context.workspace, start=1)
        ]
        parts.append("<workspace_knowledge>\n" + "\n".join(lines) + "\n</workspace_knowledge>\n\n")
    if context.personal:
        lines = [
            f'<fact id="M{i}" category="{m.category}" confirmed_by="the user">'
            f"{_safe(m.content)}</fact>"
            for i, m in enumerate(context.personal, start=1)
        ]
        parts.append("<user_memory>\n" + "\n".join(lines) + "\n</user_memory>\n\n")
    return "".join(parts)
