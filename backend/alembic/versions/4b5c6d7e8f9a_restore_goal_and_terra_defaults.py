"""Expose Goal to existing agent-enabled projects and restore the Terra default.

Revision ID: 4b5c6d7e8f9a
Revises: 3a4b5c6d7e8f
Create Date: 2026-08-23
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence, Union
from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision: str = "4b5c6d7e8f9a"
down_revision: Union[str, None] = "3a4b5c6d7e8f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPENAI_MODELS = ("gpt-5.6-luna", "gpt-5.6-sol", "gpt-5.6-terra")
OPENAI_REASONING_DEPTHS = ["none", "low", "medium", "high", "xhigh", "max"]


def _with_goal_when_agent_enabled(value: Any) -> list[str]:
    modes = [str(item).strip().lower() for item in (value or []) if str(item).strip()]
    modes = list(dict.fromkeys(modes))
    if "agent" in modes and "goal" not in modes:
        modes.append("goal")
    return modes


def upgrade() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    organizations = sa.Table("organizations", metadata, autoload_with=connection)
    project_configurations = sa.Table("project_ai_configurations", metadata, autoload_with=connection)
    platform_configurations = sa.Table("ai_platform_configurations", metadata, autoload_with=connection)
    provider_configurations = sa.Table("ai_provider_configurations", metadata, autoload_with=connection)
    model_catalog = sa.Table("ai_model_catalog_entries", metadata, autoload_with=connection)
    conversations = sa.Table("ai_conversations", metadata, autoload_with=connection)

    for row in connection.execute(sa.select(organizations.c.id, organizations.c.ai_policy)).mappings():
        policy = dict(row["ai_policy"] or {})
        policy["allowed_modes"] = _with_goal_when_agent_enabled(policy.get("allowed_modes"))
        connection.execute(organizations.update().where(
            organizations.c.id == row["id"]
        ).values(ai_policy=policy))

    for row in connection.execute(sa.select(
        project_configurations.c.id,
        project_configurations.c.allowed_modes,
    )).mappings():
        connection.execute(project_configurations.update().where(
            project_configurations.c.id == row["id"]
        ).values(allowed_modes=_with_goal_when_agent_enabled(row["allowed_modes"])))

    connection.execute(platform_configurations.update().where(
        platform_configurations.c.provider == "openai",
        platform_configurations.c.model_name.in_(["", "gpt-5.6-luna"]),
    ).values(model_name="gpt-5.6-terra", reasoning_effort="medium"))
    connection.execute(provider_configurations.update().where(
        provider_configurations.c.provider == "openai",
        provider_configurations.c.default_model_name.in_(["", "gpt-5.6-luna"]),
    ).values(default_model_name="gpt-5.6-terra"))

    now = datetime.now(timezone.utc)
    for model_id in OPENAI_MODELS:
        row = connection.execute(sa.select(model_catalog).where(
            model_catalog.c.provider == "openai",
            model_catalog.c.model_id == model_id,
        )).mappings().first()
        if row is None:
            connection.execute(model_catalog.insert().values(
                id=uuid4().hex,
                provider="openai",
                model_id=model_id,
                display_name=model_id,
                description="Release-curated OpenAI model with exact standard-token pricing.",
                status="approved",
                source="release_catalog",
                raw_metadata={},
                last_seen_at=now,
                is_available=True,
                supported_reasoning_efforts=OPENAI_REASONING_DEPTHS,
                default_reasoning_effort="medium",
                capability_source="openai-docs-2026-08-23",
                approved_at=now,
                approved_by_id=None,
                updated_by_id=None,
                created_at=now,
                updated_at=now,
            ))
            continue
        if row["status"] == "disabled":
            continue
        values: dict[str, Any] = {
            "display_name": model_id,
            "description": "Release-curated OpenAI model with exact standard-token pricing.",
            "last_seen_at": now,
            "is_available": True,
            "supported_reasoning_efforts": OPENAI_REASONING_DEPTHS,
            "default_reasoning_effort": "medium",
            "capability_source": "openai-docs-2026-08-23",
            "updated_at": now,
        }
        if row["source"] == "migration_preapproval_candidate" and row["status"] == "discovered":
            values.update(status="approved", source="release_catalog", approved_at=now)
        connection.execute(model_catalog.update().where(
            model_catalog.c.id == row["id"]
        ).values(**values))

    connection.execute(conversations.update().where(
        conversations.c.provider == "openai",
        conversations.c.model_name == "",
    ).values(model_name="gpt-5.6-terra", reasoning_effort="medium"))


def downgrade() -> None:
    # This is a forward-only data repair. Removing Goal from policies or
    # rewriting administrator model choices on downgrade would be destructive.
    pass
