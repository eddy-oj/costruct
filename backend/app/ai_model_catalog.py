from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai_provider_credentials import decrypt_provider_credential
from .models import AIModelCatalogEntry, AIModelPricing, AIProviderConfiguration

SUPPORTED_PROVIDERS = ("openai", "anthropic")
EFFORT_ORDER = ("none", "low", "medium", "high", "xhigh", "max", "ultra")
OPENAI_REASONING_REGISTRY_VERSION = "openai-docs-2026-08-23"
OPENAI_REASONING_REGISTRY: dict[str, tuple[list[str], str | None]] = {
    "gpt-5.6-luna": (["none", "low", "medium", "high", "xhigh", "max"], "medium"),
    "gpt-5.6-terra": (["none", "low", "medium", "high", "xhigh", "max"], "medium"),
    "gpt-5.6-sol": (["none", "low", "medium", "high", "xhigh", "max"], "medium"),
}
REQUIRED_PRICING_COMPONENTS = frozenset({"input_uncached", "output"})
OPTIONAL_PRICING_COMPONENTS = frozenset({
    "cache_read_input",
    "cache_creation_input",
    "cache_creation_input_5m",
    "cache_creation_input_1h",
})
ALLOWED_PRICING_COMPONENTS = REQUIRED_PRICING_COMPONENTS | OPTIONAL_PRICING_COMPONENTS


class ModelCatalogError(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_pricing_rates(rates: Any) -> dict[str, str]:
    """Validate the token-rate contract used by admission and billing."""
    if not isinstance(rates, dict) or not rates:
        raise ModelCatalogError("AI model rates must be a non-empty object.")
    normalized: dict[str, str] = {}
    for raw_component, raw_rate in rates.items():
        component = str(raw_component).strip()
        if not component or component not in ALLOWED_PRICING_COMPONENTS:
            raise ModelCatalogError(
                "AI model rates contain an unsupported component."
            )
        if component in normalized:
            raise ModelCatalogError("AI model rates contain a duplicate component.")
        try:
            rate = Decimal(str(raw_rate))
        except (InvalidOperation, TypeError, ValueError) as error:
            raise ModelCatalogError("AI model rates must be numeric.") from error
        if not rate.is_finite() or rate < 0:
            raise ModelCatalogError(
                "AI model rates must contain finite, non-negative values."
            )
        normalized[component] = str(rate)
    missing = REQUIRED_PRICING_COMPONENTS - normalized.keys()
    if missing:
        raise ModelCatalogError(
            "AI model rates require input_uncached and output components."
        )
    return normalized


def valid_pricing_rates(rates: Any) -> bool:
    try:
        normalize_pricing_rates(rates)
    except ModelCatalogError:
        return False
    return True


def provider_display_name(provider: str) -> str:
    return {"openai": "OpenAI", "anthropic": "Anthropic"}.get(provider, provider.title())


def selection_id(provider: str, model_id: str) -> str:
    return f"{provider}:{model_id}"


def split_selection_id(value: str) -> tuple[str, str]:
    provider, separator, model_id = value.strip().partition(":")
    if separator != ":" or provider not in SUPPORTED_PROVIDERS or not model_id:
        raise ModelCatalogError("Model selection must use a provider-qualified model ID.")
    return provider, model_id


def _supported_language_model(provider: str, model_id: str) -> bool:
    lowered = model_id.casefold()
    excluded = {
        "audio", "image", "realtime", "search", "transcribe", "tts", "whisper",
        "dall-e", "embedding", "moderation",
    }
    if any(term in lowered for term in excluded):
        return False
    if provider == "anthropic":
        return lowered.startswith("claude-")
    if provider == "openai":
        return lowered.startswith(("gpt-", "o1", "o3", "o4"))
    return False


def _truthy_capability(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, dict):
        if "supported" in value:
            return bool(value["supported"])
        if "available" in value:
            return bool(value["available"])
        return True
    return value is not None


def _anthropic_efforts(raw: dict[str, Any]) -> tuple[list[str], str | None, str]:
    capabilities = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    effort = capabilities.get("effort")
    values: list[str] = []
    default: str | None = None
    if isinstance(effort, list):
        values = [str(value) for value in effort if str(value) in EFFORT_ORDER]
    elif isinstance(effort, dict):
        if effort.get("supported") is False:
            return [], None, "anthropic_models_api"
        candidate_values = effort.get("values") or effort.get("levels")
        if isinstance(candidate_values, list):
            values.extend(str(value) for value in candidate_values if str(value) in EFFORT_ORDER)
        for value in EFFORT_ORDER:
            if value in effort and _truthy_capability(effort[value]):
                values.append(value)
        raw_default = effort.get("default") or effort.get("default_effort")
        if str(raw_default) in EFFORT_ORDER:
            default = str(raw_default)
    values = [value for value in EFFORT_ORDER if value in set(values)]
    if default not in values:
        default = "high" if "high" in values else "medium" if "medium" in values else values[0] if values else None
    return values, default, "anthropic_models_api" if values else "anthropic_models_api_unavailable"


def _openai_efforts(model_id: str) -> tuple[list[str], str | None, str]:
    entry = OPENAI_REASONING_REGISTRY.get(model_id)
    if entry is None:
        for registered_id, registered in OPENAI_REASONING_REGISTRY.items():
            if model_id.startswith(f"{registered_id}-"):
                entry = registered
                break
    if entry is None:
        return [], None, "openai_models_api_no_reasoning_metadata"
    return list(entry[0]), entry[1], OPENAI_REASONING_REGISTRY_VERSION


def normalize_vendor_model(provider: str, raw: dict[str, Any]) -> dict[str, Any] | None:
    model_id = str(raw.get("id") or "").strip()
    if provider not in SUPPORTED_PROVIDERS or not model_id or not _supported_language_model(provider, model_id):
        return None
    display_name = str(raw.get("display_name") or raw.get("name") or model_id).strip()
    if provider == "anthropic":
        efforts, default_effort, capability_source = _anthropic_efforts(raw)
    else:
        efforts, default_effort, capability_source = _openai_efforts(model_id)
    return {
        "provider": provider,
        "model_id": model_id,
        "display_name": display_name,
        "description": str(raw.get("description") or f"Discovered from the {provider_display_name(provider)} model API."),
        "raw_metadata": raw,
        "supported_reasoning_efforts": efforts,
        "default_reasoning_effort": default_effort,
        "capability_source": capability_source,
    }


def _provider_headers(provider: str, api_key: str) -> dict[str, str]:
    if provider == "openai":
        return {"Authorization": f"Bearer {api_key}"}
    if provider == "anthropic":
        return {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    raise ModelCatalogError("Model refresh is available only for OpenAI and Anthropic.")


def _provider_models_url(provider: str) -> str:
    if provider == "openai":
        return "https://api.openai.com/v1/models"
    if provider == "anthropic":
        return "https://api.anthropic.com/v1/models"
    raise ModelCatalogError("Model refresh is available only for OpenAI and Anthropic.")


async def fetch_vendor_models(
    provider: str,
    api_key: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    if not api_key:
        raise ModelCatalogError("The provider credential is not configured.")
    owns_client = client is None
    requester = client or httpx.AsyncClient(timeout=30)
    try:
        after_id = ""
        normalized: dict[str, dict[str, Any]] = {}
        while True:
            params = {"limit": 100}
            if provider == "anthropic" and after_id:
                params["after_id"] = after_id
            try:
                response = await requester.get(
                    _provider_models_url(provider),
                    headers=_provider_headers(provider, api_key),
                    params=params if provider == "anthropic" else None,
                )
                response.raise_for_status()
                payload = response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise ModelCatalogError(
                    f"{provider_display_name(provider)} model refresh failed."
                ) from error
            raw_models = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(raw_models, list):
                raise ModelCatalogError(
                    f"{provider_display_name(provider)} returned an invalid model list."
                )
            for raw in raw_models:
                if not isinstance(raw, dict):
                    continue
                model = normalize_vendor_model(provider, raw)
                if model:
                    normalized[model["model_id"]] = model
            if provider != "anthropic" or not bool(payload.get("has_more")):
                break
            next_after = str(payload.get("last_id") or "").strip()
            if not next_after or next_after == after_id:
                raise ModelCatalogError("Anthropic returned an invalid pagination cursor.")
            after_id = next_after
        return sorted(normalized.values(), key=lambda item: item["model_id"])
    finally:
        if owns_client:
            await requester.aclose()


async def has_active_exact_pricing(
    session: AsyncSession,
    provider: str,
    model_id: str,
    *,
    at: datetime | None = None,
) -> bool:
    moment = at or utc_now()
    rows = await session.scalars(select(AIModelPricing).where(
        AIModelPricing.provider == provider,
        AIModelPricing.model_id == model_id,
        AIModelPricing.service_tier == "standard",
        AIModelPricing.currency == "USD",
        AIModelPricing.is_active.is_(True),
        AIModelPricing.effective_from <= moment,
        or_(AIModelPricing.effective_to.is_(None), AIModelPricing.effective_to > moment),
    ).order_by(AIModelPricing.effective_from.desc()))
    return any(valid_pricing_rates(row.rates) for row in rows)


async def model_blocking_reasons(
    session: AsyncSession,
    entry: AIModelCatalogEntry,
) -> list[str]:
    reasons: list[str] = []
    if not entry.is_available:
        reasons.append("not_returned_by_latest_refresh")
    if not await has_active_exact_pricing(session, entry.provider, entry.model_id):
        reasons.append("active_exact_usd_pricing_required")
    if entry.status != "approved":
        reasons.append("admin_approval_required" if entry.status == "discovered" else "disabled_by_admin")
    return reasons


async def model_descriptor(
    session: AsyncSession,
    entry: AIModelCatalogEntry,
    *,
    default_selection: str = "",
) -> dict[str, Any]:
    reasons = await model_blocking_reasons(session, entry)
    model_selection = selection_id(entry.provider, entry.model_id)
    return {
        "selection_id": model_selection,
        "source": "platform",
        "provider": entry.provider,
        "provider_name": provider_display_name(entry.provider),
        "model_name": entry.model_id,
        "name": entry.display_name or entry.model_id,
        "short_name": entry.display_name or entry.model_id,
        "description": entry.description,
        "is_default": model_selection == default_selection,
        "status": entry.status,
        "is_available": entry.is_available,
        "supported_reasoning_efforts": list(entry.supported_reasoning_efforts or []),
        "default_reasoning_effort": entry.default_reasoning_effort,
        "capability_source": entry.capability_source or None,
        "blocking_reasons": reasons,
        "selectable": not reasons,
        "last_seen_at": entry.last_seen_at.isoformat() if entry.last_seen_at else None,
        "approved_at": entry.approved_at.isoformat() if entry.approved_at else None,
    }


async def refresh_model_catalog(
    session: AsyncSession,
    configuration: AIProviderConfiguration,
    *,
    actor_id: UUID | None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    if not configuration.is_active:
        raise ModelCatalogError("The provider must be active before its models can be refreshed.")
    api_key = decrypt_provider_credential(configuration.encrypted_api_key)
    discovered = await fetch_vendor_models(configuration.provider, api_key, client=client)
    observed_at = utc_now()
    observed_ids = {item["model_id"] for item in discovered}
    existing = {
        row.model_id: row
        for row in await session.scalars(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == configuration.provider
        ))
    }
    created_count = 0
    updated_count = 0
    for item in discovered:
        entry = existing.get(item["model_id"])
        if entry is None:
            entry = AIModelCatalogEntry(
                provider=configuration.provider,
                model_id=item["model_id"],
                status="discovered",
                source="vendor_api",
            )
            session.add(entry)
            created_count += 1
        else:
            updated_count += 1
        entry.display_name = item["display_name"]
        entry.description = item["description"]
        entry.raw_metadata = item["raw_metadata"]
        entry.last_seen_at = observed_at
        entry.is_available = True
        entry.supported_reasoning_efforts = item["supported_reasoning_efforts"]
        entry.default_reasoning_effort = item["default_reasoning_effort"]
        entry.capability_source = item["capability_source"]
        entry.updated_by_id = actor_id
        if (
            entry.status == "discovered"
            and entry.source == "migration_preapproval_candidate"
            and actor_id is not None
            and await has_active_exact_pricing(
                session, configuration.provider, item["model_id"], at=observed_at
            )
        ):
            entry.status = "approved"
            entry.source = "migration_preapproved"
            entry.approved_at = observed_at
            entry.approved_by_id = actor_id
    unavailable_count = 0
    for model_id, entry in existing.items():
        if model_id in observed_ids:
            continue
        entry.is_available = False
        entry.updated_by_id = actor_id
        unavailable_count += 1
    await session.flush()
    return {
        "provider": configuration.provider,
        "total_vendor_models": len(discovered),
        "discovered_count": created_count,
        "updated_count": updated_count,
        "unavailable_count": unavailable_count,
        "refreshed_at": observed_at.isoformat(),
    }


async def approve_catalog_model(
    session: AsyncSession,
    entry: AIModelCatalogEntry,
    *,
    actor_id: UUID,
) -> None:
    reasons = await model_blocking_reasons(session, entry)
    blockers = [
        reason for reason in reasons
        if reason not in {"admin_approval_required", "disabled_by_admin"}
    ]
    if blockers:
        raise ModelCatalogError(
            "Model approval is blocked: " + ", ".join(blockers)
        )
    entry.status = "approved"
    entry.approved_at = utc_now()
    entry.approved_by_id = actor_id
    entry.updated_by_id = actor_id
    await session.flush()


async def approved_selectable_models(
    session: AsyncSession,
    *,
    allowed_selection_ids: list[str] | None = None,
) -> list[AIModelCatalogEntry]:
    rows = list(await session.scalars(select(AIModelCatalogEntry).where(
        AIModelCatalogEntry.status == "approved",
        AIModelCatalogEntry.is_available.is_(True),
    ).order_by(AIModelCatalogEntry.provider, AIModelCatalogEntry.display_name, AIModelCatalogEntry.model_id)))
    allowed = set(allowed_selection_ids or [])
    result: list[AIModelCatalogEntry] = []
    for row in rows:
        if allowed and selection_id(row.provider, row.model_id) not in allowed:
            continue
        if await has_active_exact_pricing(session, row.provider, row.model_id):
            result.append(row)
    return result


def validate_reasoning_effort(entry: AIModelCatalogEntry, effort: str | None) -> str | None:
    if effort is None or not effort.strip():
        return entry.default_reasoning_effort
    selected = effort.strip()
    if selected not in set(entry.supported_reasoning_efforts or []):
        raise ModelCatalogError(
            f"Reasoning effort '{selected}' is not supported by {entry.provider}/{entry.model_id}."
        )
    return selected
