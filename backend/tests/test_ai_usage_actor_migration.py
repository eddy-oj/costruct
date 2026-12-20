from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "a0b1c2d3e4f5"
TARGET_REVISION = "b1c2d3e4f5a6"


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


def test_upgrade_backfills_only_provable_missing_consumers(tmp_path: Path) -> None:
    database_path = tmp_path / "ai-usage-consumers.sqlite"
    database_url = f"sqlite+aiosqlite:///{database_path}"
    with sqlite3.connect(database_path) as connection:
        connection.executescript("""
            CREATE TABLE agent_runs (
                id TEXT PRIMARY KEY,
                created_by_id TEXT
            );
            CREATE TABLE ai_usage_events (
                id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                agent_run_id TEXT,
                actor_id TEXT
            );
            INSERT INTO agent_runs (id, created_by_id) VALUES
                ('run-1', 'consumer-1'),
                ('run-2', 'consumer-2');
            INSERT INTO ai_usage_events (id, event_type, agent_run_id, actor_id) VALUES
                ('usage-missing-consumer', 'consumption', 'run-1', NULL),
                ('usage-existing-consumer', 'consumption', 'run-2', 'consumer-original'),
                ('usage-missing-run', 'consumption', 'run-missing', NULL),
                ('reservation', 'reservation', 'run-1', NULL);
        """)

    _run_alembic(database_url, "stamp", PREVIOUS_REVISION)
    _run_alembic(database_url, "upgrade", TARGET_REVISION)

    with sqlite3.connect(database_path) as connection:
        rows = connection.execute(
            "SELECT id, actor_id FROM ai_usage_events ORDER BY id"
        ).fetchall()
        revision = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0]

    assert rows == [
        ("reservation", None),
        ("usage-existing-consumer", "consumer-original"),
        ("usage-missing-consumer", "consumer-1"),
        ("usage-missing-run", None),
    ]
    assert revision == TARGET_REVISION
