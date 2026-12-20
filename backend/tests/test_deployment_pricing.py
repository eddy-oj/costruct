"""Deployment-aware pricing, checkout gating, reconciliation, and self-hosted licences."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from sqlalchemy import func, select

from app import billing
from app.config import settings
from app.database import SessionLocal
from app.models import Organization, OrganizationSubscription, ProjectMembership, SelfHostedLicence, User
from app.self_hosted_licence import public_key_base64, verify_licence, LicenceError
from tests.billing_support import configure_test_prices, current_price_id
from tests.test_billing import post_event

PERIOD_ONE_END = 1_900_000_000
PERIOD_TWO_END = 1_930_000_000


@pytest.fixture
def signing_key(monkeypatch) -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    monkeypatch.setattr(settings, "self_hosted_licence_signing_key", base64.b64encode(raw).decode())
    return key


async def configure(monkeypatch, *, self_hosted_sales: bool = False) -> None:
    monkeypatch.setattr(settings, "stripe_mode", "test")
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_billing-tests")
    monkeypatch.setattr(settings, "stripe_webhook_secret", "whsec_billing-tests")
    monkeypatch.setattr(settings, "self_hosted_sales_enabled", self_hosted_sales)
    monkeypatch.setattr(settings, "costruct_release", "2026.12.1")
    async with SessionLocal() as session:
        await configure_test_prices(session)
        await session.commit()


def subscription(organization_id: str, price_id: str, status: str = "active", *,
                 period_end: int = PERIOD_ONE_END, cancel_at_period_end: bool = False,
                 subscription_id: str = "sub_deploy", quantity: int = 1) -> dict:
    return {
        "id": subscription_id,
        "object": "subscription",
        "customer": "cus_deploy",
        "status": status,
        "cancel_at_period_end": cancel_at_period_end,
        # Metadata deliberately disagrees with the price: it must not decide.
        "metadata": {"organization_id": organization_id, "plan_key": "business", "deployment_type": "hosted"},
        "items": {"data": [{
            "id": "si_deploy",
            "price": {"id": price_id},
            "quantity": quantity,
            "current_period_start": period_end - 2_592_000,
            "current_period_end": period_end,
        }]},
    }


def subscription_event(event_id: str, created: int, subscription_id: str = "sub_deploy") -> dict:
    return {
        "id": event_id,
        "type": "customer.subscription.updated",
        "created": created,
        "livemode": False,
        "data": {"object": {"id": subscription_id, "object": "subscription"}},
    }


def checkout_completed(organization_id: str, metadata: dict, *, event_id: str, session_id: str = "cs_deploy") -> dict:
    return {
        "id": event_id,
        "type": "checkout.session.completed",
        "created": 1_800_000_000,
        "livemode": False,
        "data": {"object": {
            "id": session_id,
            "object": "checkout.session",
            "customer": "cus_deploy",
            "subscription": "sub_deploy",
            "payment_status": "paid",
            "metadata": {"organization_id": organization_id, **metadata},
        }},
    }


async def start_checkout(client, auth, organization_id: str, monkeypatch, **selection) -> tuple[int, dict, dict]:
    captured: dict = {}

    async def fake_checkout(**kwargs):
        captured.update(kwargs)
        return {"id": "cs_deploy", "url": "https://checkout.stripe.test/deploy", "expires_at": 1_900_000_000}

    monkeypatch.setattr(billing, "create_checkout_session", fake_checkout)
    response = await client.post(
        f"/api/v1/organizations/{organization_id}/billing/checkout", headers=auth, json=selection,
    )
    return response.status_code, response.json(), captured


async def test_public_catalogue_lists_every_plan_and_deployment_at_exact_prices(client, monkeypatch):
    await configure(monkeypatch)
    response = await client.get("/api/v1/public/plans")
    assert response.status_code == 200, response.text
    plans = {plan["key"]: plan for plan in response.json()}
    # Business and Individual were removed: Team starts at one editor and
    # scales to any size; Enterprise adds extras.
    assert list(plans) == ["free", "team", "enterprise"]
    assert [plan["name"] for plan in plans.values()] == ["Evaluation", "Team", "Enterprise"]

    expected = {("team", "hosted"): (6, 60), ("team", "self_hosted"): (5, 50)}
    for (plan_key, deployment), (monthly, yearly) in expected.items():
        option = plans[plan_key]["deployments"][deployment]
        assert option["kind"] == "subscription"
        assert (option["monthly"]["amount_usd"], option["yearly"]["amount_usd"]) == (monthly, yearly)
        assert option["monthly"]["currency"] == "usd"
        assert option["monthly"]["pricing_unit"] == "editor"
        # Self-hosted licences start at four editors; fewer are free.
        assert option["monthly"]["minimum_seats"] == (4 if deployment == "self_hosted" else 1)

    assert plans["team"]["deployments"]["hosted"]["checkout_available"] is True
    # Any self-hosted team of up to 3 editors is free.
    assert plans["team"]["deployments"]["self_hosted"]["free_up_to_editors"] == 3
    # Self-hosted licences are not on sale until delivery is configured.
    assert plans["team"]["deployments"]["self_hosted"]["checkout_available"] is False

    assert [plans[key]["editor_allowance"] for key in ("free", "team", "enterprise")] == [1, None, None]
    assert [plans[key]["seat_limit"] for key in ("free", "team", "enterprise")] == [1, 1000, None]
    for key in ("team", "enterprise"):
        assert plans[key]["max_viewers_per_project"] is None
        assert plans[key]["max_projects"] is None
        assert plans[key]["production_use"] is True
    assert plans["free"]["production_use"] is False
    assert plans["free"]["deployments"]["hosted"]["kind"] == "trial"
    assert plans["free"]["deployments"]["self_hosted"]["kind"] == "free"
    assert plans["enterprise"]["deployments"]["self_hosted"] == {
        "kind": "contact", "monthly": None, "yearly": None, "from_monthly_usd": None,
        "checkout_available": False, "label": "Self-hosted", "free_up_to_editors": 3,
    }
    assert plans["enterprise"]["deployments"]["hosted"]["from_monthly_usd"] is None
    assert plans["enterprise"]["checkout_available"] is False
    assert "Support and SLA agreed with you" in plans["enterprise"]["features"]


@pytest.mark.parametrize("selection, status, code", (
    ({"plan_key": "enterprise", "billing_cycle": "monthly"}, 422, None),
    ({"plan_key": "business", "billing_cycle": "monthly"}, 422, None),
    ({"plan_key": "free", "billing_cycle": "monthly"}, 422, None),
    ({"plan_key": "team", "billing_cycle": "quarterly"}, 422, None),
    ({"plan_key": "team", "deployment_type": "on_premises"}, 422, None),
    ({"plan_key": "team", "deployment_type": "self_hosted"}, 409, "self_hosted_checkout_unavailable"),
))
async def test_only_valid_plan_deployment_and_period_combinations_reach_checkout(
    client, auth, monkeypatch, selection, status, code,
):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    response_status, body, captured = await start_checkout(client, auth, organization["id"], monkeypatch, **selection)
    assert response_status == status, body
    if code:
        assert body["detail"]["code"] == code
    assert captured == {}


async def test_checkout_uses_the_exact_immutable_price_for_each_selection(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch,
        plan_key="team", deployment_type="hosted", billing_cycle="yearly",
    )
    assert status == 200, body
    assert captured["price"].stripe_price_id == current_price_id("team", "hosted", "yearly")
    assert captured["price"].amount_usd == 60
    # A workspace with only its owner is charged for one editor seat.
    assert captured["seats"] == 1
    async with SessionLocal() as session:
        item = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == UUID(organization["id"]),
        ))
        assert item and item.stripe_price_id == "price_team_yearly_test"
        assert item.deployment_type == "hosted" and item.catalog_version == "2026-12-r3"
        assert item.seat_quantity == 1


async def test_unpriced_selection_cannot_reach_checkout(client, auth, monkeypatch):
    await configure(monkeypatch)
    async with SessionLocal() as session:
        from app.models import SubscriptionPrice
        price = await session.scalar(select(SubscriptionPrice).where(
            SubscriptionPrice.stripe_price_id == "price_team_test",
        ))
        assert price
        price.stripe_price_id = ""
        await session.commit()
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch, plan_key="team", billing_cycle="monthly",
    )
    assert status == 422 and body["detail"]["code"] == "tier_price_unavailable"
    assert captured == {}


async def test_reconciliation_uses_the_recorded_price_not_checkout_metadata(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    status, body, _captured = await start_checkout(
        client, auth, organization["id"], monkeypatch, plan_key="team", billing_cycle="monthly",
    )
    assert status == 200, body
    forged = checkout_completed(
        organization["id"], {"plan_key": "business", "deployment_type": "hosted"}, event_id="evt_forged",
    )
    assert (await post_event(client, forged)).status_code == 500
    async with SessionLocal() as session:
        organization_row = await session.get(Organization, UUID(organization["id"]))
        assert organization_row and organization_row.plan_key == "free"

    honest = checkout_completed(organization["id"], {"plan_key": "team"}, event_id="evt_honest")
    assert (await post_event(client, honest)).status_code == 200

    async def current(_subscription_id: str):
        return subscription(organization["id"], "price_team_test")

    monkeypatch.setattr(billing, "retrieve_subscription", current)
    assert (await post_event(client, subscription_event("evt_sub_team", 1_800_000_100))).status_code == 200
    state = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    # Subscription metadata claimed Business; the Stripe price says Team.
    assert state["plan_key"] == "team"
    assert state["subscription"]["plan_key"] == "team"
    assert state["subscription"]["deployment_type"] == "hosted"


async def test_checkout_started_before_this_release_reconciles_to_its_legacy_price(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        # An earlier Pro subscription ended; the old code then opened a Team
        # checkout without recording its price.
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]), mode="test", plan_key="team", status="checkout_pending",
            stripe_customer_id="cus_deploy", stripe_price_id="price_legacy_pro_test",
            stripe_checkout_session_id="cs_deploy", catalog_version="2025-legacy",
        ))
        await session.commit()
    old_style = checkout_completed(
        organization["id"], {"plan_key": "team", "billing_cycle": "monthly"}, event_id="evt_old_checkout",
    )
    assert (await post_event(client, old_style)).status_code == 200
    async with SessionLocal() as session:
        item = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == UUID(organization["id"]),
        ))
        assert item and (item.plan_key, item.stripe_price_id) == ("team", "price_legacy_team_test")

    # Metadata from such a checkout can never reach a current-catalogue plan.
    escalation = checkout_completed(
        organization["id"], {"plan_key": "business", "billing_cycle": "monthly"},
        event_id="evt_old_business", session_id="cs_deploy",
    )
    escalation["created"] = 1_800_000_500
    assert (await post_event(client, escalation)).status_code == 500


async def test_legacy_pro_and_team_prices_still_reconcile(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]), mode="test", plan_key="team", status="active",
            stripe_customer_id="cus_deploy", stripe_subscription_id="sub_deploy",
            stripe_price_id="price_legacy_team_test",
        ))
        await session.commit()

    async def legacy(_subscription_id: str):
        return subscription(organization["id"], "price_legacy_team_yearly_test")

    monkeypatch.setattr(billing, "retrieve_subscription", legacy)
    assert (await post_event(client, subscription_event("evt_legacy", 1_800_000_200))).status_code == 200
    async with SessionLocal() as session:
        item = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == UUID(organization["id"]),
        ))
        organization_row = await session.get(Organization, UUID(organization["id"]))
        assert item and organization_row
        # Still on its original price: never silently moved to the new catalogue.
        assert item.stripe_price_id == "price_legacy_team_yearly_test"
        assert item.catalog_version == "2025-legacy"
        assert (item.plan_key, item.billing_cycle, item.deployment_type) == ("team", "yearly", "hosted")
        assert organization_row.plan_key == "team"


async def test_self_hosted_checkout_stays_closed_without_a_signing_key(client, auth, monkeypatch):
    await configure(monkeypatch, self_hosted_sales=True)
    monkeypatch.setattr(settings, "self_hosted_licence_signing_key", None)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch, plan_key="team", deployment_type="self_hosted",
    )
    assert status == 409 and body["detail"]["code"] == "self_hosted_checkout_unavailable"
    assert captured == {}
    plans = {plan["key"]: plan for plan in (await client.get("/api/v1/public/plans")).json()}
    assert plans["team"]["deployments"]["self_hosted"]["checkout_available"] is False


async def test_self_hosted_purchase_creates_one_durable_licence_and_preserves_covered_releases(
    client, auth, monkeypatch, signing_key,
):
    await configure(monkeypatch, self_hosted_sales=True)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    plans = {plan["key"]: plan for plan in (await client.get("/api/v1/public/plans")).json()}
    assert plans["team"]["deployments"]["self_hosted"]["checkout_available"] is True

    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch,
        plan_key="team", deployment_type="self_hosted", billing_cycle="monthly",
    )
    assert status == 200, body
    assert captured["price"].stripe_price_id == "price_self_hosted_team_test"
    assert captured["price"].amount_usd == 5
    # A licence starts at four editors, the first count that is not free.
    assert captured["seats"] == 4

    completed = checkout_completed(
        organization["id"], {"plan_key": "team", "deployment_type": "self_hosted"}, event_id="evt_sh_checkout",
    )
    state = {"value": subscription(organization["id"], "price_self_hosted_team_test", quantity=6)}

    async def current(_subscription_id: str):
        return state["value"]

    monkeypatch.setattr(billing, "retrieve_subscription", current)
    # Stripe retries, duplicate deliveries, distinct events for the same
    # subscription, and the checkout return page all converge on one licence.
    for event in (
        completed, completed,
        subscription_event("evt_sh_created", 1_800_000_010),
        subscription_event("evt_sh_created", 1_800_000_010),
        subscription_event("evt_sh_updated", 1_800_000_020),
    ):
        assert (await post_event(client, event)).status_code == 200

    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(SelfHostedLicence.id))) == 1
        licence = await session.scalar(select(SelfHostedLicence))
        organization_row = await session.get(Organization, UUID(organization["id"]))
        assert licence and organization_row
        assert (licence.plan_key, licence.status, licence.source) == ("team", "active", "stripe")
        # The licence covers exactly the six seats bought.
        assert licence.editor_allowance == 6
        assert licence.organization_id == organization_row.id
        assert licence.updates_covered_until.replace(tzinfo=timezone.utc) == datetime.fromtimestamp(PERIOD_ONE_END, timezone.utc)
        assert licence.last_covered_release == "2026.12.1"
        # A self-hosted licence never unlocks the hosted workspace.
        assert organization_row.plan_key == "free"

    billing_state = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    assert billing_state["subscription"]["deployment_type"] == "self_hosted"
    assert billing_state["self_hosted_licence"]["status"] == "active"

    # Licence delivery: a signed file, verifiable offline, with no personal data.
    delivered = await client.get(
        f"/api/v1/organizations/{organization['id']}/billing/self-hosted-licence", headers=auth,
    )
    assert delivered.status_code == 200, delivered.text
    document = verify_licence(delivered.json(), public_key_base64(signing_key))
    assert document["plan_key"] == "team" and document["deployment_type"] == "self_hosted"
    assert document["editor_allowance"] == 6 and document["viewers"] == "unlimited"
    assert "@" not in json.dumps(document)
    tampered = json.loads(json.dumps(delivered.json()))
    tampered["licence"]["editor_allowance"] = 500
    with pytest.raises(LicenceError):
        verify_licence(tampered, public_key_base64(signing_key))

    # A failed renewal keeps the licence but never covers the unpaid period.
    state["value"] = subscription(organization["id"], "price_self_hosted_team_test", "past_due", period_end=PERIOD_TWO_END, quantity=6)
    assert (await post_event(client, subscription_event("evt_sh_past_due", 1_800_000_030))).status_code == 200
    # Cancelling keeps access through the paid period.
    state["value"] = subscription(
        organization["id"], "price_self_hosted_team_test", "active", period_end=PERIOD_TWO_END, cancel_at_period_end=True,
        quantity=6,
    )
    assert (await post_event(client, subscription_event("evt_sh_paid", 1_800_000_040))).status_code == 200
    async with SessionLocal() as session:
        licence = await session.scalar(select(SelfHostedLicence))
        assert licence and licence.status == "active"
        assert licence.updates_covered_until.replace(tzinfo=timezone.utc) == datetime.fromtimestamp(PERIOD_TWO_END, timezone.utc)

    # After the period ends, later updates stop but covered releases remain licensed.
    state["value"] = subscription(organization["id"], "price_self_hosted_team_test", "canceled", period_end=PERIOD_TWO_END, quantity=6)
    deleted = subscription_event("evt_sh_deleted", 1_800_000_050)
    deleted["type"] = "customer.subscription.deleted"
    assert (await post_event(client, deleted)).status_code == 200
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(SelfHostedLicence.id))) == 1
        licence = await session.scalar(select(SelfHostedLicence))
        assert licence and licence.status == "lapsed" and licence.lapsed_at is not None
        assert licence.updates_covered_until.replace(tzinfo=timezone.utc) == datetime.fromtimestamp(PERIOD_TWO_END, timezone.utc)
        assert licence.last_covered_release == "2026.12.1"
    lapsed = await client.get(
        f"/api/v1/organizations/{organization['id']}/billing/self-hosted-licence", headers=auth,
    )
    assert lapsed.status_code == 200
    assert verify_licence(lapsed.json(), public_key_base64(signing_key))["status"] == "lapsed"


async def test_hosted_cancellation_keeps_access_through_the_paid_period(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]), mode="test", plan_key="team", status="active",
            stripe_customer_id="cus_deploy", stripe_subscription_id="sub_deploy",
            stripe_price_id="price_team_test",
        ))
        await session.commit()
    scheduled = subscription(organization["id"], "price_team_test", cancel_at_period_end=True)

    async def schedule(_subscription_id: str):
        return scheduled

    monkeypatch.setattr(billing, "schedule_subscription_cancellation", schedule)
    response = await client.post(f"/api/v1/organizations/{organization['id']}/billing/cancel", headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()["plan_key"] == "team"
    assert response.json()["subscription"]["cancel_at_period_end"] is True
    assert response.json()["self_hosted_licence"] is None


async def test_admin_overrides_understand_team_and_self_hosted_licences(client, auth, monkeypatch):
    await configure(monkeypatch)
    from tests.test_admin import make_fixture_user_platform_admin

    await make_fixture_user_platform_admin()
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    hosted = await client.put(
        f"/api/v1/admin/organizations/{organization['id']}/entitlement-override", headers=auth,
        json={"plan_key": "team", "reason": "Pilot agreement", "deployment_type": "hosted"},
    )
    assert hosted.status_code == 200, hosted.text
    assert hosted.json()["plan_key"] == "team"
    assert hosted.json()["limits"]["editors"] is None
    retired = await client.put(
        f"/api/v1/admin/organizations/{organization['id']}/entitlement-override", headers=auth,
        json={"plan_key": "business", "reason": "Retired plan", "deployment_type": "hosted"},
    )
    assert retired.status_code == 422

    licensed = await client.put(
        f"/api/v1/admin/organizations/{organization['id']}/entitlement-override", headers=auth,
        json={"plan_key": "enterprise", "reason": "Signed self-hosted contract", "deployment_type": "self_hosted"},
    )
    assert licensed.status_code == 200, licensed.text
    # A self-hosted grant is a production licence, not hosted capacity.
    assert licensed.json()["plan_key"] == "free"
    assert licensed.json()["entitlement_override"]["deployment_type"] == "self_hosted"
    async with SessionLocal() as session:
        licence = await session.scalar(select(SelfHostedLicence).where(SelfHostedLicence.source == "manual"))
        assert licence and licence.plan_key == "enterprise" and licence.status == "active"
        assert licence.editor_allowance is None

    rejected = await client.put(
        f"/api/v1/admin/organizations/{organization['id']}/entitlement-override", headers=auth,
        json={"plan_key": "free", "reason": "Not a licence", "deployment_type": "self_hosted"},
    )
    assert rejected.status_code == 422

    cleared = await client.post(
        f"/api/v1/admin/organizations/{organization['id']}/entitlement-override/clear", headers=auth,
        json={"reason": "Contract ended"},
    )
    assert cleared.status_code == 200, cleared.text
    async with SessionLocal() as session:
        licence = await session.scalar(select(SelfHostedLicence).where(SelfHostedLicence.source == "manual"))
        assert licence and licence.status == "lapsed" and licence.updates_covered_until is not None

    filtered = await client.get("/api/v1/admin/accounts/organizations?plan_key=team", headers=auth)
    assert filtered.status_code == 200, filtered.text
    assert (await client.get("/api/v1/admin/accounts/organizations?plan_key=business", headers=auth)).status_code == 422


async def test_licence_download_requires_a_billing_admin_and_a_licence(client, auth, monkeypatch, signing_key):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    missing = await client.get(
        f"/api/v1/organizations/{organization['id']}/billing/self-hosted-licence", headers=auth,
    )
    assert missing.status_code == 404
    async with SessionLocal() as session:
        session.add(SelfHostedLicence(
            organization_id=UUID(organization["id"]), mode="test", source="manual", plan_key="team",
            editor_allowance=10, status="active",
        ))
        await session.commit()

    registered = await client.post("/api/v1/auth/register", json={
        "email": "licence-member@example.com", "password": "licence-member-password", "display_name": "Member",
    })
    assert registered.status_code == 201, registered.text
    member_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    added = await client.post(
        f"/api/v1/organizations/{organization['id']}/members", headers=auth,
        json={"email": "licence-member@example.com", "role": "member"},
    )
    assert added.status_code == 201, added.text
    denied = await client.get(
        f"/api/v1/organizations/{organization['id']}/billing/self-hosted-licence", headers=member_auth,
    )
    assert denied.status_code == 404

    issued = await client.get(
        f"/api/v1/organizations/{organization['id']}/billing/self-hosted-licence", headers=auth,
    )
    assert issued.status_code == 200
    assert verify_licence(issued.json(), public_key_base64(signing_key))["licensee"]["organization_id"] == organization["id"]

    monkeypatch.setattr(settings, "self_hosted_licence_signing_key", None)
    unavailable = await client.get(
        f"/api/v1/organizations/{organization['id']}/billing/self-hosted-licence", headers=auth,
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"]["code"] == "self_hosted_licence_signing_unavailable"


async def add_editors(client, auth, count: int) -> dict:
    """Create a project and give `count` registered people editor access."""
    project = await client.post("/api/v1/projects", headers=auth, json={"name": "Seat project", "description": ""})
    assert project.status_code == 201, project.text
    emails = [f"seat-editor-{index}@example.com" for index in range(count)]
    for email in emails:
        registered = await client.post("/api/v1/auth/register", json={
            "email": email, "password": "strong-test-password", "display_name": "Editor",
        })
        assert registered.status_code == 201, registered.text
    async with SessionLocal() as session:
        for user in await session.scalars(select(User).where(User.email.in_(emails))):
            session.add(ProjectMembership(project_id=UUID(project.json()["id"]), user_id=user.id, role="editor"))
        await session.commit()
    return project.json()


async def test_hosted_checkout_charges_per_editor_within_the_plan_cap(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    await add_editors(client, auth, 2)

    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch, plan_key="team", billing_cycle="monthly",
    )
    assert status == 200, body
    # Defaults to the three editors already working in the workspace (owner included).
    assert captured["seats"] == 3 and captured["price"].amount_usd == 6
    async with SessionLocal() as session:
        await session.execute(OrganizationSubscription.__table__.delete())
        await session.commit()

    for selection, expected_status, code in (
        ({"plan_key": "team", "editor_seats": 2}, 422, "editor_seats_below_editors_in_use"),
        # The retired Individual plan can no longer be bought.
        ({"plan_key": "pro"}, 404, "subscription_tier_unavailable"),
    ):
        status, body, captured = await start_checkout(client, auth, organization["id"], monkeypatch, **selection)
        assert status == expected_status and body["detail"]["code"] == code, body
        assert captured == {}

    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch, plan_key="team", billing_cycle="yearly", editor_seats=120,
    )
    assert status == 200, body
    # Team has no editor cap: 120 editors is still self-service at $60 each a year.
    assert captured["seats"] == 120 and captured["price"].amount_usd == 60
    assert (await client.get("/api/v1/public/plans")).json()[1]["deployments"]["self_hosted"]["monthly"]["amount_usd"] == 5


async def test_paid_editor_seats_come_from_stripe_and_limit_new_editors(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Seats", "description": ""})).json()
    for index in range(2):
        assert (await client.post("/api/v1/auth/register", json={
            "email": f"paid-seat-{index}@example.com", "password": "strong-test-password", "display_name": "Editor",
        })).status_code == 201

    async def current(_subscription_id: str):
        return subscription(organization["id"], "price_team_test", quantity=2)

    monkeypatch.setattr(billing, "retrieve_subscription", current)
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]), mode="test", plan_key="team", status="active",
            stripe_customer_id="cus_deploy", stripe_subscription_id="sub_deploy", stripe_price_id="price_team_test",
        ))
        await session.commit()
    assert (await post_event(client, subscription_event("evt_seats", 1_800_000_300))).status_code == 200
    state = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    assert state["plan_key"] == "team"
    assert state["subscription"]["editor_seats"] == 2
    assert state["subscription"]["pricing_unit"] == "editor"
    assert state["editors_in_use"] == 1

    first = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth,
                              json={"email": "paid-seat-0@example.com", "role": "editor"})
    assert first.status_code == 201, first.text
    second = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth,
                               json={"email": "paid-seat-1@example.com", "role": "editor"})
    assert second.status_code == 403
    assert second.json()["detail"]["limit"] == 2
    assert "add a seat in Billing ($6 per editor per month)" in second.json()["detail"]["message"]
    viewer = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth,
                               json={"email": "paid-seat-1@example.com", "role": "viewer"})
    assert viewer.status_code == 201, viewer.text


async def test_billing_admin_changes_team_seats_without_a_cap(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        organization_row = await session.get(Organization, UUID(organization["id"]))
        organization_row.plan_key, organization_row.plan_source = "team", "stripe"
        session.add(OrganizationSubscription(
            organization_id=organization_row.id, mode="test", plan_key="team", status="active",
            stripe_customer_id="cus_deploy", stripe_subscription_id="sub_deploy", stripe_price_id="price_team_test",
            seat_quantity=2, catalog_version="2026-12-r3",
        ))
        await session.commit()
    stripe_state = {"value": subscription(organization["id"], "price_team_test", quantity=2)}
    updates: list[dict] = []

    async def current(_subscription_id: str):
        return stripe_state["value"]

    async def update(subscription_id: str, **kwargs):
        updates.append({"subscription_id": subscription_id, **{k: v for k, v in kwargs.items() if k != "idempotency_key"}})
        stripe_state["value"] = subscription(organization["id"], kwargs["price_id"], quantity=kwargs["seats"])
        return stripe_state["value"]

    monkeypatch.setattr(billing, "retrieve_subscription", current)
    monkeypatch.setattr(billing, "update_subscription_seats", update)
    url = f"/api/v1/organizations/{organization['id']}/billing/seats"

    more = await client.post(url, headers=auth, json={"editor_seats": 5})
    assert more.status_code == 200, more.text
    assert more.json()["subscription"]["editor_seats"] == 5 and more.json()["plan_key"] == "team"
    assert updates[-1] == {"subscription_id": "sub_deploy", "item_id": "si_deploy", "price_id": "price_team_test", "seats": 5, "increase": True}

    bigger = await client.post(url, headers=auth, json={"editor_seats": 75})
    assert bigger.status_code == 200, bigger.text
    # Team scales without a plan change.
    assert updates[-1]["price_id"] == "price_team_test" and updates[-1]["seats"] == 75
    assert bigger.json()["plan_key"] == "team"
    assert bigger.json()["subscription"]["editor_seats"] == 75

    fewer = await client.post(url, headers=auth, json={"editor_seats": 3})
    assert fewer.status_code == 200, fewer.text
    # Removing seats never refunds the current period and keeps the plan.
    assert updates[-1]["increase"] is False and updates[-1]["price_id"] == "price_team_test"

    assert (await client.post(url, headers=auth, json={"editor_seats": 1001})).status_code == 422
    await add_editors(client, auth, 3)
    below = await client.post(url, headers=auth, json={"editor_seats": 2})
    assert below.status_code == 422
    assert below.json()["detail"] == {"code": "editor_seats_below_editors_in_use", "editors_in_use": 4}


async def test_seat_changes_need_a_per_editor_hosted_subscription(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    url = f"/api/v1/organizations/{organization['id']}/billing/seats"
    assert (await client.post(url, headers=auth, json={"editor_seats": 3})).json()["detail"]["code"] == "editor_seats_unavailable"
    async with SessionLocal() as session:
        # A legacy flat Team subscription has no seat count to change.
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]), mode="test", plan_key="team", status="active",
            stripe_subscription_id="sub_deploy", stripe_price_id="price_legacy_team_test",
        ))
        await session.commit()
    response = await client.post(url, headers=auth, json={"editor_seats": 3})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "editor_seats_unavailable"


async def test_individual_moves_to_team_when_a_second_editor_seat_is_added(client, auth, monkeypatch):
    await configure(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        organization_row = await session.get(Organization, UUID(organization["id"]))
        organization_row.plan_key, organization_row.plan_source = "pro", "stripe"
        session.add(OrganizationSubscription(
            organization_id=organization_row.id, mode="test", plan_key="pro", status="active",
            stripe_customer_id="cus_deploy", stripe_subscription_id="sub_deploy", stripe_price_id="price_pro_test",
            seat_quantity=1, catalog_version="2026-12-r3",
        ))
        await session.commit()
    stripe_state = {"value": subscription(organization["id"], "price_pro_test", quantity=1)}
    updates: list[dict] = []

    async def current(_subscription_id: str):
        return stripe_state["value"]

    async def update(subscription_id: str, **kwargs):
        updates.append(kwargs)
        stripe_state["value"] = subscription(organization["id"], kwargs["price_id"], quantity=kwargs["seats"])
        return stripe_state["value"]

    monkeypatch.setattr(billing, "retrieve_subscription", current)
    monkeypatch.setattr(billing, "update_subscription_seats", update)
    response = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/seats", headers=auth, json={"editor_seats": 3},
    )
    assert response.status_code == 200, response.text
    assert updates[-1]["price_id"] == "price_team_test" and updates[-1]["seats"] == 3
    assert response.json()["plan_key"] == "team"


async def test_self_hosted_licence_seats_start_at_four_and_change_without_hosted_editors(
    client, auth, monkeypatch, signing_key,
):
    await configure(monkeypatch, self_hosted_sales=True)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    status, body, captured = await start_checkout(
        client, auth, organization["id"], monkeypatch,
        plan_key="team", deployment_type="self_hosted", editor_seats=3,
    )
    # Three editors are free under the licence, so there is nothing to buy.
    assert status == 422 and body["detail"] == {"code": "self_hosted_seats_below_minimum", "minimum": 4}
    assert captured == {}
    status, body, _captured = await start_checkout(
        client, auth, organization["id"], monkeypatch,
        plan_key="pro", deployment_type="self_hosted",
    )
    assert status == 404, body

    async with SessionLocal() as session:
        await session.execute(OrganizationSubscription.__table__.delete())
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]), mode="test", plan_key="team", deployment_type="self_hosted",
            status="active", stripe_customer_id="cus_deploy", stripe_subscription_id="sub_deploy",
            stripe_price_id="price_self_hosted_team_test", seat_quantity=4, catalog_version="2026-12-r3",
        ))
        await session.commit()
    stripe_state = {"value": subscription(organization["id"], "price_self_hosted_team_test", quantity=4)}

    async def current(_subscription_id: str):
        return stripe_state["value"]

    async def update(subscription_id: str, **kwargs):
        stripe_state["value"] = subscription(organization["id"], kwargs["price_id"], quantity=kwargs["seats"])
        return stripe_state["value"]

    monkeypatch.setattr(billing, "retrieve_subscription", current)
    monkeypatch.setattr(billing, "update_subscription_seats", update)
    url = f"/api/v1/organizations/{organization['id']}/billing/seats"
    grown = await client.post(url, headers=auth, json={"editor_seats": 9})
    assert grown.status_code == 200, grown.text
    assert grown.json()["subscription"]["editor_seats"] == 9
    assert grown.json()["self_hosted_licence"]["editor_allowance"] == 9
    # The hosted workspace stays on Evaluation; the licence is separate.
    assert grown.json()["plan_key"] == "free"
    below = await client.post(url, headers=auth, json={"editor_seats": 3})
    assert below.status_code == 422 and below.json()["detail"]["code"] == "self_hosted_seats_below_minimum"
