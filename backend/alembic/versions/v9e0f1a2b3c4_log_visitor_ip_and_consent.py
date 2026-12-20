"""Log each page view's IP address, browser, consent choice and account.

Adds app sections to the logged paths (normalised, without project or board
IDs).  Existing anonymous rows keep null values for the new columns.

Revision ID: v9e0f1a2b3c4
Revises: u8d9e0f1a2b3
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v9e0f1a2b3c4"
down_revision = "u8d9e0f1a2b3"
branch_labels = None
depends_on = None

PUBLIC_PATHS = ("/", "/pricing", "/technical", "/legal/terms", "/legal/privacy", "/legal/cookies", "/login", "/register")
APP_PATHS = ("/projects", "/projects/board", "/admin", "/invitation")


def _paths(paths: tuple[str, ...]) -> str:
    return "path IN (" + ", ".join(f"'{path}'" for path in paths) + ")"


def upgrade() -> None:
    with op.batch_alter_table("site_page_views") as batch:
        batch.drop_constraint(op.f("ck_site_page_views_site_page_view_path"), type_="check")
        batch.add_column(sa.Column("ip_address", sa.String(45), nullable=True))
        batch.add_column(sa.Column("user_agent", sa.String(300), nullable=True))
        batch.add_column(sa.Column("consent", sa.String(12), nullable=True))
        batch.add_column(sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=True))
    with op.batch_alter_table("site_page_views") as batch:
        batch.create_check_constraint(op.f("ck_site_page_views_site_page_view_path"), _paths(PUBLIC_PATHS + APP_PATHS))
        batch.create_check_constraint(
            op.f("ck_site_page_views_site_page_view_consent"),
            "consent IS NULL OR consent IN ('granted', 'declined', 'unset')",
        )
        batch.create_foreign_key(
            op.f("fk_site_page_views_user_id_users"), "users", ["user_id"], ["id"], ondelete="SET NULL",
        )
        batch.create_index(op.f("ix_site_page_views_ip_address"), ["ip_address"])
        batch.create_index(op.f("ix_site_page_views_consent"), ["consent"])
        batch.create_index(op.f("ix_site_page_views_user_id"), ["user_id"])


def downgrade() -> None:
    op.execute(sa.text(
        "DELETE FROM site_page_views WHERE path IN (" + ", ".join(f"'{path}'" for path in APP_PATHS) + ")"
    ))
    with op.batch_alter_table("site_page_views") as batch:
        batch.drop_index(op.f("ix_site_page_views_user_id"))
        batch.drop_index(op.f("ix_site_page_views_consent"))
        batch.drop_index(op.f("ix_site_page_views_ip_address"))
        batch.drop_constraint(op.f("fk_site_page_views_user_id_users"), type_="foreignkey")
        batch.drop_constraint(op.f("ck_site_page_views_site_page_view_consent"), type_="check")
        batch.drop_constraint(op.f("ck_site_page_views_site_page_view_path"), type_="check")
        batch.drop_column("user_id")
        batch.drop_column("consent")
        batch.drop_column("user_agent")
        batch.drop_column("ip_address")
    with op.batch_alter_table("site_page_views") as batch:
        batch.create_check_constraint(op.f("ck_site_page_views_site_page_view_path"), _paths(PUBLIC_PATHS))
