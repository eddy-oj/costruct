from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select

from app import billing
from tests.billing_support import configure_test_prices
from app.billing_catalog_seed import ensure_billing_catalog
from app.config import Settings, settings
from app.database import SessionLocal
from app.models import (
    BillingWebhookEvent,
    AuthRateLimitBucket,
    DataRightsRequest,
    OperationalWorker,
    Organization,
    OrganizationSubscription,
    PlatformAuditEvent,
    ProductAnalyticsEvent,
    SubscriptionTier,
)
from app.scheduler import Scheduler, cleanup_operational_state


async def configure_test_scheduler(monkeypatch) -> None:
    monkeypatch.setattr(settings, "stripe_mode", "test")
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_scheduler")
    monkeypatch.setattr(settings, "scheduler_billing_stale_minutes", 60)
    monkeypatch.setattr(settings, "scheduler_billing_batch_size", 10)
    async with SessionLocal() as session:
        await configure_test_prices(session)
        await session.commit()


def provider_subscription(organization_id: str, status: str = "active") -> dict:
    return {
        "id": "sub_scheduler_test",
        "object": "subscription",
        "customer": "cus_scheduler_test",
        "status": status,
        "cancel_at_period_end": False,
        "metadata": {"organization_id": organization_id, "plan_key": "pro"},
        "items": {"data": [{
            "price": {"id": "price_pro_test"},
            "current_period_end": 1_900_000_000,
        }]},
    }


async def test_scheduler_reconciles_stale_subscription_and_reports_health(
    client, auth, monkeypatch
):
    await configure_test_scheduler(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    organization_id = UUID(organization["id"])
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=organization_id,
            mode="test",
            status="past_due",
            stripe_customer_id="cus_scheduler_test",
            stripe_subscription_id="sub_scheduler_test",
            stripe_price_id="price_pro_test",
            last_synced_at=datetime.now(timezone.utc) - timedelta(hours=2),
        ))
        await session.commit()

    retrieved: list[str] = []

    async def fake_retrieve(subscription_id: str) -> dict:
        retrieved.append(subscription_id)
        return provider_subscription(organization["id"])

    monkeypatch.setattr(billing, "retrieve_subscription", fake_retrieve)
    scheduler = Scheduler(worker_id="scheduler-test", interval_seconds=60)
    result = await scheduler.run_cycle()

    assert retrieved == ["sub_scheduler_test"]
    assert result.billing.considered == 1
    assert result.billing.succeeded == 1
    assert result.billing.changed == 1
    assert result.billing.failed == 0
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, organization_id)
        local_subscription = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == organization_id
        ))
        audit = await session.scalar(select(PlatformAuditEvent).where(
            PlatformAuditEvent.event_type == "platform.billing_reconciled"
        ))
        worker = await session.get(OperationalWorker, "scheduler-test")
        assert local_organization and local_organization.plan_key == "pro"
        assert local_organization.plan_source == "stripe"
        assert local_subscription and local_subscription.status == "active"
        assert audit and audit.data["source"] == "scheduler"
        assert worker and worker.kind == "scheduler" and worker.status == "online"
        assert worker.active_jobs == 0
        assert worker.details["billing"]["succeeded"] == 1


async def test_scheduler_recovers_a_paid_checkout_when_the_webhook_was_missed(
    client, auth, monkeypatch
):
    await configure_test_scheduler(monkeypatch)
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    organization_id = UUID(organization["id"])
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=organization_id,
            mode="test",
            status="checkout_pending",
            stripe_checkout_session_id="cs_scheduler_recovery",
            last_synced_at=datetime.now(timezone.utc) - timedelta(hours=2),
        ))
        await session.commit()

    async def fake_retrieve(checkout_session_id: str) -> dict:
        assert checkout_session_id == "cs_scheduler_recovery"
        return {
            "id": checkout_session_id,
            "object": "checkout.session",
            "status": "complete",
            "payment_status": "paid",
            "livemode": False,
            "customer": "cus_scheduler_recovery",
            "subscription": "sub_scheduler_recovery",
            "metadata": {
                "checkout_kind": "subscription",
                "organization_id": organization["id"],
                "plan_key": "pro",
                "billing_cycle": "monthly",
            },
        }

    monkeypatch.setattr(billing, "retrieve_checkout_session", fake_retrieve)
    result = await Scheduler(worker_id="scheduler-checkout", interval_seconds=60).run_cycle()

    assert result.billing.considered == 1
    assert result.billing.succeeded == 1
    assert result.billing.changed == 1
    async with SessionLocal() as session:
        local_organization = await session.get(Organization, organization_id)
        local_subscription = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == organization_id
        ))
        assert local_organization and local_organization.plan_key == "pro"
        assert local_subscription and local_subscription.status == "active"
        assert local_subscription.stripe_subscription_id == "sub_scheduler_recovery"


async def test_cleanup_removes_only_expired_terminal_operational_records(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(settings, "scheduler_webhook_retention_days", 90)
    monkeypatch.setattr(settings, "scheduler_worker_retention_days", 7)
    async with SessionLocal() as session:
        session.add_all([
            BillingWebhookEvent(
                provider_event_id="evt_old_succeeded",
                event_type="checkout.session.completed",
                object_id="cs_old",
                livemode=False,
                payload_sha256="a" * 64,
                event_created_at=now - timedelta(days=100),
                status="succeeded",
                processed_at=now - timedelta(days=100),
            ),
            BillingWebhookEvent(
                provider_event_id="evt_old_failed",
                event_type="customer.subscription.updated",
                object_id="sub_failed",
                livemode=False,
                payload_sha256="b" * 64,
                event_created_at=now - timedelta(days=100),
                status="failed",
                processed_at=now - timedelta(days=100),
            ),
            OperationalWorker(
                worker_id="stale-worker",
                kind="agent",
                status="online",
                capacity=1,
                active_jobs=0,
                provider="openai",
                model_name="test",
                version="test",
                details={},
                started_at=now - timedelta(days=10),
                last_seen_at=now - timedelta(days=10),
            ),
            ProductAnalyticsEvent(
                event_name="page_view",
                surface="home",
                created_at=now - timedelta(days=31),
            ),
            DataRightsRequest(
                user_id=None,
                requester_email="former-user@example.com",
                request_type="deletion",
                status="fulfilled",
                due_at=now - timedelta(days=800),
                resolved_at=now - timedelta(days=731),
                resolution_summary="Completed under the approved procedure.",
            ),
            AuthRateLimitBucket(
                scope_hash="a" * 64,
                operation_class="login.client",
                window_started_at=now - timedelta(days=2),
                request_count=3,
            ),
            AuthRateLimitBucket(
                scope_hash="b" * 64,
                operation_class="login.client",
                window_started_at=now,
                request_count=1,
            ),
        ])
        await session.commit()

    counts = await cleanup_operational_state(now=now, current_worker_id="scheduler-current")

    assert counts["billing_webhooks"] == 1
    assert counts["operational_workers"] == 1
    assert counts["product_analytics"] == 1
    assert counts["data_rights_requests"] == 1
    assert counts["auth_rate_buckets"] == 1
    async with SessionLocal() as session:
        events = list(await session.scalars(select(BillingWebhookEvent)))
        assert [event.provider_event_id for event in events] == ["evt_old_failed"]
        assert await session.get(OperationalWorker, "stale-worker") is None
        rate_buckets = list(await session.scalars(select(AuthRateLimitBucket)))
        assert [bucket.scope_hash for bucket in rate_buckets] == ["b" * 64]


def test_production_scheduler_requires_only_database_and_stripe_retrieval_secrets():
    scheduler_settings = Settings(
        _env_file=None,
        environment="production",
        service_role="scheduler",
        database_url="postgresql+psycopg://costruct:password@database:5432/costruct",
        jwt_secret="unused-by-scheduler",
        stripe_mode="live",
        stripe_secret_key="sk_live_scheduler-placeholder",
    )

    assert scheduler_settings.jwt_secret == "unused-by-scheduler"
    assert scheduler_settings.stripe_webhook_secret is None
    assert scheduler_settings.smtp_password is None


async def test_stripe_retrieval_configuration_does_not_require_webhook_secret(monkeypatch):
    await configure_test_scheduler(monkeypatch)
    monkeypatch.setattr(settings, "stripe_webhook_secret", None)

    billing.require_stripe_api_configuration()
