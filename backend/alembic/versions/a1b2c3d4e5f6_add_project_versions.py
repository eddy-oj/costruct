"""add diff-backed project versions

Revision ID: a1b2c3d4e5f6
Revises: f7a8b9c0d1e2
Create Date: 2026-08-16 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "f7a8b9c0d1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_versions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("parent_version_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("base_version_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("artifact_kind", sa.String(length=16), nullable=False),
        sa.Column("trigger_reason", sa.String(length=40), nullable=False),
        sa.Column("chain_length", sa.Integer(), nullable=False),
        sa.Column("accumulated_diff_bytes", sa.Integer(), nullable=False),
        sa.Column("full_state_bytes", sa.Integer(), nullable=False),
        sa.Column("diff_bytes", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("artifact_kind IN ('snapshot', 'diff')", name=op.f("ck_project_versions_project_version_artifact_kind")),
        sa.ForeignKeyConstraint(["base_version_id"], ["project_versions.id"], name=op.f("fk_project_versions_base_version_id_project_versions"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], name=op.f("fk_project_versions_created_by_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_version_id"], ["project_versions.id"], name=op.f("fk_project_versions_parent_version_id_project_versions"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name=op.f("fk_project_versions_project_id_projects"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_versions")),
        sa.UniqueConstraint("project_id", "sequence", name=op.f("uq_project_versions_project_id")),
    )
    op.create_index(op.f("ix_project_versions_base_version_id"), "project_versions", ["base_version_id"], unique=False)
    op.create_index(op.f("ix_project_versions_created_by_id"), "project_versions", ["created_by_id"], unique=False)
    op.create_index(op.f("ix_project_versions_parent_version_id"), "project_versions", ["parent_version_id"], unique=False)
    op.create_index(op.f("ix_project_versions_project_id"), "project_versions", ["project_id"], unique=False)

    op.create_table(
        "project_version_artifacts",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("payload_type", sa.String(length=16), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("raw_byte_count", sa.Integer(), nullable=False),
        sa.Column("compressed_byte_count", sa.Integer(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("payload_type IN ('state', 'diff')", name=op.f("ck_project_version_artifacts_project_version_payload_type")),
        sa.ForeignKeyConstraint(["version_id"], ["project_versions.id"], name=op.f("fk_project_version_artifacts_version_id_project_versions"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_version_artifacts")),
    )
    op.create_index(op.f("ix_project_version_artifacts_version_id"), "project_version_artifacts", ["version_id"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_project_version_artifacts_version_id"), table_name="project_version_artifacts")
    op.drop_table("project_version_artifacts")
    op.drop_index(op.f("ix_project_versions_project_id"), table_name="project_versions")
    op.drop_index(op.f("ix_project_versions_parent_version_id"), table_name="project_versions")
    op.drop_index(op.f("ix_project_versions_created_by_id"), table_name="project_versions")
    op.drop_index(op.f("ix_project_versions_base_version_id"), table_name="project_versions")
    op.drop_table("project_versions")
