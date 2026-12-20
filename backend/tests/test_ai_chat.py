from __future__ import annotations

import asyncio
import base64
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import func, select

from app.config import settings
from app.database import SessionLocal
from app.models import AgentRun, Board, BpmnDefinition, ProjectChangeOperation, ProjectChangeProposal, ProjectDocument, ProjectVersion
from test_agent_runs import WORKER_HEADERS, WORKER_SECRET, create_project
from test_admin import make_fixture_user_platform_admin
from test_ai_orchestration_worker_runtime import pizza_refund_payload


async def test_obvious_failure_follow_up_is_answered_without_any_mutation_artifact(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Refunds"},
    )).json()
    conversation = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "agent", "active_board_id": board["id"]},
    )).json()
    mutation_turn = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "Create a BPMN process for pizza refunds", "credit_budget": 10},
    )
    assert mutation_turn.status_code == 201, mutation_turn.text
    run_id = mutation_turn.json()["messages"][-1]["agent_run"]["id"]
    lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "failure-follow-up-worker", "lease_seconds": 120},
    )).json()
    failed = await client.post(
        f"/api/v1/agent-worker/runs/{run_id}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "failed",
            "error": "BPMN_VALIDATION_FAILED: sequence flow target is missing",
            "retryable": False,
        },
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "failed"

    async with SessionLocal() as session:
        before = {
            "runs": int(await session.scalar(select(func.count(AgentRun.id))) or 0),
            "versions": int(await session.scalar(select(func.count(ProjectVersion.id))) or 0),
            "proposals": int(await session.scalar(select(func.count(ProjectChangeProposal.id))) or 0),
            "documents": int(await session.scalar(select(func.count(ProjectDocument.id))) or 0),
            "revision": int((await session.get(Board, UUID(board["id"]))).revision),
        }

    follow_up = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "What do you mean?", "credit_budget": 10},
    )
    assert follow_up.status_code == 201, follow_up.text
    messages = follow_up.json()["messages"]
    assistant = messages[-1]
    assert assistant["role"] == "assistant"
    assert assistant["status"] == "complete"
    assert assistant["agent_run"] is None
    assert "`AGENT_RUN_FAILED`" in assistant["content"]
    assert "sequence flow target is missing" in assistant["content"]
    assert "No project change was applied" in assistant["content"]

    async with SessionLocal() as session:
        after = {
            "runs": int(await session.scalar(select(func.count(AgentRun.id))) or 0),
            "versions": int(await session.scalar(select(func.count(ProjectVersion.id))) or 0),
            "proposals": int(await session.scalar(select(func.count(ProjectChangeProposal.id))) or 0),
            "documents": int(await session.scalar(select(func.count(ProjectDocument.id))) or 0),
            "revision": int((await session.get(Board, UUID(board["id"]))).revision),
        }
    assert after == before


async def test_pizza_refund_location_and_unsupported_style_follow_ups_target_preceding_artifact(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Pizza Operations"},
    )).json()
    conversation = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "agent", "active_board_id": board["id"]},
    )).json()
    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "Create a BPMN process for pizza refunds", "credit_budget": 10},
    )
    assert sent.status_code == 201, sent.text
    run_id = sent.json()["messages"][-1]["agent_run"]["id"]
    lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "pizza-refund-worker", "lease_seconds": 120},
    )).json()
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run_id}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Created the pizza refund BPMN process."},
            "change_set": {
                "summary": "Create the pizza refund BPMN process",
                "idempotency_key": f"pizza-refund-{run_id}",
                "operations": [{
                    "domain": "bpmn",
                    "operation": "create_bpmn_process_v2",
                    "summary": "Create Pizza refund process",
                    "payload": pizza_refund_payload(board["id"]),
                }],
            },
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed", completed.text
    async with SessionLocal() as session:
        proposal = await session.scalar(select(ProjectChangeProposal).where(
            ProjectChangeProposal.agent_run_id == UUID(run_id),
        ))
        operation = await session.scalar(select(ProjectChangeOperation).where(
            ProjectChangeOperation.proposal_id == proposal.id,
        ))
        process_id = str(operation.result["process_id"])
        assert int(await session.scalar(select(func.count(BpmnDefinition.id))) or 0) == 1
        assert int(await session.scalar(select(func.count(ProjectDocument.id))) or 0) == 0
        stable_before = {
            "runs": int(await session.scalar(select(func.count(AgentRun.id))) or 0),
            "versions": int(await session.scalar(select(func.count(ProjectVersion.id))) or 0),
            "proposals": int(await session.scalar(select(func.count(ProjectChangeProposal.id))) or 0),
            "revision": int((await session.get(Board, UUID(board["id"]))).revision),
        }

    located = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "Where was it created?", "credit_budget": 10},
    )
    assert located.status_code == 201, located.text
    location_answer = located.json()["messages"][-1]
    assert location_answer["agent_run"] is None
    assert "Pizza Operations" in location_answer["content"]
    assert board["id"] in location_answer["content"]
    assert process_id in location_answer["content"]
    assert f"/projects/{project['id']}/boards/{board['id']}" in location_answer["content"]

    unsupported = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "Make the edge labels white", "credit_budget": 10},
    )
    assert unsupported.status_code == 201, unsupported.text
    unsupported_answer = unsupported.json()["messages"][-1]
    assert unsupported_answer["agent_run"] is None
    assert "not a supported semantic mutation" in unsupported_answer["content"]
    assert "did not create a document" in unsupported_answer["content"]

    async with SessionLocal() as session:
        stable_after = {
            "runs": int(await session.scalar(select(func.count(AgentRun.id))) or 0),
            "versions": int(await session.scalar(select(func.count(ProjectVersion.id))) or 0),
            "proposals": int(await session.scalar(select(func.count(ProjectChangeProposal.id))) or 0),
            "revision": int((await session.get(Board, UUID(board["id"]))).revision),
        }
        assert int(await session.scalar(select(func.count(ProjectDocument.id))) or 0) == 0
    assert stable_after == stable_before


async def test_ai_chat_catalogue_and_policy_initialise_concurrently(client: AsyncClient, auth: dict[str, str]):
    project = await create_project(client, auth)
    catalogue, policy = await asyncio.gather(
        client.get(f"/api/v1/projects/{project['id']}/ai/models", headers=auth),
        client.get(f"/api/v1/projects/{project['id']}/ai/configuration", headers=auth),
    )
    assert catalogue.status_code == 200, catalogue.text
    assert policy.status_code == 200, policy.text
    assert catalogue.json()["default_model"]["model_name"] == policy.json()["model_name"]
    assert policy.json()["default_mode"] == "plan"
    assert policy.json()["billing"] == {
        "organization_id": project["organization_id"],
        "plan_key": "pro",
        "credit_limit": None,
        "credits_consumed": 0,
        "credits_reserved": 0,
        "credits_remaining": 10.0,
        "credit_balance_usd": 10.0,
        "credit_reserved_usd": 0.0,
        "can_manage_billing": True,
    }
    conversation = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={},
    )
    assert conversation.status_code == 201, conversation.text
    assert conversation.json()["mode"] == "plan"


async def test_ai_chat_persists_sessions_context_and_governed_agent_response(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    models = await client.get(f"/api/v1/projects/{project['id']}/ai/models", headers=auth)
    assert models.status_code == 200
    assert {item["model_name"] for item in models.json()["available_models"]} == {
        "gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-sol",
    }
    created = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={
            "mode": "guided", "model_name": "gpt-5.6-sol",
            "selected_skill_ids": ["delivery-planning", "unknown"],
        },
    )
    assert created.status_code == 201, created.text
    conversation = created.json()
    assert conversation["mode"] == "plan"
    assert conversation["selected_skill_ids"] == ["delivery-planning"]
    assert conversation["model_name"] == "gpt-5.6-sol"
    protected = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}",
        headers=auth,
        json={"context": {
            "ai_model_name": "unapproved-model",
            "plan_guidance_level": "high", "guided_planning_level": "low",
            "selected_node_ids": ["node-a"],
        }},
    )
    assert protected.status_code == 200
    assert protected.json()["model_name"] == "gpt-5.6-sol"
    assert protected.json()["context"]["ai_model_name"] == "gpt-5.6-sol"
    assert "plan_guidance_level" not in protected.json()["context"]
    assert "guided_planning_level" not in protected.json()["context"]

    document = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Release evidence", "content": "The release gate requires an accountable security owner."},
    )
    assert document.status_code == 201, document.text
    selected_document = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}", headers=auth,
        json={"context": {
            "selected_node_ids": ["node-a"],
            "selected_document_ids": [document.json()["id"]],
        }},
    )
    assert selected_document.status_code == 200, selected_document.text

    malware = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/uploads",
        headers=auth,
        json={
            "filename": "unsafe.txt", "mime_type": "text/plain",
            "content_base64": base64.b64encode(b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE").decode(),
        },
    )
    assert malware.status_code == 422
    assert "malware safety scan" in malware.json()["detail"]

    upload = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/uploads",
        headers=auth,
        json={
            "filename": "delivery-notes.md",
            "mime_type": "text/markdown",
            "content_base64": base64.b64encode(b"Launch depends on security approval.").decode(),
        },
    )
    assert upload.status_code == 201, upload.text
    assert upload.json()["scan_status"] == "clean"
    assert upload.json()["extraction_status"] == "text"
    assert upload.json()["content_preview"].startswith("Launch depends")
    assert upload.json()["expires_at"]

    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={
            "content": "Build a delivery plan and identify the critical path.",
            "attachment_ids": [upload.json()["id"]],
            "context": {"selected_node_ids": ["node-a", "node-b"]},
            "credit_budget": 10,
        },
    )
    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["title"].startswith("Build a delivery plan")
    assert [message["role"] for message in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["status"] == "queued"
    run = body["messages"][1]["agent_run"]
    assert run["conversation_id"] == conversation["id"]

    lease = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "chat-worker", "lease_seconds": 120},
    )
    assert lease.status_code == 200, lease.text
    leased = lease.json()
    assert leased["run"]["provider"] == "openai"
    assert leased["run"]["model_name"] == "gpt-5.6-sol"
    assert "Launch depends on security approval" in leased["run"]["instructions"]
    assert f"[upload:{upload.json()['id']}]" in leased["run"]["instructions"]
    assert f"[document:{document.json()['id']}]" in leased["run"]["instructions"]
    assert "The release gate requires an accountable security owner" in leased["run"]["instructions"]
    assert "Cite factual claims" in leased["run"]["instructions"]
    assert "Selected canvas node IDs: node-a, node-b" in leased["run"]["instructions"]
    assert "Act as a read-only planning partner" in leased["run"]["instructions"]
    assert "Plan guidance depth" not in leased["run"]["instructions"]

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"],
            "outcome": "completed",
            "result": {
                "summary": "Security approval is the critical-path dependency.",
                "clarification": {
                    "question": "Who should own the security approval?",
                    "options": [
                        {"label": "Security lead", "description": "Assign the accountable security lead."},
                        {"label": "Delivery lead", "description": "Keep approval within delivery ownership."},
                        {"label": "Joint approval", "description": "Require both security and delivery approval."},
                    ],
                    "recommended_option": 0,
                    "recommendation_reason": "The security lead has the relevant control accountability.",
                },
            },
        },
    )
    assert completed.status_code == 200, completed.text

    refreshed = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}", headers=auth
    )
    assistant = refreshed.json()["messages"][1]
    assert assistant["status"] == "complete"
    assert assistant["content"] == "Security approval is the critical-path dependency."
    assert assistant["clarification"]["recommended_option"] == 0
    assert len(assistant["clarification"]["options"]) == 3
    assert refreshed.json()["has_active_run"] is False
    history = await client.get(f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth)
    assert history.status_code == 200
    assert history.json()[0]["message_count"] == 2


async def test_ai_chat_resolves_the_board_visible_at_send_time(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    first = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Operations"},
    )
    second = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "New Board"},
    )
    assert first.status_code == 201 and second.status_code == 201
    board_a, board_b = first.json(), second.json()
    created = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "agent", "active_board_id": board_a["id"]},
    )
    conversation = created.json()

    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={
            "content": "Create an organisational chart for a pizza shop",
            "active_board_id": board_b["id"],
            "context": {"board_id": board_b["id"], "board_name": "New Board"},
            "credit_budget": 10,
        },
    )
    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["active_board_id"] == board_b["id"]
    assert body["context"]["board_target"] == {
        "kind": "current_board",
        "board_id": board_b["id"],
        "board_name": "New Board",
        "previous_board_id": board_a["id"],
        "previous_board_name": "Operations",
        "reason": "No explicit or provenance-backed alternative destination was requested; use the viewed board.",
        "evidence": ["current_board_default"],
    }

    lease = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "board-target-worker", "lease_seconds": 120},
    )
    assert lease.status_code == 200, lease.text
    leased = lease.json()
    assert leased["run"]["checkpoint"]["viewed_board_id"] == board_b["id"]
    assert leased["run"]["checkpoint"]["target_board_id"] == board_b["id"]
    assert leased["project_context"]["activeBoardSnapshot"]["board"]["id"] == board_b["id"]
    assert "previously used while viewing Operations" in leased["run"]["instructions"]


async def test_ai_chat_rejects_a_viewed_board_from_another_project(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    other_project = await create_project(client, auth)
    own_board = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Own board"},
    )).json()
    foreign_board = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": other_project["id"], "name": "Foreign board"},
    )).json()
    conversation = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "agent", "active_board_id": own_board["id"]},
    )).json()

    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={
            "content": "Create a chart here",
            "active_board_id": foreign_board["id"],
            "credit_budget": 5,
        },
    )
    assert sent.status_code == 422
    assert sent.json()["detail"] == "The selected board is not part of this project"

async def test_structured_plan_is_exposed_and_accepted_plan_is_grounded_in_agent_context(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    conversation = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={"mode": "plan"},
    )).json()
    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": "Plan a pizza sales BPMN.", "credit_budget": 10},
    )
    plan_run = sent.json()["messages"][-1]["agent_run"]
    leased = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "structured-plan-worker", "lease_seconds": 120},
    )).json()
    plan = {
        "title": "Pizza sales BPMN",
        "objective": "Create a complete order-to-delivery process.",
        "steps": [
            {
                "title": "Create the lanes",
                "description": "Add customer, counter, kitchen, and delivery participants.",
                "acceptance_checks": ["Every activity has an owner."],
            },
            {
                "title": "Connect the workflow",
                "description": "Model order, payment, preparation, dispatch, and completion.",
                "acceptance_checks": ["The happy path reaches an end event."],
            },
        ],
        "dependencies": ["Use the active project board."],
        "risks": ["Exception flows may require a follow-up."],
        "acceptance_criteria": ["The BPMN can be followed from order to completion."],
    }
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{plan_run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"],
            "outcome": "completed",
            "result": {"summary": "The implementation plan is ready.", "plan": plan},
        },
    )
    assert completed.status_code == 200, completed.text

    refreshed = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}",
        headers=auth,
    )
    assistant = refreshed.json()["messages"][-1]
    assert assistant["plan"] == plan

    switched = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}",
        headers=auth,
        json={"mode": "agent", "context": {"accepted_plan_run_id": plan_run["id"]}},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["mode"] == "agent"
    implementation = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={
            "content": "Implement the accepted plan.",
            "context": {"accepted_plan_run_id": plan_run["id"]},
            "credit_budget": 10,
        },
    )
    assert implementation.status_code == 201, implementation.text
    implementation_lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "accepted-plan-agent", "lease_seconds": 120},
    )).json()
    assert implementation_lease["run"]["checkpoint"]["context"]["accepted_plan_run_id"] == plan_run["id"]
    assert implementation_lease["run"]["checkpoint"]["chat_mode"] == "agent"
    assert implementation_lease["run"]["checkpoint"]["conversation_mode"] == "agent"
    assert implementation_lease["run"]["checkpoint"]["turn_route"] is None
    assert "The user explicitly accepted this structured Plan" in implementation_lease["run"]["instructions"]
    assert "Pizza sales BPMN" in implementation_lease["run"]["instructions"]


async def test_ai_chat_rejects_models_outside_the_platform_catalogue(client: AsyncClient, auth: dict[str, str]):
    project = await create_project(client, auth)
    rejected = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth,
        json={"model_name": "unapproved-model"},
    )
    assert rejected.status_code == 422


async def test_project_ai_model_skill_context_and_write_policies_are_enforced(client: AsyncClient, auth: dict[str, str]):
    project = await create_project(client, auth)
    policy = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/configuration", headers=auth,
        json={
            "allowed_modes": ["advisor", "agent"], "default_mode": "advisor",
            "allowed_model_names": ["gpt-5.6-terra"], "allowed_skill_ids": ["governance-readiness"],
            "context_policy": "project_only", "write_policy": "read_only",
        },
    )
    assert policy.status_code == 200, policy.text
    assert policy.json()["allowed_modes"] == ["advisor"]
    assert policy.json()["effective_model_names"] == ["gpt-5.6-terra"]
    assert policy.json()["context_policy"] == "project_only"
    assert policy.json()["write_policy"] == "read_only"

    models = await client.get(f"/api/v1/projects/{project['id']}/ai/models", headers=auth)
    assert [model["model_name"] for model in models.json()["available_models"]] == ["gpt-5.6-terra"]
    skills = await client.get(f"/api/v1/projects/{project['id']}/ai/skills", headers=auth)
    assert [skill["id"] for skill in skills.json()] == ["governance-readiness"]
    assert (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth,
        json={"mode": "agent", "model_name": "gpt-5.6-terra"},
    )).status_code == 422
    assert (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth,
        json={"mode": "advisor", "model_name": "gpt-5.6-sol"},
    )).status_code == 422
    allowed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth,
        json={"mode": "advisor", "model_name": "gpt-5.6-terra", "selected_skill_ids": ["delivery-planning", "governance-readiness"]},
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["selected_skill_ids"] == ["governance-readiness"]


async def test_ai_chat_sessions_are_private_to_their_creator(client: AsyncClient, auth: dict[str, str]):
    project = await create_project(client, auth)
    conversation = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth, json={}
    )).json()
    other = await client.post("/api/v1/auth/register", json={
        "email": "other@example.com", "password": "another-strong-password", "display_name": "Other",
    })
    other_auth = {"Authorization": f"Bearer {other.json()['access_token']}"}
    denied = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}", headers=other_auth
    )
    assert denied.status_code == 404


async def test_advisor_mode_is_server_enforced_and_chat_history_is_paginated(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    first = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth,
        json={"title": "First advisor session", "mode": "advisor"},
    )).json()
    second = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth,
        json={"title": "Second advisor session", "mode": "advisor"},
    )).json()

    first_page = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations?limit=1&offset=0", headers=auth,
    )
    second_page = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations?limit=1&offset=1", headers=auth,
    )
    assert first_page.status_code == second_page.status_code == 200
    assert first_page.json()[0]["id"] == second["id"]
    assert second_page.json()[0]["id"] == first["id"]

    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{second['id']}/messages",
        headers=auth,
        json={"content": "Make this project change for me.", "credit_budget": 10},
    )
    assert sent.status_code == 201, sent.text
    run_id = sent.json()["messages"][-1]["agent_run"]["id"]

    newest = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations/{second['id']}?message_limit=1&message_offset=0",
        headers=auth,
    )
    older = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations/{second['id']}?message_limit=1&message_offset=1",
        headers=auth,
    )
    assert newest.json()["message_count"] == 2
    assert newest.json()["messages_has_more"] is True
    assert newest.json()["messages"][0]["role"] == "assistant"
    assert older.json()["messages_has_more"] is False
    assert older.json()["messages"][0]["role"] == "user"

    leased = (await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "advisor-policy-worker", "lease_seconds": 120},
    )).json()
    heartbeat = await client.post(
        f"/api/v1/agent-worker/runs/{run_id}/heartbeat", headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"], "progress": 50,
            "checkpoint": {"phase": "drafting"}, "message": "Draft prepared",
            "provider": "test-provider", "model_name": "test-model", "lease_seconds": 120,
        },
    )
    assert heartbeat.status_code == 200, heartbeat.text
    assert heartbeat.json()["checkpoint"]["chat_mode"] == "advisor"

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run_id}/complete", headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"], "outcome": "completed",
            "result": {"summary": "I recommend an accountable owner."},
            "proposal": {
                "operation": "create_model_object", "summary": "Attempted advisor mutation",
                "payload": {"name": "Should not exist", "object_type": "system", "metadata": {}},
                "idempotency_key": "advisor-mutation-must-not-exist",
            },
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["proposal_id"] is None
    assert completed.json()["result"]["proposal_ignored"] is True
    assert any(event["event_type"] == "agent_run.read_only_proposal_ignored" for event in completed.json()["events"])
    proposals = await client.get(f"/api/v1/projects/{project['id']}/change-proposals", headers=auth)
    assert proposals.json() == []


async def test_agent_chat_returns_the_automatically_applied_change_payload(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    conversation = (await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth, json={"mode": "agent"},
    )).json()
    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth, json={"content": "Add a security control.", "credit_budget": 10},
    )
    run_id = sent.json()["messages"][-1]["agent_run"]["id"]
    leased = (await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "proposal-presentation-worker", "lease_seconds": 120},
    )).json()
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run_id}/complete", headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"], "outcome": "completed",
            "result": {"summary": "A security control was added."},
            "proposal": {
                "operation": "create_model_object", "summary": "Add accountable security control",
                "payload": {"name": "Security approval", "object_type": "control", "metadata": {}},
                "idempotency_key": "agent-security-control",
            },
        },
    )
    assert completed.status_code == 200, completed.text

    refreshed = await client.get(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}", headers=auth,
    )
    assistant = refreshed.json()["messages"][-1]
    assert assistant["status"] == "complete"
    assert assistant["agent_run"]["proposal_id"]
    assert assistant["agent_run"]["status"] == "completed"
    assert assistant["agent_run"]["proposal"]["status"] == "applied"
    assert assistant["agent_run"]["result"]["applied_version_id"]
    assert assistant["agent_run"]["proposal"]["summary"] == "Add accountable security control"
    assert assistant["agent_run"]["proposal"]["payload"]["name"] == "Security approval"


async def test_platform_and_project_ai_admin_are_scoped_and_custom_skills_feed_chat(
    client: AsyncClient, auth: dict[str, str]
):
    project = await create_project(client, auth)
    denied = await client.get("/api/v1/admin/ai/configuration", headers=auth)
    assert denied.status_code == 403
    await make_fixture_user_platform_admin()

    platform = await client.patch("/api/v1/admin/ai/configuration", headers=auth, json={
        "model_name": "gpt-5.6-terra", "reasoning_effort": "medium", "max_credit_budget": 80,
    })
    assert platform.status_code == 200, platform.text
    assert platform.json()["model_name"] == "gpt-5.6-terra"
    assert "credential_configured" in platform.json()

    project_config = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/configuration", headers=auth,
        json={"allowed_modes": ["advisor", "agent"], "default_mode": "advisor", "max_credit_budget": 40},
    )
    assert project_config.status_code == 200, project_config.text
    assert project_config.json()["max_credit_budget"] == 40

    skill = await client.post(f"/api/v1/projects/{project['id']}/ai/custom-skills", headers=auth, json={
        "scope": "project", "name": "Security gate", "description": "Review delivery security gates.",
        "instructions": "Require an accountable owner and evidence for every security approval gate.",
    })
    assert skill.status_code == 201, skill.text
    catalogue = await client.get(f"/api/v1/projects/{project['id']}/ai/skills", headers=auth)
    assert any(item["id"] == skill.json()["id"] and item["custom"] for item in catalogue.json())

    blocked = await client.post(f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth, json={
        "mode": "planning",
    })
    assert blocked.status_code == 422
    created = await client.post(f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth, json={
        "mode": "agent", "selected_skill_ids": [skill.json()["id"]],
    })
    assert created.status_code == 201
    assert created.json()["selected_skill_ids"] == [skill.json()["id"]]
