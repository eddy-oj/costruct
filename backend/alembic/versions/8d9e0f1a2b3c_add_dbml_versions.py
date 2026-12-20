"""Add immutable database-scoped DBML versions.

Revision ID: 8d9e0f1a2b3c
Revises: 7c8d9e0f1a2b
Create Date: 2026-08-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "8d9e0f1a2b3c"
down_revision: Union[str, None] = "7c8d9e0f1a2b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "dbml_versions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("database_model_object_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("version_label", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("change_reason", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("schema_snapshot", sa.JSON(), nullable=False),
        sa.Column("examples", sa.JSON(), nullable=False),
        sa.Column("table_count", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sequence > 0", name=op.f("ck_dbml_versions_dbml_version_positive_sequence")),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT", name=op.f("fk_dbml_versions_created_by_id_users")),
        sa.ForeignKeyConstraint(["database_model_object_id"], ["model_objects.id"], ondelete="CASCADE", name=op.f("fk_dbml_versions_database_model_object_id_model_objects")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=op.f("fk_dbml_versions_project_id_projects")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dbml_versions")),
        sa.UniqueConstraint("database_model_object_id", "sequence", name=op.f("uq_dbml_versions_database_model_object_id")),
    )
    op.create_index(op.f("ix_dbml_versions_project_id"), "dbml_versions", ["project_id"])
    op.create_index(op.f("ix_dbml_versions_database_model_object_id"), "dbml_versions", ["database_model_object_id"])
    op.create_index(op.f("ix_dbml_versions_created_by_id"), "dbml_versions", ["created_by_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_dbml_versions_created_by_id"), table_name="dbml_versions")
    op.drop_index(op.f("ix_dbml_versions_database_model_object_id"), table_name="dbml_versions")
    op.drop_index(op.f("ix_dbml_versions_project_id"), table_name="dbml_versions")
    op.drop_table("dbml_versions")
