from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.config import settings
from app.database import SessionLocal
from app.models import SocialIdentity, User
from app.routers import auth as auth_router
from app.social_auth import SocialProfile, callback_url


@pytest.mark.parametrize("provider", ("google", "microsoft", "github"))
def test_every_social_provider_uses_the_native_fastapi_callback(provider, monkeypatch):
    monkeypatch.setattr(settings, "api_public_origin", "https://co-struct.ai/")

    assert callback_url(provider) == (
        f"https://co-struct.ai/api/v1/auth/social/{provider}/callback"
    )


@pytest.mark.asyncio
async def test_social_provider_catalogue_is_visible_when_unconfigured(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    for name in (
        "google_oauth_client_id", "google_oauth_client_secret",
        "microsoft_oauth_client_id", "microsoft_oauth_client_secret",
        "github_oauth_client_id", "github_oauth_client_secret",
    ):
        monkeypatch.setattr(settings, name, None)
    response = await client.get("/api/v1/auth/social/providers")

    assert response.status_code == 200
    assert response.json() == [
        {"key": "google", "label": "Google", "enabled": False},
        {"key": "microsoft", "label": "Microsoft", "enabled": False},
        {"key": "github", "label": "GitHub", "enabled": False},
    ]


@pytest.mark.asyncio
async def test_social_login_uses_state_cookie_pkce_and_creates_one_linked_account(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "google_oauth_client_id", "google-client")
    monkeypatch.setattr(settings, "google_oauth_client_secret", "google-secret")
    monkeypatch.setattr(settings, "api_public_origin", "http://test")

    start = await client.get(
        "/api/v1/auth/social/google/start",
        params={"return_to": "/invitation?token=local"},
    )
    assert start.status_code == 302
    location = urlparse(start.headers["location"])
    query = parse_qs(location.query)
    assert location.netloc == "accounts.google.com"
    assert query["client_id"] == ["google-client"]
    assert query["redirect_uri"] == ["http://test/api/v1/auth/social/google/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) >= 43
    assert "HttpOnly" in start.headers["set-cookie"]
    assert "SameSite=lax" in start.headers["set-cookie"]

    captured: list[tuple[str, str, str]] = []

    async def verified_profile(provider: str, code: str, verifier: str) -> SocialProfile:
        captured.append((provider, code, verifier))
        return SocialProfile(
            subject="google-user-42",
            email="ada@example.com",
            display_name="Ada Lovelace",
            email_verified=True,
        )

    monkeypatch.setattr(auth_router, "exchange_social_profile", verified_profile)
    callback = await client.get(
        "/api/v1/auth/social/google/callback",
        params={"code": "provider-code", "state": query["state"][0]},
    )
    assert callback.status_code == 307
    callback_location = urlparse(callback.headers["location"])
    callback_query = parse_qs(callback_location.query)
    assert callback_location.path == "/auth/social/complete"
    assert callback_query["return_to"] == ["/invitation?token=local"]
    assert callback_location.fragment == ""
    assert "access_token" not in callback.headers["location"]
    restored = await client.post("/api/v1/auth/refresh")
    assert restored.status_code == 200, restored.text
    assert restored.json()["access_token"]
    assert captured[0][0:2] == ("google", "provider-code")
    assert len(captured[0][2]) >= 43
    assert "Max-Age=0" in callback.headers["set-cookie"]

    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "ada@example.com"))
        assert user is not None and user.email_verified
        assert user.first_run_welcome_status == "pending"
        assert user.canvas_tour_status == "pending"
        identity = await session.scalar(select(SocialIdentity).where(SocialIdentity.user_id == user.id))
        assert identity is not None
        assert (identity.provider, identity.subject) == ("google", "google-user-42")

    # A subsequent login with the same provider subject reuses both canonical rows.
    start_again = await client.get("/api/v1/auth/social/google/start")
    next_state = parse_qs(urlparse(start_again.headers["location"]).query)["state"][0]
    callback_again = await client.get(
        "/api/v1/auth/social/google/callback",
        params={"code": "provider-code-2", "state": next_state},
    )
    assert callback_again.status_code == 307
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1
        assert await session.scalar(select(func.count()).select_from(SocialIdentity)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ("google", "microsoft", "github"))
async def test_social_login_links_to_an_existing_password_account_by_verified_email(
    provider: str,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "existing@example.com",
        "password": "existing-password-123",
        "display_name": "Existing User",
    })
    assert registered.status_code == 201, registered.text
    original_user_id = registered.json()["user"]["id"]

    monkeypatch.setattr(settings, f"{provider}_oauth_client_id", f"{provider}-client")
    monkeypatch.setattr(settings, f"{provider}_oauth_client_secret", f"{provider}-secret")
    monkeypatch.setattr(settings, "api_public_origin", "http://test")

    async def verified_profile(_provider: str, _code: str, _verifier: str) -> SocialProfile:
        return SocialProfile(
            subject=f"{provider}-existing-subject",
            email="Existing@Example.com",
            display_name="Social Display Name",
            email_verified=True,
        )

    monkeypatch.setattr(auth_router, "exchange_social_profile", verified_profile)
    start = await client.get(f"/api/v1/auth/social/{provider}/start")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    callback = await client.get(
        f"/api/v1/auth/social/{provider}/callback",
        params={"code": "provider-code", "state": state},
    )
    assert callback.status_code == 307

    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "existing@example.com"))
        assert user is not None
        assert str(user.id) == original_user_id
        assert user.display_name == "Existing User"
        assert await session.scalar(select(func.count()).select_from(User)) == 1
        identity = await session.scalar(select(SocialIdentity).where(
            SocialIdentity.user_id == user.id,
            SocialIdentity.provider == provider,
        ))
        assert identity is not None
        assert identity.subject == f"{provider}-existing-subject"

    password_login = await client.post("/api/v1/auth/login", json={
        "email": "existing@example.com",
        "password": "existing-password-123",
    })
    assert password_login.status_code == 200, password_login.text
    assert password_login.json()["user"]["id"] == original_user_id


@pytest.mark.asyncio
async def test_social_callback_rejects_state_not_bound_to_browser(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "frontend_origin", "http://frontend.test")
    monkeypatch.setattr(settings, "github_oauth_client_id", "github-client")
    monkeypatch.setattr(settings, "github_oauth_client_secret", "github-secret")
    response = await client.get(
        "/api/v1/auth/social/github/callback",
        params={"code": "code", "state": "untrusted"},
    )
    assert response.status_code == 307
    assert response.headers["location"] == "http://frontend.test/login?social_error=state_expired"
    assert "Max-Age=0" in response.headers["set-cookie"]


@pytest.mark.asyncio
async def test_unconfigured_social_provider_cannot_start(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "google_oauth_client_id", None)
    monkeypatch.setattr(settings, "google_oauth_client_secret", None)
    response = await client.get("/api/v1/auth/social/google/start")
    assert response.status_code == 503
