"""Backfill the consumer on historical AI usage events.

Revision ID: b1c2d3e4f5a6
Revises: a0b1c2d3e4f5
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "b1c2d3e4f5a6"
down_revision = "a0b1c2d3e4f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Older consumption records deliberately omitted actor_id even though the
    # originating run retained its creator. Fill only provable null values and
    # preserve explicit attribution (including later user-deletion SET NULLs).
    op.execute(sa.text("""
        UPDATE ai_usage_events
        SET actor_id = (
            SELECT agent_runs.created_by_id
            FROM agent_runs
            WHERE agent_runs.id = ai_usage_events.agent_run_id
        )
        WHERE event_type = 'consumption'
          AND actor_id IS NULL
          AND agent_run_id IS NOT NULL
          AND EXISTS (
              SELECT 1
              FROM agent_runs
              WHERE agent_runs.id = ai_usage_events.agent_run_id
                AND agent_runs.created_by_id IS NOT NULL
          )
    """))


def downgrade() -> None:
    # Attribution cannot be safely distinguished from actor IDs written by the
    # application, so this data repair is intentionally not reversed.
    pass
