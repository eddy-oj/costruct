"""default end-user AI conversations to guided mode

Revision ID: 1e2f3a4b5c6d
Revises: 0d1e2f3a4b5c
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "1e2f3a4b5c6d"
down_revision: Union[str, None] = "0d1e2f3a4b5c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Null updated_by_id identifies configurations created automatically when
    # chat was first opened. Preserve administrator-selected Advisor defaults.
    op.execute(
        sa.text(
            "UPDATE project_ai_configurations "
            "SET default_mode = 'guided' "
            "WHERE default_mode = 'advisor' AND updated_by_id IS NULL"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE project_ai_configurations "
            "SET default_mode = 'advisor' "
            "WHERE default_mode = 'guided' AND updated_by_id IS NULL"
        )
    )
