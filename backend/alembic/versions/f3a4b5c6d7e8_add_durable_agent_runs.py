"""Add durable, provider-neutral agent runs.

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-08-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3a4b5c6d7e8"
down_revision: Union[str, None] = "e2f3a4b5c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("base_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
        sa.Column("provider", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("model_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("worker_id", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("checkpoint", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("lease_token_hash", sa.String(length=64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'leased', 'running', 'waiting_review', 'completed', 'rejected', 'failed', 'cancelled')",
            name=op.f("ck_agent_runs_agent_run_status"),
        ),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name=op.f("ck_agent_runs_agent_run_progress")),
        sa.ForeignKeyConstraint(["base_version_id"], ["project_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("project_id", "created_by_id", "base_version_id", "status", "lease_expires_at"):
        op.create_index(op.f(f"ix_agent_runs_{column}"), "agent_runs", [column])

    with op.batch_alter_table("project_change_proposals") as batch_op:
        batch_op.add_column(sa.Column("agent_run_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            op.f("fk_project_change_proposals_agent_run_id_agent_runs"),
            "agent_runs", ["agent_run_id"], ["id"], ondelete="SET NULL",
        )
    op.create_index(
        op.f("ix_project_change_proposals_agent_run_id"),
        "project_change_proposals", ["agent_run_id"], unique=True,
    )

    op.create_table(
        "agent_run_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("run_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("actor_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("run_id", "project_id", "actor_id", "event_type", "created_at"):
        op.create_index(op.f(f"ix_agent_run_events_{column}"), "agent_run_events", [column])


def downgrade() -> None:
    op.drop_table("agent_run_events")
    op.drop_index(op.f("ix_project_change_proposals_agent_run_id"), table_name="project_change_proposals")
    with op.batch_alter_table("project_change_proposals") as batch_op:
        batch_op.drop_constraint(
            op.f("fk_project_change_proposals_agent_run_id_agent_runs"), type_="foreignkey",
        )
        batch_op.drop_column("agent_run_id")
    op.drop_table("agent_runs")
