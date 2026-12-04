"""Web-grounded answers and citation URLs in the shared database.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-04 07:00:00.000000+00:00

Data-plane revision dp0007 made these changes for dedicated and external
databases only, so on the shared database saving any answer failed
(``column "url" of relation "message_citations" does not exist``). This applies
the same two changes here. ``IF NOT EXISTS`` keeps it safe on a database where
the column was added by hand.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE message_citations ADD COLUMN IF NOT EXISTS url VARCHAR(2000)")
    op.drop_constraint(op.f("ck_messages_answer_status_valid"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_answer_status_valid"),
        "messages",
        "answer_status IS NULL OR answer_status IN "
        "('grounded', 'insufficient_context', 'web_grounded')",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE messages SET answer_status = 'insufficient_context' "
        "WHERE answer_status = 'web_grounded'"
    )
    op.drop_constraint(op.f("ck_messages_answer_status_valid"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_answer_status_valid"),
        "messages",
        "answer_status IS NULL OR answer_status IN ('grounded', 'insufficient_context')",
    )
    op.drop_column("message_citations", "url")
