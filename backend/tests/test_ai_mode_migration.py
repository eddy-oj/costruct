from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine

from app.database import Base
from app import models  # noqa: F401


BACKEND_ROOT = Path(__file__).resolve().parents[1]
PRE_GOAL_REVISION = "1e2f3a4b5c6d"


def _run_alembic(database_url: str, *arguments: str) -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = database_url
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def _insert(connection: sqlite3.Connection, table: str, values: dict[str, Any]) -> None:
    """Fill incidental historical NOT NULL columns while keeping fixtures explicit."""
    row = dict(values)
    for _index, name, column_type, not_null, default, primary_key in connection.execute(
        f'PRAGMA table_info("{table}")'
    ):
        if name in row or not not_null or default is not None:
            continue
        if primary_key:
            raise AssertionError(f"The migration fixture must provide {table}.{name}")
        normalized_type = str(column_type).upper()
        if name.endswith("_at"):
            row[name] = "2026-08-23 10:00:00+00:00"
        elif "BOOL" in normalized_type or "INT" in normalized_type:
            row[name] = 0
        elif "JSON" in normalized_type:
            row[name] = "{}"
        else:
            row[name] = ""
    columns = ", ".join(f'"{name}"' for name in row)
    placeholders = ", ".join("?" for _name in row)
    connection.execute(
        f'INSERT INTO "{table}" ({columns}) VALUES ({placeholders})',
        tuple(row.values()),
    )


def test_upgrade_canonicalizes_both_legacy_modes_and_deduplicates_policies(tmp_path: Path) -> None:
    database_path = tmp_path / "legacy-ai-modes.sqlite"
    database_url = f"sqlite+aiosqlite:///{database_path}"
    bootstrap_engine = create_engine(f"sqlite:///{database_path}")
    try:
        Base.metadata.create_all(bootstrap_engine)
    finally:
        bootstrap_engine.dispose()
    _run_alembic(database_url, "stamp", "head")
    _run_alembic(database_url, "downgrade", PRE_GOAL_REVISION)

    user_id = "00000000000000000000000000000001"
    organization_id = "00000000000000000000000000000002"
    guided_project_id = "00000000000000000000000000000003"
    planning_project_id = "00000000000000000000000000000004"
    guided_conversation_id = "00000000000000000000000000000005"
    planning_conversation_id = "00000000000000000000000000000006"
    now = "2026-08-23 10:00:00+00:00"

    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        _insert(connection, "users", {
            "id": user_id,
            "email": "migration@example.test",
            "password_hash": "not-a-real-password-hash",
            "display_name": "Migration Fixture",
            "is_active": 1,
            "created_at": now,
            "updated_at": now,
        })
        _insert(connection, "organizations", {
            "id": organization_id,
            "name": "Migration workspace",
            "plan_key": "free",
            "plan_source": "system",
            "ai_policy": json.dumps({
                "is_enabled": True,
                "allowed_modes": [
                    "advisor", "guided", "planning", "guided", "agent", "planning",
                ],
                "max_credit_budget": 40,
            }),
            "created_at": now,
            "updated_at": now,
        })
        for project_id, name in (
            (guided_project_id, "Guided project"),
            (planning_project_id, "Planning project"),
        ):
            _insert(connection, "projects", {
                "id": project_id,
                "name": name,
                "description": "Migration regression fixture",
                "owner_id": user_id,
                "organization_id": organization_id,
                "created_at": now,
                "updated_at": now,
            })
        for index, (project_id, default_mode, allowed_modes) in enumerate((
            (
                guided_project_id,
                "guided",
                ["advisor", "guided", "planning", "guided", "agent", "planning"],
            ),
            (
                planning_project_id,
                "planning",
                ["planning", "guided", "planning", "agent", "guided"],
            ),
        ), start=7):
            _insert(connection, "project_ai_configurations", {
                "id": f"{index:032x}",
                "project_id": project_id,
                "is_enabled": 1,
                "default_mode": default_mode,
                "allowed_modes": json.dumps(allowed_modes),
                "allowed_model_names": json.dumps([
                    "gpt-5.6-luna", "gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-terra",
                ]),
                "max_credit_budget": 40,
                "system_instructions": "",
                "allowed_skill_ids": "[]",
                "context_policy": "project_and_selection",
                "write_policy": "governed_review",
                "updated_by_id": user_id,
                "created_at": now,
                "updated_at": now,
            })
        for conversation_id, project_id, mode, context in (
            (
                guided_conversation_id,
                guided_project_id,
                "guided",
                {"guided_planning_level": "high", "ai_model_name": "gpt-5.6-luna"},
            ),
            (
                planning_conversation_id,
                planning_project_id,
                "planning",
                {
                    "guided_planning_level": "medium",
                    "plan_guidance_level": "low",
                    "ai_model_name": "gpt-5.6-terra",
                },
            ),
        ):
            _insert(connection, "ai_conversations", {
                "id": conversation_id,
                "project_id": project_id,
                "created_by_id": user_id,
                "active_board_id": None,
                "title": f"Legacy {mode}",
                "mode": mode,
                "context": json.dumps(context),
                "selected_skill_ids": "[]",
                "archived_at": None,
                "created_at": now,
                "updated_at": now,
            })
        connection.commit()

    _run_alembic(database_url, "upgrade", "head")

    with sqlite3.connect(database_path) as connection:
        organization_policy = json.loads(connection.execute(
            "SELECT ai_policy FROM organizations WHERE id = ?", (organization_id,)
        ).fetchone()[0])
        assert organization_policy["allowed_modes"] == ["advisor", "plan", "agent", "goal"]
        assert organization_policy["max_credit_budget"] == 40

        configurations = connection.execute(
            "SELECT project_id, default_mode, allowed_modes, allowed_model_ids "
            "FROM project_ai_configurations ORDER BY project_id"
        ).fetchall()
        assert configurations == [
            (
                guided_project_id,
                "plan",
                json.dumps(["advisor", "plan", "agent", "goal"]),
                json.dumps(["openai:gpt-5.6-luna", "openai:gpt-5.6-terra"]),
            ),
            (
                planning_project_id,
                "plan",
                json.dumps(["plan", "agent", "goal"]),
                json.dumps(["openai:gpt-5.6-luna", "openai:gpt-5.6-terra"]),
            ),
        ]

        conversations = connection.execute(
            "SELECT id, mode, provider, model_name, reasoning_effort, context, "
            "model_selection_id, credential_source "
            "FROM ai_conversations ORDER BY id"
        ).fetchall()
        assert [(row[0], row[1], row[2], row[3], row[4], row[6], row[7]) for row in conversations] == [
            (guided_conversation_id, "plan", "openai", "gpt-5.6-luna", "medium", "openai:gpt-5.6-luna", "platform"),
            (planning_conversation_id, "plan", "openai", "gpt-5.6-terra", "medium", "openai:gpt-5.6-terra", "platform"),
        ]
        guided_context = json.loads(conversations[0][5])
        planning_context = json.loads(conversations[1][5])
        assert guided_context == {"ai_model_name": "gpt-5.6-luna"}
        assert planning_context == {"ai_model_name": "gpt-5.6-terra"}
        assert "plan_guidance_level" not in guided_context
        assert "plan_guidance_level" not in planning_context

        catalog = connection.execute(
            "SELECT model_id, status, is_available, supported_reasoning_efforts, "
            "default_reasoning_effort FROM ai_model_catalog_entries "
            "WHERE provider = 'openai' ORDER BY model_id"
        ).fetchall()
        assert catalog == [
            (model_id, "approved", 1, json.dumps(["none", "low", "medium", "high", "xhigh", "max"]), "medium")
            for model_id in ("gpt-5.6-luna", "gpt-5.6-sol", "gpt-5.6-terra")
        ]

        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert revision == "r2c3d4e5f6a7"
