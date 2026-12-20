"""Add short-lived privacy-minimised product analytics.

Revision ID: 4f5a6b7c8d9e
Revises: 3e4f5a6b7c8d
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "4f5a6b7c8d9e"
down_revision: Union[str, None] = "3e4f5a6b7c8d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_analytics_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("event_name", sa.String(length=40), nullable=False),
        sa.Column("surface", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_name IN ('page_view', 'register_cta', 'sign_in_cta', 'pricing_cta', 'analytics_enabled')",
            name=op.f("ck_product_analytics_events_product_analytics_event_name"),
        ),
        sa.CheckConstraint(
            "surface IN ('home', 'pricing', 'terms', 'privacy', 'cookies', 'login', 'register')",
            name=op.f("ck_product_analytics_events_product_analytics_surface"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("event_name", "surface", "created_at"):
        op.create_index(
            op.f(f"ix_product_analytics_events_{column}"),
            "product_analytics_events",
            [column],
        )


def downgrade() -> None:
    op.drop_table("product_analytics_events")
