"""Allow signed process role permission definitions from a definition library.

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
"""

from alembic import op


revision = "e3f4a5b6c7d8"
down_revision = "d2e3f4a5b6c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("definition_identities") as batch:
        batch.drop_constraint("definition_identity_kind", type_="check")
        batch.create_check_constraint(
            "definition_identity_kind",
            "definition_kind IN ('catalogue_item', 'business_role', 'application_role', "
            "'process_role_permission_manifest')",
        )


def downgrade() -> None:
    with op.batch_alter_table("definition_identities") as batch:
        batch.drop_constraint("definition_identity_kind", type_="check")
        batch.create_check_constraint(
            "definition_identity_kind",
            "definition_kind IN ('catalogue_item', 'business_role', 'application_role')",
        )
