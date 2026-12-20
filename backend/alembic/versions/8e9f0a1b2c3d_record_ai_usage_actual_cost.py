"""Record the priced provider cost on each AI usage identity.

Revision ID: 8e9f0a1b2c3d
Revises: 7d8e9f0a1b2c
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "8e9f0a1b2c3d"
down_revision = "7d8e9f0a1b2c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_usage_events",
        sa.Column(
            "actual_cost_usd",
            sa.Numeric(precision=12, scale=6),
            nullable=False,
            server_default="0",
        ),
    )
    # Historical platform usage already has an immutable transaction keyed by
    # the same provider request id. Backfill what can be proved without
    # inventing costs for organisation-owned credentials.
    op.execute(sa.text("""
        UPDATE ai_usage_events
        SET actual_cost_usd = COALESCE((
            SELECT -credit_transactions.amount
            FROM credit_transactions
            WHERE credit_transactions.organization_id = ai_usage_events.organization_id
              AND credit_transactions.reference_id = ai_usage_events.provider_request_id
              AND credit_transactions.transaction_type = 'ai_usage'
            ORDER BY credit_transactions.created_at ASC
            LIMIT 1
        ), 0)
        WHERE event_type = 'consumption'
          AND credential_source = 'platform'
    """))


def downgrade() -> None:
    op.drop_column("ai_usage_events", "actual_cost_usd")
