"""Add anonymous public page views, counted without cookies or consent.

Based on the production revision so it can ship ahead of the unreleased
project colour and pricing migrations; u8d9e0f1a2b3 joins the two lines.

Revision ID: t7c8d9e0f1a2
Revises: o2d3e4f5a6b7
Create Date: 2026-12-06
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "t7c8d9e0f1a2"
down_revision: Union[str, None] = "o2d3e4f5a6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PATHS = ("/", "/pricing", "/technical", "/legal/terms", "/legal/privacy", "/legal/cookies", "/login", "/register")


def upgrade() -> None:
    op.create_table(
        "site_page_views",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("path", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=120), nullable=True),
        sa.Column("entrance", sa.Boolean(), nullable=False),
        sa.Column("device", sa.String(length=8), nullable=False),
        sa.Column("is_bot", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "path IN (" + ", ".join(f"'{path}'" for path in PATHS) + ")",
            name=op.f("ck_site_page_views_site_page_view_path"),
        ),
        sa.CheckConstraint(
            "device IN ('desktop', 'mobile')",
            name=op.f("ck_site_page_views_site_page_view_device"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("path", "created_at"):
        op.create_index(op.f(f"ix_site_page_views_{column}"), "site_page_views", [column])


def downgrade() -> None:
    op.drop_table("site_page_views")
