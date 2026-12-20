"""add versioned board guides

Revision ID: a1f2b3c4d5e6
Revises: a3b4c5d6e7f8
"""
from alembic import op
import sqlalchemy as sa


revision = "a1f2b3c4d5e6"
down_revision = "a3b4c5d6e7f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("project_documents") as batch:
        batch.add_column(sa.Column("document_kind", sa.String(length=24), nullable=False, server_default="ordinary"))
        batch.add_column(sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("summary", sa.String(length=600), nullable=False, server_default=""))
        batch.add_column(sa.Column("references", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("source_board_revision", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("source_board_digest", sa.String(length=64), nullable=True))
        batch.create_foreign_key("fk_project_documents_board_id_boards", "boards", ["board_id"], ["id"], ondelete="CASCADE")
        batch.create_index("ix_project_documents_document_kind", ["document_kind"])
        batch.create_index("ix_project_documents_board_id", ["board_id"])
        batch.create_check_constraint("project_document_kind", "document_kind IN ('ordinary', 'board_guide')")
        batch.create_check_constraint("project_document_attachment_exclusive", "NOT (model_object_id IS NOT NULL AND board_id IS NOT NULL)")
        batch.create_check_constraint("project_document_kind_attachment", "(document_kind = 'ordinary' AND board_id IS NULL) OR (document_kind = 'board_guide' AND board_id IS NOT NULL AND model_object_id IS NULL)")
    op.create_index(
        "uq_project_documents_active_board_guide",
        "project_documents",
        ["board_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND document_kind = 'board_guide'"),
        sqlite_where=sa.text("deleted_at IS NULL AND document_kind = 'board_guide'"),
    )


def downgrade() -> None:
    op.drop_index("uq_project_documents_active_board_guide", table_name="project_documents")
    with op.batch_alter_table("project_documents") as batch:
        batch.drop_constraint("project_document_kind_attachment", type_="check")
        batch.drop_constraint("project_document_attachment_exclusive", type_="check")
        batch.drop_constraint("project_document_kind", type_="check")
        batch.drop_index("ix_project_documents_board_id")
        batch.drop_index("ix_project_documents_document_kind")
        batch.drop_constraint("fk_project_documents_board_id_boards", type_="foreignkey")
        batch.drop_column("source_board_digest")
        batch.drop_column("source_board_revision")
        batch.drop_column("revision")
        batch.drop_column("references")
        batch.drop_column("summary")
        batch.drop_column("board_id")
        batch.drop_column("document_kind")
