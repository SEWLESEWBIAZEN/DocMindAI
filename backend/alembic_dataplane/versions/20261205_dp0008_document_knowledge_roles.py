"""Document knowledge roles and user profile designation (ADR 0042), data plane.

Same columns as shared-database revision 0027. In a data plane, users live in the
control plane, so ``profile_user_id`` is a plain UUID without a foreign key.
No existing row changes.

Revision ID: dp0008
Revises: dp0007
Create Date: 2026-12-05 08:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "dp0008"
down_revision: str | None = "dp0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = (
    "'user_profile', 'reference_material', 'organization_knowledge', 'business_document', "
    "'legal_document', 'technical_document', 'policy_document', 'other'"
)


def upgrade() -> None:
    op.add_column("documents", sa.Column("knowledge_role", sa.String(length=32), nullable=True))
    op.add_column(
        "documents", sa.Column("knowledge_role_source", sa.String(length=8), nullable=True)
    )
    op.add_column("documents", sa.Column("knowledge_role_confidence", sa.Float(), nullable=True))
    op.add_column("documents", sa.Column("profile_user_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        op.f("ck_documents_knowledge_role_valid"),
        "documents",
        f"knowledge_role IS NULL OR knowledge_role IN ({ROLES})",
    )
    op.create_check_constraint(
        op.f("ck_documents_knowledge_role_source_valid"),
        "documents",
        "knowledge_role_source IS NULL OR knowledge_role_source IN ('auto', 'user')",
    )
    op.create_index(
        "ix_documents_workspace_id_profile_user_id",
        "documents",
        ["workspace_id", "profile_user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_documents_workspace_id_profile_user_id", table_name="documents")
    op.drop_constraint(
        op.f("ck_documents_knowledge_role_source_valid"), "documents", type_="check"
    )
    op.drop_constraint(op.f("ck_documents_knowledge_role_valid"), "documents", type_="check")
    op.drop_column("documents", "profile_user_id")
    op.drop_column("documents", "knowledge_role_confidence")
    op.drop_column("documents", "knowledge_role_source")
    op.drop_column("documents", "knowledge_role")
