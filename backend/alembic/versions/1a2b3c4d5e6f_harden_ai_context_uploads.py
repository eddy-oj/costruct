"""harden AI context uploads with extraction and expiry

Revision ID: 1a2b3c4d5e6f
Revises: 0f1a2b3c4d5e
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1a2b3c4d5e6f"
down_revision: Union[str, None] = "0f1a2b3c4d5e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ai_context_uploads") as batch:
        batch.add_column(sa.Column("extracted_text", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("vision_image_base64", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("vision_media_type", sa.String(120), nullable=False, server_default=""))
        batch.add_column(sa.Column("scan_status", sa.String(24), nullable=False, server_default="clean"))
        batch.add_column(sa.Column("extraction_status", sa.String(24), nullable=False, server_default="text"))
        batch.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_index("ix_ai_context_uploads_expires_at", ["expires_at"])
    op.execute("UPDATE ai_context_uploads SET expires_at = updated_at")
    with op.batch_alter_table("ai_context_uploads") as batch:
        batch.alter_column("expires_at", existing_type=sa.DateTime(timezone=True), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("ai_context_uploads") as batch:
        batch.drop_index("ix_ai_context_uploads_expires_at")
        batch.drop_column("expires_at")
        batch.drop_column("extraction_status")
        batch.drop_column("scan_status")
        batch.drop_column("vision_media_type")
        batch.drop_column("vision_image_base64")
        batch.drop_column("extracted_text")
