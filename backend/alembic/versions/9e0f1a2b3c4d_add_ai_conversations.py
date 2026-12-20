"""add lean project AI conversations

Revision ID: 9e0f1a2b3c4d
Revises: 8d9e0f1a2b3c
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "9e0f1a2b3c4d"
down_revision: Union[str, None] = "8d9e0f1a2b3c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_conversations",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("project_id", sa.Uuid(native_uuid=False), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("active_board_id", sa.Uuid(native_uuid=False), sa.ForeignKey("boards.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("context", sa.JSON(), nullable=False),
        sa.Column("selected_skill_ids", sa.JSON(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('advisor', 'guided', 'planning', 'agent')", name="ai_conversation_mode"),
    )
    op.create_index("ix_ai_conversations_project_id", "ai_conversations", ["project_id"])
    op.create_index("ix_ai_conversations_created_by_id", "ai_conversations", ["created_by_id"])
    op.create_index("ix_ai_conversations_active_board_id", "ai_conversations", ["active_board_id"])
    op.create_index("ix_ai_conversations_archived_at", "ai_conversations", ["archived_at"])
    with op.batch_alter_table("agent_runs") as batch:
        batch.add_column(sa.Column("conversation_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.create_foreign_key("fk_agent_runs_conversation", "ai_conversations", ["conversation_id"], ["id"], ondelete="SET NULL")
        batch.create_index("ix_agent_runs_conversation_id", ["conversation_id"])
    op.create_table(
        "ai_messages",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(native_uuid=False), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("agent_run_id", sa.Uuid(native_uuid=False), sa.ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, unique=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attachment_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ai_message_role"),
        sa.CheckConstraint("status IN ('queued', 'running', 'waiting_review', 'complete', 'failed', 'cancelled')", name="ai_message_status"),
    )
    for name, columns in (
        ("ix_ai_messages_conversation_id", ["conversation_id"]),
        ("ix_ai_messages_project_id", ["project_id"]),
        ("ix_ai_messages_created_by_id", ["created_by_id"]),
        ("ix_ai_messages_agent_run_id", ["agent_run_id"]),
    ):
        op.create_index(name, "ai_messages", columns)
    op.create_table(
        "ai_context_uploads",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(native_uuid=False), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(240), nullable=False),
        sa.Column("mime_type", sa.String(120), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ai_context_uploads_conversation_id", "ai_context_uploads", ["conversation_id"])
    op.create_index("ix_ai_context_uploads_project_id", "ai_context_uploads", ["project_id"])
    op.create_index("ix_ai_context_uploads_created_by_id", "ai_context_uploads", ["created_by_id"])


def downgrade() -> None:
    op.drop_table("ai_context_uploads")
    op.drop_table("ai_messages")
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_index("ix_agent_runs_conversation_id")
        batch.drop_constraint("fk_agent_runs_conversation", type_="foreignkey")
        batch.drop_column("conversation_id")
    op.drop_table("ai_conversations")
