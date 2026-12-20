"""add content access policies

Revision ID: k6a7b8c9d0e1
Revises: j5f6a7b8c9d0
"""

from alembic import op
import sqlalchemy as sa

revision = "k6a7b8c9d0e1"
down_revision = "j5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_access_policies",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("updated_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "resource_type IN ('board', 'board_folder', 'model_object_folder', 'model_object')",
            name="ck_content_access_policies_content_access_policy_resource_type",
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "resource_type", "resource_id"),
    )
    op.create_index("ix_content_access_policies_project_id", "content_access_policies", ["project_id"])
    op.create_index("ix_content_access_policies_resource_id", "content_access_policies", ["resource_id"])
    op.create_index("ix_content_access_policies_resource_type", "content_access_policies", ["resource_type"])
    op.create_index("ix_content_access_policies_created_by_id", "content_access_policies", ["created_by_id"])
    op.create_index("ix_content_access_policies_updated_by_id", "content_access_policies", ["updated_by_id"])
    op.create_table(
        "content_access_grants",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("policy_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("permission", sa.String(length=8), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "permission IN ('view', 'edit')",
            name="ck_content_access_grants_content_access_grant_permission",
        ),
        sa.ForeignKeyConstraint(["policy_id"], ["content_access_policies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("policy_id", "user_id"),
    )
    op.create_index("ix_content_access_grants_policy_id", "content_access_grants", ["policy_id"])
    op.create_index("ix_content_access_grants_user_id", "content_access_grants", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_content_access_grants_user_id", table_name="content_access_grants")
    op.drop_index("ix_content_access_grants_policy_id", table_name="content_access_grants")
    op.drop_table("content_access_grants")
    op.drop_index("ix_content_access_policies_updated_by_id", table_name="content_access_policies")
    op.drop_index("ix_content_access_policies_created_by_id", table_name="content_access_policies")
    op.drop_index("ix_content_access_policies_resource_type", table_name="content_access_policies")
    op.drop_index("ix_content_access_policies_resource_id", table_name="content_access_policies")
    op.drop_index("ix_content_access_policies_project_id", table_name="content_access_policies")
    op.drop_table("content_access_policies")
