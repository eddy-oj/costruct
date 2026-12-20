from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from app.ai_model_catalog import (
    ModelCatalogError,
    approve_catalog_model,
    fetch_vendor_models,
    has_active_exact_pricing,
    normalize_vendor_model,
    normalize_pricing_rates,
    refresh_model_catalog,
)
from app.ai_provider_credentials import (
    AIProviderCredentialError,
    decrypt_provider_credential,
    encrypt_provider_credential,
)
from app.ai_provider_factory import DatabaseAgentProviderResolver, ProviderResolutionError
from app.agent_worker import AnthropicMessagesProvider, OpenAIResponsesProvider
from app.billing_catalog_seed import ensure_billing_catalog, ensure_default_intent_router_override
from app.config import settings
from app.database import SessionLocal
from app.entitlements import provider_usage_cost
from app.models import (
    AIModelCatalogEntry,
    AIModelPricing,
    AIProviderConfiguration,
    User,
)
from app.routers.ai_admin import ensure_provider_configurations
from test_admin import make_fixture_user_platform_admin


def _price(provider: str, model_id: str) -> AIModelPricing:
    return AIModelPricing(
        provider=provider,
        model_id=model_id,
        service_tier="standard",
        rates={"input_uncached": "1", "cache_read_input": "0.1", "output": "5"},
        currency="USD",
        source="provider test fixture",
        effective_from=datetime.now(timezone.utc) - timedelta(days=1),
        is_active=True,
    )


async def test_default_intent_router_override_uses_luna_low_and_preserves_admin_changes():
    async with SessionLocal() as session:
        created = await ensure_default_intent_router_override(session)
        assert created.role_key == "intent_router"
        assert created.is_enabled is True
        assert created.provider == "openai"
        assert created.model_name == "gpt-5.6-luna"
        assert created.reasoning_effort == "low"
        created.is_enabled = False
        created.model_name = "admin-choice"
        await session.flush()

        preserved = await ensure_default_intent_router_override(session)
        assert preserved.id == created.id
        assert preserved.is_enabled is False
        assert preserved.model_name == "admin-choice"


def test_model_capabilities_are_provider_specific_and_unknown_effort_is_not_invented():
    openai = normalize_vendor_model("openai", {"id": "gpt-5.6-sol"})
    assert openai is not None
    assert openai["supported_reasoning_efforts"] == [
        "none", "low", "medium", "high", "xhigh", "max",
    ]
    assert "ultra" not in openai["supported_reasoning_efforts"]
    assert openai["default_reasoning_effort"] == "medium"
    assert openai["capability_source"].startswith("openai-docs-")

    unknown_openai = normalize_vendor_model("openai", {"id": "gpt-unregistered"})
    assert unknown_openai is not None
    assert unknown_openai["supported_reasoning_efforts"] == []
    assert unknown_openai["default_reasoning_effort"] is None

    no_effort = normalize_vendor_model("anthropic", {
        "id": "claude-haiku-4-5-20251001",
        "capabilities": {"effort": {"supported": False, "high": True}},
    })
    assert no_effort is not None
    assert no_effort["supported_reasoning_efforts"] == []
    assert no_effort["default_reasoning_effort"] is None

    variable_effort = normalize_vendor_model("anthropic", {
        "id": "claude-sonnet-5",
        "capabilities": {"effort": {
            "supported": True,
            "low": True,
            "medium": True,
            "high": True,
            "xhigh": True,
            "max": True,
            "ultra": False,
        }},
    })
    assert variable_effort is not None
    assert variable_effort["supported_reasoning_efforts"] == [
        "low", "medium", "high", "xhigh", "max",
    ]
    assert variable_effort["default_reasoning_effort"] == "high"

    sonnet_4_6 = normalize_vendor_model("anthropic", {
        "id": "claude-sonnet-4-6",
        "capabilities": {"effort": {
            "supported": True,
            "low": True,
            "medium": True,
            "high": True,
            "xhigh": False,
            "max": True,
        }},
    })
    assert sonnet_4_6 is not None
    assert sonnet_4_6["supported_reasoning_efforts"] == [
        "low", "medium", "high", "max",
    ]


@pytest.mark.parametrize("rates", [
    {"input_uncached": "1"},
    {"input_uncached": "-1", "output": "5"},
    {"input_uncached": "1", "cache_read_input": "Infinity", "output": "5"},
    {"input_tokens": "1", "output": "5"},
])
def test_pricing_rate_contract_rejects_incomplete_or_unusable_components(rates):
    with pytest.raises(ModelCatalogError):
        normalize_pricing_rates(rates)


async def test_anthropic_model_discovery_follows_pagination_and_preserves_capabilities():
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("after_id") == "claude-haiku-4-5-20251001":
            return httpx.Response(200, json={
                "data": [{
                    "id": "claude-sonnet-5",
                    "display_name": "Claude Sonnet 5",
                    "capabilities": {"effort": {
                        "supported": True, "low": True, "medium": True, "high": True,
                    }},
                }],
                "has_more": False,
            })
        return httpx.Response(200, json={
            "data": [{
                "id": "claude-haiku-4-5-20251001",
                "display_name": "Claude Haiku 4.5",
                "capabilities": {"effort": {"supported": False}},
            }],
            "has_more": True,
            "last_id": "claude-haiku-4-5-20251001",
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.anthropic.com"
    )
    models = await fetch_vendor_models("anthropic", "fixture-key", client=client)
    await client.aclose()

    assert [model["model_id"] for model in models] == [
        "claude-haiku-4-5-20251001", "claude-sonnet-5",
    ]
    assert models[0]["supported_reasoning_efforts"] == []
    assert models[1]["supported_reasoning_efforts"] == ["low", "medium", "high"]
    assert len(requests) == 2
    assert requests[0].url.params["limit"] == "100"
    assert requests[1].url.params["after_id"] == "claude-haiku-4-5-20251001"


def test_provider_credentials_are_encrypted_and_fail_closed(monkeypatch):
    monkeypatch.setattr(
        settings,
        "ai_provider_credential_secret",
        "provider-credential-test-secret-with-sufficient-entropy",
    )
    plaintext = "fixture-provider-key-never-returned"
    ciphertext = encrypt_provider_credential(plaintext)

    assert plaintext not in ciphertext
    assert decrypt_provider_credential(ciphertext) == plaintext
    with pytest.raises(AIProviderCredentialError, match="could not be decrypted"):
        decrypt_provider_credential("not-a-valid-encrypted-provider-key")


async def test_release_catalog_heals_migration_candidates_without_reenabling_disabled_models():
    async with SessionLocal() as session:
        session.add_all([
            AIModelCatalogEntry(
                provider="openai",
                model_id="gpt-5.6-luna",
                display_name="gpt-5.6-luna",
                status="discovered",
                source="migration_preapproval_candidate",
                is_available=False,
            ),
            AIModelCatalogEntry(
                provider="openai",
                model_id="gpt-5.6-terra",
                display_name="gpt-5.6-terra",
                status="disabled",
                source="release_catalog",
                is_available=False,
            ),
        ])
        await ensure_billing_catalog(session, "test")
        await session.commit()
        luna = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == "gpt-5.6-luna",
        ))
        terra = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == "gpt-5.6-terra",
        ))

    assert luna is not None
    assert luna.status == "approved"
    assert luna.source == "release_catalog"
    assert luna.is_available is True
    assert luna.supported_reasoning_efforts == ["none", "low", "medium", "high", "xhigh", "max"]
    assert luna.default_reasoning_effort == "medium"
    assert terra is not None and terra.status == "disabled"


async def test_imported_encrypted_credential_bootstraps_database_provider_unchanged(
    monkeypatch,
):
    credential_secret = "provider-credential-test-secret-with-sufficient-entropy"
    monkeypatch.setattr(settings, "ai_provider_credential_secret", credential_secret)
    ciphertext = encrypt_provider_credential("imported-openai-fixture")
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key_encrypted", SecretStr(ciphertext))
    monkeypatch.setattr(settings, "openai_model", "gpt-5.6-luna")
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    monkeypatch.setattr(settings, "anthropic_api_key_encrypted", None)
    monkeypatch.setattr(settings, "anthropic_model", "")

    async with SessionLocal() as session:
        rows = await ensure_provider_configurations(session)
        await session.commit()
        candidates = list(await session.scalars(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.source == "migration_preapproval_candidate"
        )))

    openai = next(row for row in rows if row.provider == "openai")
    assert openai.is_active is True
    assert openai.encrypted_api_key == ciphertext
    assert "imported-openai-fixture" not in openai.encrypted_api_key
    assert decrypt_provider_credential(openai.encrypted_api_key) == "imported-openai-fixture"
    assert any(
        row.provider == "openai" and row.model_id == "gpt-5.6-luna"
        and row.status == "discovered" and row.is_available is False
        for row in candidates
    )

    # Preapproval candidates are a migration-only snapshot. Models added to an
    # environment allowlist later must still follow normal discovery + approval.
    monkeypatch.setattr(
        settings,
        "openai_allowed_models",
        settings.openai_allowed_models + ",gpt-added-after-migration",
    )
    async with SessionLocal() as session:
        await ensure_provider_configurations(session)
        added_later = await session.scalar(select(AIModelCatalogEntry.id).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == "gpt-added-after-migration",
        ))
    assert added_later is None


async def test_refresh_preserves_admin_state_and_only_preapproves_observed_exactly_priced_models(
    monkeypatch,
):
    monkeypatch.setattr(
        settings,
        "ai_provider_credential_secret",
        "provider-credential-test-secret-with-sufficient-entropy",
    )
    async with SessionLocal() as session:
        actor = User(
            email="provider-refresh-admin@example.test",
            password_hash="not-used",
            display_name="Provider Refresh Admin",
            is_platform_admin=True,
        )
        configuration = AIProviderConfiguration(
            provider="openai",
            encrypted_api_key=encrypt_provider_credential("fixture-openai-key"),
            is_active=True,
            is_default=True,
        )
        migration_candidate = AIModelCatalogEntry(
            provider="openai",
            model_id="gpt-5.6-luna",
            display_name="gpt-5.6-luna",
            status="discovered",
            source="migration_preapproval_candidate",
            is_available=False,
        )
        missing_approved = AIModelCatalogEntry(
            provider="openai",
            model_id="gpt-previous",
            display_name="Previous approved model",
            status="approved",
            source="admin",
            is_available=True,
        )
        session.add_all([
            actor,
            configuration,
            migration_candidate,
            missing_approved,
            _price("openai", "gpt-5.6-luna"),
        ])
        await session.flush()

        async def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"data": [
                {"id": "gpt-5.6-luna", "owned_by": "openai"},
                {"id": "gpt-5.6-terra", "owned_by": "openai"},
                {"id": "text-embedding-3-small", "owned_by": "openai"},
            ]})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        result = await refresh_model_catalog(
            session, configuration, actor_id=actor.id, client=client
        )
        await client.aclose()
        await session.commit()

        luna = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == "gpt-5.6-luna",
        ))
        terra = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == "gpt-5.6-terra",
        ))
        previous = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == "gpt-previous",
        ))

        assert result["total_vendor_models"] == 2
        assert luna is not None and luna.status == "approved"
        assert luna.source == "migration_preapproved"
        assert luna.approved_by_id == actor.id
        assert terra is not None and terra.status == "discovered"
        assert terra.is_available is True
        assert previous is not None and previous.status == "approved"
        assert previous.is_available is False


async def test_worker_resolves_openai_and_anthropic_per_leased_run(monkeypatch):
    monkeypatch.setattr(
        settings,
        "ai_provider_credential_secret",
        "provider-credential-test-secret-with-sufficient-entropy",
    )
    async with SessionLocal() as session:
        session.add_all([
            AIProviderConfiguration(
                provider="openai",
                encrypted_api_key=encrypt_provider_credential("fixture-openai-key"),
                is_active=True,
                is_default=True,
                default_model_name="gpt-5.6-luna",
            ),
            AIProviderConfiguration(
                provider="anthropic",
                encrypted_api_key=encrypt_provider_credential("fixture-anthropic-key"),
                is_active=True,
                is_default=False,
                default_model_name="claude-haiku-4-5-20251001",
            ),
            AIModelCatalogEntry(
                provider="openai",
                model_id="gpt-5.6-luna",
                display_name="GPT 5.6 Luna",
                status="approved",
                source="fixture",
                is_available=True,
                supported_reasoning_efforts=["low", "medium", "high"],
                default_reasoning_effort="medium",
            ),
            AIModelCatalogEntry(
                provider="anthropic",
                model_id="claude-haiku-4-5-20251001",
                display_name="Claude Haiku 4.5",
                status="approved",
                source="fixture",
                is_available=True,
                supported_reasoning_efforts=[],
                default_reasoning_effort=None,
            ),
            _price("openai", "gpt-5.6-luna"),
            _price("anthropic", "claude-haiku-4-5-20251001"),
        ])
        await session.commit()

    resolver = DatabaseAgentProviderResolver()
    openai = await resolver.provider_for({"run": {
        "provider": "openai",
        "model_name": "gpt-5.6-luna",
        "reasoning_effort": "high",
    }})
    anthropic = await resolver.provider_for({"run": {
        "provider": "anthropic",
        "model_name": "claude-haiku-4-5-20251001",
        "reasoning_effort": None,
    }})

    assert isinstance(openai, OpenAIResponsesProvider)
    assert openai.reasoning_effort == "high"
    assert openai.credential_binding.startswith("platform:openai:openai:")
    assert isinstance(anthropic, AnthropicMessagesProvider)
    assert anthropic.reasoning_effort is None
    assert anthropic.credential_binding.startswith("platform:anthropic:anthropic:")
    assert openai.credential_binding != anthropic.credential_binding
    await openai.close()
    await anthropic.close()

    with pytest.raises(ProviderResolutionError, match="not supported"):
        await resolver.provider_for({"run": {
            "provider": "anthropic",
            "model_name": "claude-haiku-4-5-20251001",
            "reasoning_effort": "high",
        }})


async def test_model_approval_requires_exact_active_pricing_not_a_wildcard():
    async with SessionLocal() as session:
        actor = User(
            email="provider-approval-admin@example.test",
            password_hash="not-used",
            display_name="Provider Approval Admin",
            is_platform_admin=True,
        )
        model = AIModelCatalogEntry(
            provider="anthropic",
            model_id="claude-haiku-4-5-20251001",
            display_name="Claude Haiku 4.5",
            status="discovered",
            source="vendor_api",
            is_available=True,
        )
        session.add_all([actor, model, _price("anthropic", "*")])
        await session.flush()

        with pytest.raises(ModelCatalogError, match="active_exact_usd_pricing_required"):
            await approve_catalog_model(session, model, actor_id=actor.id)

        unusable_exact = _price("anthropic", model.model_id)
        unusable_exact.rates = {"input_uncached": "1"}
        session.add(unusable_exact)
        await session.flush()
        assert not await has_active_exact_pricing(session, "anthropic", model.model_id)
        with pytest.raises(ModelCatalogError, match="active_exact_usd_pricing_required"):
            await approve_catalog_model(session, model, actor_id=actor.id)
        unusable_exact.is_active = False

        session.add(_price("anthropic", model.model_id))
        await session.flush()
        await approve_catalog_model(session, model, actor_id=actor.id)
        assert model.status == "approved"

        model.status = "disabled"
        await approve_catalog_model(session, model, actor_id=actor.id)
        assert model.status == "approved"


async def test_provider_usage_prices_cache_reads_and_cache_creation_durations_separately():
    async with SessionLocal() as session:
        session.add(AIModelPricing(
            provider="anthropic",
            model_id="claude-cache-test",
            service_tier="standard",
            rates={
                "input_uncached": "1.00",
                "cache_read_input": "0.10",
                "cache_creation_input_5m": "1.25",
                "cache_creation_input_1h": "2.00",
                "output": "5.00",
            },
            currency="USD",
            source="provider test fixture",
            effective_from=datetime.now(timezone.utc) - timedelta(days=1),
            is_active=True,
        ))
        await session.flush()
        cost = await provider_usage_cost(session, SimpleNamespace(
            provider="anthropic",
            model_name="claude-cache-test",
            input_tokens=1_000_000,
            cached_input_tokens=200_000,
            cache_creation_input_tokens=300_000,
            cache_creation_5m_input_tokens=100_000,
            cache_creation_1h_input_tokens=200_000,
            output_tokens=100_000,
        ))

    assert cost == Decimal("1.545000")


async def test_provider_usage_rejects_invalid_optional_cache_pricing():
    async with SessionLocal() as session:
        session.add(AIModelPricing(
            provider="anthropic",
            model_id="claude-invalid-cache-price",
            service_tier="standard",
            rates={
                "input_uncached": "1.00",
                "cache_read_input": "NaN",
                "output": "5.00",
            },
            currency="USD",
            source="provider test fixture",
            effective_from=datetime.now(timezone.utc) - timedelta(days=1),
            is_active=True,
        ))
        await session.flush()
        with pytest.raises(HTTPException) as caught:
            await provider_usage_cost(session, SimpleNamespace(
                provider="anthropic",
                model_name="claude-invalid-cache-price",
                input_tokens=100,
                cached_input_tokens=10,
                output_tokens=20,
            ))

    assert caught.value.status_code == 503
    assert caught.value.detail["code"] == "ai_pricing_invalid"

async def test_admin_provider_credential_is_write_only_in_api_and_database_encrypted(
    client,
    auth,
    monkeypatch,
    caplog,
):
    monkeypatch.setattr(
        settings,
        "ai_provider_credential_secret",
        "provider-credential-test-secret-with-sufficient-entropy",
    )
    denied = await client.get("/api/v1/admin/ai/providers", headers=auth)
    assert denied.status_code == 403
    await make_fixture_user_platform_admin()

    plaintext = "fixture-anthropic-key-never-returned"
    updated = await client.put(
        "/api/v1/admin/ai/providers/anthropic",
        headers=auth,
        json={
            "api_key": plaintext,
            "is_active": True,
            "is_default": True,
            "default_model_name": "",
            "support_model_name": "",
        },
    )
    assert updated.status_code == 200, updated.text
    assert plaintext not in updated.text
    assert "encrypted_api_key" not in updated.json()
    assert updated.json()["credential_configured"] is True

    listed = await client.get("/api/v1/admin/ai/providers", headers=auth)
    assert listed.status_code == 200, listed.text
    assert plaintext not in listed.text
    assert all("encrypted_api_key" not in provider for provider in listed.json())
    assert plaintext not in caplog.text

    async with SessionLocal() as session:
        configuration = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "anthropic"
        ))
        assert configuration is not None
        assert plaintext not in configuration.encrypted_api_key
        assert decrypt_provider_credential(configuration.encrypted_api_key) == plaintext


async def test_admin_model_status_endpoint_enforces_pricing_gate(client, auth):
    await make_fixture_user_platform_admin()
    async with SessionLocal() as session:
        blocked = AIModelCatalogEntry(
            provider="anthropic",
            model_id="claude-unpriced-test",
            display_name="Claude unpriced test",
            status="discovered",
            source="vendor_api",
            is_available=True,
        )
        approvable = AIModelCatalogEntry(
            provider="anthropic",
            model_id="claude-priced-test",
            display_name="Claude priced test",
            status="discovered",
            source="vendor_api",
            is_available=True,
        )
        session.add_all([blocked, approvable, _price("anthropic", approvable.model_id)])
        await session.commit()
        blocked_id = blocked.id
        approvable_id = approvable.id

    rejected = await client.patch(
        f"/api/v1/admin/ai/models/{blocked_id}",
        headers=auth,
        json={"status": "approved"},
    )
    assert rejected.status_code == 422
    assert "active_exact_usd_pricing_required" in rejected.text

    approved = await client.patch(
        f"/api/v1/admin/ai/models/{approvable_id}",
        headers=auth,
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["provider"] == "anthropic"
    assert approved.json()["selection_id"] == "anthropic:claude-priced-test"
