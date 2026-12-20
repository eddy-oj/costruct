"""expand paid version history

Revision ID: h3d4e5f6a7b8
Revises: h2c3d4e5f6a7
"""

from alembic import op
import sqlalchemy as sa


revision = "h3d4e5f6a7b8"
down_revision = "h2c3d4e5f6a7"
branch_labels = None
depends_on = None


def _set_history_limit(plan_key: str, limit: int) -> None:
    tiers = sa.table(
        "subscription_tiers",
        sa.column("ref_name", sa.String()),
        sa.column("max_historical_model_count", sa.Integer()),
    )
    op.execute(
        tiers.update()
        .where(tiers.c.ref_name == plan_key)
        .values(max_historical_model_count=limit)
    )


def upgrade() -> None:
    _set_history_limit("pro", 100)
    _set_history_limit("team", 200)


def downgrade() -> None:
    _set_history_limit("pro", 50)
    _set_history_limit("team", 50)
