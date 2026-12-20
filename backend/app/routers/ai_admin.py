from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_model_catalog import (
    ModelCatalogError,
    approved_selectable_models,
    approve_catalog_model,
    has_active_exact_pricing,
    model_descriptor,
    provider_display_name,
    refresh_model_catalog,
    selection_id,
    split_selection_id,
)
from ..ai_provider_credentials import decrypt_provider_credential, encrypt_provider_credential
from ..ai_cost_monitoring import RANGE_KEYS, build_usage_dashboard, cost_monitoring_metric_values
from ..config import settings
from ..ai_modes import CANONICAL_AI_MODES, canonical_ai_mode, canonical_ai_modes
from ..database import get_session
from ..dependencies import get_current_user, require_platform_admin, require_project_role
from ..entitlements import ai_usage_totals, effective_plan_key, plan_for, provider_usage_cost_from_rates, release_agent_run_credits
from ..models import AIModelCatalogEntry, AIModelPricing, AIOrchestrationOverride, AIPlatformConfiguration, AIProviderConfiguration, AISkill, AIUsageEvent, AgentRun, CreditBalance, CreditTransaction, OperationalWorker, Organization, OrganizationAIModel, OrganizationAIProviderConnection, OrganizationMembership, PlatformAuditEvent, Project, ProjectAIConfiguration, ProjectChangeProposal, User
from ..organization_ai import model_view as organization_model_view, provider_is_allowed
from ..schemas import AIBillingReconciliationResolve, AIModelCatalogPatch, AIOrchestrationOverridePut, AIPlatformConfigurationPatch, AIProviderConfigurationPut, AIProviderCostMonitoringPut, AISkillCreate, AISkillPatch, ProjectAIConfigurationPatch

router = APIRouter(tags=["AI administration"])
MODES = list(CANONICAL_AI_MODES)
SUPPORTED_PROVIDERS = ("openai", "anthropic")
ORCHESTRATION_ROLES = (
    "intent_router", "advisor", "bpmn", "org_chart", "dbml", "timeline", "docs",
    "generic_canvas",
)


def require_supported_provider(provider: str) -> str:
    normalized = provider.strip().casefold()
    if normalized not in SUPPORTED_PROVIDERS:
        raise HTTPException(status_code=404, detail="AI provider not found")
    return normalized


async def ensure_provider_configurations(session: AsyncSession) -> list[AIProviderConfiguration]:
    """Bootstrap environment credentials once, then use only encrypted database rows."""
    legacy_platform = await session.scalar(select(AIPlatformConfiguration).where(
        AIPlatformConfiguration.singleton_key == "platform"
    ))
    existing = {
        row.provider: row
        for row in await session.scalars(select(AIProviderConfiguration))
    }
    bootstrap_values = {
        "openai": (
            settings.openai_api_key.get_secret_value() if settings.openai_api_key else "",
            settings.openai_api_key_encrypted.get_secret_value() if settings.openai_api_key_encrypted else "",
            settings.openai_model.strip(),
        ),
        "anthropic": (
            settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else "",
            settings.anthropic_api_key_encrypted.get_secret_value() if settings.anthropic_api_key_encrypted else "",
            settings.anthropic_model.strip(),
        ),
    }
    created_providers: set[str] = set()
    for provider in SUPPORTED_PROVIDERS:
        if provider in existing:
            continue
        api_key, encrypted_api_key, model_name = bootstrap_values[provider]
        if (
            legacy_platform
            and legacy_platform.provider == provider
            and legacy_platform.model_name.strip()
        ):
            model_name = legacy_platform.model_name.strip()
        support_model_name = (
            legacy_platform.support_model_name.strip()
            if legacy_platform and legacy_platform.provider == provider
            else model_name
        )
        if encrypted_api_key:
            # Validate the importer/bootstrap ciphertext against the configured
            # provider-specific encryption boundary before making it active.
            # The ciphertext is stored unchanged and plaintext is not retained.
            decrypt_provider_credential(encrypted_api_key)
        row = AIProviderConfiguration(
            provider=provider,
            encrypted_api_key=encrypted_api_key or encrypt_provider_credential(api_key),
            is_active=bool(api_key or encrypted_api_key),
            is_default=provider == "openai" and bool(api_key or encrypted_api_key),
            default_model_name=model_name,
            support_model_name=support_model_name,
        )
        session.add(row)
        existing[provider] = row
        created_providers.add(provider)
    await session.flush()
    rows = [existing[provider] for provider in SUPPORTED_PROVIDERS]
    if not any(row.is_default for row in rows):
        first_active = next((row for row in rows if row.is_active), None)
        if first_active:
            first_active.is_default = True
    # The migration-only preapproval set is captured only when provider rows are
    # first bootstrapped. A later vendor refresh must still observe and price
    # each candidate before refresh_model_catalog promotes it.
    if created_providers:
        candidates: dict[str, set[str]] = {
            "openai": set(settings.openai_allowed_model_list),
            "anthropic": set(),
        }
        if legacy_platform and legacy_platform.provider == "openai":
            candidates["openai"].update(filter(None, (
                legacy_platform.model_name.strip(), legacy_platform.support_model_name.strip(),
            )))
        if settings.anthropic_model.strip():
            candidates["anthropic"].add(settings.anthropic_model.strip())
        for provider in created_providers:
            for model_name in sorted(candidates[provider]):
                exists = await session.scalar(select(AIModelCatalogEntry.id).where(
                    AIModelCatalogEntry.provider == provider,
                    AIModelCatalogEntry.model_id == model_name,
                ))
                if exists is None:
                    session.add(AIModelCatalogEntry(
                        provider=provider,
                        model_id=model_name,
                        display_name=model_name,
                        status="discovered",
                        source="migration_preapproval_candidate",
                        is_available=False,
                    ))
        await session.flush()
    return rows


async def provider_configuration_view(
    session: AsyncSession,
    configuration: AIProviderConfiguration,
) -> dict[str, Any]:
    last_refresh_at = await session.scalar(select(func.max(AIModelCatalogEntry.last_seen_at)).where(
        AIModelCatalogEntry.provider == configuration.provider
    ))
    return {
        "provider": configuration.provider,
        "provider_name": provider_display_name(configuration.provider),
        "is_active": configuration.is_active,
        "is_default": configuration.is_default,
        "default_model_name": configuration.default_model_name,
        "support_model_name": configuration.support_model_name,
        "credential_configured": bool(configuration.encrypted_api_key),
        "last_test_status": configuration.last_test_status,
        "last_tested_at": configuration.last_tested_at.isoformat() if configuration.last_tested_at else None,
        "last_refresh_at": last_refresh_at.isoformat() if last_refresh_at else None,
        "cost_monitoring": {
            "is_enabled": configuration.cost_sync_enabled,
            "credential_configured": bool(configuration.encrypted_cost_admin_key),
            "scope_id": configuration.cost_scope_id,
            "scope_warning": configuration.cost_sync_enabled and not bool(configuration.cost_scope_id),
            "status": configuration.cost_sync_status,
            "error": configuration.cost_sync_error,
            "requested_at": configuration.cost_sync_requested_at.isoformat() if configuration.cost_sync_requested_at else None,
            "started_at": configuration.cost_sync_started_at.isoformat() if configuration.cost_sync_started_at else None,
            "completed_at": configuration.cost_sync_completed_at.isoformat() if configuration.cost_sync_completed_at else None,
            "covered_through": configuration.cost_sync_through.isoformat() if configuration.cost_sync_through else None,
            "backfill_start": configuration.cost_backfill_start.isoformat() if configuration.cost_backfill_start else None,
        },
        "updated_at": configuration.updated_at.isoformat(),
    }


def normalized_organization_policy(value: Any) -> dict[str, Any]:
    policy = value if isinstance(value, dict) else {}
    allowed_modes = canonical_ai_modes(policy.get("allowed_modes", MODES))
    return {
        "is_enabled": bool(policy.get("is_enabled", True)),
        "allowed_modes": allowed_modes or ["advisor"],
        "max_credit_budget": max(1, min(250, int(policy.get("max_credit_budget") or 250))),
        "allow_file_uploads": bool(policy.get("allow_file_uploads", True)),
        "model_source_policy": str(policy.get("model_source_policy") or "platform_only"),
        "default_model_selection_id": str(policy.get("default_model_selection_id") or ""),
    }


async def organization_policy_for_project(session: AsyncSession, project_id: UUID) -> dict[str, Any]:
    policy = await session.scalar(select(Organization.ai_policy).join(
        Project, Project.organization_id == Organization.id,
    ).where(Project.id == project_id, Project.deleted_at.is_(None)))
    return normalized_organization_policy(policy)


async def project_ai_billing_context(session: AsyncSession, project_id: UUID, user: User) -> dict[str, Any]:
    row = (await session.execute(
        select(Organization, OrganizationMembership.role)
        .join(Project, Project.organization_id == Organization.id)
        .outerjoin(OrganizationMembership, (OrganizationMembership.organization_id == Organization.id) & (OrganizationMembership.user_id == user.id))
        .where(Project.id == project_id, Project.deleted_at.is_(None))
    )).first()
    if not row:
        raise HTTPException(status_code=404, detail="Project organisation is unavailable")
    organization, organization_role = row
    usage = await ai_usage_totals(session, organization.id)
    balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
    available = float(balance.balance - balance.reserved) if balance else 0
    return {
        "organization_id": str(organization.id),
        "plan_key": effective_plan_key(organization),
        "credit_limit": None,
        "credits_consumed": usage["ai_credits_consumed"],
        "credits_reserved": usage["ai_credits_reserved"],
        "credits_remaining": available,
        "credit_balance_usd": float(balance.balance) if balance else 0,
        "credit_reserved_usd": float(balance.reserved) if balance else 0,
        "can_manage_billing": organization_role in {"owner", "administrator"},
    }


async def platform_config(session: AsyncSession) -> AIPlatformConfiguration:
    config = await session.scalar(select(AIPlatformConfiguration).where(AIPlatformConfiguration.singleton_key == "platform"))
    if config:
        return config
    config = AIPlatformConfiguration(
        singleton_key="platform",
        provider=settings.agent_provider if settings.agent_provider != "auto" else "openai",
        model_name=settings.openai_model,
        reasoning_effort=settings.openai_reasoning_effort,
    )
    try:
        async with session.begin_nested():
            session.add(config)
            await session.flush()
        return config
    except IntegrityError:
        existing = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
        if existing:
            return existing
        raise


async def project_config(session: AsyncSession, project_id: UUID) -> ProjectAIConfiguration:
    config = await session.scalar(select(ProjectAIConfiguration).where(ProjectAIConfiguration.project_id == project_id))
    if config:
        return config
    config = ProjectAIConfiguration(project_id=project_id)
    try:
        async with session.begin_nested():
            session.add(config)
            await session.flush()
        return config
    except IntegrityError:
        existing = await session.scalar(select(ProjectAIConfiguration).where(
            ProjectAIConfiguration.project_id == project_id
        ))
        if existing:
            return existing
        raise


def platform_config_view(config: AIPlatformConfiguration) -> dict[str, Any]:
    return {
        "id": str(config.id), "is_enabled": config.is_enabled, "provider": config.provider,
        "model_name": config.model_name, "support_model_name": config.support_model_name,
        "reasoning_effort": config.reasoning_effort,
        "max_credit_budget": config.max_credit_budget, "allow_file_uploads": config.allow_file_uploads,
        "system_instructions": config.system_instructions,
        "organization_byok_enabled": config.organization_byok_enabled,
        "organization_byok_provider_types": list(config.organization_byok_provider_types or []),
        "custom_ai_endpoints_enabled": config.custom_ai_endpoints_enabled,
        "organization_ai_allowed_hosts": list(config.organization_ai_allowed_hosts or []),
        "organization_ai_allowed_cidrs": list(config.organization_ai_allowed_cidrs or []),
        "monthly_ai_budget_usd": (
            str(config.monthly_ai_budget_usd) if config.monthly_ai_budget_usd is not None else None
        ),
        "ai_cost_variance_tolerance_usd": str(config.ai_cost_variance_tolerance_usd),
        "ai_cost_variance_tolerance_percent": str(config.ai_cost_variance_tolerance_percent),
        "available_model_names": list(dict.fromkeys([
            config.support_model_name,
            *settings.openai_allowed_model_list,
        ])),
        "credential_configured": bool(settings.openai_api_key),
        "worker_secret_configured": bool(settings.agent_worker_secret),
        "environment_model": settings.openai_model,
        "updated_at": config.updated_at.isoformat(),
    }


def project_config_view(config: ProjectAIConfiguration, platform: AIPlatformConfiguration, organization_policy: dict[str, Any]) -> dict[str, Any]:
    allowed_modes = [mode for mode in canonical_ai_modes(config.allowed_modes) if mode in organization_policy["allowed_modes"]]
    if config.write_policy == "read_only":
        allowed_modes = [mode for mode in allowed_modes if mode not in {"agent", "goal"}]
    effective_models = [
        model for model in available_platform_model_names(platform)
        if not config.allowed_model_names or model in config.allowed_model_names
    ]
    return {
        "id": str(config.id), "project_id": str(config.project_id),
        "is_enabled": config.is_enabled and platform.is_enabled and organization_policy["is_enabled"] and bool(allowed_modes),
        "project_enabled": config.is_enabled, "platform_enabled": platform.is_enabled,
        "organization_enabled": organization_policy["is_enabled"],
        "default_mode": canonical_ai_mode(config.default_mode) if canonical_ai_mode(config.default_mode) in allowed_modes or not allowed_modes else allowed_modes[0], "allowed_modes": allowed_modes,
        "max_credit_budget": min(config.max_credit_budget, platform.max_credit_budget, organization_policy["max_credit_budget"]),
        "project_max_credit_budget": config.max_credit_budget,
        "system_instructions": config.system_instructions,
        "provider": platform.provider, "model_name": platform.model_name,
        "allow_file_uploads": platform.allow_file_uploads and organization_policy["allow_file_uploads"],
        "allowed_model_names": config.allowed_model_names, "effective_model_names": effective_models,
        "allowed_model_ids": config.allowed_model_ids,
        "platform_model_names": available_platform_model_names(platform),
        "allowed_skill_ids": config.allowed_skill_ids,
        "context_policy": config.context_policy, "write_policy": config.write_policy,
        "organization_policy": organization_policy,
        "updated_at": config.updated_at.isoformat(),
    }


def available_platform_model_names(platform: AIPlatformConfiguration) -> list[str]:
    """Return the administrator-bounded model catalogue exposed to project chat."""
    return list(dict.fromkeys([
        platform.model_name.strip(),
        *settings.openai_allowed_model_list,
    ]))


async def project_model_catalogue(
    session: AsyncSession,
    platform: AIPlatformConfiguration,
    *,
    project_id: UUID,
    organization_policy: dict[str, Any],
    allowed_model_ids: list[str] | None = None,
    allowed_model_names: list[str] | None = None,
) -> dict[str, Any]:
    provider_rows = await ensure_provider_configurations(session)
    active_providers = {row.provider for row in provider_rows if row.is_active}
    default_provider = next((row for row in provider_rows if row.is_active and row.is_default), None)
    default_provider = default_provider or next((row for row in provider_rows if row.is_active), None)
    allowed_ids = list(allowed_model_ids or [])
    if not allowed_ids and allowed_model_names:
        allowed_ids = [selection_id("openai", model_name) for model_name in allowed_model_names]
    source_policy = str(organization_policy.get("model_source_policy") or "platform_only")
    rows = [
        row for row in await approved_selectable_models(
            session, allowed_selection_ids=allowed_ids
        )
        if row.provider in active_providers
    ] if source_policy in {"platform_only", "mixed"} else []
    # The platform singleton is the administrator-facing source of truth for
    # the chat default. Provider defaults mirror it for worker execution, but
    # may be bootstrapped concurrently on a fresh install.
    default_selection = selection_id(
        platform.provider,
        platform.model_name,
    ) if platform.provider in active_providers and platform.model_name else (
        selection_id(default_provider.provider, default_provider.default_model_name)
        if default_provider and default_provider.default_model_name else ""
    )
    available = [
        await model_descriptor(session, row, default_selection=default_selection)
        for row in rows
    ]
    if source_policy in {"organization_only", "mixed"} and platform.organization_byok_enabled:
        organization_rows = (await session.execute(select(
            OrganizationAIProviderConnection,
            OrganizationAIModel,
        ).join(
            Project, Project.organization_id == OrganizationAIProviderConnection.organization_id,
        ).join(
            OrganizationAIModel,
            OrganizationAIModel.connection_id == OrganizationAIProviderConnection.id,
        ).where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
            OrganizationAIProviderConnection.is_active.is_(True),
            OrganizationAIProviderConnection.last_test_status == "healthy",
            OrganizationAIModel.is_enabled.is_(True),
            OrganizationAIModel.is_available.is_(True),
            OrganizationAIModel.last_test_status == "healthy",
        ).order_by(OrganizationAIProviderConnection.provider, OrganizationAIModel.display_name, OrganizationAIModel.model_id))).all()
        organization_default = str(organization_policy.get("default_model_selection_id") or "")
        for connection, model in organization_rows:
            descriptor = organization_model_view(model, connection, include_health_metadata=False)
            if not provider_is_allowed(platform, connection.provider):
                continue
            if allowed_ids and descriptor["selection_id"] not in allowed_ids:
                continue
            descriptor["is_default"] = descriptor["selection_id"] == organization_default
            available.append(descriptor)
    preferred_default = str(organization_policy.get("default_model_selection_id") or "") if source_policy in {"organization_only", "mixed"} else default_selection
    if preferred_default:
        for descriptor in available:
            descriptor["is_default"] = descriptor["selection_id"] == preferred_default
    if available and not any(model["is_default"] for model in available):
        available[0]["is_default"] = True
    chosen = next((model for model in available if model["is_default"]), available[0] if available else None)
    return {
        "available_models": available,
        "default_model": {
            "source": chosen["source"] if chosen else "platform",
            "selection_id": chosen["selection_id"] if chosen else default_selection,
            "provider": chosen["provider"] if chosen else platform.provider,
            "model_name": chosen["model_name"] if chosen else platform.model_name,
            "reasoning_effort": chosen["default_reasoning_effort"] if chosen else None,
        },
        "restriction": {
            "restricted_to_platform_models": source_policy == "platform_only",
            "model_source_policy": source_policy,
        },
    }


def skill_view(skill: AISkill) -> dict[str, Any]:
    return {
        "id": str(skill.id), "project_id": str(skill.project_id), "owner_id": str(skill.owner_id),
        "scope": skill.scope, "name": skill.name, "description": skill.description,
        "instructions": skill.instructions, "is_active": skill.is_active, "custom": True,
        "created_at": skill.created_at.isoformat(), "updated_at": skill.updated_at.isoformat(),
    }


async def accessible_skills(session: AsyncSession, project_id: UUID, user: User, *, active_only: bool = True) -> list[AISkill]:
    statement = select(AISkill).where(
        AISkill.project_id == project_id,
        or_(AISkill.scope == "project", AISkill.owner_id == user.id),
    )
    if active_only:
        statement = statement.where(AISkill.is_active.is_(True))
    return list(await session.scalars(statement.order_by(AISkill.scope, AISkill.name)))


@router.get("/admin/ai/configuration")
async def get_platform_ai_configuration(session: AsyncSession = Depends(get_session), _admin: User = Depends(require_platform_admin)):
    config = await platform_config(session)
    await session.commit()
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_cost = Decimal(await session.scalar(select(func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0)).where(
        AIUsageEvent.created_at >= month_start,
        AIUsageEvent.event_type == "consumption",
        AIUsageEvent.credential_source == "platform",
    )) or 0)
    monthly_budget = Decimal(config.monthly_ai_budget_usd) if config.monthly_ai_budget_usd is not None else None
    elapsed_month = max(1.0, (now - month_start).total_seconds())
    projected_month_cost = month_cost * Decimal(str((next_month - month_start).total_seconds() / elapsed_month))
    budget_percent = float(month_cost / monthly_budget * 100) if monthly_budget else None
    if monthly_budget is None:
        budget_status = "not_configured"
    elif month_cost >= monthly_budget:
        budget_status = "exceeded"
    elif month_cost >= monthly_budget * Decimal("0.8"):
        budget_status = "warning"
    elif projected_month_cost >= monthly_budget:
        budget_status = "at_risk"
    else:
        budget_status = "healthy"
    cost_metrics = await cost_monitoring_metric_values(
        session, now=now, config=config, month_cost=month_cost
    )
    drift_providers = [
        str(item["provider"]) for item in cost_metrics["providers"] if item["drift"]
    ]
    workers = list(await session.scalars(select(OperationalWorker).where(OperationalWorker.kind == "agent")))
    status_counts = dict((await session.execute(select(AgentRun.status, func.count()).group_by(AgentRun.status))).all())
    since = datetime.now(timezone.utc) - timedelta(days=7)
    recent_runs = list(await session.scalars(select(AgentRun).where(AgentRun.created_at >= since).order_by(AgentRun.created_at.desc()).limit(1000)))
    durations = [
        (run.finished_at - run.started_at).total_seconds() * 1000 for run in recent_runs
        if run.started_at and run.finished_at
    ]
    usage = (await session.execute(select(
        func.coalesce(func.sum(AIUsageEvent.input_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.output_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.cached_input_tokens), 0),
        func.coalesce(func.sum(AIUsageEvent.consumed_credits), 0),
    ).where(AIUsageEvent.created_at >= since))).one()
    organization_usage = (await session.execute(select(
        Organization.id, Organization.name, func.sum(AIUsageEvent.consumed_credits),
        func.sum(AIUsageEvent.input_tokens + AIUsageEvent.output_tokens),
    ).join(AIUsageEvent, AIUsageEvent.organization_id == Organization.id).where(
        AIUsageEvent.created_at >= since,
    ).group_by(Organization.id, Organization.name).order_by(func.sum(AIUsageEvent.consumed_credits).desc()).limit(10))).all()
    provider_checks = list(await session.scalars(select(PlatformAuditEvent).where(
        PlatformAuditEvent.event_type == "platform.ai_connection_tested",
    ).order_by(PlatformAuditEvent.created_at.desc()).limit(10)))
    failed_runs = [run for run in recent_runs if run.status == "failed"]
    unreconciled_runs = [
        run for run in recent_runs
        if isinstance((run.checkpoint or {}).get("billing_reconciliation_required"), dict)
    ]
    platform_usage_events = list(await session.scalars(select(AIUsageEvent).where(
        AIUsageEvent.created_at >= since,
        AIUsageEvent.event_type == "consumption",
        AIUsageEvent.credential_source == "platform",
    )))
    usage_references = [
        event for event in platform_usage_events if event.provider_request_id
    ]
    request_ids = tuple({
        str(event.provider_request_id) for event in usage_references
    })
    transactions = list(await session.scalars(select(CreditTransaction).where(
        CreditTransaction.transaction_type == "ai_usage",
        CreditTransaction.reference_id.in_(request_ids or ("",)),
    )))
    transactions_by_reference = {
        (item.organization_id, item.reference_id): item for item in transactions
    }
    pricing_rows = list(await session.scalars(select(AIModelPricing).where(
        AIModelPricing.service_tier == "standard",
        AIModelPricing.currency == "USD",
    )))
    ledger_mismatches = []
    for event in usage_references:
        reference = str(event.provider_request_id)
        transaction = transactions_by_reference.get((event.organization_id, reference))
        event_time = event.created_at.replace(
            tzinfo=event.created_at.tzinfo or timezone.utc
        )
        effective_pricing = next((
            row for row in pricing_rows
            if row.provider == event.provider
            and row.model_id == event.model_name
            and row.effective_from.replace(
                tzinfo=row.effective_from.tzinfo or timezone.utc
            ) <= event_time
            and (
                row.effective_to is None
                or row.effective_to.replace(
                    tzinfo=row.effective_to.tzinfo or timezone.utc
                ) > event_time
            )
        ), None)
        transaction_metadata = (
            transaction.metadata_values
            if transaction is not None and isinstance(transaction.metadata_values, dict)
            else {}
        )
        snapshot_rates = transaction_metadata.get("pricing_rates")
        pricing_rates = (
            snapshot_rates if isinstance(snapshot_rates, dict)
            else effective_pricing.rates if effective_pricing is not None
            else None
        )
        expected_cost = (
            provider_usage_cost_from_rates(event, pricing_rates)
            if isinstance(pricing_rates, dict) else None
        )
        pricing_source = (
            "admission_snapshot"
            if isinstance(snapshot_rates, dict) else "effective_catalog"
            if effective_pricing is not None else None
        )
        charged_cost = abs(Decimal(transaction.amount)) if transaction else None
        if (
            transaction is None
            or charged_cost != Decimal(event.actual_cost_usd)
            or expected_cost is None
            or expected_cost != Decimal(event.actual_cost_usd)
        ):
            ledger_mismatches.append({
                "provider_request_id": reference,
                "provider": event.provider,
                "model_name": event.model_name,
                "usage_cost_usd": str(event.actual_cost_usd),
                "charged_usd": str(charged_cost) if charged_cost is not None else None,
                "expected_catalog_cost_usd": str(expected_cost) if expected_cost is not None else None,
                "pricing_source": pricing_source,
                "agent_run_id": str(event.agent_run_id) if event.agent_run_id else None,
            })
    return {
        "configuration": platform_config_view(config),
        "runs": {key: int(status_counts.get(key, 0)) for key in ("queued", "leased", "running", "waiting_review", "completed", "failed", "cancelled")},
        "workers": [{
            "worker_id": worker.worker_id, "status": worker.status, "capacity": worker.capacity,
            "active_jobs": worker.active_jobs, "provider": worker.provider, "model_name": worker.model_name,
            "last_seen_at": worker.last_seen_at.isoformat(),
        } for worker in workers],
        "pending_proposals": int(await session.scalar(select(func.count(ProjectChangeProposal.id)).where(ProjectChangeProposal.status == "pending")) or 0),
        "monitoring": {
            "period_days": 7, "run_count": len(recent_runs), "failure_count": len(failed_runs),
            "failure_rate": round(len(failed_runs) / len(recent_runs), 4) if recent_runs else 0,
            "average_latency_ms": round(sum(durations) / len(durations), 2) if durations else 0,
            "tokens": {"input": int(usage[0]), "output": int(usage[1]), "cached_input": int(usage[2])},
            "credits_consumed": int(usage[3]),
            "cost_budget": {
                "month_to_date_usd": format(month_cost, ".6f"),
                "monthly_budget_usd": format(monthly_budget, ".6f") if monthly_budget is not None else None,
                "projected_month_end_usd": format(projected_month_cost, ".6f"),
                "percent_used": round(budget_percent, 2) if budget_percent is not None else None,
                "status": budget_status,
                "drift_detected": bool(drift_providers),
                "drift_providers": drift_providers,
            },
            "recent_failures": [{"id": str(run.id), "title": run.title, "provider": run.provider, "model_name": run.model_name, "error": run.error[:500], "created_at": run.created_at.isoformat()} for run in failed_runs[:8]],
            "organizations": [{"id": str(row[0]), "name": row[1], "credits": int(row[2] or 0), "tokens": int(row[3] or 0)} for row in organization_usage],
            "provider_checks": [{"created_at": event.created_at.isoformat(), **event.data} for event in provider_checks],
            "billing_reconciliation": {
                "unresolved_count": len(unreconciled_runs),
                "ledger_mismatch_count": len(ledger_mismatches),
                "recent_unresolved": [{
                    "run_id": str(run.id),
                    "project_id": str(run.project_id),
                    "provider": run.provider,
                    "model_name": run.model_name,
                    "error": run.error[:500],
                    "detail": (run.checkpoint or {}).get("billing_reconciliation_required"),
                    "created_at": run.created_at.isoformat(),
                } for run in unreconciled_runs[:20]],
                "ledger_mismatches": ledger_mismatches[:20],
            },
        },
    }


@router.post("/admin/ai/billing-reconciliation/{run_id}")
async def resolve_ai_billing_reconciliation(
    run_id: UUID,
    payload: AIBillingReconciliationResolve,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    run = await session.scalar(select(AgentRun).where(
        AgentRun.id == run_id,
    ).with_for_update())
    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")
    checkpoint = dict(run.checkpoint or {})
    unresolved = checkpoint.get("billing_reconciliation_required")
    if not isinstance(unresolved, dict):
        raise HTTPException(status_code=409, detail="This run does not require billing reconciliation")

    credits_recorded = 0
    if payload.action == "record_usage":
        from .agent_runs import (
            record_worker_usage_reports,
            require_real_ai_release_usage_evidence,
        )

        credits_recorded = await record_worker_usage_reports(
            session, run, payload.usage_reports
        )
        await require_real_ai_release_usage_evidence(session, run)
    else:
        admissions = [
            {**item, "no_charge_verified": not item.get("usage_recorded")}
            for item in checkpoint.get("provider_call_admissions", [])
            if isinstance(item, dict)
        ]
        checkpoint["provider_call_admissions"] = admissions

    await release_agent_run_credits(
        session, run, f"Billing reconciliation resolved: {payload.action}"
    )
    checkpoint = dict(run.checkpoint or checkpoint)
    checkpoint.pop("billing_reconciliation_required", None)
    checkpoint["billing_reconciliation_resolved"] = {
        "action": payload.action,
        "note": payload.note.strip(),
        "resolved_by_id": str(admin.id),
        "resolved_at": datetime.now(timezone.utc).isoformat(),
        "credits_recorded": credits_recorded,
    }
    run.checkpoint = checkpoint
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_billing_reconciliation_resolved",
        entity_type="agent_run",
        entity_id=run.id,
        data={
            "action": payload.action,
            "note": payload.note.strip(),
            "credits_recorded": credits_recorded,
            "previous_detail": unresolved,
        },
    ))
    await session.commit()
    return {
        "run_id": str(run.id),
        "status": "resolved",
        "action": payload.action,
        "credits_recorded": credits_recorded,
    }


@router.post("/admin/ai/test-connection")
async def test_platform_ai_connection(
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    rows = await ensure_provider_configurations(session)
    configuration = next((row for row in rows if row.is_active and row.is_default), None)
    configuration = configuration or next((row for row in rows if row.is_active), None)
    if configuration is None:
        raise HTTPException(status_code=409, detail="No active AI provider is configured")
    return await test_ai_provider(configuration.provider, session, admin)


@router.patch("/admin/ai/configuration")
async def patch_platform_ai_configuration(payload: AIPlatformConfigurationPatch, session: AsyncSession = Depends(get_session), admin: User = Depends(require_platform_admin)):
    config = await platform_config(session)
    changes = payload.model_dump(exclude_none=True)
    if "monthly_ai_budget_usd" in payload.model_fields_set:
        changes["monthly_ai_budget_usd"] = payload.monthly_ai_budget_usd
    if "support_model_name" in changes:
        changes["support_model_name"] = changes["support_model_name"].strip()
        if changes["support_model_name"] not in settings.openai_allowed_model_list:
            raise HTTPException(status_code=422, detail="Support agent model must be in the platform model catalogue")
    if "organization_ai_allowed_hosts" in changes:
        changes["organization_ai_allowed_hosts"] = list(dict.fromkeys(
            str(value).strip().casefold().rstrip(".")
            for value in changes["organization_ai_allowed_hosts"]
            if str(value).strip()
        ))
    if "organization_ai_allowed_cidrs" in changes:
        from ipaddress import ip_network

        try:
            changes["organization_ai_allowed_cidrs"] = list(dict.fromkeys(
                str(ip_network(str(value).strip(), strict=False))
                for value in changes["organization_ai_allowed_cidrs"]
                if str(value).strip()
            ))
        except ValueError as error:
            raise HTTPException(status_code=422, detail="Organisation AI CIDRs must be valid networks") from error
    before = {key: getattr(config, key) for key in changes}
    for key, value in changes.items():
        setattr(config, key, value.strip() if isinstance(value, str) else value)
    config.updated_by_id = admin.id
    audit_before = {
        key: str(value) if isinstance(value, Decimal) else value
        for key, value in before.items()
    }
    audit_after = {
        key: str(value) if isinstance(value, Decimal) else value
        for key, value in changes.items()
    }
    session.add(PlatformAuditEvent(
        actor_id=admin.id, event_type="platform.ai_configuration_updated", entity_type="ai_configuration",
        entity_id=config.id, data={"before": audit_before, "after": audit_after},
    ))
    await session.commit()
    await session.refresh(config)
    return platform_config_view(config)


@router.get("/admin/ai/providers")
async def list_ai_providers(
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict[str, Any]]:
    rows = await ensure_provider_configurations(session)
    await session.commit()
    return [await provider_configuration_view(session, row) for row in rows]


@router.get("/admin/ai/usage-dashboard")
async def platform_ai_usage_dashboard(
    range_key: str = Query(default="30d", alias="range"),
    account_view: str = Query(default="platform"),
    provider: str = Query(default="", max_length=80),
    model: str = Query(default="", max_length=160),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    if range_key not in RANGE_KEYS:
        raise HTTPException(status_code=422, detail="Unsupported AI usage range")
    if account_view not in {"platform", "organization"}:
        raise HTTPException(status_code=422, detail="Unsupported AI account view")
    if provider and provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(status_code=422, detail="Unsupported AI provider")
    return await build_usage_dashboard(
        session,
        range_key=range_key,
        account_view=account_view,
        provider=provider,
        model=model,
    )


@router.put("/admin/ai/providers/{provider}/cost-monitoring")
async def put_ai_provider_cost_monitoring(
    provider: str,
    payload: AIProviderCostMonitoringPut,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    provider = require_supported_provider(provider)
    await ensure_provider_configurations(session)
    configuration = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == provider
    ).with_for_update())
    if configuration is None:
        raise HTTPException(status_code=404, detail="AI provider not found")
    replacement = payload.admin_api_key.get_secret_value().strip() if payload.admin_api_key else ""
    if provider == "openai" and replacement and not replacement.startswith("sk-admin-"):
        raise HTTPException(status_code=422, detail="OpenAI cost monitoring requires an Admin API key")
    if provider == "anthropic" and replacement and not replacement.startswith("sk-ant-admin"):
        raise HTTPException(status_code=422, detail="Anthropic cost monitoring requires an Admin API key")
    before = {
        "is_enabled": configuration.cost_sync_enabled,
        "credential_configured": bool(configuration.encrypted_cost_admin_key),
        "scope_id": configuration.cost_scope_id,
    }
    if payload.clear_admin_api_key:
        configuration.encrypted_cost_admin_key = ""
    elif replacement:
        configuration.encrypted_cost_admin_key = encrypt_provider_credential(replacement)
    if payload.is_enabled and not configuration.encrypted_cost_admin_key:
        raise HTTPException(status_code=422, detail="A provider Admin API key is required")
    scope_changed = configuration.cost_scope_id != payload.scope_id
    configuration.cost_sync_enabled = payload.is_enabled
    configuration.cost_scope_id = payload.scope_id
    configuration.updated_by_id = admin.id
    if payload.is_enabled:
        configuration.cost_sync_status = "queued"
        configuration.cost_sync_requested_at = datetime.now(timezone.utc)
        configuration.cost_sync_error = ""
        if scope_changed:
            configuration.cost_sync_through = None
            configuration.cost_backfill_start = None
    else:
        configuration.cost_sync_status = "unconfigured"
        configuration.cost_sync_requested_at = None
        configuration.cost_sync_error = ""
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_cost_monitoring_updated",
        entity_type="ai_provider_configuration",
        entity_id=configuration.id,
        data={
            "provider": provider,
            "before": before,
            "after": {
                "is_enabled": configuration.cost_sync_enabled,
                "credential_configured": bool(configuration.encrypted_cost_admin_key),
                "credential_updated": bool(replacement),
                "credential_cleared": payload.clear_admin_api_key,
                "scope_id": configuration.cost_scope_id,
            },
        },
    ))
    await session.commit()
    await session.refresh(configuration)
    return await provider_configuration_view(session, configuration)


@router.post("/admin/ai/cost-monitoring/sync", status_code=status.HTTP_202_ACCEPTED)
async def queue_ai_provider_cost_sync(
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    configurations = list(await session.scalars(select(AIProviderConfiguration).where(
        AIProviderConfiguration.cost_sync_enabled.is_(True)
    ).with_for_update()))
    providers: list[dict[str, str]] = []
    for configuration in configurations:
        if not configuration.encrypted_cost_admin_key:
            providers.append({"provider": configuration.provider, "status": "missing_credential"})
            continue
        last_request = configuration.cost_sync_requested_at or configuration.cost_sync_started_at
        if last_request and (now - last_request.replace(
            tzinfo=last_request.tzinfo or timezone.utc
        )) < timedelta(minutes=5):
            providers.append({"provider": configuration.provider, "status": "rate_limited"})
            continue
        configuration.cost_sync_status = "queued"
        configuration.cost_sync_requested_at = now
        configuration.cost_sync_error = ""
        providers.append({"provider": configuration.provider, "status": "queued"})
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_cost_report_sync_requested",
        entity_type="ai_platform_configuration",
        entity_id=None,
        data={"providers": providers},
    ))
    await session.commit()
    return {"status": "accepted", "providers": providers}


async def _require_approved_provider_model(
    session: AsyncSession,
    provider: str,
    model_name: str,
) -> None:
    if not model_name:
        return
    entry = await session.scalar(select(AIModelCatalogEntry).where(
        AIModelCatalogEntry.provider == provider,
        AIModelCatalogEntry.model_id == model_name,
        AIModelCatalogEntry.status == "approved",
        AIModelCatalogEntry.is_available.is_(True),
    ))
    if entry is None or not await has_active_exact_pricing(session, provider, model_name):
        raise HTTPException(
            status_code=422,
            detail="Provider defaults must use an approved, available model with exact active USD pricing",
        )


@router.put("/admin/ai/providers/{provider}")
async def put_ai_provider(
    provider: str,
    payload: AIProviderConfigurationPut,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    provider = require_supported_provider(provider)
    await ensure_provider_configurations(session)
    configuration = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == provider
    ).with_for_update())
    if configuration is None:
        raise HTTPException(status_code=404, detail="AI provider not found")
    default_model = payload.default_model_name.strip()
    support_model = payload.support_model_name.strip()
    await _require_approved_provider_model(session, provider, default_model)
    await _require_approved_provider_model(session, provider, support_model)
    replacement = payload.api_key.get_secret_value().strip() if payload.api_key else ""
    if payload.is_active and not (replacement or configuration.encrypted_api_key):
        raise HTTPException(status_code=422, detail="An API key is required to activate this provider")
    before = {
        "is_active": configuration.is_active,
        "is_default": configuration.is_default,
        "default_model_name": configuration.default_model_name,
        "support_model_name": configuration.support_model_name,
        "credential_configured": bool(configuration.encrypted_api_key),
    }
    if replacement:
        configuration.encrypted_api_key = encrypt_provider_credential(replacement)
        configuration.last_test_status = "untested"
        configuration.last_test_error = ""
        configuration.last_tested_at = None
    configuration.is_active = payload.is_active or payload.is_default
    configuration.is_default = payload.is_default
    configuration.default_model_name = default_model
    configuration.support_model_name = support_model
    configuration.updated_by_id = admin.id
    if configuration.is_default:
        for other in await session.scalars(select(AIProviderConfiguration).where(
            AIProviderConfiguration.id != configuration.id,
            AIProviderConfiguration.is_default.is_(True),
        )):
            other.is_default = False
    elif not configuration.is_active:
        configuration.is_default = False
    platform = await platform_config(session)
    if configuration.is_default:
        platform.provider = configuration.provider
        platform.model_name = default_model
        platform.support_model_name = support_model
        platform.updated_by_id = admin.id
    after = {
        "is_active": configuration.is_active,
        "is_default": configuration.is_default,
        "default_model_name": default_model,
        "support_model_name": support_model,
        "credential_configured": bool(configuration.encrypted_api_key),
        "credential_updated": bool(replacement),
    }
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_provider_configuration_updated",
        entity_type="ai_provider_configuration",
        entity_id=configuration.id,
        data={"provider": provider, "before": before, "after": after},
    ))
    await session.commit()
    await session.refresh(configuration)
    return await provider_configuration_view(session, configuration)


@router.post("/admin/ai/providers/{provider}/test")
async def test_ai_provider(
    provider: str,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    provider = require_supported_provider(provider)
    await ensure_provider_configurations(session)
    configuration = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == provider
    ).with_for_update())
    if configuration is None or not configuration.encrypted_api_key:
        raise HTTPException(status_code=409, detail="The provider credential is not configured")
    api_key = decrypt_provider_credential(configuration.encrypted_api_key)
    model_name = configuration.default_model_name.strip()
    if provider == "openai":
        url = f"https://api.openai.com/v1/models/{model_name}" if model_name else "https://api.openai.com/v1/models"
        headers = {"Authorization": f"Bearer {api_key}"}
    else:
        url = f"https://api.anthropic.com/v1/models/{model_name}" if model_name else "https://api.anthropic.com/v1/models"
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    started = perf_counter()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
        result = {
            "status": "healthy",
            "provider": provider,
            "model_name": model_name,
            "latency_ms": round((perf_counter() - started) * 1000, 2),
        }
        configuration.last_test_status = "healthy"
        configuration.last_test_error = ""
    except (httpx.HTTPError, ValueError):
        result = {
            "status": "failed",
            "provider": provider,
            "model_name": model_name,
            "latency_ms": round((perf_counter() - started) * 1000, 2),
        }
        configuration.last_test_status = "failed"
        configuration.last_test_error = "Provider connection test failed"
    configuration.last_tested_at = datetime.now(timezone.utc)
    configuration.updated_by_id = admin.id
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_connection_tested",
        entity_type="ai_provider_configuration",
        entity_id=configuration.id,
        data=result,
    ))
    await session.commit()
    if result["status"] == "failed":
        raise HTTPException(status_code=502, detail={"message": "Provider connection test failed", **result})
    return result


@router.post("/admin/ai/providers/{provider}/refresh-models")
async def refresh_ai_provider_models(
    provider: str,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    provider = require_supported_provider(provider)
    await ensure_provider_configurations(session)
    configuration = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == provider
    ))
    if configuration is None or not configuration.encrypted_api_key:
        raise HTTPException(status_code=409, detail="The provider credential is not configured")
    try:
        result = await refresh_model_catalog(
            session, configuration, actor_id=admin.id
        )
    except ModelCatalogError as error:
        session.add(PlatformAuditEvent(
            actor_id=admin.id,
            event_type="platform.ai_model_refresh_failed",
            entity_type="ai_provider_configuration",
            entity_id=configuration.id,
            data={"provider": provider, "error": str(error)[:300]},
        ))
        await session.commit()
        raise HTTPException(status_code=502, detail=str(error)) from error
    public_result = {
        "provider": provider,
        "discovered": result["discovered_count"],
        "updated": result["updated_count"],
        "unavailable": result["unavailable_count"],
    }
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_model_catalog_refreshed",
        entity_type="ai_provider_configuration",
        entity_id=configuration.id,
        data={**public_result, "total_vendor_models": result["total_vendor_models"]},
    ))
    await session.commit()
    return public_result


async def _admin_model_view(session: AsyncSession, entry: AIModelCatalogEntry) -> dict[str, Any]:
    descriptor = await model_descriptor(session, entry)
    status_reasons = {"admin_approval_required", "disabled_by_admin"}
    descriptor["blocking_reasons"] = [
        reason for reason in descriptor["blocking_reasons"] if reason not in status_reasons
    ]
    descriptor["has_active_pricing"] = await has_active_exact_pricing(
        session, entry.provider, entry.model_id
    )
    descriptor.update({
        "id": str(entry.id),
        "approved_by_id": str(entry.approved_by_id) if entry.approved_by_id else None,
    })
    return descriptor


@router.get("/admin/ai/models")
async def list_admin_ai_models(
    provider: str = "",
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict[str, Any]]:
    statement = select(AIModelCatalogEntry)
    if provider:
        statement = statement.where(
            AIModelCatalogEntry.provider == require_supported_provider(provider)
        )
    rows = list(await session.scalars(statement.order_by(
        AIModelCatalogEntry.provider,
        AIModelCatalogEntry.display_name,
        AIModelCatalogEntry.model_id,
    )))
    return [await _admin_model_view(session, row) for row in rows]


@router.patch("/admin/ai/models/{model_id}")
async def patch_admin_ai_model(
    model_id: UUID,
    payload: AIModelCatalogPatch,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    entry = await session.scalar(select(AIModelCatalogEntry).where(
        AIModelCatalogEntry.id == model_id
    ).with_for_update())
    if entry is None:
        raise HTTPException(status_code=404, detail="AI model not found")
    previous_status = entry.status
    if payload.status == "approved":
        try:
            await approve_catalog_model(session, entry, actor_id=admin.id)
        except ModelCatalogError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    else:
        entry.status = "disabled"
        entry.updated_by_id = admin.id
        for configuration in await session.scalars(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == entry.provider,
            or_(
                AIProviderConfiguration.default_model_name == entry.model_id,
                AIProviderConfiguration.support_model_name == entry.model_id,
            ),
        )):
            if configuration.default_model_name == entry.model_id:
                configuration.default_model_name = ""
            if configuration.support_model_name == entry.model_id:
                configuration.support_model_name = ""
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_model_status_updated",
        entity_type="ai_model_catalog_entry",
        entity_id=entry.id,
        data={
            "provider": entry.provider,
            "model_id": entry.model_id,
            "before": previous_status,
            "after": entry.status,
        },
    ))
    await session.commit()
    await session.refresh(entry)
    return await _admin_model_view(session, entry)


def orchestration_override_view(row: AIOrchestrationOverride | None, role_key: str) -> dict[str, Any]:
    provider = row.provider if row else ""
    model_name = row.model_name if row else ""
    return {
        "role_key": role_key,
        "is_enabled": bool(row and row.is_enabled),
        "selection_id": selection_id(provider, model_name) if provider and model_name else "",
        "provider": provider,
        "model_name": model_name,
        "reasoning_effort": row.reasoning_effort if row else None,
        "updated_at": row.updated_at.isoformat() if row else None,
    }


@router.get("/admin/ai/orchestration-overrides")
async def list_ai_orchestration_overrides(
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict[str, Any]]:
    rows = {
        row.role_key: row
        for row in await session.scalars(select(AIOrchestrationOverride))
    }
    return [orchestration_override_view(rows.get(role), role) for role in ORCHESTRATION_ROLES]


@router.put("/admin/ai/orchestration-overrides/{role_key}")
async def put_ai_orchestration_override(
    role_key: str,
    payload: AIOrchestrationOverridePut,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    if role_key not in ORCHESTRATION_ROLES:
        raise HTTPException(status_code=404, detail="AI orchestration role not found")
    row = await session.scalar(select(AIOrchestrationOverride).where(
        AIOrchestrationOverride.role_key == role_key
    ).with_for_update())
    if row is None:
        row = AIOrchestrationOverride(role_key=role_key)
        session.add(row)
        await session.flush()
    before = orchestration_override_view(row, role_key)

    provider = ""
    model_name = ""
    effort: str | None = None
    if payload.is_enabled:
        try:
            provider, model_name = split_selection_id(payload.selection_id)
        except ModelCatalogError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        provider_configuration = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == provider,
            AIProviderConfiguration.is_active.is_(True),
        ))
        model = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == provider,
            AIModelCatalogEntry.model_id == model_name,
            AIModelCatalogEntry.status == "approved",
            AIModelCatalogEntry.is_available.is_(True),
        ))
        if provider_configuration is None or model is None or not await has_active_exact_pricing(
            session, provider, model_name
        ):
            raise HTTPException(
                status_code=422,
                detail="An orchestration override requires an active provider and an approved, available, exactly priced model",
            )
        supported = list(model.supported_reasoning_efforts or [])
        requested = payload.reasoning_effort.strip() if payload.reasoning_effort else None
        if supported:
            effort = requested or model.default_reasoning_effort or supported[0]
            if effort not in supported:
                raise HTTPException(
                    status_code=422,
                    detail="Depth is not supported by the selected orchestration model",
                )
        elif requested:
            raise HTTPException(
                status_code=422,
                detail="The selected orchestration model has fixed reasoning and does not accept Depth",
            )

    row.is_enabled = payload.is_enabled
    row.provider = provider
    row.model_name = model_name
    row.reasoning_effort = effort
    row.updated_by_id = admin.id
    after = orchestration_override_view(row, role_key)
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.ai_orchestration_override_updated",
        entity_type="ai_orchestration_override",
        entity_id=row.id,
        data={"role_key": role_key, "before": before, "after": after},
    ))
    await session.commit()
    await session.refresh(row)
    return orchestration_override_view(row, role_key)


@router.get("/projects/{project_id}/ai/configuration")
async def get_project_ai_configuration(project_id: UUID, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    await require_project_role(session, project_id, user)
    platform = await platform_config(session)
    config = await project_config(session, project_id)
    await session.commit()
    return {
        **project_config_view(config, platform, await organization_policy_for_project(session, project_id)),
        "billing": await project_ai_billing_context(session, project_id, user),
    }


@router.patch("/projects/{project_id}/ai/configuration")
async def patch_project_ai_configuration(project_id: UUID, payload: ProjectAIConfigurationPatch, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    await require_project_role(session, project_id, user, "administrator")
    platform = await platform_config(session)
    config = await project_config(session, project_id)
    changes = payload.model_dump(exclude_none=True)
    if "allowed_modes" in changes:
        changes["allowed_modes"] = list(dict.fromkeys(changes["allowed_modes"]))
        if changes.get("default_mode", config.default_mode) not in changes["allowed_modes"]:
            raise HTTPException(status_code=422, detail="Default mode must be allowed")
    if "default_mode" in changes and changes["default_mode"] not in changes.get("allowed_modes", config.allowed_modes):
        raise HTTPException(status_code=422, detail="Default mode must be allowed")
    if "allowed_model_names" in changes:
        changes["allowed_model_names"] = list(dict.fromkeys(
            model.strip() for model in changes["allowed_model_names"] if model.strip()
        ))
        if "allowed_model_ids" not in changes:
            changes["allowed_model_ids"] = [
                selection_id("openai", model) for model in changes["allowed_model_names"]
            ]
    if "allowed_model_ids" in changes:
        changes["allowed_model_ids"] = list(dict.fromkeys(
            model_id.strip() for model_id in changes["allowed_model_ids"] if model_id.strip()
        ))
        organization_policy = await organization_policy_for_project(session, project_id)
        eligible_catalogue = await project_model_catalogue(
            session,
            platform,
            project_id=project_id,
            organization_policy=organization_policy,
        )
        eligible_ids = {
            str(model["selection_id"])
            for model in eligible_catalogue["available_models"]
        }
        if any(qualified_id not in eligible_ids for qualified_id in changes["allowed_model_ids"]):
            raise HTTPException(
                status_code=422,
                detail="One or more allowed models are outside the organisation or platform AI policy",
            )
    if changes.get("write_policy", config.write_policy) == "read_only" and changes.get("default_mode", config.default_mode) in {"agent", "goal"}:
        raise HTTPException(status_code=422, detail="Agent and Goal cannot be the default mode for a read-only project")
    for key, value in changes.items():
        setattr(config, key, value.strip() if isinstance(value, str) else value)
    config.updated_by_id = user.id
    await session.commit()
    await session.refresh(config)
    return {
        **project_config_view(config, platform, await organization_policy_for_project(session, project_id)),
        "billing": await project_ai_billing_context(session, project_id, user),
    }


@router.get("/projects/{project_id}/ai/custom-skills")
async def list_custom_skills(project_id: UUID, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    await require_project_role(session, project_id, user)
    return [skill_view(skill) for skill in await accessible_skills(session, project_id, user, active_only=False)]


@router.post("/projects/{project_id}/ai/custom-skills", status_code=201)
async def create_custom_skill(project_id: UUID, payload: AISkillCreate, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    await require_project_role(session, project_id, user, "administrator" if payload.scope == "project" else "editor")
    skill = AISkill(
        project_id=project_id, owner_id=user.id, scope=payload.scope, name=payload.name.strip(),
        description=payload.description.strip(), instructions=payload.instructions.strip(),
    )
    session.add(skill)
    await session.commit()
    await session.refresh(skill)
    return skill_view(skill)


async def manageable_skill(session: AsyncSession, project_id: UUID, skill_id: UUID, user: User) -> AISkill:
    skill = await session.scalar(select(AISkill).where(AISkill.id == skill_id, AISkill.project_id == project_id))
    if not skill:
        raise HTTPException(status_code=404, detail="AI skill not found")
    role = await require_project_role(session, project_id, user, "editor")
    if skill.scope == "project" and role not in {"administrator", "owner"}:
        raise HTTPException(status_code=403, detail="Project administrators manage shared AI skills")
    if skill.scope == "user" and skill.owner_id != user.id:
        raise HTTPException(status_code=404, detail="AI skill not found")
    return skill


@router.patch("/projects/{project_id}/ai/custom-skills/{skill_id}")
async def patch_custom_skill(project_id: UUID, skill_id: UUID, payload: AISkillPatch, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    skill = await manageable_skill(session, project_id, skill_id, user)
    for key, value in payload.model_dump(exclude_none=True).items():
        setattr(skill, key, value.strip() if isinstance(value, str) else value)
    await session.commit()
    await session.refresh(skill)
    return skill_view(skill)


@router.delete("/projects/{project_id}/ai/custom-skills/{skill_id}", status_code=204)
async def archive_custom_skill(project_id: UUID, skill_id: UUID, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    skill = await manageable_skill(session, project_id, skill_id, user)
    skill.is_active = False
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
