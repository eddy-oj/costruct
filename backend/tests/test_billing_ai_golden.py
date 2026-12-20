"""Golden subscription/AI-credit transitions ported from Costruct 1.

Subscriptions unlock the AI feature; prepaid USD credit funds usage.  These
tests deliberately exercise both gates through the public HTTP endpoints and
Stripe webhook reconciliation instead of mutating the effective plan directly.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from app import billing
from app.database import SessionLocal
from app.entitlements import provider_usage_cost, provider_usage_cost_from_rates
from app.models import AIModelPricing, CreditPack
from test_billing import (
    checkout_event,
    configure_stripe,
    post_event,
    subscription_state,
)
from test_agent_runs import enable_test_ai_catalogue


def test_provider_cost_rounds_up_to_ledger_precision_without_under_recovery() -> None:
    cost = provider_usage_cost_from_rates(
        SimpleNamespace(
            input_tokens=1,
            output_tokens=0,
            cached_input_tokens=0,
            cache_creation_input_tokens=0,
            cache_creation_5m_input_tokens=0,
            cache_creation_1h_input_tokens=0,
        ),
        {
            "input_uncached": "0.20",
            "cache_read_input": "0.02",
            "output": "1.20",
        },
    )

    assert cost == Decimal("0.000001")


async def project_and_conversation(client, auth) -> tuple[dict, dict]:
    await enable_test_ai_catalogue()
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Golden billing project", "description": "Subscription and credit gate"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    conversation_response = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "advisor"},
    )
    assert conversation_response.status_code == 201, conversation_response.text
    return project, conversation_response.json()


async def send_message(client, auth, project: dict, conversation: dict):
    return await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "Assess this project.", "credit_budget": 5},
    )


async def purchase_starter_credit(client, organization_id: str) -> None:
    async with SessionLocal() as session:
        pack = await session.scalar(select(CreditPack).where(
            CreditPack.mode == "test",
            CreditPack.name == "Starter Pack",
        ))
        assert pack is not None
        pack_id = str(pack.id)
    event = {
        "id": f"evt_golden_credit_{organization_id}",
        "type": "checkout.session.completed",
        "created": 1_800_000_050,
        "livemode": False,
        "data": {"object": {
            "id": f"cs_golden_credit_{organization_id}",
            "object": "checkout.session",
            "customer": f"cus_golden_{organization_id}",
            "payment_status": "paid",
            "metadata": {
                "checkout_kind": "credits",
                "organization_id": organization_id,
                "credit_pack_id": pack_id,
            },
        }},
    }
    response = await post_event(client, event)
    assert response.status_code == 200, response.text


async def upgrade_to_pro(client, organization_id: str) -> None:
    response = await post_event(client, checkout_event(
        organization_id,
        event_id=f"evt_golden_upgrade_{organization_id}",
        created=1_800_000_000,
    ))
    assert response.status_code == 200, response.text


async def test_free_user_upgrading_to_premium_without_ai_credit_cannot_use_chat(
    client, auth, monkeypatch,
):
    await configure_stripe(monkeypatch)
    project, conversation = await project_and_conversation(client, auth)
    await upgrade_to_pro(client, project["organization_id"])

    denied = await send_message(client, auth, project, conversation)

    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "insufficient_credits"


async def test_free_user_upgrading_to_premium_and_buying_ai_credit_can_use_chat(
    client, auth, monkeypatch,
):
    await configure_stripe(monkeypatch)
    project, conversation = await project_and_conversation(client, auth)
    await upgrade_to_pro(client, project["organization_id"])
    await purchase_starter_credit(client, project["organization_id"])

    accepted = await send_message(client, auth, project, conversation)

    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["messages"][-1]["status"] == "queued"


async def test_premium_user_downgrading_to_free_cannot_use_ai_even_with_credit_remaining(
    client, auth, monkeypatch,
):
    await configure_stripe(monkeypatch)
    project, conversation = await project_and_conversation(client, auth)
    await upgrade_to_pro(client, project["organization_id"])
    await purchase_starter_credit(client, project["organization_id"])

    async def canceled_subscription(_subscription_id: str) -> dict:
        return subscription_state(project["organization_id"], "canceled")

    monkeypatch.setattr(billing, "retrieve_subscription", canceled_subscription)
    downgrade = {
        "id": f"evt_golden_downgrade_{project['organization_id']}",
        "type": "customer.subscription.deleted",
        "created": 1_800_000_100,
        "livemode": False,
        "data": {"object": {"id": "sub_test_org", "object": "subscription"}},
    }
    response = await post_event(client, downgrade)
    assert response.status_code == 200, response.text

    denied = await send_message(client, auth, project, conversation)

    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "subscription_required"
    status = (await client.get(
        f"/api/v1/organizations/{project['organization_id']}/billing",
        headers=auth,
    )).json()
    assert status["plan_key"] == "free"
    assert status["credits"]["available_usd"] == 5


async def test_scheduled_cancellation_keeps_paid_ai_usage_until_period_end(
    client, auth, monkeypatch,
):
    await configure_stripe(monkeypatch)
    project, conversation = await project_and_conversation(client, auth)
    await upgrade_to_pro(client, project["organization_id"])
    await purchase_starter_credit(client, project["organization_id"])

    async def cancellation_scheduled(_subscription_id: str) -> dict:
        return subscription_state(project["organization_id"], "active")

    monkeypatch.setattr(billing, "retrieve_subscription", cancellation_scheduled)
    update = {
        "id": f"evt_golden_cancellation_scheduled_{project['organization_id']}",
        "type": "customer.subscription.updated",
        "created": 1_800_000_100,
        "livemode": False,
        "data": {"object": {"id": "sub_test_org", "object": "subscription"}},
    }
    response = await post_event(client, update)
    assert response.status_code == 200, response.text

    status = (await client.get(
        f"/api/v1/organizations/{project['organization_id']}/billing",
        headers=auth,
    )).json()
    assert status["plan_key"] == "pro"
    assert status["subscription"]["status"] == "active"
    assert status["subscription"]["cancel_at_period_end"] is True
    accepted = await send_message(client, auth, project, conversation)
    assert accepted.status_code == 201, accepted.text


async def test_existing_premium_user_with_ai_credit_can_use_chat(
    client, auth, monkeypatch,
):
    await configure_stripe(monkeypatch)
    project, conversation = await project_and_conversation(client, auth)
    await upgrade_to_pro(client, project["organization_id"])
    await purchase_starter_credit(client, project["organization_id"])

    status = (await client.get(
        f"/api/v1/organizations/{project['organization_id']}/billing",
        headers=auth,
    )).json()
    assert status["plan_key"] == "pro"
    assert status["credits"]["available_usd"] == 5
    accepted = await send_message(client, auth, project, conversation)
    assert accepted.status_code == 201, accepted.text


async def test_approved_openai_models_have_effective_dated_usd_prices(
    monkeypatch,
):
    await configure_stripe(monkeypatch)
    async with SessionLocal() as session:
        rows = list(await session.scalars(select(AIModelPricing).where(
            AIModelPricing.provider == "openai",
            AIModelPricing.service_tier == "standard",
            AIModelPricing.is_active.is_(True),
        )))
    assert {row.model_id: row.rates for row in rows} == {
        "gpt-5.6-luna": {"input_uncached": "0.20", "cache_read_input": "0.02", "output": "1.20"},
        "gpt-5.6-terra": {"input_uncached": "2.00", "cache_read_input": "0.20", "output": "12.00"},
        "gpt-5.6-sol": {"input_uncached": "4.00", "cache_read_input": "0.40", "output": "20.00"},
    }
    assert all(row.currency == "USD" for row in rows)
    assert {row.model_id: row.source for row in rows} == {
        "gpt-5.6-luna": "openai_docs_2026_08_23",
        "gpt-5.6-terra": "openai_docs_2026_08_23",
        "gpt-5.6-sol": "openai_docs_2026_08_25",
    }

    async with SessionLocal() as session:
        cost = await provider_usage_cost(session, SimpleNamespace(
            provider="openai",
            model_name="gpt-5.6-luna",
            input_tokens=1_000_000,
            cached_input_tokens=200_000,
            output_tokens=100_000,
        ))
    assert cost == Decimal("0.284000")
