from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_provider_credentials import encrypt_provider_credential
from ..database import get_session
from ..dependencies import get_current_user
from ..models import Organization, OrganizationAIModel, OrganizationAIProviderConnection, PlatformAuditEvent, User
from ..organization_ai import (
    ORGANIZATION_AI_PROVIDERS,
    OrganizationAIError,
    connection_view,
    discover_organization_models,
    mark_test_result,
    model_view,
    organization_selection_id,
    provider_is_allowed,
    test_organization_model,
)
from ..outbound_ai_urls import UnsafeAIEndpointError, validate_outbound_ai_endpoint
from ..schemas import OrganizationAIModelCreate, OrganizationAIModelPatch, OrganizationAIProviderPut, OrganizationAIProviderTest
from .ai_admin import platform_config
from .organizations import organization_ai_policy_view, require_organization_admin


router = APIRouter(prefix="/organizations", tags=["organisation AI providers"])


def _provider(value: str) -> str:
    normalized = value.strip().casefold()
    if normalized not in ORGANIZATION_AI_PROVIDERS:
        raise HTTPException(status_code=404, detail="Organisation AI provider not found")
    return normalized


async def _connection(
    session: AsyncSession,
    organization_id: UUID,
    provider: str,
    *,
    lock: bool = False,
) -> OrganizationAIProviderConnection:
    statement = select(OrganizationAIProviderConnection).where(
        OrganizationAIProviderConnection.organization_id == organization_id,
        OrganizationAIProviderConnection.provider == provider,
    )
    connection = await session.scalar(statement.with_for_update() if lock else statement)
    if not connection:
        raise HTTPException(status_code=404, detail="Organisation AI provider connection not found")
    return connection


async def _models(session: AsyncSession, connection_id: UUID) -> list[OrganizationAIModel]:
    return list(await session.scalars(select(OrganizationAIModel).where(
        OrganizationAIModel.connection_id == connection_id,
    ).order_by(OrganizationAIModel.is_default.desc(), OrganizationAIModel.display_name, OrganizationAIModel.model_id)))


def _policy_view(platform) -> dict:
    return {
        "organization_byok_enabled": platform.organization_byok_enabled,
        "allowed_provider_types": list(platform.organization_byok_provider_types or []),
        "custom_ai_endpoints_enabled": platform.custom_ai_endpoints_enabled,
    }


def _audit(session: AsyncSession, user: User, event_type: str, connection: OrganizationAIProviderConnection, data: dict | None = None) -> None:
    session.add(PlatformAuditEvent(
        actor_id=user.id,
        event_type=event_type,
        entity_type="organization_ai_provider_connection",
        entity_id=connection.id,
        data={"organization_id": str(connection.organization_id), "provider": connection.provider, **(data or {})},
    ))


@router.get("/{organization_id}/ai-providers")
async def list_organization_ai_providers(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, _membership = await require_organization_admin(session, organization_id, user)
    platform = await platform_config(session)
    rows = list(await session.scalars(select(OrganizationAIProviderConnection).where(
        OrganizationAIProviderConnection.organization_id == organization_id,
    ).order_by(OrganizationAIProviderConnection.provider)))
    model_rows = list(await session.scalars(select(OrganizationAIModel).where(
        OrganizationAIModel.organization_id == organization_id,
    )))
    by_connection: dict[UUID, list[OrganizationAIModel]] = {}
    for model in model_rows:
        by_connection.setdefault(model.connection_id, []).append(model)
    return {
        "policy": _policy_view(platform),
        "organization_policy": organization_ai_policy_view(organization),
        "available_provider_types": list(ORGANIZATION_AI_PROVIDERS),
        "connections": [connection_view(row, by_connection.get(row.id, [])) for row in rows],
    }


@router.get("/{organization_id}/ai-providers/{provider}")
async def get_organization_ai_provider(
    organization_id: UUID,
    provider: str,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user)
    row = await _connection(session, organization_id, _provider(provider))
    return connection_view(row, await _models(session, row.id))


@router.put("/{organization_id}/ai-providers/{provider}")
async def put_organization_ai_provider(
    organization_id: UUID,
    provider: str,
    payload: OrganizationAIProviderPut,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, _membership = await require_organization_admin(session, organization_id, user, lock=True)
    selected_provider = _provider(provider)
    platform = await platform_config(session)
    if not provider_is_allowed(platform, selected_provider):
        raise HTTPException(status_code=403, detail="This organisation AI provider is disabled by platform policy")
    endpoint_url = payload.endpoint_url.strip()
    if selected_provider in {"azure_openai", "custom_openai_compatible"}:
        if not endpoint_url:
            raise HTTPException(status_code=422, detail="This provider requires an endpoint URL")
        try:
            endpoint_url = validate_outbound_ai_endpoint(
                endpoint_url,
                allowed_hosts=list(platform.organization_ai_allowed_hosts or []),
                allowed_cidrs=list(platform.organization_ai_allowed_cidrs or []),
            )
        except UnsafeAIEndpointError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    else:
        endpoint_url = ""
    row = await session.scalar(select(OrganizationAIProviderConnection).where(
        OrganizationAIProviderConnection.organization_id == organization_id,
        OrganizationAIProviderConnection.provider == selected_provider,
    ).with_for_update())
    created = row is None
    if row is None:
        row = OrganizationAIProviderConnection(
            organization_id=organization.id,
            provider=selected_provider,
            updated_by_id=user.id,
        )
        session.add(row)
        await session.flush()
    was_active = row.is_active
    endpoint_changed = row.endpoint_url != endpoint_url
    key_supplied = payload.api_key is not None and bool(payload.api_key.get_secret_value().strip())
    if created and selected_provider != "custom_openai_compatible" and not key_supplied:
        raise HTTPException(status_code=422, detail="This provider requires an API key")
    if key_supplied:
        row.encrypted_api_key = encrypt_provider_credential(payload.api_key.get_secret_value().strip())
    connection_changed = key_supplied or endpoint_changed
    if connection_changed:
        row.last_test_status = "untested"
        row.last_test_error = ""
        row.last_tested_at = None
        for model in await _models(session, row.id):
            model.last_test_status = "untested"
            model.last_test_error = ""
            model.last_tested_at = None
    row.endpoint_url = endpoint_url
    row.updated_by_id = user.id
    target_active = payload.is_active and not connection_changed
    if target_active:
        healthy_model = await session.scalar(select(OrganizationAIModel.id).where(
            OrganizationAIModel.connection_id == row.id,
            OrganizationAIModel.is_enabled.is_(True),
            OrganizationAIModel.last_test_status == "healthy",
        ).limit(1))
        if healthy_model is None:
            raise HTTPException(status_code=409, detail="Test and enable at least one model before activating this connection")
    row.is_active = target_active
    if created:
        _audit(session, user, "organization.ai_provider_connected", row, {"active": row.is_active})
    elif key_supplied:
        _audit(session, user, "organization.ai_provider_credential_rotated", row)
    else:
        _audit(session, user, "organization.ai_provider_updated", row)
    if was_active != row.is_active:
        _audit(session, user, f"organization.ai_provider_{'enabled' if row.is_active else 'disabled'}", row)
    await session.commit()
    await session.refresh(row)
    return connection_view(row, await _models(session, row.id))


@router.delete("/{organization_id}/ai-providers/{provider}", status_code=204)
async def delete_organization_ai_provider(
    organization_id: UUID,
    provider: str,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    organization, _membership = await require_organization_admin(session, organization_id, user, lock=True)
    row = await _connection(session, organization_id, _provider(provider), lock=True)
    selection_prefix = f"org:{row.id}:"
    _audit(session, user, "organization.ai_provider_disconnected", row)
    await session.delete(row)
    policy = organization_ai_policy_view(organization)
    if str(policy.get("default_model_selection_id") or "").startswith(selection_prefix):
        policy["default_model_selection_id"] = ""
        remaining = await session.scalar(select(OrganizationAIProviderConnection.id).where(
            OrganizationAIProviderConnection.organization_id == organization_id,
            OrganizationAIProviderConnection.id != row.id,
            OrganizationAIProviderConnection.is_active.is_(True),
        ).limit(1))
        if remaining is None and policy["model_source_policy"] == "organization_only":
            policy["model_source_policy"] = "platform_only"
        organization.ai_policy = policy
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{organization_id}/ai-providers/{provider}/models/refresh")
async def refresh_organization_ai_models(
    organization_id: UUID,
    provider: str,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user)
    row = await _connection(session, organization_id, _provider(provider), lock=True)
    platform = await platform_config(session)
    try:
        discovered = await discover_organization_models(row, platform)
    except OrganizationAIError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    now = datetime.now(timezone.utc)
    existing = {model.model_id: model for model in await _models(session, row.id)}
    seen: set[str] = set()
    created = 0
    for item in discovered:
        model_id = item["model_id"]
        seen.add(model_id)
        model = existing.get(model_id)
        if model is None:
            model = OrganizationAIModel(
                connection_id=row.id,
                organization_id=organization_id,
                model_id=model_id,
                source="provider_refresh",
            )
            session.add(model)
            created += 1
        model.display_name = item["display_name"]
        model.description = item["description"]
        model.raw_metadata = item["raw_metadata"]
        model.supported_reasoning_efforts = item["supported_reasoning_efforts"]
        model.default_reasoning_effort = item["default_reasoning_effort"]
        model.capability_source = item["capability_source"]
        model.is_available = True
        model.last_seen_at = now
        model.updated_by_id = user.id
    unavailable = 0
    for model_id, model in existing.items():
        if model.source == "provider_refresh" and model_id not in seen:
            model.is_available = False
            model.is_enabled = False
            model.is_default = False
            unavailable += 1
    _audit(session, user, "organization.ai_provider_models_refreshed", row, {"discovered": len(discovered), "created": created, "unavailable": unavailable})
    await session.commit()
    return {"provider": row.provider, "discovered": len(discovered), "created": created, "unavailable": unavailable}


@router.post("/{organization_id}/ai-providers/{provider}/models", status_code=201)
async def create_organization_ai_model(
    organization_id: UUID,
    provider: str,
    payload: OrganizationAIModelCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user)
    row = await _connection(session, organization_id, _provider(provider), lock=True)
    model_id = payload.model_id.strip()
    existing = await session.scalar(select(OrganizationAIModel).where(
        OrganizationAIModel.connection_id == row.id,
        OrganizationAIModel.model_id == model_id,
    ))
    if existing:
        raise HTTPException(status_code=409, detail="This model is already configured")
    model = OrganizationAIModel(
        connection_id=row.id,
        organization_id=organization_id,
        model_id=model_id,
        display_name=payload.display_name.strip() or model_id,
        source="manual",
        updated_by_id=user.id,
    )
    session.add(model)
    await session.flush()
    _audit(session, user, "organization.ai_model_added", row, {"model_id": model_id})
    await session.commit()
    await session.refresh(model)
    return model_view(model, row)


async def _test_and_record(
    session: AsyncSession,
    row: OrganizationAIProviderConnection,
    model: OrganizationAIModel,
    platform,
) -> dict:
    try:
        result = await test_organization_model(row, model.model_id, platform)
    except OrganizationAIError as error:
        mark_test_result(row, model, error=str(error))
        row.is_active = False
        await session.commit()
        raise HTTPException(status_code=422, detail=str(error)) from error
    mark_test_result(row, model)
    if model.is_enabled:
        row.is_active = True
    return result


@router.post("/{organization_id}/ai-providers/{provider}/test")
async def test_organization_ai_provider(
    organization_id: UUID,
    provider: str,
    payload: OrganizationAIProviderTest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user)
    row = await _connection(session, organization_id, _provider(provider), lock=True)
    statement = select(OrganizationAIModel).where(OrganizationAIModel.connection_id == row.id)
    if payload.model_id:
        statement = statement.where(OrganizationAIModel.model_id == payload.model_id.strip())
    else:
        statement = statement.order_by(OrganizationAIModel.is_default.desc(), OrganizationAIModel.created_at).limit(1)
    model = await session.scalar(statement)
    if not model:
        raise HTTPException(status_code=422, detail="Add or discover a model before testing this provider")
    try:
        result = await _test_and_record(session, row, model, await platform_config(session))
    except HTTPException:
        _audit(session, user, "organization.ai_provider_tested", row, {"model_id": model.model_id, "status": "failed"})
        await session.commit()
        raise
    _audit(session, user, "organization.ai_provider_tested", row, {"model_id": model.model_id, "status": "healthy"})
    await session.commit()
    return result


@router.patch("/{organization_id}/ai-providers/{provider}/models/{model_id}")
async def patch_organization_ai_model(
    organization_id: UUID,
    provider: str,
    model_id: UUID,
    payload: OrganizationAIModelPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, _membership = await require_organization_admin(session, organization_id, user, lock=True)
    row = await _connection(session, organization_id, _provider(provider), lock=True)
    model = await session.scalar(select(OrganizationAIModel).where(
        OrganizationAIModel.id == model_id,
        OrganizationAIModel.connection_id == row.id,
        OrganizationAIModel.organization_id == organization_id,
    ).with_for_update())
    if not model:
        raise HTTPException(status_code=404, detail="Organisation AI model not found")
    fields = payload.model_fields_set
    if "display_name" in fields and payload.display_name is not None:
        model.display_name = payload.display_name.strip() or model.model_id
    if "reasoning_effort" in fields:
        effort = str(payload.reasoning_effort or "").strip()
        model.default_reasoning_effort = effort or None
        if effort and effort not in set(model.supported_reasoning_efforts or []):
            model.supported_reasoning_efforts = [*(model.supported_reasoning_efforts or []), effort]
    enabling = payload.is_enabled is True or payload.is_default is True
    if enabling and model.last_test_status != "healthy":
        await _test_and_record(session, row, model, await platform_config(session))
    if "is_enabled" in fields and payload.is_enabled is not None:
        model.is_enabled = payload.is_enabled
        if not model.is_enabled:
            model.is_default = False
    if "is_default" in fields and payload.is_default is not None:
        if payload.is_default:
            model.is_enabled = True
            for other in await _models(session, row.id):
                if other.id != model.id:
                    other.is_default = False
            model.is_default = True
        else:
            model.is_default = False
    model.updated_by_id = user.id
    await session.flush()
    enabled_models = [item for item in await _models(session, row.id) if item.is_enabled]
    if model.is_enabled and not any(item.is_default for item in enabled_models):
        model.is_default = True
    was_active = row.is_active
    row.is_active = bool(enabled_models)
    if row.is_active:
        row.last_test_status = "healthy"
    policy = organization_ai_policy_view(organization)
    if model.is_enabled and model.is_default:
        policy["default_model_selection_id"] = organization_selection_id(row.id, model.id)
        if policy["model_source_policy"] == "platform_only":
            policy["model_source_policy"] = "organization_only"
        organization.ai_policy = policy
    elif str(policy.get("default_model_selection_id") or "") == organization_selection_id(row.id, model.id):
        replacement = next((item for item in enabled_models if item.is_default), enabled_models[0] if enabled_models else None)
        policy["default_model_selection_id"] = organization_selection_id(row.id, replacement.id) if replacement else ""
        organization.ai_policy = policy
    _audit(session, user, "organization.ai_model_updated", row, {"model_id": model.model_id, "enabled": model.is_enabled, "default": model.is_default})
    if was_active != row.is_active:
        _audit(session, user, f"organization.ai_provider_{'enabled' if row.is_active else 'disabled'}", row)
    await session.commit()
    await session.refresh(model)
    return model_view(model, row)
