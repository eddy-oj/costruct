from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from httpx import AsyncClient

from app.config import settings
from app.database import SessionLocal
from app.models import PlatformAuditEvent, RefreshSession
from app.security import token_digest
from sqlalchemy import select, update


def token_from_message(message: str, prefix: str) -> str:
    match = re.search(rf"({prefix}_[A-Za-z0-9_-]+)", message)
    assert match
    return match.group(1)


async def test_onboarding_state_starts_pending_and_persists_for_the_current_user(
    client: AsyncClient,
):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "onboarding@example.com",
        "password": "strong-test-password",
        "display_name": "New User",
    })
    assert registered.status_code == 201, registered.text
    body = registered.json()
    assert body["user"]["first_run_welcome_status"] == "pending"
    assert body["user"]["canvas_tour_status"] == "pending"
    assert body["user"]["canvas_view_mode"] == "3d"
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    welcome = await client.patch("/api/v1/auth/onboarding", headers=headers, json={
        "first_run_welcome_status": "viewed",
    })
    assert welcome.status_code == 200, welcome.text
    assert welcome.json()["first_run_welcome_status"] == "viewed"
    assert welcome.json()["canvas_tour_status"] == "pending"

    tour = await client.patch("/api/v1/auth/onboarding", headers=headers, json={
        "canvas_tour_status": "dismissed",
    })
    assert tour.status_code == 200, tour.text
    assert tour.json()["canvas_tour_status"] == "dismissed"

    current = await client.get("/api/v1/auth/me", headers=headers)
    assert current.status_code == 200, current.text
    assert current.json()["first_run_welcome_status"] == "viewed"
    assert current.json()["canvas_tour_status"] == "dismissed"
    assert current.json()["canvas_view_mode"] == "3d"


async def test_canvas_view_mode_is_a_durable_user_preference(
    client: AsyncClient,
    auth: dict[str, str],
):
    current = await client.get("/api/v1/auth/me", headers=auth)
    assert current.status_code == 200, current.text
    assert current.json()["canvas_view_mode"] == "3d"

    updated = await client.patch("/api/v1/auth/preferences", headers=auth, json={"canvas_view_mode": "2d"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["canvas_view_mode"] == "2d"

    persisted = await client.get("/api/v1/auth/me", headers=auth)
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()["canvas_view_mode"] == "2d"

    logged_in = await client.post("/api/v1/auth/login", json={
        "email": "planner@example.com",
        "password": "strong-test-password",
    })
    assert logged_in.status_code == 200, logged_in.text
    assert logged_in.json()["user"]["canvas_view_mode"] == "2d"

    refreshed = await client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["user"]["canvas_view_mode"] == "2d"


async def test_relationship_visibility_is_private_durable_and_defaults_off(client: AsyncClient, auth: dict[str, str]):
    current = await client.get("/api/v1/auth/me", headers=auth)
    assert current.json()["dbml_relationships_visible"] is False
    user_id = current.json()["id"]
    updated = await client.patch("/api/v1/auth/preferences", headers=auth, json={"dbml_relationships_visible": True})
    assert updated.status_code == 200, updated.text
    assert updated.json()["dbml_relationships_visible"] is True
    async with SessionLocal() as session:
        from uuid import UUID
        from app.models import User
        stored = await session.get(User, UUID(user_id))
        assert stored.dbml_relationships_visible is True
    persisted = await client.get("/api/v1/auth/me", headers=auth)
    assert persisted.json()["dbml_relationships_visible"] is True
    other = await client.post("/api/v1/auth/register", json={
        "email": "relationship-view@example.com", "password": "strong-test-password", "display_name": "Other user",
    })
    assert other.status_code == 201, other.text
    assert other.json()["user"]["dbml_relationships_visible"] is False
    hidden = await client.patch("/api/v1/auth/preferences", headers=auth, json={"dbml_relationships_visible": False})
    assert hidden.status_code == 200
    assert hidden.json()["dbml_relationships_visible"] is False
    assert (await client.get("/api/v1/auth/me", headers=auth)).json()["dbml_relationships_visible"] is False
    for value in (None, "true", 1):
        invalid = await client.patch("/api/v1/auth/preferences", headers=auth, json={"dbml_relationships_visible": value})
        assert invalid.status_code == 422, invalid.text
    unauthenticated = await client.patch("/api/v1/auth/preferences", json={"dbml_relationships_visible": True})
    assert unauthenticated.status_code == 401


async def test_canvas_view_mode_rejects_empty_invalid_and_unauthenticated_updates(
    client: AsyncClient,
    auth: dict[str, str],
):
    for payload in ({}, {"canvas_view_mode": None}, {"canvas_view_mode": "4d"}):
        response = await client.patch("/api/v1/auth/preferences", headers=auth, json=payload)
        assert response.status_code == 422, response.text

    unauthenticated = await client.patch("/api/v1/auth/preferences", json={"canvas_view_mode": "2d"})
    assert unauthenticated.status_code == 401, unauthenticated.text


async def test_onboarding_state_rejects_empty_or_invalid_updates(
    client: AsyncClient,
    auth: dict[str, str],
):
    for payload in ({}, {"canvas_tour_status": None}, {"canvas_tour_status": "pending"}):
        response = await client.patch("/api/v1/auth/onboarding", headers=auth, json=payload)
        assert response.status_code == 422, response.text

    unauthenticated = await client.patch("/api/v1/auth/onboarding", json={
        "canvas_tour_status": "viewed",
    })
    assert unauthenticated.status_code == 401, unauthenticated.text


async def test_required_email_verification_is_single_use_and_blocks_login(
    client: AsyncClient,
    monkeypatch,
):
    delivered: list[tuple[str, str, str]] = []

    async def capture(recipient: str, subject: str, text: str) -> None:
        delivered.append((recipient, subject, text))

    monkeypatch.setattr(settings, "email_verification_required", True)
    monkeypatch.setattr("app.routers.auth.send_account_email", capture)
    registered = await client.post("/api/v1/auth/register", json={
        "email": "verify@example.com",
        "password": "strong-test-password",
        "display_name": "Verification User",
    })
    assert registered.status_code == 202, registered.text
    assert registered.json()["verification_required"] is True
    assert "access_token" not in registered.json()
    assert len(delivered) == 1
    assert "/verify-email#token=" in delivered[0][2]
    assert "/verify-email?token=" not in delivered[0][2]

    blocked = await client.post("/api/v1/auth/login", json={
        "email": "verify@example.com", "password": "strong-test-password",
    })
    assert blocked.status_code == 403

    raw = token_from_message(delivered[0][2], "verify")
    verified = await client.post("/api/v1/auth/verification/confirm", json={"token": raw})
    assert verified.status_code == 200, verified.text
    assert (await client.post("/api/v1/auth/verification/confirm", json={"token": raw})).status_code == 400

    login = await client.post("/api/v1/auth/login", json={
        "email": "verify@example.com", "password": "strong-test-password",
    })
    assert login.status_code == 200, login.text
    assert login.json()["user"]["email_verified"] is True
    assert login.json()["user"]["first_run_welcome_status"] == "pending"
    assert login.json()["user"]["canvas_tour_status"] == "pending"


async def test_password_reset_is_enumeration_safe_single_use_and_revokes_sessions(
    client: AsyncClient,
    monkeypatch,
):
    delivered: list[str] = []

    async def capture(_recipient: str, _subject: str, text: str) -> None:
        delivered.append(text)

    monkeypatch.setattr("app.routers.auth.send_account_email", capture)
    registered = await client.post("/api/v1/auth/register", json={
        "email": "reset@example.com",
        "password": "old-password-strong",
        "display_name": "Reset User",
    })
    assert registered.status_code == 201
    old_refresh = client.cookies.get("costruct_refresh")

    unknown = await client.post("/api/v1/auth/password-reset/request", json={"email": "unknown@example.com"})
    requested = await client.post("/api/v1/auth/password-reset/request", json={"email": "reset@example.com"})
    assert unknown.status_code == requested.status_code == 202
    assert unknown.json() == requested.json()
    assert len(delivered) == 1
    assert "/reset-password#token=" in delivered[0]
    assert "/reset-password?token=" not in delivered[0]

    raw = token_from_message(delivered[0], "reset")
    reset = await client.post("/api/v1/auth/password-reset/confirm", json={
        "token": raw, "password": "new-password-strong",
    })
    assert reset.status_code == 200, reset.text
    assert (await client.post("/api/v1/auth/password-reset/confirm", json={
        "token": raw, "password": "another-password-strong",
    })).status_code == 400
    assert (await client.post("/api/v1/auth/login", json={
        "email": "reset@example.com", "password": "old-password-strong",
    })).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={
        "email": "reset@example.com", "password": "new-password-strong",
    })).status_code == 200

    client.cookies.set("costruct_refresh", old_refresh, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401


async def test_refresh_token_reuse_revokes_the_entire_rotation_family(client: AsyncClient):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "refresh-family@example.com",
        "password": "strong-test-password",
        "display_name": "Refresh Family",
    })
    assert registered.status_code == 201, registered.text
    original = client.cookies.get("costruct_refresh")

    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    successor = client.cookies.get("costruct_refresh")
    assert successor and successor != original

    # Past the grace window for tabs racing each other, a replay is treated as theft.
    async with SessionLocal() as session:
        await session.execute(update(RefreshSession).where(
            RefreshSession.token_hash == token_digest(original),
        ).values(revoked_at=datetime.now(timezone.utc) - timedelta(minutes=5)))
        await session.commit()
    client.cookies.set("costruct_refresh", original, path="/api/v1/auth")
    replay = await client.post("/api/v1/auth/refresh")
    assert replay.status_code == 401, replay.text
    assert replay.json()["detail"]["code"] == "refresh_token_reused"

    client.cookies.set("costruct_refresh", successor, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    async with SessionLocal() as session:
        assert await session.scalar(select(PlatformAuditEvent).where(
            PlatformAuditEvent.event_type == "auth.refresh_token_reused",
        )) is not None


async def test_two_tabs_renewing_at_once_stay_signed_in(client: AsyncClient):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "two-tabs@example.com",
        "password": "strong-test-password",
        "display_name": "Two Tabs",
    })
    assert registered.status_code == 201, registered.text
    shared = client.cookies.get("costruct_refresh")

    first = await client.post("/api/v1/auth/refresh")
    assert first.status_code == 200, first.text

    client.cookies.set("costruct_refresh", shared, path="/api/v1/auth")
    second = await client.post("/api/v1/auth/refresh")
    assert second.status_code == 200, second.text
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200


async def test_an_old_token_after_sign_out_is_still_refused(client: AsyncClient):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "signed-out@example.com",
        "password": "strong-test-password",
        "display_name": "Signed Out",
    })
    assert registered.status_code == 201, registered.text
    original = client.cookies.get("costruct_refresh")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    assert (await client.post("/api/v1/auth/logout")).status_code in (200, 204)

    client.cookies.set("costruct_refresh", original, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
