from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.models import User


async def test_request_ids_structured_logs_and_protected_component_health(client, auth, caplog, monkeypatch):
    monkeypatch.setattr("app.config.settings.stripe_secret_key", None)
    monkeypatch.setattr("app.config.settings.stripe_webhook_secret", None)
    caplog.set_level(logging.INFO, logger="costruct.request")
    health = await client.get(
        "/api/v1/health", headers={"X-Request-ID": "browser-request-123"}
    )
    assert health.status_code == 200
    assert health.headers["X-Request-ID"] == "browser-request-123"
    request_event = json.loads(next(
        record.message for record in reversed(caplog.records)
        if record.name == "costruct.request"
    ))
    assert request_event["path"] == "/api/v1/health"
    assert request_event["status"] == 200
    assert request_event["duration_ms"] >= 0
    assert set(request_event) == {
        "event", "request_id", "method", "path", "status", "duration_ms",
    }

    replaced = await client.get(
        "/api/v1/health", headers={"X-Request-ID": "not a safe request id"}
    )
    assert replaced.headers["X-Request-ID"] != "not a safe request id"
    assert len(replaced.headers["X-Request-ID"]) == 32

    denied = await client.get("/api/v1/admin/operations/health", headers=auth)
    assert denied.status_code == 403
    monkeypatch.setattr("app.config.settings.agent_worker_secret", "worker-secret-with-more-than-32-characters")
    worker = await client.post(
        "/api/v1/agent-worker/status",
        headers={"X-Costruct-Worker-Secret": "worker-secret-with-more-than-32-characters"},
        json={
            "worker_id": "agent-worker-test",
            "kind": "agent",
            "status": "online",
            "capacity": 3,
            "active_jobs": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "version": "test",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "details": {},
        },
    )
    assert worker.status_code == 200, worker.text
    async with SessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert admin is not None
        admin.is_platform_admin = True
        await session.commit()
    operational = await client.get("/api/v1/admin/operations/health", headers=auth)
    assert operational.status_code == 200, operational.text
    body = operational.json()
    assert body["status"] == "ready"
    assert body["database"]["status"] == "available"
    assert body["database"]["schema_revision"] == "unmanaged"
    assert body["components"]["agent_worker"] == "healthy"
    assert body["components"]["scheduler"] == "not_configured"
    assert body["components"]["realtime"] == "local"
    assert body["queues"] == {
        "agent_queued": 0, "agent_active": 0, "mcp_active": 0,
        "billing_failed": 0, "support_open": 0,
        "privacy_open": 0,
    }
    assert body["workers"] == {
        "online": 1,
        "stale": 0,
        "capacity": 3,
        "active_jobs": 1,
        "nodes": [{
            "worker_id": "agent-worker-test",
            "kind": "agent",
            "status": "online",
            "capacity": 3,
            "active_jobs": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "version": "test",
            "last_seen_at": worker.json()["last_seen_at"],
        }],
    }
