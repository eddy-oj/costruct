"""add structured task deliverables

Revision ID: g1b2c3d4e5f6
Revises: f6b7c8d9e0a1
"""

from collections.abc import Sequence
import sqlalchemy as sa
from alembic import op

revision: str = "g1b2c3d4e5f6"
down_revision: str | None = "f6b7c8d9e0a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("deliverables_revision", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "task_deliverables",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("task_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("external_key", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("project_document_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("bpmn_definition_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("project_version_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("repository", sa.String(length=200), nullable=True),
        sa.Column("source_revision", sa.String(length=40), nullable=True),
        sa.Column("repository_path", sa.String(length=1000), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("external_url", sa.String(length=2048), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('project_document', 'board', 'bpmn_definition', 'project_version', "
            "'repository_file', 'ci_run', 'external_url')",
            name=op.f("ck_task_deliverables_task_deliverable_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('planned', 'available', 'verified', 'superseded')",
            name=op.f("ck_task_deliverables_task_deliverable_status"),
        ),
        sa.CheckConstraint("sort_order >= 0", name=op.f("ck_task_deliverables_task_deliverable_sort_order")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_document_id"], ["project_documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["board_id"], ["boards.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["bpmn_definition_id"], ["bpmn_definitions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_version_id"], ["project_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "external_key"),
    )
    for column in (
        "project_id", "task_id", "kind", "status", "project_document_id", "board_id",
        "bpmn_definition_id", "project_version_id", "created_by_id", "updated_by_id",
    ):
        op.create_index(op.f(f"ix_task_deliverables_{column}"), "task_deliverables", [column], unique=False)


def downgrade() -> None:
    op.drop_table("task_deliverables")
    with op.batch_alter_table("tasks") as batch:
        batch.drop_column("deliverables_revision")
