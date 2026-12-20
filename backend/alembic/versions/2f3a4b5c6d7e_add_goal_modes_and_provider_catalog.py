"""Add canonical chat modes, durable Goals, and provider model catalogue.

Revision ID: 2f3a4b5c6d7e
Revises: 1e2f3a4b5c6d
Create Date: 2026-08-23
"""

from __future__ import annotations

from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "2f3a4b5c6d7e"
down_revision: Union[str, None] = "1e2f3a4b5c6d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CANONICAL_MODES = ("advisor", "plan", "agent", "goal")


def _canonical_mode(value: Any) -> str:
    clean = str(value or "").strip().lower()
    return "plan" if clean in {"guided", "planning", "plan"} else clean


def _canonical_modes(value: Any) -> list[str]:
    values = value if isinstance(value, list) else list(CANONICAL_MODES)
    result: list[str] = []
    for raw in values:
        mode = _canonical_mode(raw)
        if mode in CANONICAL_MODES and mode not in result:
            result.append(mode)
    return result or ["advisor"]


def _migrate_json_policies() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    organizations = sa.Table("organizations", metadata, autoload_with=connection)
    project_configurations = sa.Table("project_ai_configurations", metadata, autoload_with=connection)
    conversations = sa.Table("ai_conversations", metadata, autoload_with=connection)

    for row in connection.execute(sa.select(organizations.c.id, organizations.c.ai_policy)).mappings():
        policy = dict(row["ai_policy"] or {})
        policy["allowed_modes"] = _canonical_modes(policy.get("allowed_modes"))
        connection.execute(
            organizations.update().where(organizations.c.id == row["id"]).values(ai_policy=policy)
        )

    for row in connection.execute(sa.select(
        project_configurations.c.id,
        project_configurations.c.default_mode,
        project_configurations.c.allowed_modes,
        project_configurations.c.allowed_model_names,
    )).mappings():
        allowed_modes = _canonical_modes(row["allowed_modes"])
        default_mode = _canonical_mode(row["default_mode"])
        if default_mode not in allowed_modes:
            default_mode = allowed_modes[0]
        model_names = [str(value).strip() for value in (row["allowed_model_names"] or []) if str(value).strip()]
        connection.execute(project_configurations.update().where(
            project_configurations.c.id == row["id"]
        ).values(
            default_mode=default_mode,
            allowed_modes=allowed_modes,
            allowed_model_ids=list(dict.fromkeys(f"openai:{name}" for name in model_names)),
        ))

    for row in connection.execute(sa.select(
        conversations.c.id,
        conversations.c.mode,
        conversations.c.context,
    )).mappings():
        context = dict(row["context"]) if isinstance(row["context"], dict) else {}
        if "plan_guidance_level" not in context and "guided_planning_level" in context:
            context["plan_guidance_level"] = context["guided_planning_level"]
        context.pop("guided_planning_level", None)
        connection.execute(conversations.update().where(conversations.c.id == row["id"]).values(
            mode=_canonical_mode(row["mode"]),
            provider="openai",
            model_name=str(context.get("ai_model_name") or ""),
            context=context,
        ))


def _legacy_mode(value: Any) -> str:
    clean = str(value or "").strip().lower()
    if clean == "plan":
        return "guided"
    if clean == "goal":
        return "agent"
    return clean if clean in {"advisor", "guided", "planning", "agent"} else "guided"


def _migrate_legacy_modes() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    organizations = sa.Table("organizations", metadata, autoload_with=connection)
    project_configurations = sa.Table("project_ai_configurations", metadata, autoload_with=connection)
    conversations = sa.Table("ai_conversations", metadata, autoload_with=connection)
    for row in connection.execute(sa.select(organizations.c.id, organizations.c.ai_policy)).mappings():
        policy = dict(row["ai_policy"] or {})
        legacy: list[str] = []
        for value in policy.get("allowed_modes") or []:
            mode = _legacy_mode(value)
            if mode not in legacy:
                legacy.append(mode)
        policy["allowed_modes"] = legacy or ["advisor"]
        connection.execute(organizations.update().where(
            organizations.c.id == row["id"]
        ).values(ai_policy=policy))
    for row in connection.execute(sa.select(
        project_configurations.c.id,
        project_configurations.c.default_mode,
        project_configurations.c.allowed_modes,
    )).mappings():
        legacy: list[str] = []
        for value in row["allowed_modes"] or []:
            mode = _legacy_mode(value)
            if mode not in legacy:
                legacy.append(mode)
        default_mode = _legacy_mode(row["default_mode"])
        if default_mode not in legacy:
            default_mode = legacy[0] if legacy else "advisor"
        connection.execute(project_configurations.update().where(
            project_configurations.c.id == row["id"]
        ).values(default_mode=default_mode, allowed_modes=legacy or ["advisor"]))
    for row in connection.execute(sa.select(
        conversations.c.id,
        conversations.c.mode,
        conversations.c.context,
    )).mappings():
        context = dict(row["context"]) if isinstance(row["context"], dict) else {}
        if "guided_planning_level" not in context and "plan_guidance_level" in context:
            context["guided_planning_level"] = context["plan_guidance_level"]
        context.pop("plan_guidance_level", None)
        connection.execute(conversations.update().where(
            conversations.c.id == row["id"]
        ).values(mode=_legacy_mode(row["mode"]), context=context))

def upgrade() -> None:
    with op.batch_alter_table("organization_memberships") as batch:
        batch.add_column(sa.Column("ai_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("goal_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    with op.batch_alter_table("project_memberships") as batch:
        batch.add_column(sa.Column("ai_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("goal_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))

    with op.batch_alter_table("ai_conversations") as batch:
        batch.add_column(sa.Column("provider", sa.String(length=80), nullable=False, server_default=""))
        batch.add_column(sa.Column("model_name", sa.String(length=160), nullable=False, server_default=""))
        batch.add_column(sa.Column("reasoning_effort", sa.String(length=32), nullable=True))
    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.add_column(sa.Column("allowed_model_ids", sa.JSON(), nullable=False, server_default="[]"))

    # Remove the legacy checks before rewriting their values.  SQLite enforces
    # the old constraints during UPDATE, so changing guided/planning to plan
    # while they remain installed would fail the migration.
    with op.batch_alter_table("ai_conversations") as batch:
        batch.drop_constraint(op.f("ck_ai_conversations_ai_conversation_mode"), type_="check")
    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.drop_constraint(op.f("ck_project_ai_configurations_project_ai_default_mode"), type_="check")

    _migrate_json_policies()

    with op.batch_alter_table("ai_conversations") as batch:
        batch.create_check_constraint(
            op.f("ck_ai_conversations_ai_conversation_mode"),
            "mode IN ('advisor', 'plan', 'agent', 'goal')",
        )
    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.create_check_constraint(
            op.f("ck_project_ai_configurations_project_ai_default_mode"),
            "default_mode IN ('advisor', 'plan', 'agent', 'goal')",
        )

    op.create_table(
        "ai_provider_configurations",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_model_name", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("support_model_name", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("last_test_status", sa.String(length=20), nullable=False, server_default="untested"),
        sa.Column("last_test_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider IN ('openai', 'anthropic')", name=op.f("ck_ai_provider_configurations_ai_provider_configuration_provider")),
        sa.CheckConstraint("last_test_status IN ('untested', 'healthy', 'failed')", name=op.f("ck_ai_provider_configurations_ai_provider_configuration_test_status")),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider"),
    )
    for column in ("provider", "is_active", "is_default", "updated_by_id"):
        op.create_index(op.f(f"ix_ai_provider_configurations_{column}"), "ai_provider_configurations", [column])

    op.create_table(
        "ai_model_catalog_entries",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("model_id", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="discovered"),
        sa.Column("source", sa.String(length=80), nullable=False, server_default="provider_refresh"),
        sa.Column("raw_metadata", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("supported_reasoning_efforts", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("default_reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("capability_source", sa.String(length=80), nullable=False, server_default="unknown"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider IN ('openai', 'anthropic')", name=op.f("ck_ai_model_catalog_entries_ai_model_catalog_provider")),
        sa.CheckConstraint("status IN ('discovered', 'approved', 'disabled')", name=op.f("ck_ai_model_catalog_entries_ai_model_catalog_status")),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "model_id"),
    )
    for column in ("provider", "model_id", "status", "last_seen_at", "is_available", "approved_by_id", "updated_by_id"):
        op.create_index(op.f(f"ix_ai_model_catalog_entries_{column}"), "ai_model_catalog_entries", [column])

    with op.batch_alter_table("agent_runs") as batch:
        batch.add_column(sa.Column("reasoning_effort", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("goal_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("goal_step", sa.Integer(), nullable=True))

    op.create_table(
        "ai_goals",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("conversation_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
        sa.Column("active_slot", sa.Boolean(), nullable=True, server_default=sa.true()),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("model_name", sa.String(length=160), nullable=False),
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("user_credit_cap", sa.Integer(), nullable=True),
        sa.Column("effective_credit_cap", sa.Integer(), nullable=False),
        sa.Column("credits_consumed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pre_goal_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("last_project_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("final_version_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("last_run_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("review_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("step_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latest_evidence", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("pause_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("no_progress_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('active', 'paused', 'budget_limited', 'awaiting_review', 'completed', 'failed', 'cancelled', 'undone')", name=op.f("ck_ai_goals_ai_goal_status")),
        sa.CheckConstraint("effective_credit_cap > 0 AND effective_credit_cap <= 250", name=op.f("ck_ai_goals_ai_goal_credit_cap")),
        sa.CheckConstraint("credits_consumed >= 0", name=op.f("ck_ai_goals_ai_goal_credits_consumed")),
        sa.CheckConstraint("step_count >= 0", name=op.f("ck_ai_goals_ai_goal_step_count")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["ai_conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pre_goal_version_id"], ["project_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["last_project_version_id"], ["project_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["final_version_id"], ["project_versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "active_slot", name="uq_ai_goal_active_project_slot"),
    )
    for column in (
        "project_id", "conversation_id", "created_by_id", "status", "pre_goal_version_id",
        "last_project_version_id", "final_version_id", "last_run_id", "review_id",
    ):
        op.create_index(op.f(f"ix_ai_goals_{column}"), "ai_goals", [column])

    op.create_table(
        "ai_goal_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("goal_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("actor_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["goal_id"], ["ai_goals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("goal_id", "project_id", "actor_id", "event_type", "created_at"):
        op.create_index(op.f(f"ix_ai_goal_events_{column}"), "ai_goal_events", [column])

    with op.batch_alter_table("agent_runs") as batch:
        batch.create_foreign_key(op.f("fk_agent_runs_goal_id_ai_goals"), "ai_goals", ["goal_id"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_agent_runs_goal_id"), "agent_runs", ["goal_id"])

    with op.batch_alter_table("project_change_proposals") as batch:
        batch.add_column(sa.Column("goal_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("goal_step", sa.Integer(), nullable=True))
        batch.create_foreign_key(op.f("fk_project_change_proposals_goal_id_ai_goals"), "ai_goals", ["goal_id"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_project_change_proposals_goal_id"), "project_change_proposals", ["goal_id"])

    with op.batch_alter_table("project_versions") as batch:
        batch.add_column(sa.Column("goal_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("ai_provenance", sa.JSON(), nullable=False, server_default="{}"))
    op.create_index(op.f("ix_project_versions_goal_id"), "project_versions", ["goal_id"])

    with op.batch_alter_table("project_version_reviews") as batch:
        batch.add_column(sa.Column("goal_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("is_lead", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.create_foreign_key(op.f("fk_project_version_reviews_goal_id_ai_goals"), "ai_goals", ["goal_id"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_project_version_reviews_goal_id"), "project_version_reviews", ["goal_id"])
    op.create_index(op.f("ix_project_version_reviews_is_lead"), "project_version_reviews", ["is_lead"])
    op.create_index(
        "uq_project_version_reviews_goal_lead",
        "project_version_reviews",
        ["goal_id"],
        unique=True,
        sqlite_where=sa.text("is_lead = 1"),
        postgresql_where=sa.text("is_lead"),
    )

    with op.batch_alter_table("ai_usage_events") as batch:
        batch.add_column(sa.Column("cache_creation_input_tokens", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("cache_creation_5m_input_tokens", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("cache_creation_1h_input_tokens", sa.Integer(), nullable=False, server_default="0"))
        batch.drop_constraint(op.f("ck_ai_usage_events_ai_usage_token_counts"), type_="check")
        batch.create_check_constraint(
            op.f("ck_ai_usage_events_ai_usage_token_counts"),
            "input_tokens >= 0 AND output_tokens >= 0 AND cached_input_tokens >= 0 "
            "AND cache_creation_input_tokens >= 0 AND cache_creation_5m_input_tokens >= 0 "
            "AND cache_creation_1h_input_tokens >= 0 "
            "AND cached_input_tokens + cache_creation_input_tokens <= input_tokens "
            "AND cache_creation_5m_input_tokens + cache_creation_1h_input_tokens <= cache_creation_input_tokens",
        )


def downgrade() -> None:
    with op.batch_alter_table("ai_usage_events") as batch:
        batch.drop_constraint(op.f("ck_ai_usage_events_ai_usage_token_counts"), type_="check")
        batch.create_check_constraint(
            op.f("ck_ai_usage_events_ai_usage_token_counts"),
            "input_tokens >= 0 AND output_tokens >= 0 AND cached_input_tokens >= 0 AND cached_input_tokens <= input_tokens",
        )
        batch.drop_column("cache_creation_1h_input_tokens")
        batch.drop_column("cache_creation_5m_input_tokens")
        batch.drop_column("cache_creation_input_tokens")

    op.drop_index("uq_project_version_reviews_goal_lead", table_name="project_version_reviews")
    op.drop_index(op.f("ix_project_version_reviews_is_lead"), table_name="project_version_reviews")
    op.drop_index(op.f("ix_project_version_reviews_goal_id"), table_name="project_version_reviews")
    with op.batch_alter_table("project_version_reviews") as batch:
        batch.drop_constraint(op.f("fk_project_version_reviews_goal_id_ai_goals"), type_="foreignkey")
        batch.drop_column("is_lead")
        batch.drop_column("goal_id")
    op.drop_index(op.f("ix_project_versions_goal_id"), table_name="project_versions")
    with op.batch_alter_table("project_versions") as batch:
        batch.drop_column("ai_provenance")
        batch.drop_column("goal_id")
    op.drop_index(op.f("ix_project_change_proposals_goal_id"), table_name="project_change_proposals")
    with op.batch_alter_table("project_change_proposals") as batch:
        batch.drop_constraint(op.f("fk_project_change_proposals_goal_id_ai_goals"), type_="foreignkey")
        batch.drop_column("goal_step")
        batch.drop_column("goal_id")
    op.drop_index(op.f("ix_agent_runs_goal_id"), table_name="agent_runs")
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_constraint(op.f("fk_agent_runs_goal_id_ai_goals"), type_="foreignkey")
    op.drop_table("ai_goal_events")
    op.drop_table("ai_goals")
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_column("goal_step")
        batch.drop_column("goal_id")
        batch.drop_column("reasoning_effort")
    op.drop_table("ai_model_catalog_entries")
    op.drop_table("ai_provider_configurations")

    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.drop_constraint(op.f("ck_project_ai_configurations_project_ai_default_mode"), type_="check")
    with op.batch_alter_table("ai_conversations") as batch:
        batch.drop_constraint(op.f("ck_ai_conversations_ai_conversation_mode"), type_="check")

    _migrate_legacy_modes()

    with op.batch_alter_table("project_ai_configurations") as batch:
        batch.create_check_constraint(
            op.f("ck_project_ai_configurations_project_ai_default_mode"),
            "default_mode IN ('advisor', 'guided', 'planning', 'agent')",
        )
        batch.drop_column("allowed_model_ids")
    with op.batch_alter_table("ai_conversations") as batch:
        batch.create_check_constraint(
            op.f("ck_ai_conversations_ai_conversation_mode"),
            "mode IN ('advisor', 'guided', 'planning', 'agent')",
        )
        batch.drop_column("reasoning_effort")
        batch.drop_column("model_name")
        batch.drop_column("provider")
    with op.batch_alter_table("project_memberships") as batch:
        batch.drop_column("goal_enabled")
        batch.drop_column("ai_enabled")
    with op.batch_alter_table("organization_memberships") as batch:
        batch.drop_column("goal_enabled")
        batch.drop_column("ai_enabled")
