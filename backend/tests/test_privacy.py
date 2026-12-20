from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from app.database import SessionLocal
from app.models import DataRightsRequest, PlatformAuditEvent, User


async def make_platform_admin() -> None:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert user
        user.is_platform_admin = True
        await session.commit()


async def test_user_can_request_review_and_export_personal_data(client, auth):
    created = await client.post(
        "/api/v1/privacy/requests", headers=auth, json={"request_type": "deletion"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "submitted"
    assert created.json()["requester_email"] == "planner@example.com"

    duplicate = await client.post(
        "/api/v1/privacy/requests", headers=auth, json={"request_type": "deletion"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "data_rights_request_open"

    exported = await client.get("/api/v1/privacy/export", headers=auth)
    assert exported.status_code == 200, exported.text
    body = exported.json()
    assert body["account"]["email"] == "planner@example.com"
    assert body["data_rights_requests"][0]["request_type"] == "deletion"
    assert body["organization_memberships"]
    assert body["project_memberships"] == []
    serialized = exported.text
    assert "password_hash" not in serialized
    assert "token_hash" not in serialized
    assert "refresh" not in serialized

    me = await client.get("/api/v1/auth/me", headers=auth)
    assert me.status_code == 200


async def test_platform_admin_routes_and_resolves_data_rights_request(client, auth):
    created = await client.post(
        "/api/v1/privacy/requests", headers=auth, json={"request_type": "access"}
    )
    request_id = created.json()["id"]
    denied = await client.get("/api/v1/admin/privacy/requests", headers=auth)
    assert denied.status_code == 403
    await make_platform_admin()

    queue = await client.get("/api/v1/admin/privacy/requests", headers=auth)
    assert queue.status_code == 200
    assert queue.json()[0]["id"] == request_id
    user_id = (await client.get("/api/v1/auth/me", headers=auth)).json()["id"]

    missing_summary = await client.patch(
        f"/api/v1/admin/privacy/requests/{request_id}",
        headers=auth,
        json={"status": "fulfilled"},
    )
    assert missing_summary.status_code == 422
    resolved = await client.patch(
        f"/api/v1/admin/privacy/requests/{request_id}",
        headers=auth,
        json={
            "status": "fulfilled",
            "assigned_to_id": user_id,
            "resolution_summary": "Identity verified and personal export supplied.",
        },
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "fulfilled"
    assert resolved.json()["resolved_at"] is not None

    async with SessionLocal() as session:
        item = await session.scalar(select(DataRightsRequest).where(DataRightsRequest.id == UUID(request_id)))
        audit = await session.scalar(select(PlatformAuditEvent).where(
            PlatformAuditEvent.event_type == "privacy.request_updated"
        ))
        assert item and item.resolution_summary.startswith("Identity verified")
        assert audit and audit.data["after"]["status"] == "fulfilled"
