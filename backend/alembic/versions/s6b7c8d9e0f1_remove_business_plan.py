"""Remove the Business plan and make small self-hosted teams free.

Business was never sold.  Any Business rows left in development or test data
become Team, which now has no editor cap, so nothing is orphaned.  Business
price rows (unsold) are removed.  Earlier subscriptions keep their prices.

Revision ID: s6b7c8d9e0f1
Revises: r5a6b7c8d9e0
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "s6b7c8d9e0f1"
down_revision = "r5a6b7c8d9e0"
branch_labels = None
depends_on = None

TEAM_ONLINE_SEAT_LIMIT = 1000

CONSTRAINTS = (
    ("organizations", "ck_organizations_organization_plan_key", "plan_key IN ({keys})", ("free", "pro", "team", "enterprise")),
    (
        "organizations", "ck_organizations_organization_entitlement_override_plan_key",
        "entitlement_override_plan_key IS NULL OR entitlement_override_plan_key IN ({keys})",
        ("free", "pro", "team", "enterprise"),
    ),
    ("organization_subscriptions", "ck_organization_subscriptions_organization_subscription_plan_key", "plan_key IN ({keys})", ("pro", "team")),
    ("subscription_prices", "ck_subscription_prices_subscription_price_plan_key", "plan_key IN ({keys})", ("pro", "team")),
    ("self_hosted_licences", "ck_self_hosted_licences_self_hosted_licence_plan_key", "plan_key IN ({keys})", ("pro", "team", "enterprise")),
)


def _replace_constraints(with_business: bool) -> None:
    for table, name, template, keys in CONSTRAINTS:
        if with_business:
            keys = (*keys[:-1], "business", keys[-1]) if keys[-1] == "enterprise" else (*keys, "business")
        expression = template.format(keys=", ".join(f"'{key}'" for key in keys))
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(op.f(name), type_="check")
        with op.batch_alter_table(table) as batch:
            batch.create_check_constraint(op.f(name), expression)


def upgrade() -> None:
    connection = op.get_bind()
    for statement in (
        "UPDATE organizations SET plan_key = 'team' WHERE plan_key = 'business'",
        "UPDATE organizations SET entitlement_override_plan_key = 'team' WHERE entitlement_override_plan_key = 'business'",
        "UPDATE organization_subscriptions SET plan_key = 'team' WHERE plan_key = 'business'",
        "UPDATE self_hosted_licences SET plan_key = 'team' WHERE plan_key = 'business'",
        "DELETE FROM subscription_prices WHERE plan_key = 'business'",
        "DELETE FROM subscription_tiers WHERE ref_name = 'business'",
    ):
        connection.execute(sa.text(statement))
    tiers = sa.table(
        "subscription_tiers", sa.column("ref_name"), sa.column("included_editor_seats"),
        sa.column("sort_order"), sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    connection.execute(tiers.update().where(tiers.c.ref_name == "team").values(
        included_editor_seats=TEAM_ONLINE_SEAT_LIMIT, updated_at=now,
    ))
    connection.execute(tiers.update().where(tiers.c.ref_name == "enterprise").values(sort_order=3, updated_at=now))
    _replace_constraints(with_business=False)


def downgrade() -> None:
    _replace_constraints(with_business=True)
    tiers = sa.table(
        "subscription_tiers", sa.column("ref_name"), sa.column("included_editor_seats"),
        sa.column("sort_order"),
    )
    connection = op.get_bind()
    connection.execute(tiers.update().where(tiers.c.ref_name == "team").values(included_editor_seats=10))
    connection.execute(tiers.update().where(tiers.c.ref_name == "enterprise").values(sort_order=4))
