"""Allow multiple platform admins and per-admin refresh session windows.

Revision ID: p0a1b2c3d4e5
Revises: n9d0e1f2a3b4
"""

import sqlalchemy as sa
from alembic import op

revision = "p0a1b2c3d4e5"
down_revision = "n9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("uq_users_single_platform_admin")
        batch_op.add_column(sa.Column("refresh_session_hours_override", sa.Integer(), nullable=True))
        batch_op.create_check_constraint(
            "valid_refresh_session_hours_override",
            "refresh_session_hours_override IS NULL OR refresh_session_hours_override BETWEEN 1 AND 168",
        )
    # The named, already-registered administrator receives the requested
    # preference without creating an account or changing anyone's role.
    op.execute(sa.text(
        "UPDATE users SET refresh_session_hours_override = 12 "
        "WHERE lower(email) = 'admin@example.invalid' AND is_platform_admin = true"
    ))


def downgrade() -> None:
    connection = op.get_bind()
    admin_count = connection.scalar(sa.text("SELECT count(*) FROM users WHERE is_platform_admin = true"))
    if admin_count and admin_count > 1:
        raise RuntimeError("Cannot restore the single-admin constraint while multiple platform admins exist")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("valid_refresh_session_hours_override", type_="check")
        batch_op.drop_column("refresh_session_hours_override")
        batch_op.create_index(
            "uq_users_single_platform_admin", ["is_platform_admin"], unique=True,
            sqlite_where=sa.text("is_platform_admin = 1"),
            postgresql_where=sa.text("is_platform_admin"),
        )
