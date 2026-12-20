"""Refresh current OpenAI and Anthropic standard model pricing.

Revision ID: 3a4b5c6d7e8f
Revises: 2f3a4b5c6d7e
Create Date: 2026-08-23
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op


revision: str = "3a4b5c6d7e8f"
down_revision: Union[str, None] = "2f3a4b5c6d7e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EFFECTIVE_FROM = datetime(2026, 8, 23, tzinfo=timezone.utc)
SONNET_5_STANDARD_FROM = datetime(2026, 9, 1, tzinfo=timezone.utc)
OPENAI_SOURCE = "openai_docs_2026_08_23"
ANTHROPIC_SOURCE = "anthropic_docs_2026_08_23"
ANTHROPIC_FUTURE_SOURCE = "anthropic_docs_2026_09_01"
OPENAI_NOTES = "https://developers.openai.com/api/docs/models/"
ANTHROPIC_NOTES = "https://platform.claude.com/docs/en/about-claude/pricing"


ROWS = (
    ("openai", "gpt-5.6-luna", {"input_uncached": "0.20", "cache_read_input": "0.02", "output": "1.20"}, OPENAI_SOURCE, EFFECTIVE_FROM, None, OPENAI_NOTES + "gpt-5.6-luna"),
    ("openai", "gpt-5.6-terra", {"input_uncached": "2.00", "cache_read_input": "0.20", "output": "12.00"}, OPENAI_SOURCE, EFFECTIVE_FROM, None, OPENAI_NOTES + "gpt-5.6-terra"),
    ("openai", "gpt-5.6-sol", {"input_uncached": "5.00", "cache_read_input": "0.50", "output": "30.00"}, OPENAI_SOURCE, EFFECTIVE_FROM, None, OPENAI_NOTES + "gpt-5.6-sol"),
    ("anthropic", "claude-opus-5", {"input_uncached": "5.00", "cache_creation_input_5m": "6.25", "cache_creation_input_1h": "10.00", "cache_read_input": "0.50", "output": "25.00"}, ANTHROPIC_SOURCE, EFFECTIVE_FROM, None, ANTHROPIC_NOTES),
    ("anthropic", "claude-sonnet-5", {"input_uncached": "2.00", "cache_creation_input_5m": "2.50", "cache_creation_input_1h": "4.00", "cache_read_input": "0.20", "output": "10.00"}, ANTHROPIC_SOURCE, EFFECTIVE_FROM, SONNET_5_STANDARD_FROM, ANTHROPIC_NOTES),
    ("anthropic", "claude-sonnet-5", {"input_uncached": "3.00", "cache_creation_input_5m": "3.75", "cache_creation_input_1h": "6.00", "cache_read_input": "0.30", "output": "15.00"}, ANTHROPIC_FUTURE_SOURCE, SONNET_5_STANDARD_FROM, None, ANTHROPIC_NOTES),
    ("anthropic", "claude-fable-5", {"input_uncached": "10.00", "cache_creation_input_5m": "12.50", "cache_creation_input_1h": "20.00", "cache_read_input": "1.00", "output": "50.00"}, ANTHROPIC_SOURCE, EFFECTIVE_FROM, None, ANTHROPIC_NOTES),
    *(("anthropic", model_id, {"input_uncached": "5.00", "cache_creation_input_5m": "6.25", "cache_creation_input_1h": "10.00", "cache_read_input": "0.50", "output": "25.00"}, ANTHROPIC_SOURCE, EFFECTIVE_FROM, None, ANTHROPIC_NOTES) for model_id in ("claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-opus-4-5-20251101")),
    *(("anthropic", model_id, {"input_uncached": "3.00", "cache_creation_input_5m": "3.75", "cache_creation_input_1h": "6.00", "cache_read_input": "0.30", "output": "15.00"}, ANTHROPIC_SOURCE, EFFECTIVE_FROM, None, ANTHROPIC_NOTES) for model_id in ("claude-sonnet-4-6", "claude-sonnet-4-5-20250929")),
    ("anthropic", "claude-haiku-4-5-20251001", {"input_uncached": "1.00", "cache_creation_input_5m": "1.25", "cache_creation_input_1h": "2.00", "cache_read_input": "0.10", "output": "5.00"}, ANTHROPIC_SOURCE, EFFECTIVE_FROM, None, ANTHROPIC_NOTES),
)


def stable_id(provider: str, model_id: str, source: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"https://co-struct.ai/ai-price/{source}/{provider}/{model_id}")


def pricing_table() -> sa.TableClause:
    return sa.table(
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


def upgrade() -> None:
    table = pricing_table()
    connection = op.get_bind()
    connection.execute(
        table.update().where(table.c.source == "openai_docs_2026_08_22").values(
            effective_to=EFFECTIVE_FROM,
            updated_at=datetime.now(timezone.utc),
        )
    )
    now = datetime.now(timezone.utc)
    for provider, model_id, rates, source, effective_from, effective_to, notes in ROWS:
        exists = connection.scalar(sa.select(sa.literal(1)).where(sa.exists(
            sa.select(table.c.id).where(
                table.c.provider == provider,
                table.c.model_id == model_id,
                table.c.service_tier == "standard",
                table.c.effective_from == effective_from,
            )
        )))
        if exists:
            continue
        connection.execute(table.insert().values(
            id=stable_id(provider, model_id, source),
            provider=provider,
            model_id=model_id,
            service_tier="standard",
            rates=rates,
            currency="USD",
            source=source,
            effective_from=effective_from,
            effective_to=effective_to,
            is_active=True,
            notes=notes,
            created_at=now,
            updated_at=now,
        ))


def downgrade() -> None:
    table = pricing_table()
    connection = op.get_bind()
    connection.execute(table.delete().where(table.c.source.in_((
        OPENAI_SOURCE,
        ANTHROPIC_SOURCE,
        ANTHROPIC_FUTURE_SOURCE,
    ))))
    connection.execute(
        table.update().where(
            table.c.source == "openai_docs_2026_08_22",
            table.c.model_id.in_(("gpt-5.6-luna", "gpt-5.6-terra")),
        ).values(effective_to=None, updated_at=datetime.now(timezone.utc))
    )
    connection.execute(
        table.update().where(
            table.c.source == "openai_docs_2026_08_22",
            table.c.model_id == "gpt-5.6-sol",
        ).values(
            effective_to=datetime(2026, 11, 22, tzinfo=timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
    )
