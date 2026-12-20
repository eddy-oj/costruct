"""security hardening for account, database, refresh, and MFA controls

Revision ID: f5a6b7c8d9e0
Revises: e4f5a6b7c8d9
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f5a6b7c8d9e0"
down_revision: Union[str, None] = "e4f5a6b7c8d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("mfa_secret_encrypted", sa.Text(), nullable=True))
        batch.add_column(sa.Column("mfa_enabled_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("mfa_recovery_codes", sa.JSON(), nullable=False, server_default="[]"))

    with op.batch_alter_table("refresh_sessions") as batch:
        batch.add_column(sa.Column("family_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(sa.text("UPDATE refresh_sessions SET family_id = id WHERE family_id IS NULL"))
    with op.batch_alter_table("refresh_sessions") as batch:
        batch.alter_column(
            "family_id",
            existing_type=sa.Uuid(native_uuid=False),
            nullable=False,
        )
        batch.create_index("ix_refresh_sessions_family_id", ["family_id"], unique=False)

    with op.batch_alter_table("project_invitations") as batch:
        batch.add_column(
            sa.Column(
                "claim_membership_id",
                sa.Uuid(native_uuid=False),
                nullable=True,
            )
        )
        batch.create_foreign_key(
            "fk_project_invitations_claim_membership",
            "project_memberships",
            ["claim_membership_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_project_invitations_claim_membership_id", ["claim_membership_id"], unique=False)

    with op.batch_alter_table("database_instances") as batch:
        batch.add_column(sa.Column("record_browsing_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("record_browsing_policy", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    with op.batch_alter_table("database_instances") as batch:
        batch.drop_column("record_browsing_policy")
        batch.drop_column("record_browsing_enabled")

    with op.batch_alter_table("project_invitations") as batch:
        batch.drop_index("ix_project_invitations_claim_membership_id")
        batch.drop_constraint("fk_project_invitations_claim_membership", type_="foreignkey")
        batch.drop_column("claim_membership_id")

    with op.batch_alter_table("refresh_sessions") as batch:
        batch.drop_index("ix_refresh_sessions_family_id")
        batch.drop_column("mfa_verified_at")
        batch.drop_column("family_id")

    with op.batch_alter_table("users") as batch:
        batch.drop_column("mfa_recovery_codes")
        batch.drop_column("mfa_enabled_at")
        batch.drop_column("mfa_secret_encrypted")
