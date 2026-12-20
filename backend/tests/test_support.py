from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.ai_provider_credentials import encrypt_provider_credential
from app.database import SessionLocal
from app.models import (
    AIModelCatalogEntry,
    AIModelPricing,
    AIPlatformConfiguration,
    AIProviderConfiguration,
    User,
)
from app.schemas import SupportAssistantRequest, SupportTicketRefinementRequest
from app.support_assistant import answer_support_question, guide_response, refine_support_ticket


async def seed_support_provider() -> None:
    async with SessionLocal() as session:
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai"
        ))
        if provider is None:
            provider = AIProviderConfiguration(provider="openai")
            session.add(provider)
        provider.encrypted_api_key = encrypt_provider_credential("support-provider-fixture")
        provider.is_active = True
        provider.is_default = True
        provider.default_model_name = "gpt-5.6-luna"
        provider.support_model_name = "gpt-5.6-luna"
        for model_name in ("gpt-5.6-luna", "gpt-5.6-terra"):
            session.add(AIModelCatalogEntry(
                provider="openai",
                model_id=model_name,
                display_name=model_name,
                status="approved",
                source="support_fixture",
                is_available=True,
                supported_reasoning_efforts=["low", "medium", "high"],
                default_reasoning_effort="medium",
            ))
            session.add(AIModelPricing(
                provider="openai",
                model_id=model_name,
                service_tier="standard",
                rates={"input_uncached": "1", "cache_read_input": "0.1", "output": "5"},
                currency="USD",
                source="support_fixture",
                effective_from=datetime.now(timezone.utc) - timedelta(days=1),
                is_active=True,
            ))
        await session.commit()


async def test_support_assistant_is_available_on_public_home_and_in_product(client, auth):
    anonymous = await client.post(
        "/api/v1/support/assistant",
        json={"message": "How do versions work?"},
    )
    assert anonymous.status_code == 200
    assert anonymous.json()["mode"] in {"ai", "product_guide"}
    assert anonymous.json()["response"]

    response = await client.post(
        "/api/v1/support/assistant",
        headers=auth,
        json={
            "message": "How do versions and releases work?",
            "conversation_history": [],
            "page_context": {"surface": "project_editor", "path": "/projects/p/boards/b"},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] in {"ai", "product_guide"}
    assert body["response"]
    assert isinstance(body["suggest_ticket"], bool)

    ticket_draft = await client.post(
        "/api/v1/support/assistant/ticket-draft",
        headers=auth,
        json={
            "intent": "support",
            "message": "Help me raise a ticket",
            "conversation_history": [],
            "page_context": {"surface": "mission_control", "path": "/projects"},
        },
    )
    assert ticket_draft.status_code == 200, ticket_draft.text
    assert ticket_draft.json()["ready"] is False
    assert ticket_draft.json()["response"].endswith("?")


async def test_support_assistant_uses_the_administered_platform_support_model(client, auth, monkeypatch):
    selected_models: list[str] = []

    async def capture_model(
        _payload,
        *,
        model_name: str,
        provider_enabled: bool = True,
        provider: str,
        api_key: str,
        reasoning_effort: str | None,
    ):
        assert provider_enabled is True
        assert provider == "openai"
        assert api_key
        assert reasoning_effort == "low"
        selected_models.append(model_name)
        return {"response": f"Answered by {model_name}", "mode": "ai", "suggest_ticket": False}

    monkeypatch.setattr("app.routers.support.answer_support_question", capture_model)
    await seed_support_provider()

    first = await client.post("/api/v1/support/assistant", json={"message": "How do versions work?"})
    assert first.status_code == 200, first.text
    assert selected_models == ["gpt-5.6-luna"]

    async with SessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert admin is not None
        admin.is_platform_admin = True
        await session.commit()

    updated = await client.put(
        "/api/v1/admin/ai/providers/openai",
        headers=auth,
        json={
            "is_active": True,
            "is_default": True,
            "default_model_name": "gpt-5.6-luna",
            "support_model_name": "gpt-5.6-terra",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["support_model_name"] == "gpt-5.6-terra"
    assert updated.json()["default_model_name"] == "gpt-5.6-luna"

    second = await client.post("/api/v1/support/assistant", json={"message": "How does billing work?"})
    assert second.status_code == 200, second.text
    assert selected_models == ["gpt-5.6-luna", "gpt-5.6-terra"]

    rejected = await client.put(
        "/api/v1/admin/ai/providers/openai",
        headers=auth,
        json={
            "is_active": True,
            "is_default": True,
            "default_model_name": "gpt-5.6-luna",
            "support_model_name": "unapproved-expensive-model",
        },
    )
    assert rejected.status_code == 422

    async with SessionLocal() as session:
        config = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
        assert config is not None
        assert config.support_model_name == "gpt-5.6-terra"


async def test_support_prompt_asks_vague_questions_to_be_refined(monkeypatch):
    request_body: dict = {}

    class ProviderResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Which part of the canvas do you need help with?"}]}]}

    class ProviderClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, _path, *, json):
            request_body.update(json)
            return ProviderResponse()

    monkeypatch.setattr("app.support_assistant.httpx.AsyncClient", ProviderClient)
    result = await answer_support_question(
        SupportAssistantRequest(message="help"),
        model_name="gpt-5.6-luna",
        api_key="test-key",
        reasoning_effort="low",
    )

    assert result["response"].startswith("Which part")
    assert request_body["model"] == "gpt-5.6-luna"
    assert request_body["reasoning"] == {"effort": "low"}
    developer_prompt = request_body["input"][0]["content"]
    assert "exactly one short clarifying question" in developer_prompt
    assert "do not recommend escalation yet" in developer_prompt
    assert "need a little more detail" in guide_response("help")
    assert "need a little more detail" in guide_response("billing")
    assert "need a little more detail" in guide_response("version")


async def test_support_assistant_uses_anthropic_messages_without_inventing_effort(monkeypatch):
    request_body: dict = {}
    request_path = ""

    class ProviderResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"content": [{"type": "text", "text": "Open Versions, then choose Save version."}]}

    class ProviderClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, path, *, json):
            nonlocal request_path
            request_path = path
            request_body.update(json)
            return ProviderResponse()

    monkeypatch.setattr("app.support_assistant.httpx.AsyncClient", ProviderClient)
    result = await answer_support_question(
        SupportAssistantRequest(message="How do I save a version?"),
        provider="anthropic",
        model_name="claude-haiku-4-5-20251001",
        api_key="test-key",
        reasoning_effort=None,
    )

    assert result["mode"] == "ai"
    assert request_path == "/messages"
    assert request_body["model"] == "claude-haiku-4-5-20251001"
    assert "system" in request_body
    assert "output_config" not in request_body


async def test_support_page_documentation_is_resolved_from_the_current_route():
    mission_control = guide_response(
        "What can I do on this page?",
        {"surface": "application", "path": "/projects"},
    )
    editor = guide_response(
        "What can I do on this page?",
        {"surface": "application", "path": "/projects/project-1/boards/board-1"},
    )

    assert "project index" in mission_control
    assert "portfolio" in mission_control
    assert "project editor" in editor
    assert "versions" in editor


async def test_guided_ticket_fallback_clarifies_then_returns_a_validated_draft():
    first = await refine_support_ticket(
        SupportTicketRefinementRequest(
            intent="support",
            message="Help me raise a ticket",
            page_context={"surface": "mission_control", "path": "/projects"},
        ),
        model_name="gpt-5.6-luna",
        provider_enabled=False,
    )
    assert first["ready"] is False
    assert first["cancelled"] is False
    assert first["response"].endswith("?")

    second = await refine_support_ticket(
        SupportTicketRefinementRequest(
            intent="support",
            message=(
                "The review panel stays loading and blocks our release; "
                "I expected it to create the review request."
            ),
            conversation_history=[
                {"role": "user", "content": "Help me raise a ticket"},
                {"role": "assistant", "content": first["response"]},
            ],
            page_context={"surface": "project_editor", "path": "/projects/p/boards/b"},
        ),
        model_name="gpt-5.6-luna",
        provider_enabled=False,
    )
    assert second["ready"] is True
    assert second["ticket_data"]["priority"] == "high"
    assert second["ticket_data"]["subject"].startswith("The review panel")
    assert "Page: /projects/p/boards/b" in second["ticket_data"]["description"]


async def test_guided_ticket_provider_returns_structured_data_without_duplicating_the_current_turn(monkeypatch):
    request_body: dict = {}

    class ProviderResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"output": [{"type": "message", "content": [{
                "type": "output_text",
                "text": '{"ready": true, "subject": "Review is blocked", "priority": "invalid", "description": "The review action remains stuck."}',
            }]}]}

    class ProviderClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, _path, *, json):
            request_body.update(json)
            return ProviderResponse()

    monkeypatch.setattr("app.support_assistant.httpx.AsyncClient", ProviderClient)
    message = "The review action is stuck, but I expected it to open."
    result = await refine_support_ticket(
        SupportTicketRefinementRequest(
            message=message,
            conversation_history=[{"role": "user", "content": message}],
            page_context={"surface": "project_editor", "path": "/projects/p/boards/b"},
        ),
        model_name="gpt-5.6-luna",
        api_key="test-key",
        reasoning_effort="low",
    )

    assert result["ready"] is True
    assert result["ticket_data"]["priority"] == "normal"
    user_messages = [item for item in request_body["input"] if item["role"] == "user"]
    assert user_messages == [{"role": "user", "content": message}]
    assert "exactly ONE short follow-up question" in request_body["input"][0]["content"]


async def test_disabled_platform_ai_keeps_public_support_off_the_provider(client, monkeypatch):
    async with SessionLocal() as session:
        config = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
        assert config is None

    first = await client.post("/api/v1/support/assistant", json={"message": "How does billing work?"})
    assert first.status_code == 200, first.text

    async with SessionLocal() as session:
        config = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
        assert config is not None
        config.is_enabled = False
        await session.commit()

    class ProviderMustNotBeCalled:
        def __init__(self, **_kwargs):
            raise AssertionError("Disabled platform AI must not call the support provider")

    monkeypatch.setattr("app.support_assistant.httpx.AsyncClient", ProviderMustNotBeCalled)
    response = await client.post(
        "/api/v1/support/assistant",
        json={"message": "How does billing work?"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "product_guide"
    assert response.json()["response"] == guide_response("How does billing work?")


async def test_unusable_database_provider_credential_keeps_support_on_static_fallback(
    client,
    monkeypatch,
):
    await seed_support_provider()
    async with SessionLocal() as session:
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai"
        ))
        assert provider is not None
        provider.encrypted_api_key = "not-a-valid-provider-ciphertext"
        await session.commit()

    class ProviderMustNotBeCalled:
        def __init__(self, **_kwargs):
            raise AssertionError("An unusable DB credential must not reach a provider")

    monkeypatch.setattr("app.support_assistant.httpx.AsyncClient", ProviderMustNotBeCalled)
    response = await client.post(
        "/api/v1/support/assistant",
        json={"message": "How do versions work?"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "product_guide"
    assert response.json()["response"] == guide_response("How do versions work?")


async def test_guided_ticket_priority_is_persisted_and_listed_in_my_cases(client, auth):
    organization_id = (await client.get("/api/v1/organizations", headers=auth)).json()[0]["id"]
    created = await client.post(
        "/api/v1/support/tickets",
        headers=auth,
        json={
            "organization_id": organization_id,
            "subject": "Release workflow is blocked",
            "description": "The release action remains unavailable after approval.",
            "priority": "high",
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["priority"] == "high"
    listed = await client.get("/api/v1/support/tickets", headers=auth)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [created.json()["id"]]


async def test_support_ticket_privacy_history_and_platform_routing(client, auth):
    me = (await client.get("/api/v1/auth/me", headers=auth)).json()
    organizations = (await client.get("/api/v1/organizations", headers=auth)).json()
    organization_id = organizations[0]["id"]

    created = await client.post(
        "/api/v1/support/tickets",
        headers=auth,
        json={
            "organization_id": organization_id,
            "subject": "Version review is blocked",
            "description": "The review panel stays in a loading state after assigning an approver.",
        },
    )
    assert created.status_code == 201, created.text
    ticket = created.json()
    assert ticket["status"] == "open"
    assert ticket["priority"] == "normal"
    assert ticket["requester_email"] == "planner@example.com"
    assert [event["event_type"] for event in ticket["events"]] == ["created"]

    own = await client.get("/api/v1/support/tickets", headers=auth)
    assert [item["id"] for item in own.json()] == [ticket["id"]]

    other_registration = await client.post("/api/v1/auth/register", json={
        "email": "other@example.com",
        "password": "another-strong-password",
        "display_name": "Other User",
    })
    other_auth = {"Authorization": f"Bearer {other_registration.json()['access_token']}"}
    other_me = (await client.get("/api/v1/auth/me", headers=other_auth)).json()
    hidden = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=other_auth,
        json={"message": "I should not see this case."},
    )
    assert hidden.status_code == 404

    async with SessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert admin is not None
        admin.is_platform_admin = True
        await session.commit()

    routed = await client.patch(
        f"/api/v1/admin/support/tickets/{ticket['id']}",
        headers=auth,
        json={
            "status": "waiting_on_requester",
            "priority": "high",
            "assigned_to_id": other_me["id"],
        },
    )
    assert routed.status_code == 200, routed.text
    routed_body = routed.json()
    assert routed_body["status"] == "waiting_on_requester"
    assert routed_body["priority"] == "high"
    assert routed_body["assigned_to_id"] == other_me["id"]
    assert [event["event_type"] for event in routed_body["events"]] == [
        "created", "status_changed", "priority_changed", "assignment_changed",
    ]

    delegated = await client.get("/api/v1/support/tickets", headers=other_auth)
    assert [item["id"] for item in delegated.json()] == [ticket["id"]]
    delegated_reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=other_auth,
        json={"message": "I have taken ownership and started investigating."},
    )
    assert delegated_reply.status_code == 200, delegated_reply.text
    assert delegated_reply.json()["status"] == "waiting_on_requester"

    reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=auth,
        json={"message": "The issue occurs in Chrome and Firefox."},
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "open"
    assert [event["event_type"] for event in reply.json()["events"]][-2:] == [
        "comment", "status_changed",
    ]

    active = await client.get(
        "/api/v1/admin/support/tickets?status=active", headers=auth
    )
    assert active.status_code == 200, active.text
    assert [item["id"] for item in active.json()] == [ticket["id"]]

    closed = await client.patch(
        f"/api/v1/admin/support/tickets/{ticket['id']}",
        headers=auth,
        json={"status": "closed"},
    )
    assert closed.status_code == 200
    assert closed.json()["resolved_at"]
    refused = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=auth,
        json={"message": "A late reply."},
    )
    assert refused.status_code == 409

    admin_list = await client.get(
        "/api/v1/admin/support/tickets?status=closed", headers=auth
    )
    assert [item["id"] for item in admin_list.json()] == [ticket["id"]]


async def test_support_staff_can_email_a_reply_to_the_requester(client, auth, monkeypatch):
    created = await client.post(
        "/api/v1/support/tickets",
        headers=auth,
        json={
            "subject": "Approval service is unavailable",
            "description": "The approval service remains unavailable after refreshing the project.",
        },
    )
    assert created.status_code == 201, created.text
    ticket = created.json()

    staff_registration = await client.post("/api/v1/auth/register", json={
        "email": "support@example.com",
        "password": "another-strong-password",
        "display_name": "Support Operator",
    })
    staff_auth = {"Authorization": f"Bearer {staff_registration.json()['access_token']}"}
    async with SessionLocal() as session:
        staff = await session.scalar(select(User).where(User.email == "support@example.com"))
        assert staff is not None
        staff.is_platform_admin = True
        await session.commit()

    delivered: list[tuple[str, str, str]] = []

    async def capture_email(recipient: str, subject: str, text: str) -> None:
        delivered.append((recipient, subject, text))

    monkeypatch.setattr("app.routers.support.send_account_email", capture_email)
    reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=staff_auth,
        json={
            "message": "The service is restored. Please retry your approval.",
            "email_requester": True,
        },
    )

    assert reply.status_code == 200, reply.text
    assert len(delivered) == 1
    recipient, subject, text = delivered[0]
    assert recipient == "planner@example.com"
    assert ticket["id"][:8].upper() in subject
    assert "Approval service is unavailable" in subject
    assert "Support Operator replied" in text
    assert "The service is restored. Please retry your approval." in text
    assert "http://localhost:5173/projects" in text

    no_email_reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=staff_auth,
        json={"message": "This update is available in the case history only."},
    )
    assert no_email_reply.status_code == 200, no_email_reply.text
    assert len(delivered) == 1

    requester_reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=auth,
        json={"message": "Thank you."},
    )
    assert requester_reply.status_code == 200, requester_reply.text
    assert len(delivered) == 1

    async def fail_email(_recipient: str, _subject: str, _text: str) -> None:
        raise RuntimeError("SMTP is unavailable")

    monkeypatch.setattr("app.routers.support.send_account_email", fail_email)
    preserved_reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/comments",
        headers=staff_auth,
        json={
            "message": "This response must remain saved if email delivery fails.",
            "email_requester": True,
        },
    )
    assert preserved_reply.status_code == 200, preserved_reply.text
    assert preserved_reply.json()["events"][-1]["message"] == (
        "This response must remain saved if email delivery fails."
    )
