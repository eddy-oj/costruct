from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.entitlements import provider_usage_cost
from app.models import (
    AIConversation,
    AIMessage,
    AIModelCatalogEntry,
    AIModelPricing,
    AIProviderConfiguration,
    AgentRun,
    AgentRunStep,
    Board,
    CanvasNode,
    CreditBalance,
    CreditReservation,
    OrganizationMembership,
    Organization,
    Project,
    ProjectChangeProposal,
    ProjectMembership,
)

WORKER_SECRET = "test-worker-secret-with-more-than-thirty-two-characters"
WORKER_HEADERS = {"X-Costruct-Worker-Secret": WORKER_SECRET}


async def test_provider_usage_cost_supports_original_wildcard_model_rates() -> None:
    async with SessionLocal() as session:
        session.add(AIModelPricing(
            provider="openai", model_id="*", service_tier="standard",
            rates={"input_uncached": "1", "cache_read_input": "0.5", "output": "2"},
            effective_from=datetime.now(timezone.utc) - timedelta(days=1), source="test",
        ))
        await session.flush()
        cost = await provider_usage_cost(session, SimpleNamespace(
            provider="openai", model_name="new-model", input_tokens=1_000_000,
            cached_input_tokens=200_000, output_tokens=100_000,
        ))
    assert cost == Decimal("1.100000")


async def seed_test_ai_catalogue(session) -> None:
    provider = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == "openai",
    ))
    if provider is None:
        provider = AIProviderConfiguration(
            provider="openai",
            is_active=True,
            is_default=True,
            default_model_name="gpt-5.6-luna",
            support_model_name="gpt-5.6-luna",
        )
        session.add(provider)
    else:
        provider.is_active = True
        provider.is_default = True
        provider.default_model_name = "gpt-5.6-luna"
    for model_name in ("gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-sol"):
        entry = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.model_id == model_name,
        ))
        if entry is None:
            session.add(AIModelCatalogEntry(
                provider="openai",
                model_id=model_name,
                display_name=model_name,
                status="approved",
                source="test_fixture",
                is_available=True,
                supported_reasoning_efforts=[
                    "none", "low", "medium", "high", "xhigh", "max",
                ],
                default_reasoning_effort="medium",
                capability_source="test_fixture",
            ))


async def enable_test_ai_catalogue() -> None:
    async with SessionLocal() as session:
        await seed_test_ai_catalogue(session)
        await session.commit()


async def enable_agent_credits(project_id: str) -> None:
    async with SessionLocal() as session:
        project = await session.get(Project, UUID(project_id))
        assert project is not None
        organization = await session.get(Organization, project.organization_id)
        assert organization is not None
        organization.plan_key = "pro"
        organization.plan_source = "manual"
        balance = await session.scalar(select(CreditBalance).where(CreditBalance.organization_id == organization.id))
        assert balance is not None
        balance.balance = Decimal("10")
        pricing = await session.scalar(select(AIModelPricing).where(
            AIModelPricing.provider == "test-provider", AIModelPricing.model_id == "test-model",
        ))
        if not pricing:
            session.add(AIModelPricing(
                provider="test-provider", model_id="test-model", service_tier="standard",
                rates={"input_uncached": "1", "cache_read_input": "0.5", "output": "2"},
                effective_from=datetime.now(timezone.utc) - timedelta(days=1), source="test",
            ))
        await seed_test_ai_catalogue(session)
        await session.commit()


async def create_project(
    client: AsyncClient,
    auth: dict[str, str],
    *,
    ai_enabled: bool = True,
) -> dict:
    response = await client.post(
        "/api/v1/projects", headers=auth,
        json={"name": "Agent project", "description": "Governed automation"},
    )
    assert response.status_code == 201, response.text
    project = response.json()
    if ai_enabled:
        await enable_agent_credits(project["id"])
    return project


async def create_run(
    client: AsyncClient,
    auth: dict[str, str],
    project_id: str,
    *,
    title: str = "Map the target architecture",
    max_attempts: int = 3,
    credit_budget: int = 25,
) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/agent-runs", headers=auth,
        json={
            "title": title,
            "instructions": "Inspect the project and propose a reusable target system item.",
            "max_attempts": max_attempts,
            "credit_budget": credit_budget,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_new_board_reference_creates_board_and_content_atomically(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    run = await create_run(client, auth, project["id"])
    lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "new-board-reference-worker", "lease_seconds": 120},
    )).json()
    assert lease["run"]["id"] == run["id"]
    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        stored.checkpoint = {
            **(stored.checkpoint or {}),
            "chat_mode": "agent",
            "board_target": {"kind": "new_board", "board_name": "Pizza Shop"},
            "target_board_id": None,
        }
        await session.commit()
    heartbeat = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/heartbeat",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "progress": 50,
            "checkpoint": {"phase": "orchestration"},
            "message": "Preparing atomic new-board change set",
            "provider": "test-provider",
            "model_name": "test-model",
            "lease_seconds": 120,
        },
    )
    assert heartbeat.status_code == 200, heartbeat.text
    assert heartbeat.json()["checkpoint"]["board_target"]["kind"] == "new_board"

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Create a pizza shop chart on its own board"},
            "change_set": {
                "summary": "Create Pizza Shop board and organisation chart",
                "idempotency_key": f"new-board-reference-{run['id']}",
                "operations": [
                    {
                        "domain": "generic_canvas",
                        "operation": "create_board",
                        "summary": "Create Pizza Shop board",
                        "payload": {"name": "Pizza Shop", "_result_ref": "new_board"},
                    },
                    {
                        "domain": "org_chart",
                        "operation": "create_org_chart",
                        "summary": "Create Pizza Shop organisation chart",
                        "payload": {
                            "board_id": "$board:new_board",
                            "base_revision": 0,
                            "name": "Pizza Shop",
                            "roles": [{"key": "owner", "name": "Owner", "order": 0}],
                            "reporting_lines": [],
                        },
                    },
                ],
            },
        },
    )
    assert completed.status_code == 200, completed.text
    body = completed.json()
    assert body["status"] == "completed", body
    target_board_id = body["result"]["target_board_id"]
    assert target_board_id

    async with SessionLocal() as session:
        board = await session.get(Board, UUID(target_board_id))
        assert board is not None and board.name == "Pizza Shop"
        chart_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
        )))
        assert any(node.payload.get("orgChart") is True for node in chart_nodes)


async def test_agent_run_is_durable_and_applies_agent_changes_automatically(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    run = await create_run(client, auth, project["id"])

    assert run["status"] == "queued"
    assert run["base_version_id"]
    assert run["credit_budget"] == 25
    assert run["credits_reserved"] == 25
    assert run["events"][0]["event_type"] == "agent_run.queued"

    denied = await client.post(
        "/api/v1/agent-worker/lease",
        headers={"X-Costruct-Worker-Secret": "wrong-secret"},
        json={"worker_id": "worker-a", "lease_seconds": 120},
    )
    assert denied.status_code == 401

    lease = await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "worker-a", "lease_seconds": 120},
    )
    assert lease.status_code == 200, lease.text
    leased = lease.json()
    assert leased["run"]["id"] == run["id"]
    assert leased["run"]["attempt"] == 1
    assert leased["project_context"]["project"]["id"] == project["id"]

    heartbeat = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/heartbeat", headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"], "progress": 55,
            "checkpoint": {"phase": "analysis"}, "message": "Project context inspected",
            "provider": "test-provider", "model_name": "test-model", "lease_seconds": 120,
        },
    )
    assert heartbeat.status_code == 200, heartbeat.text
    assert heartbeat.json()["status"] == "running"
    assert heartbeat.json()["checkpoint"] == {
        "phase": "analysis",
        "initial_credit_budget": 25,
    }

    before = await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)
    assert before.json() == []

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete", headers=WORKER_HEADERS,
        json={
            "lease_token": leased["lease_token"], "outcome": "completed",
            "result": {"summary": "One semantic item proposed"},
            "proposal": {
                "operation": "create_model_object", "summary": "Add target order platform",
                "payload": {"name": "Order platform", "object_type": "system", "metadata": {"stage": "target"}},
                "idempotency_key": "agent-target-system-1",
            },
        },
    )
    assert completed.status_code == 200, completed.text
    completed_body = completed.json()
    assert completed_body["status"] == "completed"
    assert completed_body["proposal_id"]
    assert completed_body["credits_reserved"] == 0

    after = await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)
    assert [item["name"] for item in after.json()] == ["Order platform"]
    final = await client.get(f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}", headers=auth)
    assert final.json()["status"] == "completed"
    assert final.json()["result"]["applied_version_id"]
    assert final.json()["events"][-1]["event_type"] == "agent_run.completed"


async def test_in_flight_agent_cannot_apply_after_current_project_policy_revokes_agent_mode(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    run = await create_run(client, auth, project["id"], title="Revoked in-flight Agent")
    lease = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "policy-revocation-worker", "lease_seconds": 120},
    )
    assert lease.status_code == 200, lease.text

    revoked = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/configuration",
        headers=auth,
        json={
            "allowed_modes": ["advisor", "plan"],
            "default_mode": "plan",
            "write_policy": "read_only",
        },
    )
    assert revoked.status_code == 200, revoked.text

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease.json()["lease_token"],
            "outcome": "completed",
            "result": {"summary": "This stale result must not be applied."},
            "proposal": {
                "operation": "create_model_object",
                "summary": "Attempt stale policy mutation",
                "payload": {
                    "name": "Must not exist",
                    "object_type": "system",
                    "metadata": {},
                },
                "idempotency_key": "revoked-in-flight-agent",
            },
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "failed"
    assert "no longer enabled" in completed.json()["error"]
    assert completed.json()["credits_reserved"] == 0
    objects = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
    )
    assert objects.status_code == 200, objects.text
    assert objects.json() == []


async def test_accepted_plan_agent_changes_can_be_undone_to_the_immutable_baseline(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    board_response = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Pizza process"},
    )
    assert board_response.status_code == 201, board_response.text
    board = board_response.json()
    run = await create_run(client, auth, project["id"], title="Implement accepted pizza plan")
    lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "plan-undo-worker", "lease_seconds": 120},
    )).json()
    heartbeat = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/heartbeat",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "progress": 50,
            "checkpoint": {
                "chat_mode": "agent",
                "context": {"accepted_plan_run_id": str(uuid4())},
            },
            "message": "Implementing accepted Plan",
            "provider": "test-provider",
            "model_name": "test-model",
            "lease_seconds": 120,
        },
    )
    assert heartbeat.status_code == 200, heartbeat.text
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "The accepted Plan change is ready."},
            "proposal": {
                "operation": "create_bpmn_process",
                "summary": "Add the complete pizza sales BPMN flow",
                "payload": {
                    "board_id": board["id"],
                    "name": "Pizza sales process",
                    "primary_participant_name": "Pizza shop team",
                    "nodes": [
                        {"key": "start", "node_type": "bpmnStartEvent", "label": "Order received", "x": 80, "y": 120},
                        {"key": "task", "node_type": "bpmnTask", "label": "Prepare pizza", "x": 260, "y": 105},
                        {"key": "end", "node_type": "bpmnEndEvent", "label": "Order complete", "x": 500, "y": 120},
                    ],
                    "edges": [
                        {"source_key": "start", "target_key": "task", "label": ""},
                        {"source_key": "task", "target_key": "end", "label": ""},
                    ],
                },
                "idempotency_key": "accepted-plan-pizza-process",
            },
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["result"]["applied_version_id"]
    applied_snapshot = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot", headers=auth,
    )).json()
    applied_types = [node["node_type"] for node in applied_snapshot["nodes"]]
    assert applied_types.count("bpmnContainer") == 1
    assert applied_types.count("bpmnLane") == 1
    assert applied_types.count("bpmnStartEvent") == 1
    assert applied_types.count("bpmnTask") == 1
    assert applied_types.count("bpmnEndEvent") == 1
    assert len(applied_snapshot["edges"]) == 2
    assert len(applied_snapshot["bpmnDefinitions"]) == 1
    definition = applied_snapshot["bpmnDefinitions"][0]
    assert definition["validatedVersionId"] == completed.json()["result"]["applied_version_id"]
    assert definition["validationReport"]["xsd_validation"]["performed"] is True
    assert definition["validationReport"]["semantic_round_trip"]["passed"] is True

    undone = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}/undo",
        headers=auth,
        json={"confirmation": "UNDO", "acknowledge_intervening_changes": False},
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["result"]["undone_at"]
    assert undone.json()["result"]["undo_safety_version_id"]
    assert (await client.get(
        f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
    )).json() == []
    restored_snapshot = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot", headers=auth,
    )).json()
    assert restored_snapshot["nodes"] == []
    assert restored_snapshot["edges"] == []
    repeated = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}/undo",
        headers=auth,
        json={"confirmation": "UNDO"},
    )
    assert repeated.status_code == 409
    assert repeated.json()["detail"]["code"] == "agent_plan_already_undone"


async def test_agent_run_retries_failed_attempts_and_supports_guarded_manual_retry(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    run = await create_run(client, auth, project["id"], title="Retryable run", max_attempts=2)
    async with SessionLocal() as session:
        stored_run = await session.get(AgentRun, UUID(run["id"]))
        assert stored_run is not None
        conversation = AIConversation(
            project_id=stored_run.project_id,
            created_by_id=stored_run.created_by_id,
            title="Retry lineage",
            mode="agent",
            provider="openai",
            model_name="gpt-5.6-luna",
            reasoning_effort="low",
            context={"selected_node_ids": ["node-from-user-context"]},
            selected_skill_ids=["bpmn"],
        )
        session.add(conversation)
        await session.flush()
        stored_run.conversation_id = conversation.id
        stored_run.checkpoint = {
            "chat_mode": "agent",
            "context": {"selected_node_ids": ["node-from-user-context"]},
            "requested_provider": "openai",
            "requested_model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "attachment_ids": ["upload-source"],
            "initial_credit_budget": 25,
            "orchestration": {
                "goal": "stale prior execution",
                "composed": {"summary": "This must never be replayed"},
            },
            "provider_credit_envelopes_started": 0,
            "provider_calls_started": 0,
        }
        session.add(AIMessage(
            conversation_id=conversation.id,
            project_id=stored_run.project_id,
            created_by_id=None,
            agent_run_id=stored_run.id,
            role="assistant",
            content="",
            status="queued",
            attachment_ids=[],
        ))
        await session.commit()

    first_lease = (await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "worker-a", "lease_seconds": 60},
    )).json()
    step_payload = {
        "lease_token": first_lease["lease_token"],
        "sequence": 1,
        "role": "bpmn",
        "domain": "bpmn",
        "status": "completed",
        "attempt": 1,
        "provider": "openai",
        "model_name": "gpt-5.6-luna",
        "reasoning_effort": "low",
        "checkpoint": {"provider_response_id": "response-from-generation-zero"},
        "result": {"summary": "Completed generation-zero specialist"},
        "validation_report": {"valid": True, "errors": []},
        "error": "",
    }
    first_step = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/steps/specialist_bpmn",
        headers=WORKER_HEADERS,
        json=step_payload,
    )
    assert first_step.status_code == 200, first_step.text
    first_failure = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete", headers=WORKER_HEADERS,
        json={"lease_token": first_lease["lease_token"], "outcome": "failed", "error": "Provider timeout"},
    )
    assert first_failure.status_code == 200
    assert first_failure.json()["status"] == "queued"

    second_lease = (await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "worker-b", "lease_seconds": 60},
    )).json()
    assert second_lease["run"]["id"] == run["id"]
    assert [item["step_key"] for item in second_lease["run"]["orchestration_steps"]] == [
        "specialist_bpmn"
    ]
    # Crash/lease replay inside one generation sees the immutable completed
    # sibling and may acknowledge the exact same result idempotently.
    replayed_step = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/steps/specialist_bpmn",
        headers=WORKER_HEADERS,
        json={**step_payload, "lease_token": second_lease["lease_token"]},
    )
    assert replayed_step.status_code == 200, replayed_step.text
    assert replayed_step.json()["id"] == first_step.json()["id"]
    second_failure = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete", headers=WORKER_HEADERS,
        json={"lease_token": second_lease["lease_token"], "outcome": "failed", "error": "Provider unavailable"},
    )
    assert second_failure.json()["status"] == "failed"
    assert second_failure.json()["attempt"] == 2

    changed = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Fresh retry board"},
    )
    assert changed.status_code == 201, changed.text
    async with SessionLocal() as session:
        stored_run = await session.get(AgentRun, UUID(run["id"]))
        assert stored_run is not None
        prior_proposal = ProjectChangeProposal(
            project_id=stored_run.project_id,
            created_by_id=stored_run.created_by_id,
            agent_run_id=stored_run.id,
            operation="change_set",
            summary="Failed generation-zero proposal",
            payload={"operations": []},
            idempotency_key="failed-generation-zero-proposal",
            request_digest="0" * 64,
            status="failed",
        )
        session.add(prior_proposal)
        await session.commit()
        prior_proposal_id = str(prior_proposal.id)

    retried = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}/retry", headers=auth,
        json={"reason": "Provider incident resolved"},
    )
    assert retried.status_code == 200
    retry_run = retried.json()
    assert retry_run["id"] != run["id"]
    assert retry_run["status"] == "queued"
    assert retry_run["attempt"] == 0
    assert retry_run["max_attempts"] == 2
    assert retry_run["base_version_id"] != run["base_version_id"]
    assert retry_run["proposal_id"] is None
    assert retry_run["orchestration_steps"] == []
    assert retry_run["checkpoint"] == {
        "chat_mode": "agent",
        "context": {"selected_node_ids": ["node-from-user-context"]},
        "requested_provider": "openai",
        "requested_model_name": "gpt-5.6-luna",
        "reasoning_effort": "low",
        "attachment_ids": ["upload-source"],
        "active_board_id": None,
        "selected_skill_ids": ["bpmn"],
        "initial_credit_budget": 25,
        "retry_generation": 1,
        "retry_parent_run_id": run["id"],
        "retry_root_run_id": run["id"],
    }
    assert "orchestration" not in retry_run["checkpoint"]
    assert "provider_calls_started" not in retry_run["checkpoint"]
    assert "provider_credit_envelopes_started" not in retry_run["checkpoint"]

    original = await client.get(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}", headers=auth,
    )
    assert original.status_code == 200, original.text
    original_run = original.json()
    assert original_run["status"] == "failed"
    assert original_run["error"] == "Provider unavailable"
    assert original_run["proposal_id"] == prior_proposal_id
    assert original_run["checkpoint"]["orchestration"]["composed"]["summary"] == (
        "This must never be replayed"
    )
    assert original_run["checkpoint"]["manual_retry_successor_run_id"] == retry_run["id"]
    assert [item["id"] for item in original_run["orchestration_steps"]] == [
        first_step.json()["id"]
    ]

    # Retrying the same terminal generation after a lost HTTP response returns
    # its already-created successor and cannot duplicate reservations/messages.
    repeated_retry = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}/retry",
        headers=auth,
        json={"reason": "Duplicate network retry"},
    )
    assert repeated_retry.status_code == 200, repeated_retry.text
    assert repeated_retry.json()["id"] == retry_run["id"]
    async with SessionLocal() as session:
        all_runs = list(await session.scalars(select(AgentRun).where(
            AgentRun.project_id == UUID(project["id"]),
        )))
        messages = list(await session.scalars(select(AIMessage).where(
            AIMessage.conversation_id == UUID(retry_run["conversation_id"]),
        )))
        old_reservation = await session.scalar(select(CreditReservation).where(
            CreditReservation.reference_id == run["id"],
        ))
        new_reservation = await session.scalar(select(CreditReservation).where(
            CreditReservation.reference_id == retry_run["id"],
        ))
        assert len(all_runs) == 2
        assert len(messages) == 2
        assert {str(message.agent_run_id) for message in messages} == {
            run["id"], retry_run["id"],
        }
        assert old_reservation is not None and old_reservation.status in {"released", "settled"}
        assert new_reservation is not None and new_reservation.status == "reserved"

    retry_lease_response = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "worker-c", "lease_seconds": 60},
    )
    assert retry_lease_response.status_code == 200, retry_lease_response.text
    retry_lease = retry_lease_response.json()
    assert retry_lease["run"]["id"] == retry_run["id"]
    assert retry_lease["run"]["orchestration_steps"] == []
    assert "Fresh retry board" in {
        board["name"] for board in retry_lease["project_context"]["boards"]
    }
    retry_heartbeat = await client.post(
        f"/api/v1/agent-worker/runs/{retry_run['id']}/heartbeat",
        headers=WORKER_HEADERS,
        json={
            "lease_token": retry_lease["lease_token"],
            "progress": 20,
            "checkpoint": {
                "orchestration": {"goal": "fresh generation-one execution"},
                "retry_generation": 999,
                "retry_parent_run_id": "worker-cannot-overwrite-lineage",
                "selected_skill_ids": ["worker-cannot-overwrite-skills"],
            },
            "message": "Fresh execution started",
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "lease_seconds": 60,
        },
    )
    assert retry_heartbeat.status_code == 200, retry_heartbeat.text
    assert retry_heartbeat.json()["checkpoint"]["orchestration"] == {
        "goal": "fresh generation-one execution"
    }
    assert retry_heartbeat.json()["checkpoint"]["retry_generation"] == 1
    assert retry_heartbeat.json()["checkpoint"]["retry_parent_run_id"] == run["id"]
    assert retry_heartbeat.json()["checkpoint"]["selected_skill_ids"] == ["bpmn"]
    new_generation_step = await client.post(
        f"/api/v1/agent-worker/runs/{retry_run['id']}/steps/specialist_bpmn",
        headers=WORKER_HEADERS,
        json={
            **step_payload,
            "lease_token": retry_lease["lease_token"],
            "checkpoint": {"provider_response_id": "response-from-generation-one"},
            "result": {"summary": "Fresh generation-one specialist"},
        },
    )
    assert new_generation_step.status_code == 200, new_generation_step.text
    assert new_generation_step.json()["id"] != first_step.json()["id"]

    cancelled = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{retry_run['id']}/cancel", headers=auth,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["credits_reserved"] == 0

    no_work = await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "worker-c", "lease_seconds": 60},
    )
    assert no_work.status_code == 204


async def test_agent_run_retry_and_lease_recheck_the_original_creators_access(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    registration = await client.post("/api/v1/auth/register", json={
        "email": "original-agent-creator@example.com",
        "password": "strong-agent-creator-password",
        "display_name": "Original Agent Creator",
    })
    assert registration.status_code == 201, registration.text
    creator = registration.json()["user"]
    creator_auth = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    async with SessionLocal() as session:
        project_row = await session.get(Project, UUID(project["id"]))
        assert project_row is not None
        organization = await session.get(Organization, project_row.organization_id)
        assert organization is not None
        organization.plan_key = "enterprise"
        session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=UUID(creator["id"]),
            role="member",
        ))
        membership = ProjectMembership(
            project_id=project_row.id,
            user_id=UUID(creator["id"]),
            role="editor",
        )
        session.add(membership)
        await session.commit()
        await session.refresh(membership)
        membership_id = membership.id

    cancelled_run = await create_run(client, creator_auth, project["id"], title="Original authority retry")
    cancelled = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{cancelled_run['id']}/cancel",
        headers=creator_auth,
    )
    assert cancelled.status_code == 200, cancelled.text
    async with SessionLocal() as session:
        membership = await session.get(ProjectMembership, membership_id)
        assert membership is not None
        membership.ai_enabled = False
        await session.commit()

    retry = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{cancelled_run['id']}/retry",
        headers=auth,
        json={"reason": "An owner cannot silently adopt revoked authority"},
    )
    assert retry.status_code == 403, retry.text
    assert retry.json()["detail"]["code"] == "agent_run_creator_access_revoked"

    async with SessionLocal() as session:
        membership = await session.get(ProjectMembership, membership_id)
        assert membership is not None
        membership.ai_enabled = True
        await session.commit()
    queued_run = await create_run(client, creator_auth, project["id"], title="Lease authority recheck")
    async with SessionLocal() as session:
        membership = await session.get(ProjectMembership, membership_id)
        assert membership is not None
        membership.ai_enabled = False
        await session.commit()

    no_work = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "authority-check-worker", "lease_seconds": 60},
    )
    assert no_work.status_code == 204, no_work.text
    async with SessionLocal() as session:
        run = await session.get(AgentRun, UUID(queued_run["id"]))
        assert run is not None
        assert run.status == "failed"
        assert "blocked" in run.error.lower()
        assert run.lease_token_hash is None


async def test_agent_worker_proposal_payload_is_allowlisted_before_automatic_application(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    board_response = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Target"},
    )
    assert board_response.status_code == 201, board_response.text
    board = board_response.json()
    run = await create_run(client, auth, project["id"], title="Validate provider proposal")
    lease = (await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "validation-worker", "lease_seconds": 120},
    )).json()

    rejected = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "proposal": {
                "operation": "create_board",
                "summary": "Attempt an out-of-contract write",
                "payload": {"name": "Target", "project_id": project["id"]},
                "idempotency_key": "invalid-provider-payload",
            },
        },
    )
    assert rejected.status_code == 422
    assert "unsupported fields" in rejected.text

    accepted = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "proposal": {
                "operation": "create_canvas_node",
                "summary": "Add a bounded visual note",
                "payload": {
                    "board_id": board["id"],
                    "node_type": "text",
                    "label": "Review",
                    "x": 10,
                    "y": 20,
                },
                "idempotency_key": "valid-provider-payload",
            },
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "completed"
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert [node["label"]["text"] for node in snapshot["nodes"]] == ["Review"]


async def test_agent_proposal_detects_project_changes_after_its_baseline(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth)
    run = await create_run(client, auth, project["id"], title="Conflict-aware run")
    lease = (await client.post(
        "/api/v1/agent-worker/lease", headers=WORKER_HEADERS,
        json={"worker_id": "worker-a", "lease_seconds": 120},
    )).json()
    changed = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Changed after baseline"},
    )
    assert changed.status_code == 201
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete", headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"], "outcome": "completed",
            "proposal": {
                "operation": "create_model_object", "summary": "Add a governed system",
                "payload": {"name": "Governed system", "object_type": "system", "metadata": {}},
                "idempotency_key": "conflict-system-1",
            },
        },
    )
    assert completed.status_code == 200, completed.text
    proposal_id = completed.json()["proposal_id"]
    assert completed.json()["status"] == "failed"
    assert "project changed" in completed.json()["error"].lower()
    proposals = await client.get(
        f"/api/v1/projects/{project['id']}/change-proposals", headers=auth,
    )
    proposal = next(item for item in proposals.json() if item["id"] == proposal_id)
    assert proposal["status"] == "failed"
    retried = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}/retry", headers=auth,
        json={"reason": "Use the current project state"},
    )
    assert retried.status_code == 200
    assert retried.json()["id"] != run["id"]
    assert retried.json()["base_version_id"] != run["base_version_id"]
    assert retried.json()["proposal_id"] is None
    original = await client.get(
        f"/api/v1/projects/{project['id']}/agent-runs/{run['id']}", headers=auth,
    )
    assert original.status_code == 200, original.text
    assert original.json()["status"] == "failed"
    assert original.json()["proposal_id"] == proposal_id
    assert original.json()["checkpoint"]["manual_retry_successor_run_id"] == retried.json()["id"]


async def test_agent_credit_reservations_meter_provider_usage_and_enforce_plan_limits(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await create_project(client, auth, ai_enabled=False)

    versions_before = await client.get(
        f"/api/v1/projects/{project['id']}/versions", headers=auth
    )
    denied = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs",
        headers=auth,
        json={
            "title": "Starter plan run",
            "instructions": "This run must be rejected before it reaches the worker queue.",
            "credit_budget": 5,
        },
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "subscription_required"
    versions_after = await client.get(
        f"/api/v1/projects/{project['id']}/versions", headers=auth
    )
    assert versions_after.json() == versions_before.json()

    await enable_agent_credits(project["id"])
    run = await create_run(client, auth, project["id"], credit_budget=5)
    assert run["credits_consumed"] == 0
    assert run["credits_reserved"] == 5

    organizations = (await client.get("/api/v1/organizations", headers=auth)).json()
    organization = next(item for item in organizations if item["id"] == project["organization_id"])
    assert organization["usage"]["ai_credits_consumed"] == 0
    assert organization["usage"]["ai_credits_reserved"] == 5

    lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "metered-worker", "lease_seconds": 120},
    )).json()
    invalid = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "usage_reports": [{
                "provider": "test-provider",
                "model_name": "test-model",
                "provider_request_id": "provider-request-invalid",
                "input_tokens": 100,
                "output_tokens": 0,
                "cached_input_tokens": 101,
            }],
        },
    )
    assert invalid.status_code == 422

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Metered work complete"},
            "usage_reports": [{
                "provider": "test-provider",
                "model_name": "test-model",
                "provider_request_id": "provider-request-1",
                "input_tokens": 2_300,
                "output_tokens": 700,
                "cached_input_tokens": 300,
            }],
        },
    )
    assert completed.status_code == 200, completed.text
    body = completed.json()
    assert body["status"] == "completed"
    assert body["credits_consumed"] == 3
    assert body["credits_reserved"] == 0
    assert body["input_tokens"] == 2_300
    assert body["output_tokens"] == 700
    assert body["cached_input_tokens"] == 300

    organizations = (await client.get("/api/v1/organizations", headers=auth)).json()
    organization = next(item for item in organizations if item["id"] == project["organization_id"])
    assert organization["usage"]["ai_credits_consumed"] == 3
    assert organization["usage"]["ai_credits_reserved"] == 0

    duplicate_run = await create_run(
        client, auth, project["id"], title="Idempotent provider callback", credit_budget=5
    )
    duplicate_lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "metered-worker", "lease_seconds": 120},
    )).json()
    duplicate = await client.post(
        f"/api/v1/agent-worker/runs/{duplicate_run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": duplicate_lease["lease_token"],
            "outcome": "completed",
            "usage_reports": [{
                "provider": "test-provider",
                "model_name": "test-model",
                "provider_request_id": "provider-request-1",
                "input_tokens": 2_300,
                "output_tokens": 700,
                "cached_input_tokens": 300,
            }],
        },
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["code"] == "provider_request_identity_reused"
    duplicate_failed = await client.post(
        f"/api/v1/agent-worker/runs/{duplicate_run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": duplicate_lease["lease_token"],
            "outcome": "failed",
            "error": "Provider request identity was already consumed by another run",
            "retryable": False,
        },
    )
    assert duplicate_failed.status_code == 200, duplicate_failed.text
    assert duplicate_failed.json()["status"] == "failed"

    exhausted_run = await create_run(
        client, auth, project["id"], title="Budget exhaustion", credit_budget=2
    )
    exhausted_lease = (await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "metered-worker", "lease_seconds": 120},
    )).json()
    exhausted = await client.post(
        f"/api/v1/agent-worker/runs/{exhausted_run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": exhausted_lease["lease_token"],
            "outcome": "failed",
            "error": "Provider used the remaining budget before failing",
            "usage_reports": [{
                "provider": "test-provider",
                "model_name": "test-model",
                "provider_request_id": "provider-request-over-budget",
                "input_tokens": 2_500,
                "output_tokens": 500,
                "cached_input_tokens": 0,
            }],
        },
    )
    assert exhausted.status_code == 200, exhausted.text
    assert exhausted.json()["status"] == "failed"
    assert exhausted.json()["credits_consumed"] == 3
    assert exhausted.json()["credits_reserved"] == 0
