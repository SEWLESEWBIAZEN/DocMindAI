"""Citation source kinds (ADR 0044): cite DocuMind's product guide and plan catalog.

The same columns as data-plane revision dp0011 adds to dedicated and external
databases. ``source_kind`` says what a citation points at; ``source_ref`` is the
product guide page and the version it was cited from.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable: citations made before this revision are documents or web pages, which
    # the application tells apart by their url.
    op.add_column(
        "message_citations", sa.Column("source_kind", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "message_citations", sa.Column("source_ref", sa.String(length=300), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_message_citations_source_kind_valid"),
        "message_citations",
        "source_kind IS NULL OR source_kind IN "
        "('document', 'web', 'product_guide', 'plan_catalog')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_message_citations_source_kind_valid"), "message_citations", type_="check"
    )
    op.drop_column("message_citations", "source_ref")
    op.drop_column("message_citations", "source_kind")
