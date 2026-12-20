"""seed effective-dated OpenAI model pricing

Revision ID: 5e6f7a8b9c0d
Revises: 4d5e6f7a8b9c
"""
from datetime import datetime, timezone
from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "5e6f7a8b9c0d"
down_revision: Union[str, None] = "4d5e6f7a8b9c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE = "openai_docs_2026_08_22"
EFFECTIVE_FROM = datetime(2026, 8, 22, tzinfo=timezone.utc)
ROWS = (
    (
        "gpt-5.6-luna",
        {"input_uncached": "0.20", "cache_read_input": "0.02", "output": "1.20"},
        None,
        "https://developers.openai.com/api/docs/models/gpt-5.6-luna",
    ),
    (
        "gpt-5.6-terra",
        {"input_uncached": "2.00", "cache_read_input": "0.20", "output": "12.00"},
        None,
        "https://developers.openai.com/api/docs/models/gpt-5.6-terra",
    ),
    (
        "gpt-5.6-sol",
        {"input_uncached": "4.00", "cache_read_input": "0.40", "output": "20.00"},
        datetime(2026, 11, 22, tzinfo=timezone.utc),
        "https://developers.openai.com/api/docs/models/gpt-5.6-sol",
    ),
)


def stable_id(model_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"https://co-struct.ai/ai-price/{SOURCE}/{model_id}")


def upgrade() -> None:
    # Keep the lightweight migration table fully typed. In particular, JSON
    # needs its bind processor on SQLite; an untyped column attempts to bind a
    # Python dict directly and makes a fresh database upgrade fail.
    table = sa.table(
        "ai_model_pricing",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("provider", sa.String(20)),
        sa.column("model_id", sa.String(160)),
        sa.column("service_tier", sa.String(40)),
        sa.column("rates", sa.JSON()),
        sa.column("currency", sa.String(3)),
        sa.column("source", sa.String(80)),
        sa.column("effective_from", sa.DateTime(timezone=True)),
        sa.column("effective_to", sa.DateTime(timezone=True)),
        sa.column("is_active", sa.Boolean()),
        sa.column("notes", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    connection = op.get_bind()
    for model_id, rates, effective_to, notes in ROWS:
        exists = connection.scalar(sa.select(sa.literal(1)).where(sa.exists(
            sa.select(table.c.id).where(
                table.c.provider == "openai",
                table.c.model_id == model_id,
                table.c.service_tier == "standard",
                table.c.is_active.is_(True),
            )
        )))
        if exists:
            continue
        connection.execute(table.insert().values(
            id=stable_id(model_id),
            provider="openai",
            model_id=model_id,
            service_tier="standard",
            rates=rates,
            currency="USD",
            source=SOURCE,
            effective_from=EFFECTIVE_FROM,
            effective_to=effective_to,
            is_active=True,
            notes=notes,
            created_at=now,
            updated_at=now,
        ))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM ai_model_pricing WHERE source = :source").bindparams(source=SOURCE))
