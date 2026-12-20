"""Stop offering the Individual plan.

Team costs the same per editor and starts at one editor, so Individual is
hidden from the public catalogue and can no longer be bought. Its rows stay
so any existing subscription keeps resolving.

Revision ID: w0f1a2b3c4d5
Revises: v9e0f1a2b3c4
"""

from __future__ import annotations

from alembic import op

revision = "w0f1a2b3c4d5"
down_revision = "v9e0f1a2b3c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE subscription_tiers SET is_public = false WHERE ref_name = 'pro'")
    op.execute("UPDATE subscription_prices SET is_public = false WHERE plan_key = 'pro'")


def downgrade() -> None:
    op.execute("UPDATE subscription_tiers SET is_public = true WHERE ref_name = 'pro'")
    op.execute(
        "UPDATE subscription_prices SET is_public = true "
        "WHERE plan_key = 'pro' AND catalog_version = '2026-12-r3'"
    )
