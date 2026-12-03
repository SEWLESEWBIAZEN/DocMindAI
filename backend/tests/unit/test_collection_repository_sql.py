"""Collections list SQL must not require document_collections.kind (Sign M1)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql

from documind.infrastructure.database.models import DocumentCollection, DocumentCollectionItem
from documind.infrastructure.database.repositories.documents import _COLLECTION_READ
from documind.infrastructure.database.repositories.visibility import collection_visible


def _list_sql(*, viewer: uuid.UUID | None) -> str:
    workspace_id = uuid.uuid4()
    count = (
        select(func.count())
        .where(
            DocumentCollectionItem.collection_id == DocumentCollection.id,
            DocumentCollectionItem.workspace_id == workspace_id,
        )
        .correlate(DocumentCollection)
        .scalar_subquery()
    )
    stmt = (
        select(DocumentCollection, count)
        .options(_COLLECTION_READ)
        .where(DocumentCollection.workspace_id == workspace_id, collection_visible(viewer))
        .order_by(func.lower(DocumentCollection.name))
    )
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_list_with_counts_sql_omits_kind_column() -> None:
    sql = _list_sql(viewer=None)
    assert "document_collections.kind" not in sql
    assert "document_collections.name" in sql
    assert "document_collections.restricted" in sql


def test_list_with_counts_sql_omits_kind_for_members() -> None:
    sql = _list_sql(viewer=uuid.uuid4())
    assert "document_collections.kind" not in sql
    assert "collection_members" in sql
