"""Add platform AI cost monitoring and provider reconciliation.

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "c2d3e4f5a6b7"
down_revision = "b1c2d3e4f5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ai_platform_configurations") as batch:
        batch.add_column(sa.Column("monthly_ai_budget_usd", sa.Numeric(14, 2), nullable=True))
        batch.add_column(sa.Column(
            "ai_cost_variance_tolerance_usd", sa.Numeric(14, 6), nullable=False,
            server_default="0.01",
        ))
        batch.add_column(sa.Column(
            "ai_cost_variance_tolerance_percent", sa.Numeric(7, 4), nullable=False,
            server_default="1.0",
        ))
    with op.batch_alter_table("ai_provider_configurations") as batch:
        batch.add_column(sa.Column("encrypted_cost_admin_key", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("cost_sync_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("cost_scope_id", sa.String(200), nullable=False, server_default=""))
        batch.add_column(sa.Column("cost_sync_status", sa.String(20), nullable=False, server_default="unconfigured"))
        batch.add_column(sa.Column("cost_sync_error", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("cost_sync_requested_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("cost_sync_started_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("cost_sync_completed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("cost_sync_through", sa.Date(), nullable=True))
        batch.add_column(sa.Column("cost_backfill_start", sa.Date(), nullable=True))
        batch.create_check_constraint(
            "ai_provider_configuration_cost_sync_status",
            "cost_sync_status IN ('unconfigured', 'queued', 'syncing', 'healthy', 'failed')",
        )
        batch.create_index("ix_ai_provider_configurations_cost_sync_enabled", ["cost_sync_enabled"])
        batch.create_index("ix_ai_provider_configurations_cost_sync_status", ["cost_sync_status"])
    op.create_table(
        "ai_provider_cost_snapshots",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("scope_id", sa.String(200), nullable=False, server_default=""),
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bucket_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reported_cost_usd", sa.Numeric(14, 6), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("components", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("currency = 'USD'", name="ai_provider_cost_snapshot_currency"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "scope_id", "bucket_start"),
    )
    op.create_index("ix_ai_provider_cost_snapshots_provider", "ai_provider_cost_snapshots", ["provider"])
    op.create_index("ix_ai_provider_cost_snapshots_bucket_start", "ai_provider_cost_snapshots", ["bucket_start"])
    op.create_index(
        "ix_ai_provider_cost_snapshots_provider_scope_bucket",
        "ai_provider_cost_snapshots",
        ["provider", "scope_id", "bucket_start"],
    )
    op.create_index(
        "ix_ai_usage_dashboard",
        "ai_usage_events",
        ["credential_source", "event_type", "created_at", "provider", "model_name"],
    )


def downgrade() -> None:
    op.drop_index("ix_ai_usage_dashboard", table_name="ai_usage_events")
    op.drop_table("ai_provider_cost_snapshots")
    with op.batch_alter_table("ai_provider_configurations") as batch:
        batch.drop_index("ix_ai_provider_configurations_cost_sync_status")
        batch.drop_index("ix_ai_provider_configurations_cost_sync_enabled")
        batch.drop_constraint("ai_provider_configuration_cost_sync_status", type_="check")
        for column in (
            "cost_backfill_start", "cost_sync_through", "cost_sync_completed_at",
            "cost_sync_started_at", "cost_sync_requested_at", "cost_sync_error",
            "cost_sync_status", "cost_scope_id", "cost_sync_enabled", "encrypted_cost_admin_key",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("ai_platform_configurations") as batch:
        batch.drop_column("ai_cost_variance_tolerance_percent")
        batch.drop_column("ai_cost_variance_tolerance_usd")
        batch.drop_column("monthly_ai_budget_usd")
