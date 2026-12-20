"""add searchable version subjects and generic sign-offs

Revision ID: y9d0e1f2a3b4
Revises: x8c9d0e1f2a3
"""

from alembic import op
import sqlalchemy as sa


revision = "y9d0e1f2a3b4"
down_revision = "x8c9d0e1f2a3"
branch_labels = None
depends_on = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    ]


def upgrade() -> None:
    op.create_table(
        "project_version_subjects",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("subject_type", sa.String(length=24), nullable=False),
        sa.Column("subject_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("subject_name", sa.String(length=300), nullable=False),
        sa.Column("subject_sequence", sa.Integer(), nullable=False),
        sa.Column("change_kind", sa.String(length=16), nullable=False),
        sa.Column("access_resource_type", sa.String(length=24), nullable=True),
        sa.Column("access_resource_id", sa.Uuid(native_uuid=False), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("subject_type IN ('project', 'board', 'bpmn', 'database', 'timeline', 'document', 'activity', 'other')", name="project_version_subject_type"),
        sa.CheckConstraint("change_kind IN ('added', 'changed', 'removed')", name="project_version_subject_change_kind"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["project_versions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "subject_type", "subject_id"),
    )
    for column in ("project_id", "version_id", "subject_type", "subject_id", "access_resource_id"):
        op.create_index(f"ix_project_version_subjects_{column}", "project_version_subjects", [column])

    op.create_table(
        "version_signoff_policies",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("subject_type", sa.String(length=24), nullable=False),
        sa.Column("subject_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("signer_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("assigned_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_timestamps(),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["signer_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["assigned_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "subject_type", "subject_id", "signer_id"),
    )
    for column in ("project_id", "subject_type", "subject_id", "signer_id", "active"):
        op.create_index(f"ix_version_signoff_policies_{column}", "version_signoff_policies", [column])

    op.create_table(
        "version_subject_signoffs",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_subject_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("signer_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("status IN ('pending', 'approved', 'changes_requested')", name="version_subject_signoff_status"),
        sa.ForeignKeyConstraint(["version_subject_id"], ["project_version_subjects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["signer_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_subject_id", "signer_id"),
    )
    for column in ("version_subject_id", "signer_id", "status"):
        op.create_index(f"ix_version_subject_signoffs_{column}", "version_subject_signoffs", [column])


def downgrade() -> None:
    op.drop_table("version_subject_signoffs")
    op.drop_table("version_signoff_policies")
    op.drop_table("project_version_subjects")
