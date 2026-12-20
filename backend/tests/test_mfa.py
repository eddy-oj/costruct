from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.mfa import _totp_code
from app.models import PlatformAuditEvent, User
from app.security import create_access_token


async def test_platform_admin_mfa_requirement_can_be_temporarily_disabled(
    client: AsyncClient,
    monkeypatch,
):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "temporary-admin@example.com",
        "password": "strong-test-password",
        "display_name": "Temporary Admin",
    })
    assert registered.status_code == 201, registered.text
    user_id = UUID(registered.json()["user"]["id"])
    headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    async with SessionLocal() as session:
        user = await session.get(User, user_id)
        assert user is not None
        user.is_platform_admin = True
        await session.commit()

    monkeypatch.setattr(settings, "platform_admin_mfa_required", False)

    status = await client.get("/api/v1/auth/mfa/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["required"] is False
    assert status.json()["enabled"] is False
    assert (await client.get("/api/v1/admin/overview", headers=headers)).status_code == 200


async def test_platform_administration_requires_recent_mfa_and_recovery_codes_are_single_use(
    client: AsyncClient,
):
    registered = await client.post("/api/v1/auth/register", json={
        "email": "platform-admin@example.com",
        "password": "strong-test-password",
        "display_name": "Platform Admin",
    })
    assert registered.status_code == 201, registered.text
    user_id = UUID(registered.json()["user"]["id"])
    initial_headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    async with SessionLocal() as session:
        user = await session.get(User, user_id)
        assert user is not None
        user.is_platform_admin = True
        await session.commit()

    blocked = await client.get("/api/v1/admin/overview", headers=initial_headers)
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["detail"]["code"] == "mfa_setup_required"

    setup = await client.post("/api/v1/auth/mfa/setup", headers=initial_headers)
    assert setup.status_code == 200, setup.text
    setup_body = setup.json()
    code = _totp_code(setup_body["secret"], int(time.time()) // 30)
    confirmed = await client.post("/api/v1/auth/mfa/confirm", headers=initial_headers, json={
        "setup_token": setup_body["setup_token"],
        "code": code,
    })
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["user"]["mfa_enabled"] is True
    assert len(body["recovery_codes"]) == 10
    verified_headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert (await client.get("/api/v1/admin/overview", headers=verified_headers)).status_code == 200

    stale = create_access_token(user_id, mfa_verified_at=datetime.now(timezone.utc) - timedelta(minutes=11))
    stale_response = await client.get(
        "/api/v1/admin/overview",
        headers={"Authorization": f"Bearer {stale}"},
    )
    assert stale_response.status_code == 403
    assert stale_response.json()["detail"]["code"] == "mfa_required"

    recovery = body["recovery_codes"][0]
    recovered = await client.post("/api/v1/auth/mfa/verify", headers=verified_headers, json={"code": recovery})
    assert recovered.status_code == 200, recovered.text
    recovered_headers = {"Authorization": f"Bearer {recovered.json()['access_token']}"}
    reused = await client.post("/api/v1/auth/mfa/verify", headers=recovered_headers, json={"code": recovery})
    assert reused.status_code == 400, reused.text
    assert reused.json()["detail"]["code"] == "mfa_code_invalid"

    async with SessionLocal() as session:
        events = set(await session.scalars(select(PlatformAuditEvent.event_type).where(
            PlatformAuditEvent.actor_id == user_id,
        )))
        assert {"auth.mfa_enabled", "auth.mfa_verified"} <= events
