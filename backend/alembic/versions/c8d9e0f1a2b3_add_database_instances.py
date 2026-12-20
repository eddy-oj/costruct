"""add live database instances

Revision ID: c8d9e0f1a2b3
Revises: b2c3d4e5f6a7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8d9e0f1a2b3"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "database_instances",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("database_model_object_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("engine", sa.String(length=24), nullable=False),
        sa.Column("encrypted_config", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("schema_summary", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "engine IN ('postgresql', 'mysql', 'sqlite', 'sqlserver')",
            name=op.f("ck_database_instances_database_instance_engine"),
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="CASCADE", name=op.f("fk_database_instances_created_by_id_users")),
        sa.ForeignKeyConstraint(["database_model_object_id"], ["model_objects.id"], ondelete="CASCADE", name=op.f("fk_database_instances_database_model_object_id_model_objects")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=op.f("fk_database_instances_project_id_projects")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_database_instances")),
        sa.UniqueConstraint("database_model_object_id", "name", name=op.f("uq_database_instances_database_model_object_id")),
    )
    op.create_index(op.f("ix_database_instances_project_id"), "database_instances", ["project_id"])
    op.create_index(op.f("ix_database_instances_database_model_object_id"), "database_instances", ["database_model_object_id"])
    op.create_index(op.f("ix_database_instances_created_by_id"), "database_instances", ["created_by_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_database_instances_created_by_id"), table_name="database_instances")
    op.drop_index(op.f("ix_database_instances_database_model_object_id"), table_name="database_instances")
    op.drop_index(op.f("ix_database_instances_project_id"), table_name="database_instances")
    op.drop_table("database_instances")
