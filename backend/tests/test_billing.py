from __future__ import annotations

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app import billing
from app.config import settings
from app.database import SessionLocal
from app.billing_catalog_seed import ensure_billing_catalog
from app.models import BillingWebhookEvent, CreditBalance, CreditCheckoutAttempt, CreditPack, CreditTransaction, Organization, OrganizationSubscription, SubscriptionPrice, SubscriptionTier
from tests.billing_support import configure_test_prices


async def configure_stripe(monkeypatch) -> None:
    monkeypatch.setattr(settings, "stripe_mode", "test")
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_billing-tests")
    monkeypatch.setattr(settings, "stripe_webhook_secret", "whsec_billing-tests")
    async with SessionLocal() as session:
        await configure_test_prices(session)
        await session.commit()


def signed_event(event: dict) -> tuple[bytes, str]:
    payload = json.dumps(event, separators=(",", ":")).encode()
    timestamp = int(time.time())
    digest = hmac.new(
        (settings.stripe_webhook_secret or "").encode(),
        f"{timestamp}.".encode() + payload,
        hashlib.sha256,
    ).hexdigest()
    return payload, f"t={timestamp},v1={digest}"


async def post_event(client, event: dict):
    payload, signature = signed_event(event)
    return await client.post(
        "/api/v1/billing/webhooks/stripe",
        content=payload,
        headers={"Stripe-Signature": signature, "Content-Type": "application/json"},
    )


async def test_billing_overview_lists_every_membership_and_gates_management(client, auth):
    owner_organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    registration = await client.post("/api/v1/auth/register", json={
        "email": "billing-member@example.com",
        "password": "billing-member-password",
        "display_name": "Billing Member",
    })
    assert registration.status_code == 201, registration.text
    member_auth = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    added = await client.post(
        f"/api/v1/organizations/{owner_organization['id']}/members",
        headers=auth,
        json={"email": "billing-member@example.com", "role": "member"},
    )
    assert added.status_code == 201, added.text

    async with SessionLocal() as session:
        organization = await session.get(Organization, UUID(owner_organization["id"]))
        assert organization
        organization.plan_key = "pro"
        organization.plan_source = "stripe"
        session.add(OrganizationSubscription(
            organization_id=organization.id,
            mode="test",
            plan_key="pro",
            billing_cycle="monthly",
            status="active",
            stripe_customer_id="cus_overview_test",
            stripe_subscription_id="sub_overview_test",
        ))
        balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
        assert balance
        balance.balance = 12
        balance.reserved = 2
        await session.commit()

    owner_overview = await client.get("/api/v1/billing/overview", headers=auth)
    assert owner_overview.status_code == 200, owner_overview.text
    owner_item = next(item for item in owner_overview.json() if item["organization_id"] == owner_organization["id"])
    assert owner_item == {
        "organization_id": owner_organization["id"],
        "organization_name": owner_organization["name"],
        "role": "owner",
        "plan_key": "pro",
        "plan_source": "stripe",
        "status": "active",
        "deployment_type": "hosted",
        "billing_cycle": "monthly",
        "cancel_at_period_end": False,
        "current_period_end": None,
        "credits": {"balance_usd": 12.0, "reserved_usd": 2.0, "available_usd": 10.0},
        "can_manage": True,
        "portal_available": True,
    }

    member_overview = await client.get("/api/v1/billing/overview", headers=member_auth)
    assert member_overview.status_code == 200, member_overview.text
    member_item = next(item for item in member_overview.json() if item["organization_id"] == owner_organization["id"])
    assert member_item["plan_key"] == "pro"
    assert member_item["status"] == "active"
    assert member_item["credits"]["available_usd"] == 10.0
    assert member_item["can_manage"] is False
    assert member_item["portal_available"] is False
    assert (await client.get(f"/api/v1/organizations/{owner_organization['id']}/billing", headers=member_auth)).status_code == 404


def checkout_event(organization_id: str, *, event_id: str = "evt_checkout", created: int = 1_800_000_000, livemode: bool = False, plan_key: str = "pro") -> dict:
    return {
        "id": event_id,
        "type": "checkout.session.completed",
        "created": created,
        "livemode": livemode,
        "data": {"object": {
            "id": "cs_test_completed",
            "object": "checkout.session",
            "customer": "cus_test_org",
            "subscription": "sub_test_org",
            "payment_status": "paid",
            "metadata": {"organization_id": organization_id, "plan_key": plan_key, "billing_cycle": "monthly"},
        }},
    }


def subscription_state(organization_id: str, status: str) -> dict:
    return {
        "id": "sub_test_org",
        "object": "subscription",
        "customer": "cus_test_org",
        "status": status,
        "cancel_at_period_end": status == "active",
        "metadata": {"organization_id": organization_id, "plan_key": "pro"},
        "items": {"data": [{
            "id": "si_test",
            "price": {"id": "price_pro_test"},
            "current_period_end": 1_900_000_000,
        }]},
    }


async def test_checkout_and_portal_use_hosted_stripe_sessions(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    captured = {}

    async def fake_checkout(**kwargs):
        captured.update(kwargs)
        return {
            "id": "cs_test_pending",
            "url": "https://checkout.stripe.test/session",
            "expires_at": 1_900_000_000,
            "customer": None,
        }

    monkeypatch.setattr(billing, "create_checkout_session", fake_checkout)
    created = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/checkout",
        headers=auth,
        json={"plan_key": "team", "billing_cycle": "monthly"},
    )
    assert created.status_code == 200, created.text
    assert created.json()["url"] == "https://checkout.stripe.test/session"
    assert captured["organization"].id.hex == organization["id"].replace("-", "")
    assert captured["customer_email"] == "planner@example.com"
    assert captured["idempotency_key"].startswith("costruct-checkout-")

    duplicate = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/checkout",
        headers=auth,
        json={"plan_key": "team", "billing_cycle": "monthly"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "checkout_already_pending"

    completed = await post_event(client, checkout_event(organization["id"], plan_key="team"))
    assert completed.status_code == 200, completed.text
    monkeypatch.setattr(billing, "create_portal_session", lambda **_kwargs: None)

    async def fake_portal(**kwargs):
        assert kwargs == {"customer_id": "cus_test_org"}
        return {"url": "https://billing.stripe.test/portal"}

    monkeypatch.setattr(billing, "create_portal_session", fake_portal)
    portal = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/portal",
        headers=auth,
    )
    assert portal.status_code == 200, portal.text
    assert portal.json()["url"] == "https://billing.stripe.test/portal"


async def test_portal_session_rejects_immediate_subscription_cancellation(monkeypatch):
    await configure_stripe(monkeypatch)
    cancellation_mode = "at_period_end"

    async def create_session(params):
        assert params["customer"] == "cus_portal_policy"
        return {
            "id": "bps_policy",
            "configuration": "bpc_policy",
            "url": "https://billing.stripe.test/portal-policy",
        }

    async def retrieve_configuration(configuration_id):
        assert configuration_id == "bpc_policy"
        return {
            "id": configuration_id,
            "features": {
                "subscription_cancel": {
                    "enabled": True,
                    "mode": cancellation_mode,
                },
            },
        }

    stripe_client = SimpleNamespace(v1=SimpleNamespace(
        billing_portal=SimpleNamespace(
            sessions=SimpleNamespace(create_async=create_session),
            configurations=SimpleNamespace(retrieve_async=retrieve_configuration),
        ),
    ))
    monkeypatch.setattr(billing, "client", lambda: stripe_client)

    portal = await billing.create_portal_session(customer_id="cus_portal_policy")
    assert portal["url"] == "https://billing.stripe.test/portal-policy"

    cancellation_mode = "immediately"
    try:
        await billing.create_portal_session(customer_id="cus_portal_policy")
    except billing.BillingReconciliationError as exc:
        assert "end of the billing period" in str(exc)
    else:
        raise AssertionError("Immediate portal cancellation must fail closed")


@pytest.mark.parametrize(("plan_key", "price_id"), (
    ("pro", "price_pro_test"),
    ("team", "price_team_test"),
))
async def test_self_service_cancellation_keeps_plan_until_provider_period_end(
    client, auth, monkeypatch, plan_key, price_id,
):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        assert local_organization
        local_organization.plan_key = plan_key
        local_organization.plan_source = "stripe"
        session.add(OrganizationSubscription(
            organization_id=local_organization.id,
            mode="test",
            plan_key=plan_key,
            billing_cycle="monthly",
            status="active",
            stripe_customer_id="cus_test_org",
            stripe_subscription_id="sub_test_org",
            stripe_price_id=price_id,
        ))
        await session.commit()

    async def schedule(subscription_id: str):
        assert subscription_id == "sub_test_org"
        state = subscription_state(organization["id"], "active")
        state["metadata"]["plan_key"] = plan_key
        state["items"]["data"][0]["price"]["id"] = price_id
        return state

    monkeypatch.setattr(billing, "schedule_subscription_cancellation", schedule)
    canceled = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/cancel",
        headers=auth,
    )
    assert canceled.status_code == 200, canceled.text
    assert canceled.json()["plan_key"] == plan_key
    assert canceled.json()["subscription"]["status"] == "active"
    assert canceled.json()["subscription"]["cancel_at_period_end"] is True
    assert canceled.json()["subscription"]["current_period_end"] == "2030-03-17T17:46:40+00:00"

    async def ended_subscription(_subscription_id: str):
        state = subscription_state(organization["id"], "canceled")
        state["metadata"]["plan_key"] = plan_key
        state["items"]["data"][0]["price"]["id"] = price_id
        return state

    monkeypatch.setattr(billing, "retrieve_subscription", ended_subscription)
    ended = {
        "id": "evt_subscription_period_ended",
        "type": "customer.subscription.deleted",
        "created": 1_900_000_001,
        "livemode": False,
        "data": {"object": {"id": "sub_test_org", "object": "subscription"}},
    }
    assert (await post_event(client, ended)).status_code == 200
    final_status = (await client.get(
        f"/api/v1/organizations/{organization['id']}/billing",
        headers=auth,
    )).json()
    assert final_status["plan_key"] == "free"
    assert final_status["subscription"]["status"] == "canceled"


async def test_subscription_checkout_recovers_crash_with_same_cart_and_key(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    persisted_key = "costruct-checkout-persisted-crash-key"
    async with SessionLocal() as session:
        tier = await session.scalar(select(SubscriptionTier).where(
            SubscriptionTier.ref_name == "team",
            SubscriptionTier.mode == "test",
        ))
        assert tier
        fingerprint = billing.checkout_cart_fingerprint(
            checkout_kind="subscription",
            mode="test",
            organization_id=UUID(organization["id"]),
            plan_key="team",
            deployment_type="hosted",
            billing_cycle="monthly",
            subscription_price_id="price_team_test",
            editor_seats=1,
            credit_pack_id=None,
            credit_pack_price_id=None,
            stripe_customer_id=None,
            customer_email="planner@example.com",
            frontend_origin=settings.frontend_origin.rstrip("/"),
        )
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]),
            mode="test",
            plan_key="team",
            billing_cycle="monthly",
            status="checkout_pending",
            checkout_idempotency_key=persisted_key,
            checkout_cart_fingerprint=fingerprint,
        ))
        await session.commit()

    async def fake_checkout(**kwargs):
        assert kwargs["idempotency_key"] == persisted_key
        return {
            "id": "cs_recovered_subscription",
            "url": "https://checkout.stripe.test/recovered-subscription",
            "expires_at": 1_900_000_000,
        }

    monkeypatch.setattr(billing, "create_checkout_session", fake_checkout)
    recovered = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/checkout",
        headers=auth,
        json={"plan_key": "team", "billing_cycle": "monthly"},
    )
    assert recovered.status_code == 200, recovered.text
    async with SessionLocal() as session:
        item = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == UUID(organization["id"]),
        ))
        assert item
        assert item.checkout_idempotency_key == persisted_key
        assert item.stripe_checkout_session_id == "cs_recovered_subscription"


async def test_subscription_checkout_crash_recovery_rejects_changed_cart(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        tier = await session.scalar(select(SubscriptionTier).where(
            SubscriptionTier.ref_name == "team",
            SubscriptionTier.mode == "test",
        ))
        assert tier
        fingerprint = billing.checkout_cart_fingerprint(
            checkout_kind="subscription",
            mode="test",
            organization_id=UUID(organization["id"]),
            plan_key="team",
            deployment_type="hosted",
            billing_cycle="monthly",
            subscription_price_id="price_team_test",
            editor_seats=1,
            credit_pack_id=None,
            credit_pack_price_id=None,
            stripe_customer_id=None,
            customer_email="planner@example.com",
            frontend_origin=settings.frontend_origin.rstrip("/"),
        )
        session.add(OrganizationSubscription(
            organization_id=UUID(organization["id"]),
            mode="test",
            plan_key="team",
            billing_cycle="monthly",
            status="checkout_pending",
            checkout_idempotency_key="persisted-monthly-key",
            checkout_cart_fingerprint=fingerprint,
        ))
        await session.commit()

    async def should_not_create(**_kwargs):
        raise AssertionError("changed cart must not reach Stripe")

    monkeypatch.setattr(billing, "create_checkout_session", should_not_create)
    changed = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/checkout",
        headers=auth,
        json={"plan_key": "team", "billing_cycle": "yearly"},
    )
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "checkout_recovery_conflict"


async def test_stripe_combined_cart_contains_recurring_and_one_time_prices(monkeypatch):
    await configure_stripe(monkeypatch)
    async with SessionLocal() as session:
        tier = await session.scalar(select(SubscriptionTier).where(
            SubscriptionTier.ref_name == "pro", SubscriptionTier.mode == "test",
        ))
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.name == "Starter Pack", CreditPack.mode == "test",
        ))
        price = await session.scalar(select(SubscriptionPrice).where(
            SubscriptionPrice.stripe_price_id == "price_pro_test", SubscriptionPrice.mode == "test",
        ))
        assert tier and pack and price
        pack.stripe_price_id = "price_starter_pack_test"
        await session.commit()
        organization_id = UUID("11111111-1111-1111-1111-111111111111")
        captured = {}

        async def create_async(params, options):
            captured["params"] = params
            captured["options"] = options
            return {"id": "cs_combined", "url": "https://checkout.stripe.test/combined"}

        fake_client = SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(
            sessions=SimpleNamespace(create_async=create_async),
        )))
        monkeypatch.setattr(billing, "client", lambda: fake_client)
        await billing.create_checkout_session(
            organization=SimpleNamespace(id=organization_id),
            customer_email="owner@example.com",
            customer_id=None,
            idempotency_key="combined-key",
            price=price,
            credit_pack=pack,
        )

    params = captured["params"]
    assert params["mode"] == "subscription"
    assert params["line_items"] == [
        {"price": "price_pro_test", "quantity": 1},
        {"price": "price_starter_pack_test", "quantity": 1},
    ]
    assert params["metadata"]["credit_pack_id"] == str(pack.id)
    assert params["subscription_data"]["metadata"] == {
        "organization_id": str(organization_id),
        "plan_key": "pro",
        "deployment_type": "hosted",
        "billing_cycle": "monthly",
        "catalog_version": "2026-12-r3",
        "pricing_unit": "editor",
    }
    assert "allow_promotion_codes" not in params
    assert "session_id={CHECKOUT_SESSION_ID}" in params["success_url"]
    assert captured["options"] == {"idempotency_key": "combined-key"}


async def test_stripe_credit_cart_metadata_identifies_durable_attempt(monkeypatch):
    await configure_stripe(monkeypatch)
    attempt_id = uuid4()
    organization_id = UUID("22222222-2222-2222-2222-222222222222")
    captured = {}
    async with SessionLocal() as session:
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.name == "Starter Pack",
            CreditPack.mode == "test",
        ))
        assert pack
        pack.stripe_price_id = "price_starter_pack_test"
        await session.commit()

        async def create_async(params, options):
            captured["params"] = params
            captured["options"] = options
            return {"id": "cs_credit_metadata", "url": "https://checkout.stripe.test/credit"}

        fake_client = SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(
            sessions=SimpleNamespace(create_async=create_async),
        )))
        monkeypatch.setattr(billing, "client", lambda: fake_client)
        await billing.create_credit_pack_checkout_session(
            organization=SimpleNamespace(id=organization_id),
            customer_email="owner@example.com",
            customer_id=None,
            pack=pack,
            checkout_attempt_id=attempt_id,
            idempotency_key="credit-metadata-key",
        )

    assert captured["params"]["metadata"] == {
        "checkout_kind": "credits",
        "organization_id": str(organization_id),
        "credit_pack_id": str(pack.id),
        "credit_checkout_attempt_id": str(attempt_id),
    }
    assert captured["options"] == {"idempotency_key": "credit-metadata-key"}


async def test_combined_checkout_return_activates_subscription_and_adds_credit_once(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    project = (await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Checkout return project", "description": ""},
    )).json()
    board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Return board"},
    )).json()
    return_to = f"/projects/{project['id']}/boards/{board['id']}"
    async with SessionLocal() as session:
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        assert pack
        pack.stripe_price_id = "price_starter_pack_test"
        pack_id = str(pack.id)
        await session.commit()
    captured = {}

    async def fake_checkout(**kwargs):
        captured.update(kwargs)
        return {
            "id": "cs_test_combined",
            "url": "https://checkout.stripe.test/combined",
            "expires_at": 1_900_000_000,
            "customer": None,
        }

    monkeypatch.setattr(billing, "create_checkout_session", fake_checkout)
    created = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/checkout",
        headers=auth,
        json={
            "plan_key": "team",
            "billing_cycle": "monthly",
            "credit_pack_id": pack_id,
            "return_to": return_to,
        },
    )
    assert created.status_code == 200, created.text
    assert str(captured["credit_pack"].id) == pack_id

    async def paid_checkout(_checkout_session_id: str):
        return {
            "id": "cs_test_combined",
            "object": "checkout.session",
            "status": "complete",
            "payment_status": "paid",
            "livemode": False,
            "customer": "cus_test_combined",
            "subscription": "sub_test_combined",
            "metadata": {
                "checkout_kind": "subscription",
                "organization_id": organization["id"],
                "plan_key": "team",
                "billing_cycle": "monthly",
                "credit_pack_id": pack_id,
            },
        }

    monkeypatch.setattr(billing, "retrieve_checkout_session", paid_checkout)
    for _attempt in range(2):
        reconciled = await client.post(
            f"/api/v1/organizations/{organization['id']}/billing/reconcile",
            headers=auth,
            json={"checkout_session_id": "cs_test_combined"},
        )
        assert reconciled.status_code == 200, reconciled.text
        assert reconciled.json()["plan_key"] == "team"
        assert reconciled.json()["subscription"]["status"] == "active"
        assert reconciled.json()["credits"]["available_usd"] == 5
        assert reconciled.json()["return_to"] == return_to
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(CreditTransaction.id))) == 1
        subscription = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == UUID(organization["id"]),
        ))
        assert subscription and subscription.checkout_return_path == return_to


async def test_checkout_rejects_an_external_return_destination(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]

    rejected = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/checkout",
        headers=auth,
        json={
            "plan_key": "pro",
            "billing_cycle": "monthly",
            "return_to": "https://attacker.example/paid",
        },
    )

    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "invalid_checkout_return"


async def test_signed_webhooks_are_idempotent_and_do_not_store_raw_payload(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    event = checkout_event(organization["id"])
    first = await post_event(client, event)
    second = await post_event(client, event)
    assert first.status_code == 200, first.text
    assert first.json() == {"received": True, "duplicate": False, "status": "succeeded"}
    assert second.status_code == 200, second.text
    assert second.json() == {"received": True, "duplicate": True, "status": "succeeded"}

    billing_status = await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)
    assert billing_status.json()["plan_key"] == "pro"
    assert billing_status.json()["plan_source"] == "stripe"
    assert billing_status.json()["subscription"]["status"] == "active"

    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(BillingWebhookEvent.id))) == 1
        ledger = await session.scalar(select(BillingWebhookEvent))
        assert ledger and ledger.payload_sha256 == hashlib.sha256(signed_event(event)[0]).hexdigest()
        assert not hasattr(ledger, "payload")


async def test_credit_pack_checkout_and_webhook_add_exact_usd_balance_once(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    project = (await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Credit return project", "description": ""},
    )).json()
    board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Credit return board"},
    )).json()
    return_to = f"/projects/{project['id']}/boards/{board['id']}"
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        assert local_organization and pack
        local_organization.plan_key = "pro"
        local_organization.plan_source = "manual"
        pack.stripe_price_id = "price_starter_pack_test"
        pack_id = str(pack.id)
        await session.commit()

    captured = {}

    async def fake_credit_checkout(**kwargs):
        assert str(kwargs["pack"].id) == pack_id
        captured.update(kwargs)
        return {"id": "cs_credit", "url": "https://checkout.stripe.test/credit", "expires_at": 1_900_000_000}

    monkeypatch.setattr(billing, "create_credit_pack_checkout_session", fake_credit_checkout)
    checkout = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/credits/checkout",
        headers=auth,
        json={"credit_pack_id": pack_id, "return_to": return_to},
    )
    assert checkout.status_code == 200, checkout.text

    event = {
        "id": "evt_credit_purchase",
        "type": "checkout.session.completed",
        "created": 1_800_000_000,
        "livemode": False,
        "data": {"object": {
            "id": "cs_credit", "object": "checkout.session", "customer": "cus_credit",
            "status": "complete", "livemode": False,
            "payment_status": "paid", "metadata": {
                "checkout_kind": "credits", "organization_id": organization["id"], "credit_pack_id": pack_id,
                "credit_checkout_attempt_id": str(captured["checkout_attempt_id"]),
            },
        }},
    }
    assert (await post_event(client, event)).status_code == 200
    assert (await post_event(client, event)).json()["duplicate"] is True
    async def paid_credit_checkout(_checkout_session_id: str):
        return event["data"]["object"]

    monkeypatch.setattr(billing, "retrieve_checkout_session", paid_credit_checkout)
    reconciled = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/reconcile",
        headers=auth,
        json={"checkout_session_id": "cs_credit"},
    )
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["return_to"] == return_to
    status = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    assert status["credits"]["available_usd"] == 5
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(CreditTransaction.id))) == 1
        first_attempt = await session.get(
            CreditCheckoutAttempt,
            captured["checkout_attempt_id"],
        )
        assert first_attempt and first_attempt.status == "checkout_completed"
        assert first_attempt.checkout_return_path == return_to

    async def second_credit_checkout(**kwargs):
        assert kwargs["checkout_attempt_id"] != captured["checkout_attempt_id"]
        return {
            "id": "cs_credit_second",
            "url": "https://checkout.stripe.test/credit-second",
            "expires_at": 1_900_000_100,
        }

    monkeypatch.setattr(billing, "create_credit_pack_checkout_session", second_credit_checkout)
    second_checkout = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/credits/checkout",
        headers=auth,
        json={"credit_pack_id": pack_id},
    )
    assert second_checkout.status_code == 200, second_checkout.text
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(CreditCheckoutAttempt.id))) == 2


async def test_credit_checkout_recovers_crash_with_durable_attempt_key(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    attempt_id = uuid4()
    persisted_key = "costruct-credit-persisted-crash-key"
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        assert local_organization and pack
        local_organization.plan_key = "pro"
        local_organization.plan_source = "manual"
        pack.stripe_price_id = "price_starter_pack_test"
        fingerprint = billing.checkout_cart_fingerprint(
            checkout_kind="credits",
            mode="test",
            organization_id=local_organization.id,
            credit_pack_id=pack.id,
            credit_pack_price_id=pack.stripe_price_id,
            stripe_customer_id=None,
            customer_email="planner@example.com",
            frontend_origin=settings.frontend_origin.rstrip("/"),
        )
        session.add(CreditCheckoutAttempt(
            id=attempt_id,
            organization_id=local_organization.id,
            credit_pack_id=pack.id,
            mode="test",
            status="checkout_pending",
            idempotency_key=persisted_key,
            cart_fingerprint=fingerprint,
        ))
        pack_id = str(pack.id)
        await session.commit()

    async def fake_credit_checkout(**kwargs):
        assert kwargs["checkout_attempt_id"] == attempt_id
        assert kwargs["idempotency_key"] == persisted_key
        return {
            "id": "cs_credit_recovered",
            "url": "https://checkout.stripe.test/credit-recovered",
            "expires_at": 1_900_000_000,
        }

    monkeypatch.setattr(billing, "create_credit_pack_checkout_session", fake_credit_checkout)
    recovered = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/credits/checkout",
        headers=auth,
        json={"credit_pack_id": pack_id},
    )
    assert recovered.status_code == 200, recovered.text
    async with SessionLocal() as session:
        attempt = await session.get(CreditCheckoutAttempt, attempt_id)
        assert attempt
        assert attempt.idempotency_key == persisted_key
        assert attempt.stripe_checkout_session_id == "cs_credit_recovered"


async def test_credit_checkout_crash_recovery_rejects_changed_pack(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        starter = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        basic = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Basic Pack",
        ))
        assert local_organization and starter and basic
        local_organization.plan_key = "pro"
        local_organization.plan_source = "manual"
        starter.stripe_price_id = "price_starter_pack_test"
        basic.stripe_price_id = "price_basic_pack_test"
        fingerprint = billing.checkout_cart_fingerprint(
            checkout_kind="credits",
            mode="test",
            organization_id=local_organization.id,
            credit_pack_id=starter.id,
            credit_pack_price_id=starter.stripe_price_id,
            stripe_customer_id=None,
            customer_email="planner@example.com",
            frontend_origin=settings.frontend_origin.rstrip("/"),
        )
        session.add(CreditCheckoutAttempt(
            organization_id=local_organization.id,
            credit_pack_id=starter.id,
            mode="test",
            status="checkout_pending",
            idempotency_key="persisted-starter-key",
            cart_fingerprint=fingerprint,
        ))
        basic_id = str(basic.id)
        await session.commit()

    async def should_not_create(**_kwargs):
        raise AssertionError("changed pack must not reach Stripe")

    monkeypatch.setattr(billing, "create_credit_pack_checkout_session", should_not_create)
    changed = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/credits/checkout",
        headers=auth,
        json={"credit_pack_id": basic_id},
    )
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "credit_checkout_recovery_conflict"


async def test_credit_webhook_recovers_attempt_before_session_was_persisted(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    attempt_id = uuid4()
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        assert local_organization and pack
        local_organization.plan_key = "pro"
        local_organization.plan_source = "manual"
        pack.stripe_price_id = "price_starter_pack_test"
        session.add(CreditCheckoutAttempt(
            id=attempt_id,
            organization_id=local_organization.id,
            credit_pack_id=pack.id,
            mode="test",
            status="checkout_pending",
            idempotency_key="credit-webhook-crash-key",
            cart_fingerprint=billing.checkout_cart_fingerprint(
                checkout_kind="credits",
                mode="test",
                organization_id=local_organization.id,
                credit_pack_id=pack.id,
                credit_pack_price_id=pack.stripe_price_id,
                stripe_customer_id=None,
                customer_email="planner@example.com",
                frontend_origin=settings.frontend_origin.rstrip("/"),
            ),
        ))
        pack_id = str(pack.id)
        await session.commit()

    event = {
        "id": "evt_credit_crash_recovery",
        "type": "checkout.session.completed",
        "created": 1_800_000_000,
        "livemode": False,
        "data": {"object": {
            "id": "cs_credit_crash_recovery",
            "object": "checkout.session",
            "customer": "cus_credit_crash_recovery",
            "payment_status": "paid",
            "metadata": {
                "checkout_kind": "credits",
                "organization_id": organization["id"],
                "credit_pack_id": pack_id,
                "credit_checkout_attempt_id": str(attempt_id),
            },
        }},
    }
    recovered = await post_event(client, event)
    assert recovered.status_code == 200, recovered.text
    async with SessionLocal() as session:
        attempt = await session.get(CreditCheckoutAttempt, attempt_id)
        assert attempt
        assert attempt.status == "checkout_completed"
        assert attempt.stripe_checkout_session_id == "cs_credit_crash_recovery"
        assert await session.scalar(select(func.count(CreditTransaction.id))) == 1


async def test_async_credit_payment_blocks_duplicate_until_terminal_event(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    attempt_id = uuid4()
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        assert local_organization and pack
        local_organization.plan_key = "pro"
        local_organization.plan_source = "manual"
        pack.stripe_price_id = "price_starter_pack_test"
        session.add(CreditCheckoutAttempt(
            id=attempt_id,
            organization_id=local_organization.id,
            credit_pack_id=pack.id,
            mode="test",
            status="checkout_pending",
            idempotency_key="credit-async-payment-key",
            cart_fingerprint=billing.checkout_cart_fingerprint(
                checkout_kind="credits",
                mode="test",
                organization_id=local_organization.id,
                credit_pack_id=pack.id,
                credit_pack_price_id=pack.stripe_price_id,
                stripe_customer_id=None,
                customer_email="planner@example.com",
                frontend_origin=settings.frontend_origin.rstrip("/"),
            ),
            stripe_checkout_session_id="cs_credit_async",
        ))
        pack_id = str(pack.id)
        await session.commit()

    base_object = {
        "id": "cs_credit_async",
        "object": "checkout.session",
        "customer": "cus_credit_async",
        "metadata": {
            "checkout_kind": "credits",
            "organization_id": organization["id"],
            "credit_pack_id": pack_id,
            "credit_checkout_attempt_id": str(attempt_id),
        },
    }
    pending_event = {
        "id": "evt_credit_async_pending",
        "type": "checkout.session.completed",
        "created": 1_800_000_000,
        "livemode": False,
        "data": {"object": {**base_object, "payment_status": "unpaid"}},
    }
    pending = await post_event(client, pending_event)
    assert pending.status_code == 200, pending.text
    assert pending.json()["status"] == "ignored"

    async def should_not_create(**_kwargs):
        raise AssertionError("an async payment is still in flight")

    monkeypatch.setattr(billing, "create_credit_pack_checkout_session", should_not_create)
    duplicate = await client.post(
        f"/api/v1/organizations/{organization['id']}/billing/credits/checkout",
        headers=auth,
        json={"credit_pack_id": pack_id},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "credit_checkout_already_pending"

    succeeded_event = {
        "id": "evt_credit_async_succeeded",
        "type": "checkout.session.async_payment_succeeded",
        "created": 1_800_000_100,
        "livemode": False,
        "data": {"object": {**base_object, "payment_status": "paid"}},
    }
    succeeded = await post_event(client, succeeded_event)
    assert succeeded.status_code == 200, succeeded.text
    async with SessionLocal() as session:
        attempt = await session.get(CreditCheckoutAttempt, attempt_id)
        assert attempt and attempt.status == "checkout_completed"
        assert await session.scalar(select(func.count(CreditTransaction.id))) == 1


async def test_legacy_costruct_webhook_path_remains_compatible(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    event = checkout_event(organization["id"], event_id="evt_legacy_path")
    payload, signature = signed_event(event)

    response = await client.post(
        "/api/billing/stripe/webhook/",
        content=payload,
        headers={"Stripe-Signature": signature, "Content-Type": "application/json"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"received": True, "duplicate": False, "status": "succeeded"}


async def test_wrong_mode_and_invalid_signatures_are_rejected(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    payload, _signature = signed_event(checkout_event(organization["id"], event_id="evt_invalid"))
    invalid = await client.post(
        "/api/v1/billing/webhooks/stripe",
        content=payload,
        headers={"Stripe-Signature": "t=1,v1=bad", "Content-Type": "application/json"},
    )
    assert invalid.status_code == 400
    assert invalid.json()["detail"]["code"] == "invalid_stripe_signature"

    wrong_mode = await post_event(client, checkout_event(
        organization["id"], event_id="evt_live", livemode=True,
    ))
    assert wrong_mode.status_code == 400
    assert wrong_mode.json()["detail"]["code"] == "stripe_mode_mismatch"
    async with SessionLocal() as session:
        ledger = await session.scalar(select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == "evt_live",
        ))
        assert ledger and ledger.status == "rejected"


async def test_subscription_updates_fetch_current_state_and_preserve_active_entitlement_override(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    assert (await post_event(client, checkout_event(organization["id"], created=1_800_000_000))).status_code == 200

    current_state = subscription_state(organization["id"], "active")

    async def fake_retrieve(_subscription_id: str):
        return current_state

    monkeypatch.setattr(billing, "retrieve_subscription", fake_retrieve)
    update = {
        "id": "evt_subscription_new",
        "type": "customer.subscription.updated",
        "created": 1_800_000_100,
        "livemode": False,
        "data": {"object": {"id": "sub_test_org", "object": "subscription"}},
    }
    assert (await post_event(client, update)).status_code == 200
    status = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    assert status["subscription"]["cancel_at_period_end"] is True
    assert status["subscription"]["current_period_end"] == "2030-03-17T17:46:40+00:00"

    # A delayed older event fetches provider state but cannot roll back the
    # newer local event watermark.
    current_state = subscription_state(organization["id"], "canceled")
    delayed = {**update, "id": "evt_subscription_old", "created": 1_799_999_999}
    delayed_result = await post_event(client, delayed)
    assert delayed_result.status_code == 200
    assert delayed_result.json()["status"] == "ignored"
    status = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    assert status["plan_key"] == "pro"

    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        assert local_organization
        local_organization.entitlement_override_plan_key = "enterprise"
        local_organization.entitlement_override_reason = "Contracted enterprise access"
        await session.commit()

    current_state = subscription_state(organization["id"], "canceled")
    canceled = {**update, "id": "evt_subscription_cancelled", "created": 1_800_000_200}
    assert (await post_event(client, canceled)).status_code == 200
    status = (await client.get(f"/api/v1/organizations/{organization['id']}/billing", headers=auth)).json()
    assert status["plan_key"] == "enterprise"
    assert status["plan_source"] == "manual"
    assert status["subscription"]["status"] == "canceled"
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, UUID(organization["id"]))
        assert local_organization
        assert local_organization.plan_key == "free"
        assert local_organization.plan_source == "stripe"
        assert local_organization.entitlement_override_plan_key == "enterprise"
        assert local_organization.entitlement_override_reason == "Contracted enterprise access"


async def test_failed_webhook_reconciliation_is_recorded_and_retryable(client, auth, monkeypatch):
    await configure_stripe(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    assert (await post_event(client, checkout_event(organization["id"]))).status_code == 200
    event = {
        "id": "evt_retryable_subscription",
        "type": "customer.subscription.updated",
        "created": 1_800_000_300,
        "livemode": False,
        "data": {"object": {"id": "sub_test_org", "object": "subscription"}},
    }

    async def invalid_state(_subscription_id: str):
        state = subscription_state(organization["id"], "active")
        state["items"]["data"][0]["price"] = {"id": "price_unknown"}
        return state

    monkeypatch.setattr(billing, "retrieve_subscription", invalid_state)
    failed = await post_event(client, event)
    assert failed.status_code == 500
    async with SessionLocal() as session:
        ledger = await session.scalar(select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == event["id"],
        ))
        assert ledger and ledger.status == "failed" and ledger.attempt_count == 1

    async def valid_state(_subscription_id: str):
        return subscription_state(organization["id"], "active")

    monkeypatch.setattr(billing, "retrieve_subscription", valid_state)
    retry = await post_event(client, event)
    assert retry.status_code == 200, retry.text
    assert retry.json() == {"received": True, "duplicate": False, "status": "succeeded"}
    async with SessionLocal() as session:
        ledger = await session.scalar(select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == event["id"],
        ))
        assert ledger and ledger.status == "succeeded" and ledger.attempt_count == 2
