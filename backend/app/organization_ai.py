"""Organisation-owned AI provider policy, discovery, testing, and safe views."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai_model_catalog import normalize_vendor_model
from .ai_provider_credentials import AIProviderCredentialError, decrypt_provider_credential, provider_credential_binding
from .models import AIPlatformConfiguration, Organization, OrganizationAIModel, OrganizationAIProviderConnection, Project, ProjectAIConfiguration
from .outbound_ai_urls import bounded_ai_request, enforce_response_size, validate_outbound_ai_endpoint


ORGANIZATION_AI_PROVIDERS = (
    "openai",
    "anthropic",
    "google_gemini",
    "azure_openai",
    "custom_openai_compatible",
)
PROVIDER_NAMES = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google_gemini": "Google Gemini",
    "azure_openai": "Azure OpenAI",
    "custom_openai_compatible": "Custom OpenAI-compatible",
}
FIXED_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "google_gemini": "https://generativelanguage.googleapis.com/v1beta",
}


class OrganizationAIError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ResolvedOrganizationAIModel:
    selection_id: str
    connection_id: UUID
    organization_id: UUID
    provider: str
    model_name: str
    reasoning_effort: str | None
    api_key: str
    endpoint_url: str
    allowed_hosts: tuple[str, ...]
    allowed_cidrs: tuple[str, ...]
    credential_binding: str


def organization_selection_id(connection_id: UUID, model_id: UUID) -> str:
    return f"org:{connection_id}:{model_id}"


def split_organization_selection_id(value: str) -> tuple[UUID, UUID]:
    pieces = str(value or "").split(":")
    if len(pieces) != 3 or pieces[0] != "org":
        raise OrganizationAIError("The organisation AI model selection is invalid")
    try:
        return UUID(pieces[1]), UUID(pieces[2])
    except ValueError as error:
        raise OrganizationAIError("The organisation AI model selection is invalid") from error


def provider_is_allowed(platform: AIPlatformConfiguration, provider: str) -> bool:
    if not platform.organization_byok_enabled:
        return False
    allowed = {str(value) for value in (platform.organization_byok_provider_types or [])}
    if provider not in allowed:
        return False
    if provider == "custom_openai_compatible" and not platform.custom_ai_endpoints_enabled:
        return False
    return provider in ORGANIZATION_AI_PROVIDERS


def _safe_endpoint(connection: OrganizationAIProviderConnection, platform: AIPlatformConfiguration) -> str:
    if connection.provider in FIXED_ENDPOINTS:
        return FIXED_ENDPOINTS[connection.provider]
    if not connection.endpoint_url:
        raise OrganizationAIError("This provider requires an endpoint URL")
    return validate_outbound_ai_endpoint(
        connection.endpoint_url,
        allowed_hosts=list(platform.organization_ai_allowed_hosts or []),
        allowed_cidrs=list(platform.organization_ai_allowed_cidrs or []),
    )


def _api_key(connection: OrganizationAIProviderConnection) -> str:
    try:
        return decrypt_provider_credential(connection.encrypted_api_key)
    except AIProviderCredentialError as error:
        raise OrganizationAIError("The organisation AI credential is unavailable") from error


def connection_view(connection: OrganizationAIProviderConnection, models: list[OrganizationAIModel]) -> dict[str, Any]:
    return {
        "id": str(connection.id),
        "organization_id": str(connection.organization_id),
        "provider": connection.provider,
        "provider_name": PROVIDER_NAMES.get(connection.provider, connection.provider),
        "endpoint_url": connection.endpoint_url,
        "is_active": connection.is_active,
        "credential_configured": bool(connection.encrypted_api_key),
        "last_test_status": connection.last_test_status,
        "last_test_error": connection.last_test_error,
        "last_tested_at": connection.last_tested_at.isoformat() if connection.last_tested_at else None,
        "models": [model_view(model, connection) for model in models],
        "created_at": connection.created_at.isoformat(),
        "updated_at": connection.updated_at.isoformat(),
    }


def model_view(
    model: OrganizationAIModel,
    connection: OrganizationAIProviderConnection,
    *,
    include_health_metadata: bool = True,
) -> dict[str, Any]:
    result = {
        "id": str(model.id),
        "selection_id": organization_selection_id(connection.id, model.id),
        "source": "organization",
        "provider": connection.provider,
        "provider_name": PROVIDER_NAMES.get(connection.provider, connection.provider),
        "connection_label": f"{PROVIDER_NAMES.get(connection.provider, connection.provider)} · Organisation key",
        "model_name": model.model_id,
        "name": model.display_name or model.model_id,
        "short_name": model.display_name or model.model_id,
        "description": model.description,
        "is_default": model.is_default,
        "status": "approved" if model.is_enabled else "disabled",
        "supported_reasoning_efforts": list(model.supported_reasoning_efforts or []),
        "default_reasoning_effort": model.default_reasoning_effort,
        "capability_source": model.capability_source or None,
        "selectable": bool(model.is_enabled and model.is_available and model.last_test_status == "healthy" and connection.is_active),
        "blocking_reasons": [] if model.is_enabled and model.is_available and model.last_test_status == "healthy" and connection.is_active else ["organization_model_not_ready"],
    }
    if include_health_metadata:
        result.update({
            "connection_id": str(model.connection_id),
            "is_available": model.is_available,
            "is_enabled": model.is_enabled,
            "last_test_status": model.last_test_status,
            "last_test_error": model.last_test_error,
            "last_tested_at": model.last_tested_at.isoformat() if model.last_tested_at else None,
            "last_seen_at": model.last_seen_at.isoformat() if model.last_seen_at else None,
        })
    return result


def _chat_completions_url(endpoint: str, *, azure: bool) -> str:
    normalized = endpoint.rstrip("/")
    if normalized.endswith("/chat/completions"):
        return normalized
    if azure:
        if normalized.endswith("/openai/v1"):
            return normalized + "/chat/completions"
        return normalized + "/openai/v1/chat/completions"
    if normalized.endswith("/v1"):
        return normalized + "/chat/completions"
    return normalized + "/v1/chat/completions"


def _models_url(endpoint: str) -> str:
    normalized = endpoint.rstrip("/")
    if normalized.endswith("/v1"):
        return normalized + "/models"
    return normalized + "/v1/models"


def _test_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    }


def _json_text(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value or ""))
    except json.JSONDecodeError as error:
        raise OrganizationAIError("The provider did not return valid structured JSON") from error
    if not isinstance(parsed, dict):
        raise OrganizationAIError("The provider did not return a structured JSON object")
    return parsed


async def test_organization_model(
    connection: OrganizationAIProviderConnection,
    model_id: str,
    platform: AIPlatformConfiguration,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    if not provider_is_allowed(platform, connection.provider):
        raise OrganizationAIError("This organisation AI provider is disabled by platform policy")
    endpoint = _safe_endpoint(connection, platform)
    api_key = _api_key(connection)
    if connection.provider != "custom_openai_compatible" and not api_key:
        raise OrganizationAIError("This provider requires an API key")
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10), follow_redirects=False, trust_env=False)
    started = perf_counter()
    try:
        if connection.provider == "openai":
            response = await bounded_ai_request(
                http,
                "POST",
                endpoint + "/responses",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model_id,
                    "input": "Return a JSON object with ok set to true.",
                    "max_output_tokens": 32,
                    "text": {"format": {"type": "json_schema", "name": "costruct_connection_test", "strict": True, "schema": _test_schema()}},
                },
            )
            _raise_probe_error(response, "OpenAI")
            data = response.json()
            text = next((part.get("text") for item in data.get("output", []) if isinstance(item, dict) for part in item.get("content", []) if isinstance(part, dict) and part.get("type") == "output_text"), "")
            parsed = _json_text(text)
        elif connection.provider == "anthropic":
            response = await bounded_ai_request(
                http,
                "POST",
                endpoint + "/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={
                    "model": model_id,
                    "max_tokens": 32,
                    "messages": [{"role": "user", "content": "Return ok as true."}],
                    "output_config": {"format": {"type": "json_schema", "schema": _test_schema()}},
                },
            )
            _raise_probe_error(response, "Anthropic")
            data = response.json()
            text = next((block.get("text") for block in data.get("content", []) if isinstance(block, dict) and block.get("type") == "text"), "")
            parsed = _json_text(text)
        elif connection.provider == "google_gemini":
            response = await bounded_ai_request(
                http,
                "POST",
                f"{endpoint}/models/{model_id}:generateContent",
                headers={"x-goog-api-key": api_key, "content-type": "application/json"},
                json={
                    "contents": [{"role": "user", "parts": [{"text": "Return ok as true."}]}],
                    "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": _test_schema(), "maxOutputTokens": 32},
                },
            )
            _raise_probe_error(response, "Google Gemini")
            data = response.json()
            candidates = data.get("candidates") or []
            parts = candidates[0].get("content", {}).get("parts", []) if candidates and isinstance(candidates[0], dict) else []
            parsed = _json_text(next((part.get("text") for part in parts if isinstance(part, dict)), ""))
        else:
            headers = {"content-type": "application/json"}
            if connection.provider == "azure_openai":
                headers["api-key"] = api_key
            elif api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            response = await bounded_ai_request(
                http,
                "POST",
                _chat_completions_url(endpoint, azure=connection.provider == "azure_openai"),
                headers=headers,
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": "Return ok as true."}],
                    "max_tokens": 32,
                    "response_format": {"type": "json_schema", "json_schema": {"name": "costruct_connection_test", "strict": True, "schema": _test_schema()}},
                },
            )
            _raise_probe_error(response, PROVIDER_NAMES[connection.provider])
            data = response.json()
            choices = data.get("choices") or []
            content = choices[0].get("message", {}).get("content", "") if choices and isinstance(choices[0], dict) else ""
            parsed = _json_text(content)
        if parsed.get("ok") is not True:
            raise OrganizationAIError("The provider did not satisfy the structured-output test")
        return {"status": "healthy", "model_id": model_id, "latency_ms": round((perf_counter() - started) * 1000, 2)}
    except httpx.TimeoutException as error:
        raise OrganizationAIError("The provider connection test timed out") from error
    except httpx.HTTPError as error:
        raise OrganizationAIError("The provider connection test failed") from error
    except ValueError as error:
        raise OrganizationAIError("The provider returned an invalid or oversized response") from error
    finally:
        if owns_client:
            await http.aclose()


def _raise_probe_error(response: httpx.Response, provider_name: str) -> None:
    try:
        enforce_response_size(response.content)
    except ValueError as error:
        raise OrganizationAIError(f"{provider_name} returned an oversized response") from error
    if not response.is_success:
        raise OrganizationAIError(f"{provider_name} rejected the connection test with HTTP {response.status_code}")


async def discover_organization_models(
    connection: OrganizationAIProviderConnection,
    platform: AIPlatformConfiguration,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    if not provider_is_allowed(platform, connection.provider):
        raise OrganizationAIError("This organisation AI provider is disabled by platform policy")
    if connection.provider == "azure_openai":
        return []
    endpoint = _safe_endpoint(connection, platform)
    api_key = _api_key(connection)
    if connection.provider != "custom_openai_compatible" and not api_key:
        raise OrganizationAIError("This provider requires an API key")
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10), follow_redirects=False, trust_env=False)
    try:
        if connection.provider == "openai":
            response = await bounded_ai_request(http, "GET", endpoint + "/models", headers={"Authorization": f"Bearer {api_key}"})
        elif connection.provider == "anthropic":
            response = await bounded_ai_request(http, "GET", endpoint + "/models", headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        elif connection.provider == "google_gemini":
            response = await bounded_ai_request(http, "GET", endpoint + "/models", headers={"x-goog-api-key": api_key})
        else:
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            response = await bounded_ai_request(http, "GET", _models_url(endpoint), headers=headers)
        _raise_probe_error(response, PROVIDER_NAMES[connection.provider])
        data = response.json()
        raw_models = data.get("models") if connection.provider == "google_gemini" else data.get("data")
        if connection.provider == "anthropic":
            raw_models = data.get("data")
        models: list[dict[str, Any]] = []
        for item in raw_models or []:
            if not isinstance(item, dict):
                continue
            raw_id = str(item.get("name") if connection.provider == "google_gemini" else item.get("id") or "")
            model_id = raw_id.removeprefix("models/").strip()
            if not model_id:
                continue
            supported = item.get("supportedGenerationMethods") or []
            if connection.provider == "google_gemini" and supported and "generateContent" not in supported:
                continue
            normalized_capabilities = normalize_vendor_model(connection.provider, item) if connection.provider in {"openai", "anthropic"} else None
            models.append({
                "model_id": model_id,
                "display_name": str(item.get("display_name") or item.get("displayName") or model_id),
                "description": str(item.get("description") or "")[:2000],
                "raw_metadata": item,
                "supported_reasoning_efforts": list(normalized_capabilities["supported_reasoning_efforts"]) if normalized_capabilities else [],
                "default_reasoning_effort": normalized_capabilities["default_reasoning_effort"] if normalized_capabilities else None,
                "capability_source": normalized_capabilities["capability_source"] if normalized_capabilities else f"{connection.provider}_models_api_no_reasoning_metadata",
            })
        return models
    except httpx.TimeoutException as error:
        raise OrganizationAIError("Provider model discovery timed out") from error
    except httpx.HTTPError as error:
        raise OrganizationAIError("Provider model discovery failed") from error
    except ValueError as error:
        raise OrganizationAIError("Provider model discovery returned an invalid or oversized response") from error
    finally:
        if owns_client:
            await http.aclose()


def mark_test_result(connection: OrganizationAIProviderConnection, model: OrganizationAIModel, *, error: str = "") -> None:
    now = datetime.now(timezone.utc)
    status = "failed" if error else "healthy"
    safe_error = error[:500]
    connection.last_test_status = status
    connection.last_test_error = safe_error
    connection.last_tested_at = now
    model.last_test_status = status
    model.last_test_error = safe_error
    model.last_tested_at = now


async def resolve_organization_ai_model(
    session: AsyncSession,
    *,
    project_id: UUID,
    selection_id: str,
    reasoning_effort: str | None = None,
) -> ResolvedOrganizationAIModel:
    connection_id, model_uuid = split_organization_selection_id(selection_id)
    row = (await session.execute(select(
        ProjectAIConfiguration,
        Project.organization_id,
        Organization.ai_policy,
        AIPlatformConfiguration,
        OrganizationAIProviderConnection,
        OrganizationAIModel,
    ).join(Project, ProjectAIConfiguration.project_id == Project.id).join(
        Organization, Organization.id == Project.organization_id
    ).join(
        AIPlatformConfiguration, AIPlatformConfiguration.singleton_key == "platform"
    ).join(
        OrganizationAIProviderConnection,
        OrganizationAIProviderConnection.organization_id == Organization.id,
    ).join(
        OrganizationAIModel,
        OrganizationAIModel.connection_id == OrganizationAIProviderConnection.id,
    ).where(
        ProjectAIConfiguration.project_id == project_id,
        Project.deleted_at.is_(None),
        OrganizationAIProviderConnection.id == connection_id,
        OrganizationAIModel.id == model_uuid,
    ))).first()
    if not row:
        raise OrganizationAIError("The selected organisation AI model is unavailable")
    project_config, organization_id, raw_policy, platform, connection, model = row
    policy = raw_policy if isinstance(raw_policy, dict) else {}
    if str(policy.get("model_source_policy") or "platform_only") not in {"organization_only", "mixed"}:
        raise OrganizationAIError("Organisation-provided AI models are disabled by organisation policy")
    if not provider_is_allowed(platform, connection.provider):
        raise OrganizationAIError("This organisation AI provider is disabled by platform policy")
    if not connection.is_active or connection.last_test_status != "healthy":
        raise OrganizationAIError("The organisation AI provider connection is not healthy")
    if not model.is_enabled or not model.is_available or model.last_test_status != "healthy":
        raise OrganizationAIError("The selected organisation AI model is not enabled and healthy")
    allowed_ids = set(project_config.allowed_model_ids or [])
    if allowed_ids and selection_id not in allowed_ids:
        raise OrganizationAIError("This organisation AI model is disabled for the project")
    supported = {str(value) for value in (model.supported_reasoning_efforts or []) if str(value)}
    selected_effort = reasoning_effort or model.default_reasoning_effort
    if selected_effort and selected_effort not in supported:
        raise OrganizationAIError("The selected reasoning Depth is not supported by this organisation model")
    return ResolvedOrganizationAIModel(
        selection_id=selection_id,
        connection_id=connection.id,
        organization_id=organization_id,
        provider=connection.provider,
        model_name=model.model_id,
        reasoning_effort=selected_effort,
        api_key=_api_key(connection),
        endpoint_url=_safe_endpoint(connection, platform),
        allowed_hosts=tuple(str(value) for value in (platform.organization_ai_allowed_hosts or [])),
        allowed_cidrs=tuple(str(value) for value in (platform.organization_ai_allowed_cidrs or [])),
        credential_binding=provider_credential_binding(
            credential_source="organization",
            provider=connection.provider,
            encrypted_credential=connection.encrypted_api_key,
            connection_id=str(connection.id),
        ),
    )
