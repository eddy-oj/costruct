"""Add version reviews and project audit events.

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-08-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c0d1e2f3a4b5"
down_revision: Union[str, None] = "b9c0d1e2f3a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_version_reviews",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("requested_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'changes_requested', 'cancelled')",
            name=op.f("ck_project_version_reviews_project_version_review_status"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["project_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "reviewer_id"),
    )
    op.create_index(op.f("ix_project_version_reviews_project_id"), "project_version_reviews", ["project_id"])
    op.create_index(op.f("ix_project_version_reviews_version_id"), "project_version_reviews", ["version_id"])
    op.create_index(op.f("ix_project_version_reviews_reviewer_id"), "project_version_reviews", ["reviewer_id"])
    op.create_index(op.f("ix_project_version_reviews_requested_by_id"), "project_version_reviews", ["requested_by_id"])

    op.create_table(
        "project_audit_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("actor_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("entity_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("project_id", "actor_id", "event_type", "entity_id", "request_id", "created_at"):
        op.create_index(op.f(f"ix_project_audit_events_{column}"), "project_audit_events", [column])


def downgrade() -> None:
    op.drop_table("project_audit_events")
    op.drop_table("project_version_reviews")
