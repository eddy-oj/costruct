"""add platform and project AI configuration and scoped skills

Revision ID: 0f1a2b3c4d5e
Revises: 9e0f1a2b3c4d
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0f1a2b3c4d5e"
down_revision: Union[str, None] = "9e0f1a2b3c4d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_platform_configurations",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("singleton_key", sa.String(16), nullable=False, unique=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("model_name", sa.String(120), nullable=False),
        sa.Column("reasoning_effort", sa.String(16), nullable=False),
        sa.Column("max_credit_budget", sa.Integer(), nullable=False),
        sa.Column("allow_file_uploads", sa.Boolean(), nullable=False),
        sa.Column("system_instructions", sa.Text(), nullable=False),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("reasoning_effort IN ('none', 'low', 'medium', 'high', 'xhigh', 'max')", name="ai_platform_reasoning_effort"),
    )
    op.create_table(
        "project_ai_configurations",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("project_id", sa.Uuid(native_uuid=False), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("default_mode", sa.String(24), nullable=False),
        sa.Column("allowed_modes", sa.JSON(), nullable=False),
        sa.Column("max_credit_budget", sa.Integer(), nullable=False),
        sa.Column("system_instructions", sa.Text(), nullable=False),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("default_mode IN ('advisor', 'guided', 'planning', 'agent')", name="project_ai_default_mode"),
    )
    op.create_index("ix_project_ai_configurations_project_id", "project_ai_configurations", ["project_id"])
    op.create_table(
        "ai_skills",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("project_id", sa.Uuid(native_uuid=False), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Uuid(native_uuid=False), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope IN ('project', 'user')", name="ai_skill_scope"),
    )
    op.create_index("ix_ai_skills_project_id", "ai_skills", ["project_id"])
    op.create_index("ix_ai_skills_owner_id", "ai_skills", ["owner_id"])
    op.create_index("ix_ai_skills_is_active", "ai_skills", ["is_active"])


def downgrade() -> None:
    op.drop_table("ai_skills")
    op.drop_table("project_ai_configurations")
    op.drop_table("ai_platform_configurations")
