import pytest
from httpx import AsyncClient

from app.config import settings
from app.main import _is_trusted_frontend_origin


async def test_cookie_auth_rejects_cross_site_origin_without_consuming_session(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    rejected = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": "https://attacker.example"},
    )
    assert rejected.status_code == 403
    assert rejected.json()["detail"]["code"] == "csrf_origin_rejected"
    assert rejected.headers["x-content-type-options"] == "nosniff"
    assert rejected.headers["x-request-id"]

    accepted = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": "http://localhost:5173"},
    )
    assert accepted.status_code == 200, accepted.text


async def test_fetch_metadata_protects_cookie_auth_but_not_bearer_routes(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    rejected = await client.post(
        "/api/v1/auth/logout",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert rejected.status_code == 403

    still_valid = await client.post("/api/v1/auth/refresh")
    assert still_valid.status_code == 200, still_valid.text

    bearer_request = await client.get(
        "/api/v1/projects",
        headers={**auth, "Origin": "https://attacker.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert bearer_request.status_code == 200


async def test_cookie_auth_accepts_equivalent_development_loopback_origin(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    accepted = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": "http://127.0.0.1:5173"},
    )
    assert accepted.status_code == 200, accepted.text


@pytest.mark.parametrize(
    ("environment", "origin", "trusted"),
    [
        ("development", "http://127.0.0.1:5173", True),
        ("development", "http://[::1]:5173", True),
        ("development", "http://localhost:5173/", True),
        ("development", "http://127.0.0.1:5174", False),
        ("development", "https://127.0.0.1:5173", False),
        ("development", "http://attacker.example:5173", False),
        ("development", "http://localhost.attacker.example:5173", False),
        ("production", "http://127.0.0.1:5173", False),
        ("production", "http://localhost:5173", True),
    ],
)
def test_loopback_origin_aliases_are_trusted_only_in_local_environments(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    origin: str,
    trusted: bool,
) -> None:
    monkeypatch.setattr(settings, "environment", environment)
    monkeypatch.setattr(settings, "frontend_origin", "http://localhost:5173")
    assert _is_trusted_frontend_origin(origin) is trusted
