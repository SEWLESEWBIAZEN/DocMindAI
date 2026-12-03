"""Workspace toggle: allow AI web search when documents lack an answer.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-03 08:50:00.000000+00:00

Apply with the control-plane migrate job, e.g. ``docker compose run --rm migrate``
or ``alembic upgrade head``. Until this runs, the app omits the column from
ordinary Workspace reads (deferred) and treats the toggle as off.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "web_search_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "web_search_enabled")
