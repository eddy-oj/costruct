"""allow immutable legacy tier-refill credit history

Revision ID: 7a8b9c0d1e2f
Revises: 6f7a8b9c0d1e
"""

from typing import Sequence, Union

from alembic import op


revision: str = "7a8b9c0d1e2f"
down_revision: Union[str, None] = "6f7a8b9c0d1e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OLD_TYPES = (
    "purchase",
    "promotional_credit",
    "ai_usage",
    "refund",
    "admin_adjustment",
    "expiry",
)
NEW_TYPES = (
    "purchase",
    "promotional_credit",
    "tier_refill",
    "ai_usage",
    "refund",
    "admin_adjustment",
    "expiry",
)


def _expression(values: tuple[str, ...]) -> str:
    return "transaction_type IN (" + ", ".join(repr(value) for value in values) + ")"


def upgrade() -> None:
    with op.batch_alter_table("credit_transactions") as batch_op:
        batch_op.drop_constraint(op.f("ck_credit_transactions_credit_transaction_type"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_credit_transactions_credit_transaction_type"),
            _expression(NEW_TYPES),
        )


def downgrade() -> None:
    # Refuse to silently erase the meaning of immutable financial history.
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM credit_transactions WHERE transaction_type = 'tier_refill' LIMIT 1"
    ).first():
        raise RuntimeError(
            "Cannot downgrade while legacy tier_refill credit transactions exist"
        )
    with op.batch_alter_table("credit_transactions") as batch_op:
        batch_op.drop_constraint(op.f("ck_credit_transactions_credit_transaction_type"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_credit_transactions_credit_transaction_type"),
            _expression(OLD_TYPES),
        )
