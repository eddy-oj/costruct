"""Add an explicit role-binding policy to external definition sources.

Revision ID: g5c6d7e8f9a0
Revises: f4b5c6d7e8f9
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "g5c6d7e8f9a0"
down_revision = "f4b5c6d7e8f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("definition_sources") as batch:
        batch.add_column(
            sa.Column(
                "role_binding_policy",
                sa.String(length=24),
                nullable=False,
                server_default="catalogue_optional",
            )
        )
        batch.create_check_constraint(
            "definition_source_role_binding_policy",
            "role_binding_policy IN ('catalogue_optional', 'catalogue_required')",
        )


def downgrade() -> None:
    with op.batch_alter_table("definition_sources") as batch:
        batch.drop_constraint(
            "definition_source_role_binding_policy", type_="check"
        )
        batch.drop_column("role_binding_policy")
