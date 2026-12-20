"""add timeline dependencies

Revision ID: a9c1f2e3d4b5
Revises: 78a8534745ec
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9c1f2e3d4b5"
down_revision: str | None = "78a8534745ec"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "timeline_dependencies",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("timeline_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("predecessor_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("successor_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("dependency_type", sa.String(length=32), nullable=False),
        sa.Column("lag_days", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("predecessor_id != successor_id", name=op.f("ck_timeline_dependencies_different_endpoints")),
        sa.ForeignKeyConstraint(["predecessor_id"], ["timeline_tasks.id"], name=op.f("fk_timeline_dependencies_predecessor_id_timeline_tasks"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["successor_id"], ["timeline_tasks.id"], name=op.f("fk_timeline_dependencies_successor_id_timeline_tasks"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["timeline_id"], ["timelines.id"], name=op.f("fk_timeline_dependencies_timeline_id_timelines"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_timeline_dependencies")),
        sa.UniqueConstraint("timeline_id", "predecessor_id", "successor_id", name=op.f("uq_timeline_dependencies_timeline_id")),
    )
    op.create_index(op.f("ix_timeline_dependencies_predecessor_id"), "timeline_dependencies", ["predecessor_id"], unique=False)
    op.create_index(op.f("ix_timeline_dependencies_successor_id"), "timeline_dependencies", ["successor_id"], unique=False)
    op.create_index(op.f("ix_timeline_dependencies_timeline_id"), "timeline_dependencies", ["timeline_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_timeline_dependencies_timeline_id"), table_name="timeline_dependencies")
    op.drop_index(op.f("ix_timeline_dependencies_successor_id"), table_name="timeline_dependencies")
    op.drop_index(op.f("ix_timeline_dependencies_predecessor_id"), table_name="timeline_dependencies")
    op.drop_table("timeline_dependencies")
