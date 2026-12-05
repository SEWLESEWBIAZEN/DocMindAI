"""Safe reads of ``workspaces.web_search_enabled`` before migration 0025."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from documind.infrastructure.database.models import Workspace

_MIGRATE_HINT = (
    "Apply control-plane migration 0025 (workspaces.web_search_enabled), e.g. "
    "`docker compose run --rm migrate` or `alembic upgrade head`."
)


async def read_web_search_enabled(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    """Return the toggle, or False when the column is not migrated yet.

    Uses a savepoint so a missing-column error does not abort the outer
    request transaction (chat load / workspace resolve).
    """
    try:
        async with session.begin_nested():
            value = await session.scalar(
                select(Workspace.web_search_enabled).where(Workspace.id == workspace_id)
            )
            return bool(value)
    except ProgrammingError:
        return False


def migration_required_message() -> str:
    return (
        "Web search settings need a database migration before they can be changed. "
        + _MIGRATE_HINT
    )
