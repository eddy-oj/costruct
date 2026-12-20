from __future__ import annotations

from pydantic import SecretStr
from prometheus_client import CONTENT_TYPE_LATEST

from app.config import settings


async def test_metrics_require_dedicated_bearer_token(client, monkeypatch):
    token = "metrics-test-token-with-more-than-thirty-two-characters"
    monkeypatch.setattr(settings, "metrics_bearer_token", SecretStr(token))

    missing = await client.get("/metrics")
    invalid = await client.get("/metrics", headers={"Authorization": "Bearer wrong"})
    valid = await client.get("/metrics", headers={"Authorization": f"Bearer {token}"})

    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert invalid.status_code == 401
    assert valid.status_code == 200
    assert valid.headers["content-type"] == CONTENT_TYPE_LATEST
    assert valid.headers["cache-control"] == "no-store"


async def test_metrics_export_only_bounded_operational_labels(client, monkeypatch):
    token = "metrics-test-token-with-more-than-thirty-two-characters"
    monkeypatch.setattr(settings, "metrics_bearer_token", SecretStr(token))

    await client.get("/api/v1/health?private=value")
    response = await client.get(
        "/metrics",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert 'costruct_http_requests_total{method="GET",route="/api/v1/health",status_class="2xx"}' in response.text
    assert 'costruct_queue_depth{queue="agent_queued"} 0.0' in response.text
    assert 'costruct_queue_depth{queue="billing_failed"} 0.0' in response.text
    assert 'costruct_workers{kind="agent",state="online"} 0.0' in response.text
    assert 'costruct_realtime_state{state="local"} 1.0' in response.text
    assert 'costruct_ai_cost_sync_age_seconds{provider="openai"} 0.0' in response.text
    assert 'costruct_ai_cost_reconciliation_drift{provider="anthropic"} 0.0' in response.text
    assert 'costruct_ai_monthly_budget_ratio 0.0' in response.text
    assert "# HELP costruct_mcp_tool_requests_total" in response.text
    assert "# HELP costruct_mcp_tool_duration_seconds" in response.text
    assert "# HELP costruct_mcp_tool_request_bytes" in response.text
    assert "# HELP costruct_mcp_tool_response_bytes" in response.text
    assert "# HELP costruct_mcp_tool_conflicts_total" in response.text
    assert "private=value" not in response.text
    assert "planner@example.com" not in response.text
    assert token not in response.text


async def test_metrics_are_hidden_when_no_token_is_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_bearer_token", None)

    response = await client.get("/metrics")

    assert response.status_code == 404
