"""enforce one platform super administrator

Revision ID: 3c4d5e6f7a8b
Revises: 2b3c4d5e6f7a
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "3c4d5e6f7a8b"
down_revision: Union[str, None] = "2b3c4d5e6f7a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_users_single_platform_admin", "users", ["is_platform_admin"], unique=True,
        sqlite_where=sa.text("is_platform_admin = 1"),
        postgresql_where=sa.text("is_platform_admin"),
    )


def downgrade() -> None:
    op.drop_index("uq_users_single_platform_admin", table_name="users")
