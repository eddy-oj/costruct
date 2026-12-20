"""Add organisation-owned BYOK AI providers and model selections.

Revision ID: 7d8e9f0a1b2c
Revises: 6d7e8f9a0b1c
Create Date: 2026-08-23
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "7d8e9f0a1b2c"
down_revision: Union[str, None] = "6d7e8f9a0b1c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ai_platform_configurations") as batch:
        batch.add_column(sa.Column("organization_byok_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column(
            "organization_byok_provider_types",
            sa.JSON(),
            nullable=False,
            server_default='["openai","anthropic","google_gemini","azure_openai"]',
        ))
        batch.add_column(sa.Column("custom_ai_endpoints_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("organization_ai_allowed_hosts", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("organization_ai_allowed_cidrs", sa.JSON(), nullable=False, server_default="[]"))

    op.create_table(
        "organization_ai_provider_connections",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False, server_default=""),
        sa.Column("endpoint_url", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_test_status", sa.String(length=20), nullable=False, server_default="untested"),
        sa.Column("last_test_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "provider IN ('openai', 'anthropic', 'google_gemini', 'azure_openai', 'custom_openai_compatible')",
            name=op.f("ck_organization_ai_provider_connections_organization_ai_provider_connection_provider"),
        ),
        sa.CheckConstraint(
            "last_test_status IN ('untested', 'healthy', 'failed')",
            name=op.f("ck_organization_ai_provider_connections_organization_ai_provider_connection_test_status"),
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "provider"),
    )
    for column in ("organization_id", "provider", "is_active", "updated_by_id"):
        op.create_index(op.f(f"ix_organization_ai_provider_connections_{column}"), "organization_ai_provider_connections", [column])

    op.create_table(
        "organization_ai_models",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("connection_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("model_id", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=40), nullable=False, server_default="manual"),
        sa.Column("raw_metadata", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("supported_reasoning_efforts", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("default_reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("capability_source", sa.String(length=80), nullable=False, server_default="connection_test"),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_test_status", sa.String(length=20), nullable=False, server_default="untested"),
        sa.Column("last_test_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "last_test_status IN ('untested', 'healthy', 'failed')",
            name=op.f("ck_organization_ai_models_organization_ai_model_test_status"),
        ),
        sa.ForeignKeyConstraint(["connection_id"], ["organization_ai_provider_connections.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("connection_id", "model_id"),
    )
    for column in ("connection_id", "organization_id", "model_id", "is_available", "is_enabled", "is_default", "last_seen_at", "updated_by_id"):
        op.create_index(op.f(f"ix_organization_ai_models_{column}"), "organization_ai_models", [column])

    for table in ("ai_conversations", "agent_runs", "ai_goals"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("model_selection_id", sa.String(length=260), nullable=False, server_default=""))
            batch.add_column(sa.Column("credential_source", sa.String(length=24), nullable=False, server_default="platform"))
            batch.add_column(sa.Column("organization_ai_provider_connection_id", sa.Uuid(native_uuid=False), nullable=True))
            batch.create_foreign_key(
                op.f(f"fk_{table}_organization_ai_provider_connection_id_organization_ai_provider_connections"),
                "organization_ai_provider_connections",
                ["organization_ai_provider_connection_id"],
                ["id"],
                ondelete="SET NULL",
            )
        op.create_index(op.f(f"ix_{table}_model_selection_id"), table, ["model_selection_id"])
        op.create_index(op.f(f"ix_{table}_credential_source"), table, ["credential_source"])
        op.create_index(op.f(f"ix_{table}_organization_ai_provider_connection_id"), table, ["organization_ai_provider_connection_id"])
        op.execute(sa.text(
            f"UPDATE {table} SET model_selection_id = provider || ':' || model_name "
            "WHERE provider != '' AND model_name != '' AND model_selection_id = ''"
        ))

    with op.batch_alter_table("ai_usage_events") as batch:
        batch.drop_constraint(op.f("ck_ai_usage_events_ai_usage_event_shape"), type_="check")
        batch.add_column(sa.Column("organization_ai_provider_connection_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("execution_units", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("credential_source", sa.String(length=24), nullable=False, server_default="platform"))
        batch.create_foreign_key(
            op.f("fk_ai_usage_events_organization_ai_provider_connection_id_organization_ai_provider_connections"),
            "organization_ai_provider_connections",
            ["organization_ai_provider_connection_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_check_constraint(op.f("ck_ai_usage_events_ai_usage_execution_units"), "execution_units >= 0")
        batch.create_check_constraint(op.f("ck_ai_usage_events_ai_usage_credential_source"), "credential_source IN ('platform', 'organization')")
        batch.create_check_constraint(
            op.f("ck_ai_usage_events_ai_usage_event_shape"),
            "(event_type = 'reservation' AND credential_source = 'platform' AND reservation_delta > 0 AND consumed_credits = 0) OR "
            "(event_type = 'consumption' AND reservation_delta <= 0 AND provider != '' AND provider_request_id IS NOT NULL "
            "AND ((credential_source = 'platform' AND consumed_credits > 0) OR "
            "(credential_source = 'organization' AND consumed_credits = 0))) OR "
            "(event_type = 'release' AND credential_source = 'platform' AND reservation_delta < 0 AND consumed_credits = 0)",
        )
    op.create_index(op.f("ix_ai_usage_events_organization_ai_provider_connection_id"), "ai_usage_events", ["organization_ai_provider_connection_id"])
    op.create_index(op.f("ix_ai_usage_events_credential_source"), "ai_usage_events", ["credential_source"])


def downgrade() -> None:
    op.drop_index(op.f("ix_ai_usage_events_credential_source"), table_name="ai_usage_events")
    op.drop_index(op.f("ix_ai_usage_events_organization_ai_provider_connection_id"), table_name="ai_usage_events")
    with op.batch_alter_table("ai_usage_events") as batch:
        batch.drop_constraint(op.f("ck_ai_usage_events_ai_usage_event_shape"), type_="check")
        batch.drop_constraint(op.f("ck_ai_usage_events_ai_usage_credential_source"), type_="check")
        batch.drop_constraint(op.f("ck_ai_usage_events_ai_usage_execution_units"), type_="check")
        batch.drop_constraint(op.f("fk_ai_usage_events_organization_ai_provider_connection_id_organization_ai_provider_connections"), type_="foreignkey")
        batch.drop_column("credential_source")
        batch.drop_column("execution_units")
        batch.drop_column("organization_ai_provider_connection_id")
        batch.create_check_constraint(
            op.f("ck_ai_usage_events_ai_usage_event_shape"),
            "(event_type = 'reservation' AND reservation_delta > 0 AND consumed_credits = 0) OR "
            "(event_type = 'consumption' AND reservation_delta <= 0 AND consumed_credits > 0 AND provider != '' AND provider_request_id IS NOT NULL) OR "
            "(event_type = 'release' AND reservation_delta < 0 AND consumed_credits = 0)",
        )

    for table in ("ai_goals", "agent_runs", "ai_conversations"):
        op.drop_index(op.f(f"ix_{table}_organization_ai_provider_connection_id"), table_name=table)
        op.drop_index(op.f(f"ix_{table}_credential_source"), table_name=table)
        op.drop_index(op.f(f"ix_{table}_model_selection_id"), table_name=table)
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(
                op.f(f"fk_{table}_organization_ai_provider_connection_id_organization_ai_provider_connections"),
                type_="foreignkey",
            )
            batch.drop_column("organization_ai_provider_connection_id")
            batch.drop_column("credential_source")
            batch.drop_column("model_selection_id")

    op.drop_table("organization_ai_models")
    op.drop_table("organization_ai_provider_connections")
    with op.batch_alter_table("ai_platform_configurations") as batch:
        batch.drop_column("organization_ai_allowed_cidrs")
        batch.drop_column("organization_ai_allowed_hosts")
        batch.drop_column("custom_ai_endpoints_enabled")
        batch.drop_column("organization_byok_provider_types")
        batch.drop_column("organization_byok_enabled")
