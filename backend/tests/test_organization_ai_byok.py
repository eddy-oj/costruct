from __future__ import annotations

import gzip
import json
import socket
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.ai_provider_credentials import decrypt_provider_credential, encrypt_provider_credential
from app.config import settings
from app.database import SessionLocal
from app.entitlements import record_agent_usage, reserve_agent_run_credits
from app.models import (
    AIPlatformConfiguration,
    AIConversation,
    AIUsageEvent,
    AgentRun,
    CreditBalance,
    CreditReservation,
    Organization,
    OrganizationAIModel,
    OrganizationAIProviderConnection,
    PlatformAuditEvent,
    Project,
    User,
)
from app.organization_ai import OrganizationAIError, discover_organization_models, resolve_organization_ai_model, test_organization_model as probe_organization_model
from app.organization_ai_runtime import GeminiGenerateContentProvider, OpenAICompatibleChatProvider
from app.outbound_ai_urls import UnsafeAIEndpointError, bounded_ai_request, validate_outbound_ai_endpoint
from app.project_versions import create_project_version
from app.routers import organization_ai_providers as provider_router
from test_agent_runs import create_project


PROVIDERS = [
    "openai",
    "anthropic",
    "google_gemini",
    "azure_openai",
    "custom_openai_compatible",
]


async def enable_byok_platform() -> None:
    async with SessionLocal() as session:
        platform = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
        if platform is None:
            platform = AIPlatformConfiguration(singleton_key="platform")
            session.add(platform)
        platform.organization_byok_enabled = True
        platform.organization_byok_provider_types = PROVIDERS
        platform.custom_ai_endpoints_enabled = True
        await session.commit()


async def register(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    response = await client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "strong-test-password",
        "display_name": email.split("@", 1)[0],
    })
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_provider_management_is_organization_scoped_write_only_and_opaque(
    client: httpx.AsyncClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await enable_byok_platform()
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    organization_id = organization["id"]
    secret = "sk-organization-secret-never-returned"

    connected = await client.put(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai",
        headers=auth,
        json={"api_key": secret, "is_active": False},
    )
    assert connected.status_code == 200, connected.text
    assert connected.json()["credential_configured"] is True
    assert secret not in connected.text
    assert "encrypted_api_key" not in connected.text

    async with SessionLocal() as session:
        connection = await session.scalar(select(OrganizationAIProviderConnection).where(
            OrganizationAIProviderConnection.organization_id == UUID(organization_id),
            OrganizationAIProviderConnection.provider == "openai",
        ))
        assert connection is not None
        original_ciphertext = connection.encrypted_api_key
        assert original_ciphertext != secret
        assert decrypt_provider_credential(original_ciphertext) == secret

    retained = await client.put(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai",
        headers=auth,
        json={"api_key": "", "is_active": False},
    )
    assert retained.status_code == 200, retained.text
    async with SessionLocal() as session:
        connection = await session.scalar(select(OrganizationAIProviderConnection).where(
            OrganizationAIProviderConnection.organization_id == UUID(organization_id),
            OrganizationAIProviderConnection.provider == "openai",
        ))
        assert connection is not None
        assert connection.encrypted_api_key == original_ciphertext

    member_auth = await register(client, "byok-member@example.com")
    added = await client.post(
        f"/api/v1/organizations/{organization_id}/members",
        headers=auth,
        json={"email": "byok-member@example.com", "role": "member"},
    )
    assert added.status_code == 201, added.text
    forbidden = await client.get(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai",
        headers=member_auth,
    )
    assert forbidden.status_code == 404

    rotated_secret = "sk-rotated-organization-secret"
    rotated = await client.put(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai",
        headers=auth,
        json={"api_key": rotated_secret, "is_active": False},
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated_secret not in rotated.text

    model_response = await client.post(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai/models",
        headers=auth,
        json={"model_id": "gpt-byok-test", "display_name": "BYOK test model"},
    )
    assert model_response.status_code == 201, model_response.text
    model_id = model_response.json()["id"]
    selection_id = model_response.json()["selection_id"]
    assert selection_id.startswith("org:")
    assert "gpt-byok-test" not in selection_id

    async def healthy_probe(_connection, exact_model_id, _platform):
        assert exact_model_id == "gpt-byok-test"
        return {"status": "healthy", "model_id": exact_model_id, "latency_ms": 1.0}

    monkeypatch.setattr(provider_router, "test_organization_model", healthy_probe)
    enabled = await client.patch(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai/models/{model_id}",
        headers=auth,
        json={"is_enabled": True, "is_default": True},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["selectable"] is True

    catalogue = await client.get(
        f"/api/v1/organizations/{organization_id}/ai-providers",
        headers=auth,
    )
    assert catalogue.status_code == 200, catalogue.text
    assert catalogue.json()["organization_policy"]["model_source_policy"] == "organization_only"
    assert catalogue.json()["organization_policy"]["default_model_selection_id"] == selection_id
    assert rotated_secret not in catalogue.text

    project = await create_project(client, auth)
    models = await client.get(f"/api/v1/projects/{project['id']}/ai/models", headers=auth)
    assert models.status_code == 200, models.text
    assert models.json()["default_model"]["selection_id"] == selection_id
    assert len(models.json()["available_models"]) == 1
    organization_option = next(item for item in models.json()["available_models"] if item["selection_id"] == selection_id)
    assert organization_option["source"] == "organization"
    assert organization_option["connection_label"] == "OpenAI · Organisation key"
    assert "last_test_error" not in organization_option

    mixed_policy = await client.patch(
        f"/api/v1/organizations/{organization_id}/ai-policy",
        headers=auth,
        json={"model_source_policy": "mixed", "default_model_selection_id": selection_id},
    )
    assert mixed_policy.status_code == 200, mixed_policy.text
    mixed_models = await client.get(f"/api/v1/projects/{project['id']}/ai/models", headers=auth)
    assert mixed_models.status_code == 200, mixed_models.text
    platform_option = next(item for item in mixed_models.json()["available_models"] if item["source"] == "platform")

    narrowed = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/configuration",
        headers=auth,
        json={"allowed_model_ids": [platform_option["selection_id"]]},
    )
    assert narrowed.status_code == 200, narrowed.text
    narrowed_rejection = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "advisor", "model_selection_id": selection_id},
    )
    assert narrowed_rejection.status_code == 422
    reset_narrowing = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/configuration",
        headers=auth,
        json={"allowed_model_ids": []},
    )
    assert reset_narrowing.status_code == 200, reset_narrowing.text

    platform_conversation = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "advisor", "model_selection_id": platform_option["selection_id"]},
    )
    assert platform_conversation.status_code == 201, platform_conversation.text
    assert platform_conversation.json()["credential_source"] == "platform"
    organization_only = await client.patch(
        f"/api/v1/organizations/{organization_id}/ai-policy",
        headers=auth,
        json={"model_source_policy": "organization_only", "default_model_selection_id": selection_id},
    )
    assert organization_only.status_code == 200, organization_only.text

    conversation = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "advisor", "model_selection_id": selection_id},
    )
    assert conversation.status_code == 201, conversation.text
    assert conversation.json()["credential_source"] == "organization"
    assert conversation.json()["model_selection_id"] == selection_id

    outsider_auth = await register(client, "byok-outsider@example.com")
    outsider_project = await create_project(client, outsider_auth)
    async with SessionLocal() as session:
        with pytest.raises(OrganizationAIError, match="unavailable"):
            await resolve_organization_ai_model(
                session,
                project_id=UUID(outsider_project["id"]),
                selection_id=selection_id,
            )

    conflicting = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"model_selection_id": selection_id, "provider": "openai", "model_name": "gpt-platform"},
    )
    assert conflicting.status_code == 422

    invalidated = await client.put(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai",
        headers=auth,
        json={"api_key": "sk-after-capability-test", "is_active": True},
    )
    assert invalidated.status_code == 200, invalidated.text
    assert invalidated.json()["is_active"] is False
    assert invalidated.json()["last_test_status"] == "untested"
    assert invalidated.json()["models"][0]["last_test_status"] == "untested"
    assert "sk-after-capability-test" not in invalidated.text

    disabled = await client.patch(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai/models/{model_id}",
        headers=auth,
        json={"is_enabled": False},
    )
    assert disabled.status_code == 200, disabled.text
    unavailable = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "advisor", "model_selection_id": selection_id},
    )
    assert unavailable.status_code == 422
    assert "not healthy" in unavailable.text or "not enabled" in unavailable.text

    disconnected = await client.delete(
        f"/api/v1/organizations/{organization_id}/ai-providers/openai",
        headers=auth,
    )
    assert disconnected.status_code == 204, disconnected.text
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(OrganizationAIProviderConnection.id))) == 0
        assert await session.scalar(select(func.count(OrganizationAIModel.id))) == 0
        stored_conversation = await session.get(AIConversation, UUID(conversation.json()["id"]))
        assert stored_conversation is not None
        assert stored_conversation.model_selection_id == selection_id
        assert stored_conversation.credential_source == "organization"
        assert stored_conversation.organization_ai_provider_connection_id is None
        audit_types = set(await session.scalars(select(PlatformAuditEvent.event_type)))
        assert {
            "organization.ai_provider_connected",
            "organization.ai_provider_credential_rotated",
            "organization.ai_provider_enabled",
            "organization.ai_provider_disabled",
            "organization.ai_provider_disconnected",
        }.issubset(audit_types)


async def test_byok_requires_paid_plan_but_records_tokens_without_costruct_credit(
    client: httpx.AsyncClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_payload = await create_project(client, auth)
    project_id = UUID(project_payload["id"])
    async with SessionLocal() as session:
        project = await session.get(Project, project_id)
        user = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert project is not None and user is not None
        base_version = await create_project_version(
            session, project_id, user, "BYOK accounting base", commit=False,
        )
        organization = await session.get(Organization, project.organization_id)
        balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == project.organization_id))
        assert organization is not None and balance is not None
        connection = OrganizationAIProviderConnection(
            organization_id=organization.id,
            provider="openai",
            encrypted_api_key=encrypt_provider_credential("sk-test"),
            is_active=True,
            last_test_status="healthy",
        )
        session.add(connection)
        await session.flush()
        run = AgentRun(
            project_id=project.id,
            created_by_id=user.id,
            base_version_id=base_version.id,
            title="BYOK accounting",
            instructions="Verify provider-funded accounting.",
            provider="openai",
            model_name="gpt-byok",
            model_selection_id=f"org:{connection.id}:00000000-0000-0000-0000-000000000001",
            credential_source="organization",
            organization_ai_provider_connection_id=connection.id,
            credit_budget=25,
        )
        session.add(run)
        await session.flush()

        organization.plan_key = "free"
        with pytest.raises(HTTPException) as blocked:
            await reserve_agent_run_credits(session, run, actor_id=user.id, reason="free-plan check")
        assert blocked.value.status_code == 403

        organization.plan_key = "pro"
        balance_before = Decimal(balance.balance)
        await reserve_agent_run_credits(session, run, actor_id=user.id, reason="BYOK run")
        assert await session.scalar(select(CreditReservation.id).where(CreditReservation.reference_id == str(run.id))) is None
        execution_units = await record_agent_usage(session, run, SimpleNamespace(
            provider="openai",
            model_name="gpt-byok",
            provider_request_id="byok-request-1",
            input_tokens=1_200,
            output_tokens=100,
            cached_input_tokens=200,
            cache_creation_input_tokens=0,
            cache_creation_5m_input_tokens=0,
            cache_creation_1h_input_tokens=0,
        ))
        await session.commit()
        await session.refresh(balance)
        assert execution_units == 2
        assert balance.balance == balance_before
        usage = await session.scalar(select(AIUsageEvent).where(AIUsageEvent.provider_request_id == "byok-request-1"))
        assert usage is not None
        assert usage.credential_source == "organization"
        assert usage.organization_ai_provider_connection_id == connection.id
        assert usage.consumed_credits == 0
        assert usage.execution_units == 2
        assert (usage.input_tokens, usage.output_tokens) == (1_200, 100)
        run_id = run.id

    worker_secret = "test-worker-secret-with-more-than-thirty-two-characters"
    monkeypatch.setattr(settings, "agent_worker_secret", worker_secret)
    leased = await client.post(
        "/api/v1/agent-worker/lease",
        headers={"X-Costruct-Worker-Secret": worker_secret},
        json={"worker_id": "byok-retry-worker", "lease_seconds": 120},
    )
    assert leased.status_code == 200, leased.text
    assert leased.json()["run"]["id"] == str(run_id)
    assert leased.json()["run"]["credential_source"] == "organization"


def _dns_result(address: str):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (address, 443, 0, 0) if family == socket.AF_INET6 else (address, 443))]


def test_outbound_endpoint_validation_blocks_ssrf_and_revalidates_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: _dns_result("10.0.0.8"))
    with pytest.raises(UnsafeAIEndpointError, match="private or reserved"):
        validate_outbound_ai_endpoint("https://llm.example.test")
    assert validate_outbound_ai_endpoint(
        "https://llm.example.test/v1/",
        allowed_cidrs=["10.0.0.0/8"],
    ) == "https://llm.example.test/v1"

    for unsafe in (
        "http://llm.example.test",
        "https://user:password@llm.example.test",
        "https://llm.example.test?token=secret",
        "https://llm.example.test/#fragment",
    ):
        with pytest.raises(UnsafeAIEndpointError):
            validate_outbound_ai_endpoint(unsafe)

    answers = iter([_dns_result("93.184.216.34"), _dns_result("127.0.0.1")])
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: next(answers))
    assert validate_outbound_ai_endpoint("https://rebind.example.test") == "https://rebind.example.test"
    with pytest.raises(UnsafeAIEndpointError, match="private or reserved"):
        validate_outbound_ai_endpoint("https://rebind.example.test")


async def test_outbound_response_reader_stops_at_the_hard_size_cap() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, content=b"x" * 65)
    ))
    try:
        with pytest.raises(ValueError, match="exceeded"):
            await bounded_ai_request(client, "GET", "https://provider.example.test/models", maximum_bytes=64)
    finally:
        await client.aclose()


async def test_outbound_response_reader_decodes_compressed_provider_body_once() -> None:
    payload = b'{"status":"completed","output":[]}'
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            content=gzip.compress(payload),
            headers={
                "Content-Encoding": "gzip",
                "Content-Type": "application/json",
                "X-Provider-Request-Id": "response-compressed",
            },
        )
    ))
    try:
        response = await bounded_ai_request(
            client,
            "GET",
            "https://provider.example.test/responses/response-compressed",
        )
    finally:
        await client.aclose()

    assert response.json() == {"status": "completed", "output": []}
    assert response.headers["x-provider-request-id"] == "response-compressed"
    assert "content-encoding" not in response.headers
    assert int(response.headers["content-length"]) == len(payload)


async def test_outbound_response_reader_caps_decoded_compressed_body() -> None:
    payload = b"x" * 10_000
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            content=gzip.compress(payload),
            headers={"Content-Encoding": "gzip"},
        )
    ))
    try:
        with pytest.raises(ValueError, match="exceeded"):
            await bounded_ai_request(
                client,
                "GET",
                "https://provider.example.test/responses/large-compressed",
                maximum_bytes=1024,
            )
    finally:
        await client.aclose()


async def test_connection_probe_redacts_provider_bodies_and_credentials() -> None:
    secret = "provider-key-that-must-not-leak"
    connection = OrganizationAIProviderConnection(
        provider="openai",
        encrypted_api_key=encrypt_provider_credential(secret),
    )
    platform = AIPlatformConfiguration(
        singleton_key="platform",
        organization_byok_enabled=True,
        organization_byok_provider_types=["openai"],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _request: httpx.Response(401, json={"error": f"invalid {secret}"})
    ))
    try:
        with pytest.raises(OrganizationAIError) as rejected:
            await probe_organization_model(connection, "gpt-test", platform, client=client)
    finally:
        await client.aclose()
    assert "HTTP 401" in str(rejected.value)
    assert secret not in str(rejected.value)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_all_organization_provider_probes_use_strict_structured_output(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: _dns_result("93.184.216.34"))
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content)
        if provider == "openai":
            assert request.headers["authorization"] == "Bearer provider-secret"
            assert payload["text"]["format"]["type"] == "json_schema"
            assert payload["text"]["format"]["strict"] is True
            return httpx.Response(200, json={
                "id": "resp-probe",
                "output": [{"content": [{"type": "output_text", "text": '{"ok":true}'}]}],
            })
        if provider == "anthropic":
            assert request.headers["x-api-key"] == "provider-secret"
            assert payload["output_config"]["format"]["type"] == "json_schema"
            return httpx.Response(200, json={"content": [{"type": "text", "text": '{"ok":true}'}]})
        if provider == "google_gemini":
            assert request.headers["x-goog-api-key"] == "provider-secret"
            assert payload["generationConfig"]["responseMimeType"] == "application/json"
            assert payload["generationConfig"]["responseJsonSchema"]["additionalProperties"] is False
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]})
        assert request.headers["api-key" if provider == "azure_openai" else "authorization"] == (
            "provider-secret" if provider == "azure_openai" else "Bearer provider-secret"
        )
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

    endpoint = "https://azure.example.test" if provider == "azure_openai" else "https://custom.example.test"
    connection = OrganizationAIProviderConnection(
        provider=provider,
        encrypted_api_key=encrypt_provider_credential("provider-secret"),
        endpoint_url=endpoint if provider in {"azure_openai", "custom_openai_compatible"} else "",
    )
    platform = AIPlatformConfiguration(
        singleton_key="platform",
        organization_byok_enabled=True,
        organization_byok_provider_types=PROVIDERS,
        custom_ai_endpoints_enabled=True,
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        result = await probe_organization_model(connection, "model-test", platform, client=client)
    finally:
        await client.aclose()
    assert result["status"] == "healthy"
    assert len(requests) == 1
    assert "provider-secret" not in json.dumps(result)
    assert requests[0].url.path.endswith(
        "/openai/v1/chat/completions" if provider == "azure_openai"
        else "/v1/chat/completions" if provider == "custom_openai_compatible"
        else "/responses" if provider == "openai"
        else "/messages" if provider == "anthropic"
        else ":generateContent"
    )


@pytest.mark.parametrize("provider", ["openai", "anthropic", "google_gemini", "custom_openai_compatible"])
async def test_model_discovery_is_non_selecting_and_parses_each_provider(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: _dns_result("93.184.216.34"))

    async def handler(_request: httpx.Request) -> httpx.Response:
        if provider == "google_gemini":
            return httpx.Response(200, json={"models": [{
                "name": "models/gemini-test",
                "displayName": "Gemini test",
                "supportedGenerationMethods": ["generateContent"],
            }]})
        return httpx.Response(200, json={"data": [{"id": f"{provider}-test", "display_name": "Discovered model"}]})

    connection = OrganizationAIProviderConnection(
        provider=provider,
        encrypted_api_key=encrypt_provider_credential("provider-secret"),
        endpoint_url="https://custom.example.test" if provider == "custom_openai_compatible" else "",
    )
    platform = AIPlatformConfiguration(
        singleton_key="platform",
        organization_byok_enabled=True,
        organization_byok_provider_types=PROVIDERS,
        custom_ai_endpoints_enabled=True,
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        discovered = await discover_organization_models(connection, platform, client=client)
    finally:
        await client.aclose()
    assert len(discovered) == 1
    assert discovered[0]["model_id"] == ("gemini-test" if provider == "google_gemini" else f"{provider}-test")
    assert "is_enabled" not in discovered[0]
    assert discovered[0]["capability_source"].endswith("no_reasoning_metadata") or discovered[0]["capability_source"].endswith("unavailable")


def _runtime_lease() -> dict:
    return {
        "run": {
            "id": "11111111-1111-1111-1111-111111111111",
            "attempt": 1,
            "title": "Review the architecture",
            "instructions": "Return a bounded architecture review.",
            "credit_budget": 25,
            "checkpoint": {"chat_mode": "agent"},
        },
        "project_context": {"project": {"id": "project-1", "name": "Architecture"}},
        "vision_attachments": [],
    }


@pytest.mark.parametrize("provider", ["azure_openai", "custom_openai_compatible"])
async def test_openai_compatible_runtime_executes_strict_schema_and_parses_usage(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: _dns_result("93.184.216.34"))
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content)
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        assert payload["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
        return httpx.Response(200, json={
            "id": "runtime-request-1",
            "model": "deployment-a",
            "choices": [{"message": {"content": json.dumps({
                "summary": "Architecture reviewed.",
                "clarification": None,
                "plan": None,
                "proposal": None,
            })}}],
            "usage": {
                "prompt_tokens": 1_200,
                "completion_tokens": 100,
                "prompt_tokens_details": {"cached_tokens": 200},
            },
        })

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    runtime = OpenAICompatibleChatProvider(
        provider=provider,
        api_key="secret",
        endpoint_url="https://runtime.example.test",
        model_name="deployment-a",
        timeout_seconds=30,
        client=client,
    )
    heartbeats: list[tuple[dict, int, str]] = []

    async def heartbeat(checkpoint, progress, message):
        heartbeats.append((checkpoint, progress, message))

    try:
        result = await runtime.execute(_runtime_lease(), heartbeat)
    finally:
        await client.aclose()
    assert result.result["summary"] == "Architecture reviewed."
    assert result.proposal is None
    assert result.usage_reports[0]["input_tokens"] == 1_200
    assert result.usage_reports[0]["cached_input_tokens"] == 200
    assert requests[0].url.path.endswith(
        "/openai/v1/chat/completions" if provider == "azure_openai" else "/v1/chat/completions"
    )
    assert heartbeats[-1][1] == 80


async def test_gemini_runtime_executes_json_schema_and_parses_usage() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content)
        generation = payload["generationConfig"]
        assert generation["responseMimeType"] == "application/json"
        assert generation["responseJsonSchema"]["additionalProperties"] is False
        return httpx.Response(200, headers={"x-request-id": "gemini-request-1"}, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "summary": "Gemini reviewed the project.",
                "clarification": None,
                "plan": None,
                "proposal": None,
            })}]}}],
            "usageMetadata": {
                "promptTokenCount": 900,
                "candidatesTokenCount": 80,
                "cachedContentTokenCount": 100,
            },
        })

    client = httpx.AsyncClient(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        transport=httpx.MockTransport(handler),
    )
    runtime = GeminiGenerateContentProvider(
        "secret", "gemini-test", timeout_seconds=30, client=client,
    )

    async def heartbeat(_checkpoint, _progress, _message):
        return None

    try:
        result = await runtime.execute(_runtime_lease(), heartbeat)
    finally:
        await client.aclose()
    assert result.result["summary"] == "Gemini reviewed the project."
    assert result.usage_reports[0]["provider_request_id"] == "gemini-request-1"
    assert result.usage_reports[0]["output_tokens"] == 80
    assert requests[0].url.path.endswith("/models/gemini-test:generateContent")
