import asyncio
from datetime import timedelta

from fastapi import Request
from sqlalchemy import select

from app.auth_rate_limit import AuthRateLimitExceeded, admit_scope, client_address
from app.config import settings
from app.database import SessionLocal
from app.models import AuthRateLimitBucket


async def test_login_limits_account_fingerprint_without_storing_identity(client) -> None:
    payload = {"email": "target@example.com", "password": "not-the-password"}
    responses = [await client.post("/api/v1/auth/login", json=payload) for _ in range(11)]

    assert [response.status_code for response in responses[:10]] == [401] * 10
    assert responses[10].status_code == 429
    assert responses[10].json()["detail"] == {
        "code": "authentication_rate_limited",
        "message": "Too many authentication attempts. Try again later.",
    }
    assert int(responses[10].headers["retry-after"]) > 0

    async with SessionLocal() as session:
        buckets = list(await session.scalars(select(AuthRateLimitBucket)))
        assert {bucket.operation_class for bucket in buckets} == {"login.client", "login.account"}
        assert all(len(bucket.scope_hash) == 64 for bucket in buckets)
        assert "target@example.com" not in "".join(bucket.scope_hash for bucket in buckets)


async def test_successful_logins_do_not_exhaust_the_failed_account_budget(client, auth) -> None:
    payload = {"email": "planner@example.com", "password": "strong-test-password"}
    responses = [await client.post("/api/v1/auth/login", json=payload) for _ in range(11)]

    assert [response.status_code for response in responses] == [200] * 11
    async with SessionLocal() as session:
        buckets = list(await session.scalars(select(AuthRateLimitBucket)))
        assert "login.account" not in {bucket.operation_class for bucket in buckets}
        assert next(bucket.request_count for bucket in buckets if bucket.operation_class == "login.client") == 11


async def test_atomic_bucket_never_admits_more_than_the_limit() -> None:
    async def attempt() -> bool:
        try:
            await admit_scope(
                "a" * 64,
                "login.account",
                limit=4,
                window=timedelta(minutes=5),
            )
            return True
        except AuthRateLimitExceeded:
            return False

    admitted = await asyncio.gather(*(attempt() for _ in range(8)))
    assert admitted.count(True) == 4
    assert admitted.count(False) == 4


def test_forwarded_address_uses_nearest_untrusted_hop(monkeypatch) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "172.16.0.0/12")
    request = Request({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": [(b"x-forwarded-for", b"203.0.113.8, 198.51.100.4")],
        "client": ("172.18.0.9", 43120),
        "server": ("api", 8010),
        "scheme": "http",
    })

    assert client_address(request) == "198.51.100.4"


def test_untrusted_peer_cannot_spoof_forwarded_address(monkeypatch) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "172.16.0.0/12")
    request = Request({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": [(b"x-forwarded-for", b"203.0.113.8")],
        "client": ("198.51.100.9", 43120),
        "server": ("api", 8010),
        "scheme": "http",
    })

    assert client_address(request) == "198.51.100.9"
