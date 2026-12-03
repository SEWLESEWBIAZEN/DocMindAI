"""Allow web_grounded answers and optional citation URLs.

Revision ID: dp0007
Revises: dp0006
Create Date: 2026-12-03 08:50:00.000000+00:00

Apply with dataplane migrate (``docker compose run --rm migrate`` /
``documind-manage dataplanes migrate``). Until this runs, chat citation
SELECTs omit ``url`` (deferred + load_only) so Ask still loads.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "dp0007"
down_revision: str | None = "dp0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_messages_answer_status_valid"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_answer_status_valid"),
        "messages",
        "answer_status IS NULL OR answer_status IN "
        "('grounded', 'insufficient_context', 'web_grounded')",
    )
    op.add_column("message_citations", sa.Column("url", sa.String(length=2000), nullable=True))


def downgrade() -> None:
    op.drop_column("message_citations", "url")
    op.drop_constraint(op.f("ck_messages_answer_status_valid"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_answer_status_valid"),
        "messages",
        "answer_status IS NULL OR answer_status IN ('grounded', 'insufficient_context')",
    )
