"""Add cached project model-object counts.

Revision ID: x8c9d0e1f2a3
Revises: w7b8c9d0e1f2
"""

from alembic import op
import sqlalchemy as sa

revision = "x8c9d0e1f2a3"
down_revision = "w7b8c9d0e1f2"
branch_labels = None
depends_on = None

EXCLUDED_TYPES = "'line','arrow','rect','circle','text','code','container','image','icon','combinedTimelineView','dbmlTableContract'"


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("model_object_count", sa.Integer(), server_default="0", nullable=False))
        batch_op.add_column(sa.Column("model_object_counted_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(sa.text(f"""
        UPDATE projects
        SET model_object_count = (
            SELECT COUNT(*) FROM model_objects
            WHERE model_objects.project_id = projects.id
              AND model_objects.deleted_at IS NULL
              AND model_objects.object_type NOT IN ({EXCLUDED_TYPES})
        ),
        model_object_counted_at = CURRENT_TIMESTAMP
    """))


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_column("model_object_counted_at")
        batch_op.drop_column("model_object_count")
