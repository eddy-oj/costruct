"""Add monotonic external definition snapshot sequence.

Revision ID: w7b8c9d0e1f2
Revises: v6a7b8c9d0e1
"""

from alembic import op
import sqlalchemy as sa


revision = "w7b8c9d0e1f2"
down_revision = "v6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    columns = {column["name"] for column in inspector.get_columns("definition_sources")}
    checks = {constraint.get("name") for constraint in inspector.get_check_constraints("definition_sources")}
    with op.batch_alter_table("definition_sources") as batch:
        if "last_snapshot_sequence" not in columns:
            batch.add_column(
                sa.Column("last_snapshot_sequence", sa.BigInteger(), nullable=False, server_default="0"),
            )
        if "definition_source_snapshot_sequence_nonnegative" not in checks:
            batch.create_check_constraint(
                "definition_source_snapshot_sequence_nonnegative",
                "last_snapshot_sequence >= 0",
            )


def downgrade() -> None:
    with op.batch_alter_table("definition_sources") as batch:
        batch.drop_constraint(
            "definition_source_snapshot_sequence_nonnegative",
            type_="check",
        )
        batch.drop_column("last_snapshot_sequence")
