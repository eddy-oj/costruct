"""add board guide content digest

Revision ID: c1d2e3f4a5b6
Revises: a1f2b3c4d5e6
"""
from __future__ import annotations

import hashlib

from alembic import op
import sqlalchemy as sa


revision = "c1d2e3f4a5b6"
down_revision = "a1f2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("project_documents") as batch:
        batch.add_column(sa.Column("content_digest", sa.String(length=64), nullable=False, server_default=""))

    connection = op.get_bind()
    documents = sa.table(
        "project_documents",
        sa.column("id"),
        sa.column("content"),
        sa.column("content_digest"),
    )
    rows = connection.execute(sa.select(documents.c.id, documents.c.content)).all()
    for document_id, content in rows:
        digest = hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()
        connection.execute(
            documents.update().where(documents.c.id == document_id).values(content_digest=digest)
        )


def downgrade() -> None:
    with op.batch_alter_table("project_documents") as batch:
        batch.drop_column("content_digest")
