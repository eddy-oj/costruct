"""Add durable AI orchestration state and canonical BPMN definitions.

Revision ID: 6d7e8f9a0b1c
Revises: 5c6d7e8f9a0b
Create Date: 2026-08-23
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union
from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision: str = "6d7e8f9a0b1c"
down_revision: Union[str, None] = "5c6d7e8f9a0b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _domain_for_operation(operation: str) -> str:
    if operation.startswith("create_bpmn") or operation.startswith("patch_bpmn"):
        return "bpmn"
    if "org_chart" in operation:
        return "org_chart"
    if "dbml" in operation:
        return "dbml"
    if "timeline" in operation:
        return "timeline"
    if "document" in operation:
        return "docs"
    return "generic_canvas"


def _operation_status(proposal_status: str) -> str:
    return {
        "applied": "applied",
        "failed": "failed",
        "rejected": "rolled_back",
    }.get(proposal_status, "pending")


def upgrade() -> None:
    with op.batch_alter_table("project_change_proposals") as batch:
        batch.add_column(sa.Column("domains", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("validation_reports", sa.JSON(), nullable=False, server_default="[]"))

    op.create_table(
        "project_change_operations",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("proposal_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("domain", sa.String(length=32), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sequence >= 0", name=op.f("ck_project_change_operations_project_change_operation_sequence")),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'failed', 'rolled_back')",
            name=op.f("ck_project_change_operations_project_change_operation_status"),
        ),
        sa.ForeignKeyConstraint(["proposal_id"], ["project_change_proposals.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", "sequence"),
    )
    for column in ("proposal_id", "domain", "operation", "status"):
        op.create_index(op.f(f"ix_project_change_operations_{column}"), "project_change_operations", [column])

    op.create_table(
        "ai_orchestration_overrides",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("role_key", sa.String(length=32), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("provider", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("model_name", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role_key IN ('intent_router', 'advisor', 'bpmn', 'org_chart', 'dbml', 'timeline', 'docs', 'generic_canvas')",
            name=op.f("ck_ai_orchestration_overrides_ai_orchestration_override_role"),
        ),
        sa.CheckConstraint(
            "provider IN ('', 'openai', 'anthropic')",
            name=op.f("ck_ai_orchestration_overrides_ai_orchestration_override_provider"),
        ),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("role_key"),
    )
    for column in ("role_key", "is_enabled", "updated_by_id"):
        op.create_index(op.f(f"ix_ai_orchestration_overrides_{column}"), "ai_orchestration_overrides", [column])

    op.create_table(
        "agent_run_steps",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("run_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("step_key", sa.String(length=96), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("domain", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("model_name", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("checkpoint", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("validation_report", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sequence >= 0", name=op.f("ck_agent_run_steps_agent_run_step_sequence")),
        sa.CheckConstraint("attempt >= 0", name=op.f("ck_agent_run_steps_agent_run_step_attempt")),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_agent_run_steps_agent_run_step_status"),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "step_key"),
    )
    for column in ("run_id", "project_id", "role", "domain", "status"):
        op.create_index(op.f(f"ix_agent_run_steps_{column}"), "agent_run_steps", [column])

    with op.batch_alter_table("ai_usage_events") as batch:
        batch.add_column(sa.Column("agent_run_step_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.create_foreign_key(
            op.f("fk_ai_usage_events_agent_run_step_id_agent_run_steps"),
            "agent_run_steps",
            ["agent_run_step_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(op.f("ix_ai_usage_events_agent_run_step_id"), "ai_usage_events", ["agent_run_step_id"])

    op.create_table(
        "bpmn_definitions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("process_model_object_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("standard_version", sa.String(length=16), nullable=False, server_default="2.0.2"),
        sa.Column("conformance_class", sa.String(length=32), nullable=False, server_default="process_modeling"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("semantic_document", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("canonical_xml", sa.Text(), nullable=False, server_default=""),
        sa.Column("validation_report", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("validated_version_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("revision >= 0", name=op.f("ck_bpmn_definitions_bpmn_definition_revision")),
        sa.CheckConstraint(
            "conformance_class IN ('process_modeling')",
            name=op.f("ck_bpmn_definitions_bpmn_definition_conformance_class"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["process_model_object_id"], ["model_objects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["validated_version_id"], ["project_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("process_model_object_id"),
    )
    for column in ("project_id", "process_model_object_id", "validated_version_id", "updated_by_id"):
        op.create_index(op.f(f"ix_bpmn_definitions_{column}"), "bpmn_definitions", [column])

    connection = op.get_bind()
    metadata = sa.MetaData()
    proposals = sa.Table("project_change_proposals", metadata, autoload_with=connection)
    operations = sa.Table("project_change_operations", metadata, autoload_with=connection)
    now = datetime.now(timezone.utc)
    for row in connection.execute(sa.select(
        proposals.c.id,
        proposals.c.operation,
        proposals.c.summary,
        proposals.c.payload,
        proposals.c.status,
    )).mappings():
        domain = _domain_for_operation(str(row["operation"] or ""))
        operation_id = uuid4()
        connection.execute(operations.insert().values(
            # SQLite reflects UUID-backed CHAR columns as plain CHAR, so it
            # does not apply SQLAlchemy's UUID bind conversion here.
            id=operation_id.hex if connection.dialect.name == "sqlite" else operation_id,
            proposal_id=row["id"],
            sequence=0,
            domain=domain,
            operation=row["operation"],
            summary=row["summary"],
            payload=row["payload"] or {},
            status=_operation_status(str(row["status"] or "")),
            result={},
            created_at=now,
            updated_at=now,
        ))
        connection.execute(proposals.update().where(proposals.c.id == row["id"]).values(domains=[domain]))


def downgrade() -> None:
    op.drop_table("bpmn_definitions")
    op.drop_index(op.f("ix_ai_usage_events_agent_run_step_id"), table_name="ai_usage_events")
    with op.batch_alter_table("ai_usage_events") as batch:
        batch.drop_constraint(op.f("fk_ai_usage_events_agent_run_step_id_agent_run_steps"), type_="foreignkey")
        batch.drop_column("agent_run_step_id")
    op.drop_table("agent_run_steps")
    op.drop_table("ai_orchestration_overrides")
    op.drop_table("project_change_operations")
    with op.batch_alter_table("project_change_proposals") as batch:
        batch.drop_column("validation_reports")
        batch.drop_column("domains")
