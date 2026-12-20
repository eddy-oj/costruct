"""Add lean organisation billing boundaries and plan entitlements.

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
Create Date: 2026-08-19
"""

from datetime import datetime, timezone
from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: Union[str, None] = "b6c7d8e9f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("plan_key", sa.String(length=32), nullable=False, server_default="starter"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "plan_key IN ('starter', 'professional', 'enterprise')",
            name=op.f("ck_organizations_organization_plan_key"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_organizations_plan_key"), "organizations", ["plan_key"])
    op.create_table(
        "organization_memberships",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("role", sa.String(length=24), nullable=False, server_default="member"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'administrator', 'member')",
            name=op.f("ck_organization_memberships_organization_membership_role"),
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "user_id"),
    )
    op.create_index(
        op.f("ix_organization_memberships_organization_id"),
        "organization_memberships",
        ["organization_id"],
    )
    op.create_index(op.f("ix_organization_memberships_user_id"), "organization_memberships", ["user_id"])

    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            op.f("fk_projects_organization_id_organizations"),
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    connection = op.get_bind()
    users = sa.table(
        "users",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("display_name", sa.String()),
        sa.column("email", sa.String()),
    )
    organizations = sa.table(
        "organizations",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("name", sa.String()),
        sa.column("plan_key", sa.String()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    organization_memberships = sa.table(
        "organization_memberships",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("organization_id", sa.Uuid(native_uuid=False)),
        sa.column("user_id", sa.Uuid(native_uuid=False)),
        sa.column("role", sa.String()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    projects = sa.table(
        "projects",
        sa.column("owner_id", sa.Uuid(native_uuid=False)),
        sa.column("organization_id", sa.Uuid(native_uuid=False)),
    )
    now = datetime.now(timezone.utc)
    for user_id, display_name, email in connection.execute(
        sa.select(users.c.id, users.c.display_name, users.c.email)
    ):
        organization_id = uuid.uuid4()
        connection.execute(organizations.insert().values(
            id=organization_id,
            name=f"{(display_name or email).strip()}'s workspace",
            plan_key="starter",
            created_at=now,
            updated_at=now,
        ))
        connection.execute(organization_memberships.insert().values(
            id=uuid.uuid4(),
            organization_id=organization_id,
            user_id=user_id,
            role="owner",
            created_at=now,
            updated_at=now,
        ))
        connection.execute(
            projects.update().where(projects.c.owner_id == user_id).values(organization_id=organization_id)
        )

    with op.batch_alter_table("projects") as batch_op:
        batch_op.alter_column("organization_id", existing_type=sa.Uuid(native_uuid=False), nullable=False)
    op.create_index(op.f("ix_projects_organization_id"), "projects", ["organization_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_projects_organization_id"), table_name="projects")
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_constraint(op.f("fk_projects_organization_id_organizations"), type_="foreignkey")
        batch_op.drop_column("organization_id")
    op.drop_table("organization_memberships")
    op.drop_table("organizations")
