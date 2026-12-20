"""store trusted checkout return paths

Revision ID: 0d1e2f3a4b5c
Revises: 9c0d1e2f3a4b
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "0d1e2f3a4b5c"
down_revision: Union[str, None] = "9c0d1e2f3a4b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "organization_subscriptions",
        sa.Column("checkout_return_path", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "credit_checkout_attempts",
        sa.Column("checkout_return_path", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("credit_checkout_attempts", "checkout_return_path")
    op.drop_column("organization_subscriptions", "checkout_return_path")
