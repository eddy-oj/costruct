"""Add durable organisation entitlement overrides.

Revision ID: l7b8c9d0e1f2
Revises: k6a7b8c9d0e1
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "l7b8c9d0e1f2"
down_revision = "k6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("organizations") as batch:
        batch.add_column(sa.Column("entitlement_override_plan_key", sa.String(32), nullable=True))
        batch.add_column(sa.Column("entitlement_override_reason", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("entitlement_override_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("entitlement_override_actor_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("entitlement_override_created_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_foreign_key(
            "fk_organizations_entitlement_override_actor_id_users",
            "users", ["entitlement_override_actor_id"], ["id"], ondelete="SET NULL",
        )
        batch.create_check_constraint(
            "organization_entitlement_override_plan_key",
            "entitlement_override_plan_key IS NULL OR entitlement_override_plan_key IN ('free', 'pro', 'team', 'enterprise')",
        )
        batch.create_index("ix_organizations_entitlement_override_plan_key", ["entitlement_override_plan_key"])
        batch.create_index("ix_organizations_entitlement_override_expires_at", ["entitlement_override_expires_at"])
        batch.create_index("ix_organizations_entitlement_override_actor_id", ["entitlement_override_actor_id"])

    # Preserve every existing manual entitlement as a non-expiring override.
    op.execute(sa.text(
        "UPDATE organizations SET entitlement_override_plan_key = plan_key, "
        "entitlement_override_reason = 'Migrated existing manual entitlement', "
        "entitlement_override_created_at = updated_at WHERE plan_source = 'manual'"
    ))
    # Restore the underlying plan from an entitled subscription where possible.
    op.execute(sa.text(
        "UPDATE organizations SET plan_key = COALESCE((SELECT os.plan_key FROM organization_subscriptions os "
        "WHERE os.organization_id = organizations.id AND os.status IN ('active', 'trialing', 'past_due') LIMIT 1), 'free'), "
        "plan_source = CASE WHEN EXISTS (SELECT 1 FROM organization_subscriptions os WHERE os.organization_id = organizations.id "
        "AND os.status IN ('active', 'trialing', 'past_due')) THEN 'stripe' ELSE 'system' END "
        "WHERE plan_source = 'manual'"
    ))


def downgrade() -> None:
    # Materialise active overrides back into the legacy plan columns.
    op.execute(sa.text(
        "UPDATE organizations SET plan_key = entitlement_override_plan_key, plan_source = 'manual' "
        "WHERE entitlement_override_plan_key IS NOT NULL AND "
        "(entitlement_override_expires_at IS NULL OR entitlement_override_expires_at > CURRENT_TIMESTAMP)"
    ))
    with op.batch_alter_table("organizations") as batch:
        batch.drop_index("ix_organizations_entitlement_override_actor_id")
        batch.drop_index("ix_organizations_entitlement_override_expires_at")
        batch.drop_index("ix_organizations_entitlement_override_plan_key")
        batch.drop_constraint(
            op.f("ck_organizations_organization_entitlement_override_plan_key"),
            type_="check",
        )
        batch.drop_constraint("fk_organizations_entitlement_override_actor_id_users", type_="foreignkey")
        batch.drop_column("entitlement_override_created_at")
        batch.drop_column("entitlement_override_actor_id")
        batch.drop_column("entitlement_override_expires_at")
        batch.drop_column("entitlement_override_reason")
        batch.drop_column("entitlement_override_plan_key")
