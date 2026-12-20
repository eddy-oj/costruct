"""Add governed release metadata to project versions.

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, None] = "d8e9f0a1b2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("project_versions") as batch_op:
        batch_op.add_column(
            sa.Column("release_status", sa.String(length=16), nullable=False, server_default="unreleased")
        )
        batch_op.add_column(sa.Column("release_notes", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("released_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("released_by_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_project_versions_project_version_release_status"),
            "release_status IN ('unreleased', 'released', 'withdrawn')",
        )
        batch_op.create_foreign_key(
            op.f("fk_project_versions_released_by_id_users"),
            "users",
            ["released_by_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index(op.f("ix_project_versions_release_status"), ["release_status"])
        batch_op.create_index(op.f("ix_project_versions_released_by_id"), ["released_by_id"])


def downgrade() -> None:
    with op.batch_alter_table("project_versions") as batch_op:
        batch_op.drop_index(op.f("ix_project_versions_released_by_id"))
        batch_op.drop_index(op.f("ix_project_versions_release_status"))
        batch_op.drop_constraint(op.f("fk_project_versions_released_by_id_users"), type_="foreignkey")
        batch_op.drop_constraint(op.f("ck_project_versions_project_version_release_status"), type_="check")
        batch_op.drop_column("released_by_id")
        batch_op.drop_column("released_at")
        batch_op.drop_column("release_notes")
        batch_op.drop_column("release_status")
