"""Whose profile is it? Resolving the asker's profile documents (ADR 0042).

A workspace can hold many CVs: the asker's, colleagues', candidates'. Only
documents that describe the *asker* may be used as their profile. In order:

1. **designated**: documents the asker marked as their own profile. This is the
   only fully trusted link between a person and a document.
2. **probable**: no designation, but exactly one profile-like document (classified
   ``user_profile`` with enough confidence, not designated by anyone else) that
   either names the person the asker says they are ("I am …"), or, in the asker's
   *personal* workspace, is the only one they uploaded. The answer says it is
   assuming this, and the user is told how to confirm it.
3. **ambiguous**: several candidates and nothing to choose between them. None is
   used; the model asks.
4. **missing**: nothing that describes the asker.

The candidates come from a query with the asker's own visibility filter, so a
document they can't read (another workspace, a restricted collection) can never
be chosen. Every other profile-like document is excluded from "supporting
material" for personal questions, so a colleague's CV can't be mistaken for
advice or for the asker's history. In shared channels (``public_only``) personal
profiles are never used.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from documind.domain.identity.policies import WorkspaceContext, WorkspaceKind
from documind.domain.rag.knowledge import REVIEW_THRESHOLD, KnowledgeRole
from documind.infrastructure.database.repositories.retrieval import KnowledgeDocument

ProfileStatus = Literal["designated", "probable", "ambiguous", "missing", "unavailable"]


@dataclass(frozen=True, slots=True)
class ProfileResolution:
    status: ProfileStatus
    document_ids: tuple[uuid.UUID, ...] = ()
    titles: tuple[str, ...] = ()
    #: Profile-like documents that are *not* the asker's: never supporting material
    #: for a personal question.
    excluded: frozenset[uuid.UUID] = frozenset()
    #: Plain-language notes for the model (no document text).
    notes: tuple[str, ...] = ()
    candidates: tuple[str, ...] = field(default=())


def _is_profile_like(d: KnowledgeDocument) -> bool:
    if d.knowledge_role != KnowledgeRole.USER_PROFILE.value:
        return False
    return d.role_source == "user" or (d.role_confidence or 0.0) >= REVIEW_THRESHOLD


def _names(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[\w'\u2019-]+", text)}


def mentions_name(text: str, name: str) -> bool:
    """Every part of ``name`` appears as a word in ``text`` (case-insensitive)."""
    parts = _names(name)
    return bool(parts) and parts <= _names(text)


async def resolve_profile(
    ctx: WorkspaceContext,
    documents: Sequence[KnowledgeDocument],
    *,
    stated_name: str | None,
    opening_text: Callable[[uuid.UUID], Awaitable[str]],
) -> ProfileResolution:
    """The asker's profile documents among ``documents`` (already access-filtered)."""
    profile_like = {d.id for d in documents if _is_profile_like(d) or d.profile_user_id}
    if ctx.public_only:
        return ProfileResolution(
            "unavailable",
            excluded=frozenset(profile_like),
            notes=(
                "Personal profiles are not used in shared channels; answer without the "
                "user's personal background.",
            ),
        )
    mine = [d for d in documents if d.profile_user_id == ctx.user_id]
    if mine:
        ids = tuple(d.id for d in mine)
        return ProfileResolution(
            "designated",
            ids,
            tuple(d.title for d in mine),
            excluded=frozenset(profile_like - set(ids)),
        )
    candidates = [d for d in documents if d.profile_user_id is None and _is_profile_like(d)]
    chosen: KnowledgeDocument | None = None
    if stated_name and candidates:
        named = [d for d in candidates if mentions_name(await opening_text(d.id), stated_name)]
        if len(named) == 1:
            chosen = named[0]
    elif ctx.workspace_kind == WorkspaceKind.PERSONAL:
        own = [d for d in candidates if d.uploaded_by_user_id == ctx.user_id]
        if len(own) == 1 and len(candidates) == 1:
            chosen = own[0]
    if chosen is not None:
        return ProfileResolution(
            "probable",
            (chosen.id,),
            (chosen.title,),
            excluded=frozenset(profile_like - {chosen.id}),
            notes=(
                f"No document is marked as the user's profile. '{chosen.title}' appears to "
                "describe the user, so it is used as their profile; say briefly that you are "
                "assuming this.",
            ),
        )
    if candidates:
        titles = tuple(d.title for d in candidates[:5])
        return ProfileResolution(
            "ambiguous",
            excluded=frozenset(profile_like),
            notes=(
                "No document is marked as the user's profile, and it is not clear which, if "
                "any, of these profile documents describes the user: "
                + "; ".join(f"'{t}'" for t in titles)
                + ". Do not assume one is theirs; ask, or answer without personal details.",
            ),
            candidates=titles,
        )
    return ProfileResolution(
        "missing",
        excluded=frozenset(profile_like),
        notes=(
            "No document describing the user (such as a CV or profile) is available. Do not "
            "invent personal details; say which background information would change the "
            "answer.",
        ),
    )
