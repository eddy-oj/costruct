from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from app import ai_cost_monitoring
from app.ai_provider_credentials import decrypt_provider_credential, encrypt_provider_credential
from app.database import SessionLocal
from app.models import (
    AIPlatformConfiguration,
    AIProviderConfiguration,
    AIProviderCostSnapshot,
    AIUsageEvent,
    Organization,
)
from app.routers.ai_admin import ensure_provider_configurations
from test_admin import make_fixture_user_platform_admin


async def _seed_usage(*, credential_source: str = "platform") -> tuple[datetime, Organization]:
    now = datetime.now(timezone.utc)
    created_at = now - timedelta(days=2)
    async with SessionLocal() as session:
        organization = await session.scalar(select(Organization))
        assert organization is not None
        session.add(AIUsageEvent(
            organization_id=organization.id,
            event_type="consumption",
            period_start=created_at.date(),
            reservation_delta=-2 if credential_source == "platform" else 0,
            consumed_credits=2 if credential_source == "platform" else 0,
            execution_units=2,
            input_tokens=1500,
            output_tokens=500,
            cached_input_tokens=500,
            actual_cost_usd=Decimal("1.25") if credential_source == "platform" else Decimal("0"),
            provider="openai",
            model_name="gpt-cost-test",
            provider_request_id=f"cost-{credential_source}",
            credential_source=credential_source,
            reason="dashboard fixture",
            created_at=created_at,
        ))
        await session.commit()
    return created_at, organization


async def test_usage_dashboard_aggregates_metered_cost_budget_and_reconciliation(client, auth):
    await make_fixture_user_platform_admin()
    created_at, organization = await _seed_usage()
    configured = await client.get("/api/v1/admin/ai/configuration", headers=auth)
    assert configured.status_code == 200, configured.text
    patched = await client.patch("/api/v1/admin/ai/configuration", headers=auth, json={
        "monthly_ai_budget_usd": "10.00",
        "ai_cost_variance_tolerance_usd": "0.01",
        "ai_cost_variance_tolerance_percent": "1",
    })
    assert patched.status_code == 200, patched.text
    bucket_start = created_at.replace(hour=0, minute=0, second=0, microsecond=0)
    async with SessionLocal() as session:
        await ensure_provider_configurations(session)
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai"
        ))
        assert provider is not None
        provider.cost_sync_enabled = True
        provider.cost_sync_status = "healthy"
        provider.cost_sync_completed_at = datetime.now(timezone.utc)
        provider.cost_sync_through = bucket_start.date()
        session.add(AIProviderCostSnapshot(
            provider="openai",
            scope_id="",
            bucket_start=bucket_start,
            bucket_end=bucket_start + timedelta(days=1),
            reported_cost_usd=Decimal("1.50"),
            currency="USD",
            components=[{"line_item": "responses", "amount_usd": "1.500000"}],
            source="test",
            fetched_at=datetime.now(timezone.utc),
        ))
        await session.commit()

    response = await client.get(
        "/api/v1/admin/ai/usage-dashboard?range=7d&account_view=platform",
        headers=auth,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["summary"] == {
        "calls": 1,
        "input_tokens": 1500,
        "output_tokens": 500,
        "cached_input_tokens": 500,
        "billable_tokens": 1500,
        "metered_cost_usd": "1.250000",
        "effective_cost_per_million_tokens_usd": "833.333333",
    }
    assert data["budget"]["monthly_budget_usd"] == "10.000000"
    assert data["reconciliation"]["provider_reported_cost_usd"] == "1.500000"
    assert data["reconciliation"]["metered_covered_cost_usd"] == "1.250000"
    assert data["reconciliation"]["variance_usd"] == "0.250000"
    assert data["reconciliation"]["drift"] is True
    assert data["breakdowns"]["models"][0]["cost_basis"] == "metered"
    assert data["breakdowns"]["organizations"][0]["id"] == str(organization.id)
    overview = await client.get("/api/v1/admin/ai/configuration", headers=auth)
    assert overview.status_code == 200, overview.text
    assert overview.json()["monitoring"]["cost_budget"]["drift_detected"] is True
    assert overview.json()["monitoring"]["cost_budget"]["drift_providers"] == ["openai"]


async def test_byok_dashboard_is_usage_only_and_model_filter_disables_reconciliation(client, auth):
    await make_fixture_user_platform_admin()
    await _seed_usage(credential_source="organization")
    byok = await client.get(
        "/api/v1/admin/ai/usage-dashboard?range=30d&account_view=organization",
        headers=auth,
    )
    assert byok.status_code == 200, byok.text
    assert byok.json()["summary"]["billable_tokens"] == 1500
    assert byok.json()["summary"]["metered_cost_usd"] == "0.000000"
    assert byok.json()["reconciliation"]["applicable"] is False

    model = await client.get(
        "/api/v1/admin/ai/usage-dashboard?range=30d&account_view=platform&model=gpt-cost-test",
        headers=auth,
    )
    assert model.status_code == 200, model.text
    assert model.json()["reconciliation"]["applicable"] is False
    assert "individual model" in model.json()["reconciliation"]["reason"]


async def test_cost_monitoring_configuration_is_write_only_and_refresh_is_rate_limited(client, auth):
    await make_fixture_user_platform_admin()
    standard_key = await client.put(
        "/api/v1/admin/ai/providers/openai/cost-monitoring",
        headers=auth,
        json={"is_enabled": True, "admin_api_key": "sk-standard-key", "scope_id": ""},
    )
    assert standard_key.status_code == 422
    configured = await client.put(
        "/api/v1/admin/ai/providers/openai/cost-monitoring",
        headers=auth,
        json={"is_enabled": True, "admin_api_key": "sk-admin-secret-value", "scope_id": "proj_costruct"},
    )
    assert configured.status_code == 200, configured.text
    monitoring = configured.json()["cost_monitoring"]
    assert monitoring["credential_configured"] is True
    assert monitoring["scope_id"] == "proj_costruct"
    assert "secret-value" not in configured.text
    awaiting = await client.get(
        "/api/v1/admin/ai/usage-dashboard?range=7d&account_view=platform",
        headers=auth,
    )
    assert awaiting.status_code == 200, awaiting.text
    assert awaiting.json()["reconciliation"]["applicable"] is False
    assert "Awaiting" in awaiting.json()["reconciliation"]["reason"]
    async with SessionLocal() as session:
        row = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai"
        ))
        assert row is not None
        assert row.encrypted_cost_admin_key != "sk-admin-secret-value"
        assert decrypt_provider_credential(row.encrypted_cost_admin_key) == "sk-admin-secret-value"

    refresh = await client.post("/api/v1/admin/ai/cost-monitoring/sync", headers=auth)
    assert refresh.status_code == 202, refresh.text
    assert refresh.json()["providers"] == [{"provider": "openai", "status": "rate_limited"}]


async def test_scheduler_sync_upserts_provider_buckets_and_advances_coverage(monkeypatch):
    now = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        providers = await ensure_provider_configurations(session)
        provider = next(item for item in providers if item.provider == "openai")
        provider.encrypted_cost_admin_key = encrypt_provider_credential("sk-admin-test")
        provider.cost_sync_enabled = True
        provider.cost_sync_status = "queued"
        provider.cost_sync_requested_at = now
        await session.commit()

    async def fake_buckets(configuration, *, start, end):
        assert configuration.provider == "openai"
        bucket_start = end - timedelta(days=1)
        return [{
            "bucket_start": bucket_start,
            "bucket_end": end,
            "reported_cost_usd": Decimal("2.75"),
            "components": [{"amount_usd": "2.750000"}],
            "source": "openai_costs_api",
        }]

    monkeypatch.setattr(ai_cost_monitoring, "_provider_cost_buckets", fake_buckets)
    result = await ai_cost_monitoring.sync_due_ai_provider_costs(now=now)
    assert result["succeeded"] == 1
    assert result["failed"] == 0
    async with SessionLocal() as session:
        snapshot = await session.scalar(select(AIProviderCostSnapshot))
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai"
        ))
        assert snapshot and snapshot.reported_cost_usd == Decimal("2.750000")
        assert provider and provider.cost_sync_status == "healthy"
        assert provider.cost_sync_through == now.date() - timedelta(days=1)


class _CostResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _CostClient:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return _CostResponse(self.payloads.pop(0))


async def test_openai_cost_report_parser_paginates_and_filters_project(monkeypatch):
    day = datetime(2026, 8, 20, tzinfo=timezone.utc)
    client = _CostClient([
        {"data": [{"start_time": int(day.timestamp()), "end_time": int((day + timedelta(days=1)).timestamp()), "results": [
            {"amount": {"value": 1.25, "currency": "usd"}, "project_id": "proj_wanted", "line_item": "Responses"},
            {"amount": {"value": 8, "currency": "usd"}, "project_id": "proj_other", "line_item": "Responses"},
        ]}], "has_more": True, "next_page": "page_2"},
        {"data": [{"start_time": int((day + timedelta(days=1)).timestamp()), "end_time": int((day + timedelta(days=2)).timestamp()), "results": [
            {"amount": {"value": 0.75, "currency": "usd"}, "project_id": "proj_wanted", "line_item": "Images"},
        ]}], "has_more": False, "next_page": None},
    ])
    monkeypatch.setattr(ai_cost_monitoring.httpx, "AsyncClient", lambda **_kwargs: client)
    configuration = SimpleNamespace(
        provider="openai", cost_scope_id="proj_wanted",
        encrypted_cost_admin_key=encrypt_provider_credential("sk-admin-test"),
    )

    buckets = await ai_cost_monitoring._provider_cost_buckets(
        configuration, start=day, end=day + timedelta(days=2)
    )

    assert [item["reported_cost_usd"] for item in buckets] == [Decimal("1.25"), Decimal("0.75")]
    assert len(client.requests) == 2
    assert ("page", "page_2") in client.requests[1][1]["params"]


async def test_anthropic_cost_report_parser_converts_cents_to_usd(monkeypatch):
    day = datetime(2026, 8, 20, tzinfo=timezone.utc)
    client = _CostClient([{"data": [{
        "starting_at": day.isoformat(), "ending_at": (day + timedelta(days=1)).isoformat(),
        "results": [
            {"amount": "125.5", "currency": "USD", "workspace_id": "wrkspc_wanted", "description": "Claude tokens"},
            {"amount": "900", "currency": "USD", "workspace_id": "wrkspc_other", "description": "Other"},
        ],
    }], "has_more": False, "next_page": None}])
    monkeypatch.setattr(ai_cost_monitoring.httpx, "AsyncClient", lambda **_kwargs: client)
    configuration = SimpleNamespace(
        provider="anthropic", cost_scope_id="wrkspc_wanted",
        encrypted_cost_admin_key=encrypt_provider_credential("sk-ant-admin-test"),
    )

    buckets = await ai_cost_monitoring._provider_cost_buckets(
        configuration, start=day, end=day + timedelta(days=1)
    )

    assert buckets[0]["reported_cost_usd"] == Decimal("1.255")
    assert buckets[0]["components"][0]["amount_usd"] == "1.255000"
