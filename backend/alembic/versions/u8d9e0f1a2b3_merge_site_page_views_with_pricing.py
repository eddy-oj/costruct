"""Join the site page view migration with the pricing migration line.

t7c8d9e0f1a2 shipped to production on top of o2d3e4f5a6b7 while project
colour defaults and pricing (p3e4f5a6b7c8 to s6b7c8d9e0f1) were unreleased.
This merge has no schema changes; it lets either order upgrade to one head.

Revision ID: u8d9e0f1a2b3
Revises: s6b7c8d9e0f1, t7c8d9e0f1a2
Create Date: 2026-12-06
"""

from typing import Sequence, Union

revision: str = "u8d9e0f1a2b3"
down_revision: Union[str, Sequence[str], None] = ("s6b7c8d9e0f1", "t7c8d9e0f1a2")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
