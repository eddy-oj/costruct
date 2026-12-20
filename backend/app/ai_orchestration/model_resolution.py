"""Runtime provider/model policy for orchestration roles.

This module deliberately resolves metadata only. Provider credentials stay behind
the provider factory boundary and are never included in the returned value.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeAlias, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_model_catalog import has_active_exact_pricing, validate_reasoning_effort
from ..ai_provider_credentials import provider_credential_binding
from ..models import (
    AIModelCatalogEntry,
    AIOrchestrationOverride,
    AIProviderConfiguration,
)


OrchestrationRoleKey: TypeAlias = Literal[
    "intent_router",
    "advisor",
    "bpmn",
    "org_chart",
    "dbml",
    "timeline",
    "docs",
    "generic_canvas",
]
ResolutionSource: TypeAlias = Literal["run", "override"]

ORCHESTRATION_ROLE_KEYS: tuple[OrchestrationRoleKey, ...] = (
    "intent_router",
    "advisor",
    "bpmn",
    "org_chart",
    "dbml",
    "timeline",
    "docs",
    "generic_canvas",
)


class OrchestrationModelResolutionError(RuntimeError):
    """The selected role cannot be executed under the current admin policy."""


@dataclass(frozen=True, slots=True)
class ResolvedOrchestrationModel:
    """Non-secret model selection safe to persist in step provenance."""

    role_key: OrchestrationRoleKey
    provider: str
    model_name: str
    reasoning_effort: str | None
    source: ResolutionSource
    override_id: str | None = None
    credential_binding: str = ""

    def to_dict(self) -> dict[str, str | None]:
        return {
            "role_key": self.role_key,
            "provider": self.provider,
            "model_name": self.model_name,
            "reasoning_effort": self.reasoning_effort,
            "source": self.source,
            "override_id": self.override_id,
            "credential_binding": self.credential_binding,
        }


PricingCheck: TypeAlias = Callable[
    [AsyncSession, str, str],
    Awaitable[bool],
]
_LOAD_OVERRIDE = object()


def _optional_depth(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise OrchestrationModelResolutionError(
            "The selected orchestration reasoning Depth is invalid"
        )
    normalized = value.strip()
    return normalized or None


def _required_selection(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OrchestrationModelResolutionError(
            f"The selected orchestration {label} is not configured"
        )
    return value.strip()


async def resolve_orchestration_model(
    session: AsyncSession,
    *,
    role_key: str,
    run_provider: str,
    run_model_name: str,
    run_reasoning_effort: str | None,
    override: AIOrchestrationOverride | None | object = _LOAD_OVERRIDE,
    pricing_check: PricingCheck = has_active_exact_pricing,
) -> ResolvedOrchestrationModel:
    """Resolve and revalidate one role's provider/model/Depth selection.

    A missing or disabled override falls back to the values persisted on the
    leased run. An enabled override is authoritative: invalid override state
    fails closed instead of silently spending against the run-level model.

    Passing ``override`` is useful when callers loaded all role overrides in one
    query. If omitted, this function loads the role's optional override itself.
    """

    if role_key not in ORCHESTRATION_ROLE_KEYS:
        raise OrchestrationModelResolutionError(
            "The selected orchestration role is not supported"
        )
    typed_role = cast(OrchestrationRoleKey, role_key)

    selected_override: AIOrchestrationOverride | None
    if override is _LOAD_OVERRIDE:
        selected_override = await session.scalar(
            select(AIOrchestrationOverride).where(
                AIOrchestrationOverride.role_key == typed_role
            )
        )
    else:
        selected_override = cast(AIOrchestrationOverride | None, override)

    use_override = (
        selected_override is not None
        and getattr(selected_override, "is_enabled", False) is True
    )
    if use_override:
        selected_role = getattr(selected_override, "role_key", None)
        if selected_role != typed_role:
            raise OrchestrationModelResolutionError(
                "The selected orchestration override does not match the requested role"
            )
        provider = _required_selection(
            getattr(selected_override, "provider", None), label="provider"
        )
        model_name = _required_selection(
            getattr(selected_override, "model_name", None), label="model"
        )
        requested_depth = _optional_depth(
            getattr(selected_override, "reasoning_effort", None)
        )
        source: ResolutionSource = "override"
        raw_override_id = getattr(selected_override, "id", None)
        override_id = str(raw_override_id) if raw_override_id is not None else None
    else:
        provider = _required_selection(run_provider, label="provider")
        model_name = _required_selection(run_model_name, label="model")
        requested_depth = _optional_depth(run_reasoning_effort)
        source = "run"
        override_id = None

    provider_configuration = await session.scalar(
        select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == provider,
            AIProviderConfiguration.is_active.is_(True),
        )
    )
    if provider_configuration is None:
        raise OrchestrationModelResolutionError(
            "The selected orchestration provider is not active"
        )

    catalog_entry = await session.scalar(
        select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == provider,
            AIModelCatalogEntry.model_id == model_name,
            AIModelCatalogEntry.status == "approved",
            AIModelCatalogEntry.is_available.is_(True),
        )
    )
    if catalog_entry is None:
        raise OrchestrationModelResolutionError(
            "The selected orchestration model is not approved and available"
        )
    if not await pricing_check(session, provider, model_name):
        raise OrchestrationModelResolutionError(
            "The selected orchestration model has no active exact USD pricing"
        )

    try:
        reasoning_effort = validate_reasoning_effort(
            catalog_entry, requested_depth
        )
    except Exception as error:
        raise OrchestrationModelResolutionError(str(error)) from error

    # validate_reasoning_effort intentionally treats a missing selection as the
    # catalog default. Recheck that default as well so corrupt/stale capability
    # metadata cannot select a Depth the model does not advertise.
    supported_depths = {
        value.strip()
        for value in (catalog_entry.supported_reasoning_efforts or [])
        if isinstance(value, str) and value.strip()
    }
    if reasoning_effort is not None and reasoning_effort not in supported_depths:
        raise OrchestrationModelResolutionError(
            "The selected orchestration reasoning Depth is not supported by the model"
        )

    return ResolvedOrchestrationModel(
        role_key=typed_role,
        provider=provider,
        model_name=model_name,
        reasoning_effort=reasoning_effort,
        source=source,
        override_id=override_id,
        credential_binding=provider_credential_binding(
            credential_source="platform",
            provider=provider,
            encrypted_credential=provider_configuration.encrypted_api_key,
        ),
    )
