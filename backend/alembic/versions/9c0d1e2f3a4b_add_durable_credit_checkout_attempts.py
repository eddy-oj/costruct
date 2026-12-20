"""add durable checkout cart identity and credit checkout attempts

Revision ID: 9c0d1e2f3a4b
Revises: 8b9c0d1e2f3a
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "9c0d1e2f3a4b"
down_revision: Union[str, None] = "8b9c0d1e2f3a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "organization_subscriptions",
        sa.Column("checkout_cart_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "organization_subscriptions",
        sa.Column("checkout_attempt_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "credit_checkout_attempts",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("credit_pack_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="checkout_pending"),
        sa.Column("idempotency_key", sa.String(length=120), nullable=False),
        sa.Column("cart_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("stripe_checkout_session_id", sa.String(length=255), nullable=True),
        sa.Column("checkout_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "mode IN ('test', 'live')",
            name=op.f("ck_credit_checkout_attempts_credit_checkout_attempt_mode"),
        ),
        sa.CheckConstraint(
            "status IN ('checkout_pending', 'checkout_payment_pending', "
            "'checkout_completed', 'checkout_failed', 'checkout_expired', "
            "'checkout_cancelled')",
            name=op.f("ck_credit_checkout_attempts_credit_checkout_attempt_status"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["credit_pack_id"],
            ["credit_packs.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "idempotency_key",
            name="uq_credit_checkout_attempts_idempotency_key",
        ),
        sa.UniqueConstraint(
            "mode",
            "stripe_checkout_session_id",
            name="uq_credit_checkout_attempts_mode_checkout_session",
        ),
    )
    for column in (
        "organization_id",
        "credit_pack_id",
        "created_by_id",
        "mode",
        "status",
    ):
        op.create_index(
            op.f(f"ix_credit_checkout_attempts_{column}"),
            "credit_checkout_attempts",
            [column],
        )


def downgrade() -> None:
    op.drop_table("credit_checkout_attempts")
    op.drop_column("organization_subscriptions", "checkout_attempt_started_at")
    op.drop_column("organization_subscriptions", "checkout_cart_fingerprint")
