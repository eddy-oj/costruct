from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.cookies import SimpleCookie
from uuid import UUID

import jwt
from httpx import AsyncClient
from sqlalchemy import select

from app.database import SessionLocal
from app.config import settings
from app.models import (
    CreditBalance,
    CreditTransaction,
    Organization,
    OrganizationSubscription,
    PlatformAuditEvent,
    User,
)
from test_agent_runs import create_project


async def make_fixture_user_platform_admin() -> None:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert user
        user.is_platform_admin = True
        await session.commit()


async def test_platform_admin_overview_and_user_controls_are_server_enforced(client: AsyncClient, auth: dict[str, str]):
    denied = await client.get("/api/v1/admin/overview", headers=auth)
    assert denied.status_code == 403
    await make_fixture_user_platform_admin()

    registered = await client.post("/api/v1/auth/register", json={
        "email": "managed-user@example.com",
        "password": "managed-user-password",
        "display_name": "Managed User",
    })
    assert registered.status_code == 201, registered.text
    target_id = registered.json()["user"]["id"]

    overview = await client.get("/api/v1/admin/overview", headers=auth)
    assert overview.status_code == 200, overview.text
    assert overview.json()["counts"]["users"] == 2
    assert overview.json()["counts"]["active_users"] == 2

    users = await client.get("/api/v1/admin/users?query=managed", headers=auth)
    assert users.status_code == 200
    assert [user["id"] for user in users.json()] == [target_id]
    suspended = await client.patch(
        f"/api/v1/admin/users/{target_id}",
        headers=auth,
        json={"is_active": False},
    )
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["is_active"] is False
    assert suspended.json()["is_platform_admin"] is False
    refreshed = await client.get("/api/v1/admin/overview", headers=auth)
    assert refreshed.json()["counts"]["active_users"] == 1
    assert refreshed.json()["recent_events"][0]["event_type"] == "platform.user_updated"


async def test_entitlement_overrides_are_access_only_expirable_and_audited(
    client: AsyncClient, auth: dict[str, str]
):
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    organization_id = organization["id"]
    override_path = f"/api/v1/admin/organizations/{organization_id}/entitlement-override"

    # Organisation ownership does not grant access to the private platform controls.
    denied = await client.put(
        override_path,
        headers=auth,
        json={"plan_key": "team", "reason": "Customer support grant", "expires_at": None},
    )
    assert denied.status_code == 403

    async with SessionLocal() as session:
        row = await session.get(Organization, UUID(organization_id))
        assert row
        row.plan_key = "pro"
        row.plan_source = "stripe"
        session.add(OrganizationSubscription(
            organization_id=row.id,
            mode="test",
            plan_key="pro",
            billing_cycle="monthly",
            status="active",
            stripe_customer_id="cus_admin_override",
            stripe_subscription_id="sub_admin_override",
        ))
        await session.commit()

    await make_fixture_user_platform_admin()
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    created = await client.put(
        override_path,
        headers=auth,
        json={
            "plan_key": "team",
            "reason": "Customer support grant",
            "expires_at": expiry.isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["plan_key"] == "team"
    assert created.json()["plan_source"] == "manual"
    assert created.json()["underlying_plan_key"] == "pro"
    assert created.json()["underlying_plan_source"] == "stripe"
    assert created.json()["entitlement_override"]["is_active"] is True

    invalid_expiry = await client.put(
        override_path,
        headers=auth,
        json={
            "plan_key": "enterprise",
            "reason": "Invalid retrospective grant",
            "expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        },
    )
    assert invalid_expiry.status_code == 422
    assert invalid_expiry.json()["detail"]["code"] == "override_expiry_must_be_future"

    replaced = await client.put(
        override_path,
        headers=auth,
        json={"plan_key": "enterprise", "reason": "Extended service recovery", "expires_at": None},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["plan_key"] == "enterprise"
    assert replaced.json()["entitlement_override"]["reason"] == "Extended service recovery"
    assert replaced.json()["entitlement_override"]["expires_at"] is None

    async with SessionLocal() as session:
        subscription = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == UUID(organization_id)
        ))
        assert subscription
        assert subscription.plan_key == "pro"
        assert subscription.status == "active"
        assert subscription.stripe_subscription_id == "sub_admin_override"

        row = await session.get(Organization, UUID(organization_id))
        assert row
        row.entitlement_override_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()

    expired = await client.get(
        "/api/v1/admin/accounts/organizations?override_state=expired",
        headers=auth,
    )
    assert expired.status_code == 200, expired.text
    assert expired.json()["items"][0]["id"] == organization_id
    assert expired.json()["items"][0]["plan_key"] == "pro"
    assert expired.json()["items"][0]["entitlement_override"]["is_active"] is False

    cleared = await client.post(
        f"{override_path}/clear",
        headers=auth,
        json={"reason": "Service recovery period ended"},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["plan_key"] == "pro"
    assert cleared.json()["plan_source"] == "stripe"
    assert cleared.json()["entitlement_override"] is None

    async with SessionLocal() as session:
        events = list(await session.scalars(select(PlatformAuditEvent).where(
            PlatformAuditEvent.entity_id == UUID(organization_id),
            PlatformAuditEvent.event_type.in_((
                "platform.entitlement_override_updated",
                "platform.entitlement_override_cleared",
            )),
        ).order_by(PlatformAuditEvent.created_at)))
        assert [event.event_type for event in events] == [
            "platform.entitlement_override_updated",
            "platform.entitlement_override_updated",
            "platform.entitlement_override_cleared",
        ]
        assert events[0].data["after"]["reason"] == "Customer support grant"
        assert events[-1].data["reason"] == "Service recovery period ended"


async def test_platform_credit_adjustments_append_to_the_ledger_and_protect_reservations(
    client: AsyncClient, auth: dict[str, str]
):
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    organization_id = organization["id"]
    adjustment_path = f"/api/v1/admin/organizations/{organization_id}/credit-adjustments"

    denied = await client.post(
        adjustment_path,
        headers=auth,
        json={"direction": "add", "amount_usd": "10.25", "reason": "Support credit"},
    )
    assert denied.status_code == 403

    await make_fixture_user_platform_admin()
    added = await client.post(
        adjustment_path,
        headers=auth,
        json={"direction": "add", "amount_usd": "10.25", "reason": "Support credit"},
    )
    assert added.status_code == 200, added.text
    assert added.json()["balance_usd"] == 10.25
    assert added.json()["available_usd"] == 10.25

    excessive_precision = await client.post(
        adjustment_path,
        headers=auth,
        json={"direction": "add", "amount_usd": "0.001", "reason": "Invalid precision"},
    )
    assert excessive_precision.status_code == 422

    async with SessionLocal() as session:
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == UUID(organization_id)
        ))
        assert balance
        balance.reserved = Decimal("4.00")
        await session.commit()

    below_reserved = await client.post(
        adjustment_path,
        headers=auth,
        json={"direction": "deduct", "amount_usd": "6.26", "reason": "Oversized correction"},
    )
    assert below_reserved.status_code == 422
    assert below_reserved.json()["detail"]["code"] == "credit_adjustment_below_reserved"

    deducted = await client.post(
        adjustment_path,
        headers=auth,
        json={"direction": "deduct", "amount_usd": "6.25", "reason": "Correct duplicate grant"},
    )
    assert deducted.status_code == 200, deducted.text
    assert deducted.json()["organization_id"] == organization_id
    assert deducted.json()["balance_usd"] == 4.0
    assert deducted.json()["reserved_usd"] == 4.0
    assert deducted.json()["available_usd"] == 0.0

    async with SessionLocal() as session:
        transactions = list(await session.scalars(select(CreditTransaction).where(
            CreditTransaction.organization_id == UUID(organization_id),
            CreditTransaction.transaction_type == "admin_adjustment",
        ).order_by(CreditTransaction.created_at)))
        assert len(transactions) == 2
        assert transactions[0].amount == Decimal("10.250000")
        assert transactions[0].balance_after == Decimal("10.250000")
        assert transactions[0].description == "Support credit"
        assert transactions[1].amount == Decimal("-6.250000")
        assert transactions[1].balance_after == Decimal("4.000000")
        assert transactions[1].description == "Correct duplicate grant"
        assert transactions[0].reference_id != transactions[1].reference_id

        events = list(await session.scalars(select(PlatformAuditEvent).where(
            PlatformAuditEvent.entity_id == UUID(organization_id),
            PlatformAuditEvent.event_type == "platform.credit_adjusted",
        ).order_by(PlatformAuditEvent.created_at)))
        assert len(events) == 2
        assert events[0].data["direction"] == "add"
        assert events[1].data["direction"] == "deduct"


async def test_platform_admin_grants_are_additive_and_last_admin_is_protected(
    client: AsyncClient, auth: dict[str, str]
):
    await make_fixture_user_platform_admin()
    registered = await client.post("/api/v1/auth/register", json={
        "email": "next-admin@example.com",
        "password": "next-admin-password",
        "display_name": "Next Admin",
    })
    assert registered.status_code == 201, registered.text
    target_id = registered.json()["user"]["id"]
    target_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    nonadmin_window = await client.patch(
        f"/api/v1/admin/users/{target_id}", headers=auth,
        json={"refresh_session_hours_override": 12},
    )
    assert nonadmin_window.status_code == 422

    granted = await client.patch(
        f"/api/v1/admin/users/{target_id}",
        headers=auth,
        json={"is_platform_admin": True, "refresh_session_hours_override": 12},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["refresh_session_hours_override"] == 12
    signed_in = await client.post("/api/v1/auth/login", json={
        "email": "next-admin@example.com", "password": "next-admin-password",
    })
    assert signed_in.status_code == 200, signed_in.text
    cookie = SimpleCookie()
    cookie.load(signed_in.headers["set-cookie"])
    assert cookie["costruct_refresh"]["max-age"] == str(12 * 3600)
    token = client.cookies.get("costruct_refresh")
    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    assert claims["exp"] - claims["iat"] == 12 * 3600
    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    rotated_cookie = SimpleCookie()
    rotated_cookie.load(rotated.headers["set-cookie"])
    assert rotated_cookie["costruct_refresh"]["max-age"] == str(12 * 3600)
    cleared = await client.patch(
        f"/api/v1/admin/users/{target_id}", headers=auth,
        json={"refresh_session_hours_override": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["refresh_session_hours_override"] is None
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401

    invalid_hours = await client.patch(
        f"/api/v1/admin/users/{target_id}",
        headers=auth,
        json={"refresh_session_hours_override": 169},
    )
    assert invalid_hours.status_code == 422
    fractional_hours = await client.patch(
        f"/api/v1/admin/users/{target_id}", headers=auth,
        json={"refresh_session_hours_override": 12.5},
    )
    assert fractional_hours.status_code == 422
    assert (await client.get("/api/v1/admin/overview", headers=auth)).status_code == 200
    target_denied = await client.get("/api/v1/admin/overview", headers=target_auth)
    assert target_denied.status_code == 403
    assert target_denied.json()["detail"]["code"] == "mfa_setup_required"

    async with SessionLocal() as session:
        admins = list(await session.scalars(select(User).where(User.is_platform_admin.is_(True))))
    assert len(admins) == 2
    account_page = await client.get("/api/v1/admin/accounts/users", headers=auth)
    assert account_page.json()["active_platform_admins"] == 2

    removed = await client.patch(f"/api/v1/admin/users/{target_id}", headers=auth, json={"is_platform_admin": False})
    assert removed.status_code == 200, removed.text
    assert removed.json()["refresh_session_hours_override"] is None
    own_id = (await client.get("/api/v1/auth/me", headers=auth)).json()["id"]
    last = await client.patch(f"/api/v1/admin/users/{own_id}", headers=auth, json={"is_active": False})
    assert last.status_code == 422


async def test_health_endpoints_probe_readiness_and_add_security_headers(client: AsyncClient):
    live = await client.get("/api/v1/health/live")
    ready = await client.get("/api/v1/health/ready")
    assert live.status_code == 200 and live.json() == {"status": "ok"}
    assert ready.status_code == 200 and ready.json() == {"status": "ready", "database": "available"}
    assert ready.headers["x-content-type-options"] == "nosniff"
    assert ready.headers["x-frame-options"] == "DENY"


async def test_platform_admin_can_browse_allowlisted_data_objects_without_secret_columns(
    client: AsyncClient, auth: dict[str, str]
):
    denied = await client.get("/api/v1/admin/data-objects", headers=auth)
    assert denied.status_code == 403
    await make_fixture_user_platform_admin()

    catalogue = await client.get("/api/v1/admin/data-objects", headers=auth)
    assert catalogue.status_code == 200
    assert {item["key"] for item in catalogue.json()} >= {
        "users", "projects", "model-objects", "versions", "agent-runs", "support-tickets",
    }

    page = await client.get("/api/v1/admin/data-objects/users?query=planner", headers=auth)
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 1
    assert page.json()["rows"][0]["email"] == "planner@example.com"
    assert "password_hash" not in page.json()["columns"]
    assert "token_hash" not in page.text

    missing = await client.get("/api/v1/admin/data-objects/arbitrary-table", headers=auth)
    assert missing.status_code == 404


async def test_platform_admin_ai_skill_data_object_crud_is_explicitly_allowlisted(
    client: AsyncClient, auth: dict[str, str]
):
    project = await create_project(client, auth)
    await make_fixture_user_platform_admin()
    owner = (await client.get("/api/v1/admin/users?query=planner", headers=auth)).json()[0]
    catalogue = (await client.get("/api/v1/admin/data-objects", headers=auth)).json()
    skills_definition = next(item for item in catalogue if item["key"] == "ai-skills")
    assert skills_definition["mutations"]["operations"] == ["create", "update", "delete"]
    assert next(item for item in catalogue if item["key"] == "users")["mutations"] is None

    created = await client.post("/api/v1/admin/data-objects/ai-skills", headers=auth, json={"values": {
        "project_id": project["id"], "owner_id": owner["id"], "scope": "project",
        "name": "Platform-created review", "description": "Review evidence", "instructions": "Require attributable evidence for every claim.",
    }})
    assert created.status_code == 201, created.text
    skill_id = created.json()["id"]
    updated = await client.patch(f"/api/v1/admin/data-objects/ai-skills/{skill_id}", headers=auth, json={"values": {
        "name": "Platform evidence review",
    }})
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Platform evidence review"
    archived = await client.delete(f"/api/v1/admin/data-objects/ai-skills/{skill_id}", headers=auth)
    assert archived.status_code == 204
    page = await client.get("/api/v1/admin/data-objects/ai-skills?query=Platform%20evidence", headers=auth)
    assert page.json()["rows"][0]["is_active"] is False
    denied = await client.post("/api/v1/admin/data-objects/users", headers=auth, json={"values": {}})
    assert denied.status_code == 405


async def test_platform_admin_can_effectively_date_ai_model_pricing(
    client: AsyncClient, auth: dict[str, str]
):
    await make_fixture_user_platform_admin()
    catalogue = (await client.get("/api/v1/admin/data-objects", headers=auth)).json()
    definition = next(item for item in catalogue if item["key"] == "ai-model-pricing")
    assert definition["mutations"]["operations"] == ["create", "update", "delete"]

    created = await client.post(
        "/api/v1/admin/data-objects/ai-model-pricing",
        headers=auth,
        json={"values": {
            "provider": "OpenAI",
            "model_id": "gpt-test",
            "service_tier": "standard",
            "rates": {"input_uncached": "0.000001", "output": "0.000002"},
            "effective_from": "2026-08-22T00:00:00Z",
            "source": "provider price sheet",
            "notes": "Test rate",
        }},
    )
    assert created.status_code == 201, created.text
    row_id = created.json()["id"]
    assert created.json()["provider"] == "openai"
    assert created.json()["currency"] == "USD"
    assert created.json()["rates"]["output"] == "0.000002"

    missing_required = await client.patch(
        f"/api/v1/admin/data-objects/ai-model-pricing/{row_id}",
        headers=auth,
        json={"values": {"rates": {"input_uncached": "0.1"}}},
    )
    assert missing_required.status_code == 422
    assert "require input_uncached and output" in missing_required.text

    invalid_cache_rate = await client.patch(
        f"/api/v1/admin/data-objects/ai-model-pricing/{row_id}",
        headers=auth,
        json={"values": {"rates": {
            "input_uncached": "0.1",
            "cache_read_input": "NaN",
            "output": "1.0",
        }}},
    )
    assert invalid_cache_rate.status_code == 422
    assert "finite, non-negative" in invalid_cache_rate.text

    archived = await client.delete(
        f"/api/v1/admin/data-objects/ai-model-pricing/{row_id}", headers=auth
    )
    assert archived.status_code == 204
    page = await client.get(
        "/api/v1/admin/data-objects/ai-model-pricing?query=gpt-test", headers=auth
    )
    row = page.json()["rows"][0]
    assert row["is_active"] is False
    assert row["effective_to"] is not None
