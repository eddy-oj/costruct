"""Cover the latest saved BPMN edit lookup within each project."""
from alembic import op

revision = "m0b1c2d3e4f5"
down_revision = "l9a0b1c2d3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_bpmn_draft_project_heads", "bpmn_draft_edits",
        ["project_id", "definition_id", "board_revision"],
    )


def downgrade() -> None:
    op.drop_index("ix_bpmn_draft_project_heads", table_name="bpmn_draft_edits")
