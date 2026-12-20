"""add the platform support assistant model

Revision ID: 8b9c0d1e2f3a
Revises: 7a8b9c0d1e2f
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "8b9c0d1e2f3a"
down_revision: Union[str, None] = "7a8b9c0d1e2f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_platform_configurations",
        sa.Column(
            "support_model_name",
            sa.String(length=120),
            nullable=False,
            server_default="gpt-5.6-luna",
        ),
    )


def downgrade() -> None:
    op.drop_column("ai_platform_configurations", "support_model_name")
