from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select

from .ai_model_catalog import has_active_exact_pricing, validate_reasoning_effort
from .ai_provider_credentials import AIProviderCredentialError, decrypt_provider_credential, provider_credential_binding
from .config import settings
from .database import SessionLocal
from .models import AIModelCatalogEntry, AIProviderConfiguration
from .organization_ai import OrganizationAIError, resolve_organization_ai_model


class ProviderResolutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResolvedProviderModel:
    provider: str
    model_name: str
    reasoning_effort: str | None
    api_key: str
    credential_source: str = "platform"
    connection_id: UUID | None = None
    endpoint_url: str = ""
    allowed_hosts: tuple[str, ...] = ()
    allowed_cidrs: tuple[str, ...] = ()
    credential_binding: str = ""


async def resolve_database_provider_model(
    session,
    *,
    requested_provider: str = "",
    requested_model: str = "",
    requested_reasoning_effort: str | None = None,
    requested_selection_id: str = "",
    project_id: UUID | None = None,
    model_purpose: Literal["default", "support"] = "default",
) -> ResolvedProviderModel:
    if requested_selection_id.startswith("org:"):
        if project_id is None:
            raise ProviderResolutionError("The organisation AI selection has no project boundary")
        try:
            resolved = await resolve_organization_ai_model(
                session,
                project_id=project_id,
                selection_id=requested_selection_id,
                reasoning_effort=requested_reasoning_effort,
            )
        except OrganizationAIError as error:
            raise ProviderResolutionError(str(error)) from error
        return ResolvedProviderModel(
            provider=resolved.provider,
            model_name=resolved.model_name,
            reasoning_effort=resolved.reasoning_effort,
            api_key=resolved.api_key,
            credential_source="organization",
            connection_id=resolved.connection_id,
            endpoint_url=resolved.endpoint_url,
            allowed_hosts=resolved.allowed_hosts,
            allowed_cidrs=resolved.allowed_cidrs,
            credential_binding=resolved.credential_binding,
        )
    configuration = None
    if requested_provider:
        configuration = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == requested_provider,
            AIProviderConfiguration.is_active.is_(True),
        ))
    else:
        configuration = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.is_active.is_(True),
            AIProviderConfiguration.is_default.is_(True),
        ))
        if configuration is None:
            configuration = await session.scalar(select(AIProviderConfiguration).where(
                AIProviderConfiguration.is_active.is_(True)
            ).order_by(AIProviderConfiguration.provider).limit(1))
    if configuration is None:
        raise ProviderResolutionError("No active AI provider configuration is available")
    provider = configuration.provider
    configured_model = (
        configuration.support_model_name
        if model_purpose == "support"
        else configuration.default_model_name
    )
    model_name = requested_model or configured_model.strip()
    if not model_name:
        raise ProviderResolutionError(
            f"The selected AI provider has no {model_purpose} model"
        )
    entry = await session.scalar(select(AIModelCatalogEntry).where(
        AIModelCatalogEntry.provider == provider,
        AIModelCatalogEntry.model_id == model_name,
        AIModelCatalogEntry.status == "approved",
        AIModelCatalogEntry.is_available.is_(True),
    ))
    if entry is None:
        raise ProviderResolutionError("The selected provider model is not approved and available")
    if not await has_active_exact_pricing(session, provider, model_name):
        raise ProviderResolutionError("The selected provider model has no active exact USD pricing")
    effort = requested_reasoning_effort
    if effort is None and model_purpose == "support" and "low" in set(
        entry.supported_reasoning_efforts or []
    ):
        effort = "low"
    try:
        reasoning_effort = validate_reasoning_effort(entry, effort)
    except Exception as error:
        raise ProviderResolutionError(str(error)) from error
    try:
        api_key = decrypt_provider_credential(configuration.encrypted_api_key)
    except AIProviderCredentialError as error:
        raise ProviderResolutionError(
            "The selected AI provider credential is unavailable"
        ) from error
    if not api_key:
        raise ProviderResolutionError("The selected AI provider credential is not configured")
    return ResolvedProviderModel(
        provider=provider,
        model_name=model_name,
        reasoning_effort=reasoning_effort,
        api_key=api_key,
        credential_binding=provider_credential_binding(
            credential_source="platform",
            provider=provider,
            encrypted_credential=configuration.encrypted_api_key,
        ),
    )


class DatabaseAgentProviderResolver:
    """Resolve an approved provider/model per leased run without returning secrets via the API."""

    name = "multi"
    model_name = "provider-catalog"

    async def provider_for(self, lease: dict[str, Any]):
        run = lease.get("run") if isinstance(lease.get("run"), dict) else {}
        requested_provider = str(run.get("provider") or "").strip()
        requested_model = str(run.get("model_name") or "").strip()
        requested_selection_id = str(run.get("model_selection_id") or "").strip()
        raw_project_id = run.get("project_id")
        try:
            project_id = UUID(str(raw_project_id)) if raw_project_id else None
        except ValueError as error:
            raise ProviderResolutionError("The leased run has an invalid project boundary") from error
        async with SessionLocal() as session:
            resolved = await resolve_database_provider_model(
                session,
                requested_provider=requested_provider,
                requested_model=requested_model,
                requested_reasoning_effort=run.get("reasoning_effort"),
                requested_selection_id=requested_selection_id,
                project_id=project_id,
            )

        # Import lazily so app.agent_worker can construct this resolver without a
        # module cycle while retaining backwards-compatible class exports.
        from .agent_worker import AnthropicMessagesProvider, OpenAIResponsesProvider

        if resolved.provider == "openai":
            return OpenAIResponsesProvider(
                resolved.api_key,
                resolved.model_name,
                timeout_seconds=settings.openai_request_timeout_seconds,
                reasoning_effort=resolved.reasoning_effort,
                credential_binding=resolved.credential_binding,
            )
        if resolved.provider == "anthropic":
            return AnthropicMessagesProvider(
                resolved.api_key,
                resolved.model_name,
                timeout_seconds=settings.anthropic_request_timeout_seconds,
                reasoning_effort=resolved.reasoning_effort,
                credential_binding=resolved.credential_binding,
            )
        if resolved.provider == "google_gemini":
            from .organization_ai_runtime import GeminiGenerateContentProvider

            return GeminiGenerateContentProvider(
                resolved.api_key,
                resolved.model_name,
                timeout_seconds=settings.openai_request_timeout_seconds,
                reasoning_effort=resolved.reasoning_effort,
                credential_binding=resolved.credential_binding,
            )
        if resolved.provider in {"azure_openai", "custom_openai_compatible"}:
            from .organization_ai_runtime import OpenAICompatibleChatProvider

            return OpenAICompatibleChatProvider(
                provider=resolved.provider,
                api_key=resolved.api_key,
                endpoint_url=resolved.endpoint_url,
                model_name=resolved.model_name,
                timeout_seconds=settings.openai_request_timeout_seconds,
                reasoning_effort=resolved.reasoning_effort,
                allowed_hosts=resolved.allowed_hosts,
                allowed_cidrs=resolved.allowed_cidrs,
                credential_binding=resolved.credential_binding,
            )
        raise ProviderResolutionError("The selected AI provider is unsupported")

    async def close(self) -> None:
        return None
