"""Use the provider reasoning effort as the only AI depth setting.

Revision ID: 5c6d7e8f9a0b
Revises: 4b5c6d7e8f9a
Create Date: 2026-08-23
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "5c6d7e8f9a0b"
down_revision: Union[str, None] = "4b5c6d7e8f9a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    conversations = sa.Table("ai_conversations", metadata, autoload_with=connection)
    model_catalog = sa.Table("ai_model_catalog_entries", metadata, autoload_with=connection)

    model_defaults = {
        (row["provider"], row["model_id"]): row["default_reasoning_effort"]
        for row in connection.execute(sa.select(
            model_catalog.c.provider,
            model_catalog.c.model_id,
            model_catalog.c.default_reasoning_effort,
        )).mappings()
        if row["default_reasoning_effort"]
    }

    for row in connection.execute(sa.select(
        conversations.c.id,
        conversations.c.provider,
        conversations.c.model_name,
        conversations.c.reasoning_effort,
        conversations.c.context,
    )).mappings():
        values: dict[str, object] = {}
        if isinstance(row["context"], Mapping):
            context = dict(row["context"])
            removed = context.pop("plan_guidance_level", None)
            removed_legacy = context.pop("guided_planning_level", None)
            if removed is not None or removed_legacy is not None:
                values["context"] = context
        if not str(row["reasoning_effort"] or "").strip():
            default_effort = model_defaults.get((row["provider"], row["model_name"]))
            if default_effort:
                values["reasoning_effort"] = default_effort
        if values:
            connection.execute(conversations.update().where(
                conversations.c.id == row["id"]
            ).values(**values))


def downgrade() -> None:
    # The removed Plan-only setting had no unambiguous relationship to vendor
    # reasoning effort, so recreating it would invent user data.
    pass
