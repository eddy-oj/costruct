"""add organisation and project AI policy layers

Revision ID: 2b3c4d5e6f7a
Revises: 1a2b3c4d5e6f
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "2b3c4d5e6f7a"
down_revision: Union[str, None] = "1a2b3c4d5e6f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("organizations") as batch:
        batch.add_column(sa.Column("ai_policy", sa.JSON(), nullable=False, server_default='{"is_enabled":true,"allowed_modes":["advisor","guided","planning","agent"],"max_credit_budget":250,"allow_file_uploads":true}'))
    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.add_column(sa.Column("allowed_model_names", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("allowed_skill_ids", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("context_policy", sa.String(32), nullable=False, server_default="project_and_selection"))
        batch.add_column(sa.Column("write_policy", sa.String(32), nullable=False, server_default="governed_review"))


def downgrade() -> None:
    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.drop_column("write_policy")
        batch.drop_column("context_policy")
        batch.drop_column("allowed_skill_ids")
        batch.drop_column("allowed_model_names")
    with op.batch_alter_table("organizations") as batch:
        batch.drop_column("ai_policy")
