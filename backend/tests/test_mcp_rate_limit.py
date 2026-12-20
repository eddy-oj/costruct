from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app import mcp_server
from app.database import SessionLocal
from app.mcp_rate_limit import (
    LocalMCPRateLimiter,
    MCPRateLimitExceeded,
    PostgresMCPRateLimiter,
)
from app.models import MCPRateLimitBucket, MCPRequestLease


async def _create_token(client, auth, *, access_level: str = "write") -> tuple[dict, dict]:
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Limited MCP project", "description": "Admission control"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Limited client", "access_level": access_level, "expires_in_days": 30},
    )
    assert token_response.status_code == 201, token_response.text
    return project, token_response.json()


async def test_local_limiter_enforces_rate_and_releases_concurrency():
    token_id = uuid4()
    rate_limiter = LocalMCPRateLimiter(
        limits={"write": 2}, max_concurrent=4, window=timedelta(minutes=1)
    )
    for _ in range(2):
        lease = await rate_limiter.admit(token_id, "write")
        await lease.release()
    with pytest.raises(MCPRateLimitExceeded) as rate_rejection:
        await rate_limiter.admit(token_id, "write")
    assert rate_rejection.value.operation_class == "write"
    assert 1 <= rate_rejection.value.retry_after <= 60

    concurrency_limiter = LocalMCPRateLimiter(
        limits={"read": 20}, max_concurrent=2, lease_ttl=timedelta(seconds=30)
    )
    first = await concurrency_limiter.admit(token_id, "read")
    second = await concurrency_limiter.admit(token_id, "read")
    with pytest.raises(MCPRateLimitExceeded) as concurrency_rejection:
        await concurrency_limiter.admit(token_id, "read")
    assert concurrency_rejection.value.concurrency is True
    await first.release()
    replacement = await concurrency_limiter.admit(token_id, "read")
    await replacement.release()
    await second.release()


async def test_database_limiter_persists_bounded_buckets_and_expiring_leases(client, auth):
    _, token = await _create_token(client, auth)
    token_id = UUID(token["id"])
    limiter = PostgresMCPRateLimiter(limits={"auth": 2}, max_concurrent=1)

    first = await limiter.admit(token_id, "auth")
    with pytest.raises(MCPRateLimitExceeded) as concurrency_rejection:
        await limiter.admit(token_id, "auth")
    assert concurrency_rejection.value.concurrency is True
    await first.release()

    second = await limiter.admit(token_id, "auth")
    await second.release()
    with pytest.raises(MCPRateLimitExceeded) as rate_rejection:
        await limiter.admit(token_id, "auth")
    assert rate_rejection.value.operation_class == "auth"

    async with SessionLocal() as session:
        bucket_count = await session.scalar(select(func.count(MCPRateLimitBucket.id)))
        bucket = await session.scalar(select(MCPRateLimitBucket))
        lease_count = await session.scalar(select(func.count(MCPRequestLease.id)))
    assert bucket_count == 1
    assert bucket is not None and bucket.request_count == 2
    assert lease_count == 0


async def test_http_429_is_returned_before_mcp_tool_execution(client, auth, monkeypatch):
    project, token = await _create_token(client, auth, access_level="propose")

    class RejectingLimiter:
        async def admit(self, _token_id, operation_class):
            raise MCPRateLimitExceeded(operation_class, 17)

    monkeypatch.setattr(mcp_server, "mcp_rate_limiter", RejectingLimiter())
    response = await client.post(
        f"/mcp/{project['id']}/mcp",
        headers={
            "Authorization": f"Bearer {token['raw_token']}",
            "Accept": "application/json, text/event-stream",
            "X-Request-ID": "mcp-rate-rejection-123",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "create_canvas_node",
                "arguments": {
                    "board_id": str(uuid4()),
                    "node_type": "text",
                    "label": "Must not run",
                    "x": 0,
                    "y": 0,
                    "idempotency_key": "rate-rejected-write",
                },
            },
        },
    )

    assert response.status_code == 429
    assert response.headers["retry-after"] == "17"
    assert response.headers["x-request-id"] == "mcp-rate-rejection-123"
    assert response.json() == {
        "detail": "MCP rate limit exceeded",
        "operation_class": "proposal",
        "retry_after": 17,
    }
    proposals = await client.get(
        f"/api/v1/projects/{project['id']}/change-proposals?proposal_status=pending",
        headers=auth,
    )
    assert proposals.status_code == 200
    assert proposals.json() == []
