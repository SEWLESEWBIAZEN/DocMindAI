"""Memory embeddings (ADR 0043): recall memories by meaning.

The same columns as control-plane revision 0028 adds to the shared database.

Revision ID: dp0010
Revises: dp0009
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "dp0010"
down_revision: str | None = "dp0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable: existing memories are embedded the next time they could be recalled.
    op.add_column("memories", sa.Column("embedding", Vector(1536), nullable=True))
    op.add_column("memories", sa.Column("embedding_model", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("memories", "embedding_model")
    op.drop_column("memories", "embedding")
