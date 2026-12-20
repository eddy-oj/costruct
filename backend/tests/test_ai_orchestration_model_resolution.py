from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.ai_orchestration.model_resolution import (
    OrchestrationModelResolutionError,
    resolve_orchestration_model,
)
from app.database import SessionLocal
from app.models import (
    AIModelCatalogEntry,
    AIModelPricing,
    AIOrchestrationOverride,
    AIProviderConfiguration,
)


def _provider(provider: str, *, active: bool = True) -> AIProviderConfiguration:
    return AIProviderConfiguration(
        provider=provider,
        encrypted_api_key="unused-by-metadata-resolution",
        is_active=active,
        is_default=provider == "openai",
    )


def _model(
    provider: str,
    model_name: str,
    *,
    status: str = "approved",
    available: bool = True,
    depths: list[str] | None = None,
    default_depth: str | None = None,
) -> AIModelCatalogEntry:
    return AIModelCatalogEntry(
        provider=provider,
        model_id=model_name,
        display_name=model_name,
        status=status,
        source="orchestration-test",
        is_available=available,
        supported_reasoning_efforts=depths or [],
        default_reasoning_effort=default_depth,
    )


def _price(provider: str, model_name: str) -> AIModelPricing:
    return AIModelPricing(
        provider=provider,
        model_id=model_name,
        service_tier="standard",
        rates={"input_uncached": "1", "output": "4"},
        currency="USD",
        source="orchestration-test",
        effective_from=datetime.now(timezone.utc) - timedelta(days=1),
        is_active=True,
    )


async def test_missing_override_uses_and_revalidates_run_selection():
    async with SessionLocal() as session:
        session.add_all([
            _provider("openai"),
            _model(
                "openai",
                "gpt-run",
                depths=["low", "medium", "high"],
                default_depth="medium",
            ),
            _price("openai", "gpt-run"),
        ])
        await session.flush()

        resolved = await resolve_orchestration_model(
            session,
            role_key="intent_router",
            run_provider="openai",
            run_model_name="gpt-run",
            run_reasoning_effort=" high ",
        )

    assert resolved.source == "run"
    assert resolved.provider == "openai"
    assert resolved.model_name == "gpt-run"
    assert resolved.reasoning_effort == "high"
    assert resolved.override_id is None
    assert "api_key" not in resolved.to_dict()


async def test_enabled_override_is_authoritative_for_role():
    async with SessionLocal() as session:
        override = AIOrchestrationOverride(
            role_key="bpmn",
            is_enabled=True,
            provider="anthropic",
            model_name="claude-specialist",
            reasoning_effort="low",
        )
        session.add_all([
            _provider("openai"),
            _provider("anthropic"),
            _model("openai", "gpt-run", depths=["medium"], default_depth="medium"),
            _model(
                "anthropic",
                "claude-specialist",
                depths=["low", "high"],
                default_depth="high",
            ),
            _price("openai", "gpt-run"),
            _price("anthropic", "claude-specialist"),
            override,
        ])
        await session.flush()

        resolved = await resolve_orchestration_model(
            session,
            role_key="bpmn",
            run_provider="openai",
            run_model_name="gpt-run",
            run_reasoning_effort="medium",
        )

    assert resolved.source == "override"
    assert resolved.provider == "anthropic"
    assert resolved.model_name == "claude-specialist"
    assert resolved.reasoning_effort == "low"
    assert resolved.override_id == str(override.id)


async def test_disabled_override_falls_back_to_run_selection():
    async with SessionLocal() as session:
        session.add_all([
            _provider("openai"),
            _model("openai", "gpt-run", depths=["low"], default_depth="low"),
            _price("openai", "gpt-run"),
            AIOrchestrationOverride(
                role_key="docs",
                is_enabled=False,
                provider="anthropic",
                model_name="disabled-override",
                reasoning_effort="high",
            ),
        ])
        await session.flush()

        resolved = await resolve_orchestration_model(
            session,
            role_key="docs",
            run_provider="openai",
            run_model_name="gpt-run",
            run_reasoning_effort="low",
        )

    assert resolved.source == "run"
    assert resolved.model_name == "gpt-run"
    assert resolved.reasoning_effort == "low"


@pytest.mark.parametrize(
    ("active", "status", "available", "priced", "depth", "message"),
    [
        (False, "approved", True, True, "high", "provider is not active"),
        (True, "disabled", True, True, "high", "not approved and available"),
        (True, "approved", False, True, "high", "not approved and available"),
        (True, "approved", True, False, "high", "no active exact USD pricing"),
        (True, "approved", True, True, "max", "not supported"),
    ],
)
async def test_stale_enabled_override_fails_closed_instead_of_using_run(
    active: bool,
    status: str,
    available: bool,
    priced: bool,
    depth: str,
    message: str,
):
    async with SessionLocal() as session:
        rows = [
            _provider("openai"),
            _provider("anthropic", active=active),
            _model("openai", "gpt-run", depths=["low"], default_depth="low"),
            _price("openai", "gpt-run"),
            _model(
                "anthropic",
                "claude-stale",
                status=status,
                available=available,
                depths=["low", "high"],
                default_depth="high",
            ),
            AIOrchestrationOverride(
                role_key="timeline",
                is_enabled=True,
                provider="anthropic",
                model_name="claude-stale",
                reasoning_effort=depth,
            ),
        ]
        if priced:
            rows.append(_price("anthropic", "claude-stale"))
        session.add_all(rows)
        await session.flush()

        with pytest.raises(OrchestrationModelResolutionError, match=message):
            await resolve_orchestration_model(
                session,
                role_key="timeline",
                run_provider="openai",
                run_model_name="gpt-run",
                run_reasoning_effort="low",
            )


async def test_override_without_depth_uses_only_a_valid_catalog_default():
    async with SessionLocal() as session:
        model = _model(
            "openai",
            "gpt-specialist",
            depths=["low", "medium"],
            default_depth="medium",
        )
        override = AIOrchestrationOverride(
            role_key="generic_canvas",
            is_enabled=True,
            provider="openai",
            model_name="gpt-specialist",
            reasoning_effort=None,
        )
        session.add_all([
            _provider("openai"),
            model,
            _price("openai", "gpt-specialist"),
            override,
        ])
        await session.flush()

        resolved = await resolve_orchestration_model(
            session,
            role_key="generic_canvas",
            run_provider="anthropic",
            run_model_name="unused-run-model",
            run_reasoning_effort="high",
        )
        assert resolved.reasoning_effort == "medium"

        model.default_reasoning_effort = "max"
        await session.flush()
        with pytest.raises(OrchestrationModelResolutionError, match="not supported"):
            await resolve_orchestration_model(
                session,
                role_key="generic_canvas",
                run_provider="anthropic",
                run_model_name="unused-run-model",
                run_reasoning_effort="high",
                override=override,
            )


async def test_explicit_override_must_match_role_and_unknown_roles_are_rejected():
    async with SessionLocal() as session:
        mismatched = AIOrchestrationOverride(
            role_key="docs",
            is_enabled=True,
            provider="openai",
            model_name="gpt-specialist",
            reasoning_effort=None,
        )
        with pytest.raises(OrchestrationModelResolutionError, match="does not match"):
            await resolve_orchestration_model(
                session,
                role_key="dbml",
                run_provider="openai",
                run_model_name="gpt-run",
                run_reasoning_effort=None,
                override=mismatched,
            )

        with pytest.raises(OrchestrationModelResolutionError, match="role is not supported"):
            await resolve_orchestration_model(
                session,
                role_key="shell",
                run_provider="openai",
                run_model_name="gpt-run",
                run_reasoning_effort=None,
                override=None,
            )
