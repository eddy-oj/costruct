from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

import app.routers.ai_goals as ai_goals_router
from app.config import settings
from app.database import SessionLocal
from app.ai_provider_credentials import encrypt_provider_credential
from app.models import (
    AIGoal,
    AIModelCatalogEntry,
    AIModelPricing,
    AIProviderConfiguration,
    AgentRun,
    CreditBalance,
    IdempotencyRecord,
    ModelObject,
    Organization,
    OrganizationMembership,
    Project,
    ProjectAIConfiguration,
    ProjectChangeProposal,
    ProjectMembership,
    ProjectVersion,
)


WORKER_SECRET = "goal-test-worker-secret-with-more-than-thirty-two-characters"
WORKER_HEADERS = {"X-Costruct-Worker-Secret": WORKER_SECRET}
PROVIDER = "openai"
MODEL = "gpt-5.6-luna"


async def _create_project(client: AsyncClient, auth: dict[str, str]) -> dict:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Goal project", "description": "A durable Goal test project"},
    )
    assert response.status_code == 201, response.text
    project = response.json()
    async with SessionLocal() as session:
        row = await session.get(Project, UUID(project["id"]))
        assert row is not None
        organization = await session.get(Organization, row.organization_id)
        assert organization is not None
        organization.plan_key = "enterprise"
        organization.plan_source = "manual"
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == organization.id,
        ))
        assert balance is not None
        balance.balance = Decimal("100")
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == PROVIDER,
        ))
        if provider is None:
            provider = AIProviderConfiguration(provider=PROVIDER)
            session.add(provider)
        provider.encrypted_api_key = encrypt_provider_credential("goal-test-provider-key")
        provider.is_active = True
        provider.is_default = True
        provider.default_model_name = MODEL
        provider.support_model_name = MODEL
        model = await session.scalar(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == PROVIDER,
            AIModelCatalogEntry.model_id == MODEL,
        ))
        if model is None:
            model = AIModelCatalogEntry(provider=PROVIDER, model_id=MODEL)
            session.add(model)
        model.display_name = "GPT 5.6 Luna"
        model.status = "approved"
        model.source = "goal_test"
        model.is_available = True
        model.last_seen_at = datetime.now(timezone.utc)
        model.supported_reasoning_efforts = ["low", "medium", "high"]
        model.default_reasoning_effort = "low"
        pricing = await session.scalar(select(AIModelPricing).where(
            AIModelPricing.provider == PROVIDER,
            AIModelPricing.model_id == MODEL,
            AIModelPricing.service_tier == "standard",
        ))
        if pricing is None:
            session.add(AIModelPricing(
                provider=PROVIDER,
                model_id=MODEL,
                service_tier="standard",
                rates={"input_uncached": "1", "cache_read_input": "0.1", "output": "5"},
                currency="USD",
                source="goal_test",
                effective_from=datetime.now(timezone.utc) - timedelta(days=1),
                is_active=True,
            ))
        await session.commit()
    return project


async def _start_goal(
    client: AsyncClient,
    auth: dict[str, str],
    project_id: str,
    *,
    objective: str = "Create one governed target system item",
    cap: int | None = None,
) -> tuple[dict, dict]:
    conversation_response = await client.post(
        f"/api/v1/projects/{project_id}/ai/conversations",
        headers=auth,
        json={
            "mode": "goal",
            "provider": PROVIDER,
            "model_name": MODEL,
            "reasoning_effort": "low",
        },
    )
    assert conversation_response.status_code == 201, conversation_response.text
    body: dict[str, object] = {"objective": objective, "reasoning_effort": "low"}
    if cap is not None:
        body["user_credit_cap"] = cap
    goal_response = await client.post(
        f"/api/v1/projects/{project_id}/ai/conversations/{conversation_response.json()['id']}/goals",
        headers=auth,
        json=body,
    )
    assert goal_response.status_code == 201, goal_response.text
    return conversation_response.json(), goal_response.json()


async def _lease(client: AsyncClient, worker: str = "goal-worker") -> dict:
    response = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": worker, "lease_seconds": 120},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _complete(
    client: AsyncClient,
    lease: dict,
    *,
    result: dict,
    proposal: dict | None = None,
    usage_reports: list[dict] | None = None,
):
    response = await client.post(
        f"/api/v1/agent-worker/runs/{lease['run']['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": result,
            "proposal": proposal,
            "usage_reports": usage_reports or [],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_goal_applies_bounded_step_requires_lead_review_and_can_undo(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    conversation, goal = await _start_goal(client, auth, project["id"])
    assert goal["status"] == "active"
    assert goal["reasoning_effort"] == "low"
    assert goal["pre_goal_version_id"] == goal["last_project_version_id"]

    first = await _lease(client)
    assert first["run"]["goal_id"] == goal["id"]
    await _complete(
        client,
        first,
        result={
            "summary": "Created the target system item.",
            "goal_status": "in_progress",
            "meaningful_progress": True,
            "next_action": "Verify the canonical item.",
            "evidence": [],
        },
        proposal={
            "operation": "create_model_object",
            "summary": "Create target system",
            "payload": {"name": "Target system", "object_type": "system", "metadata": {}},
            "idempotency_key": "goal-create-target-system",
        },
    )
    duplicate = await client.post(
        f"/api/v1/agent-worker/runs/{first['run']['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": first["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Duplicate delivery", "goal_status": "in_progress"},
            "proposal": {
                "operation": "create_model_object",
                "summary": "Duplicate target system",
                "payload": {"name": "Target system"},
                "idempotency_key": "goal-create-target-system",
            },
        },
    )
    assert duplicate.status_code == 409
    after_step = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert after_step["status"] == "active"
    assert after_step["step_count"] == 1
    assert after_step["last_project_version_id"] != goal["pre_goal_version_id"]

    step_version = (await client.get(
        f"/api/v1/projects/{project['id']}/versions/{after_step['last_project_version_id']}",
        headers=auth,
    )).json()
    assert step_version["goal_id"] == goal["id"]
    assert step_version["provenance"] == {
        "source": "goal",
        "kind": "step",
        "goal_id": goal["id"],
        "provider": PROVIDER,
        "model_name": MODEL,
            "reasoning_effort": "low",
            "model_selection_id": f"{PROVIDER}:{MODEL}",
            "credential_source": "platform",
            "goal_step": 1,
        "agent_run_id": first["run"]["id"],
        "proposal_id": step_version["provenance"]["proposal_id"],
    }

    second = await _lease(client)
    assert "Assistant: Created the target system item." in second["run"]["instructions"]
    await _complete(
        client,
        second,
        result={
            "summary": "The target system exists in canonical project state.",
            "goal_status": "objective_met",
            "meaningful_progress": True,
            "next_action": "Request lead approval.",
            "evidence": [{
                "claim": "The governed target system exists.",
                "project_state_ref": f"version:{after_step['last_project_version_id']}",
            }],
        },
    )
    awaiting = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert awaiting["status"] == "awaiting_review"
    assert awaiting["final_version_id"]

    review_response = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{awaiting['final_version_id']}/reviews",
        headers=auth,
        json={"reviewer_id": project["owner_id"], "comment": "Lead review", "is_lead": True},
    )
    assert review_response.status_code == 201, review_response.text
    review = review_response.json()
    assert review["goal_id"] == goal["id"]
    assert review["is_lead"] is True
    approval = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{awaiting['final_version_id']}/reviews/{review['id']}",
        headers=auth,
        json={"status": "approved", "comment": "Objective verified."},
    )
    assert approval.status_code == 200, approval.text
    completed = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert completed["status"] == "completed"
    assert completed["lead_review_id"] == review["id"]
    assert completed["lead_reviewer"]["id"] == project["owner_id"]

    undone_response = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/undo",
        headers=auth,
        json={"confirmation": "UNDO", "acknowledge_intervening_changes": False},
    )
    assert undone_response.status_code == 200, undone_response.text
    assert undone_response.json()["status"] == "undone"
    async with SessionLocal() as session:
        active_target_count = await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Target system",
            ModelObject.deleted_at.is_(None),
        ))
        proposals = list(await session.scalars(select(ProjectChangeProposal).where(
            ProjectChangeProposal.goal_id == UUID(goal["id"]),
        )))
        assert active_target_count == 0
        assert len(proposals) == 1 and proposals[0].status == "applied"


async def test_goal_allows_one_meaningful_non_mutating_continuation_then_pauses(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    first = await _lease(client)
    await _complete(client, first, result={
        "summary": "Inspected the project and narrowed the next action.",
        "goal_status": "in_progress",
        "meaningful_progress": True,
        "next_action": "Verify one more dependency.",
        "evidence": [],
    })
    second = await _lease(client)
    assert "Inspected the project" in second["run"]["instructions"]
    await _complete(client, second, result={
        "summary": "Performed another read-only inspection.",
        "goal_status": "in_progress",
        "meaningful_progress": True,
        "next_action": "A user should choose the target.",
        "evidence": [],
    })
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "paused"
    assert state["no_progress_count"] == 2
    no_work = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "idle-worker", "lease_seconds": 120},
    )
    assert no_work.status_code == 204


async def test_goal_user_feedback_cancels_stale_queue_and_resume_includes_feedback(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    conversation, goal = await _start_goal(client, auth, project["id"])
    stale_run_id = goal["last_run_id"]
    feedback = "Use the finance-approved target name and keep the scope to one item."
    message = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": feedback, "credit_budget": 10},
    )
    assert message.status_code == 201, message.text
    assert message.json()["goal"]["status"] == "paused"
    async with SessionLocal() as session:
        stale = await session.get(AgentRun, UUID(stale_run_id))
        assert stale is not None and stale.status == "cancelled"

    resumed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["last_run_id"] != stale_run_id
    continuation = await _lease(client)
    assert continuation["run"]["id"] == resumed.json()["last_run_id"]
    assert feedback in continuation["run"]["instructions"]


async def test_goal_direct_pause_resume_and_cancel_are_durable_safe_boundaries(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    first_run_id = goal["last_run_id"]

    paused = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/pause",
        headers=auth,
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    assert paused.json()["pause_reason"] == "Paused by a user."
    async with SessionLocal() as session:
        first_run = await session.get(AgentRun, UUID(first_run_id))
        assert first_run is not None
        assert first_run.status == "cancelled"

    resumed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "active"
    resumed_run_id = resumed.json()["last_run_id"]
    assert resumed_run_id != first_run_id

    cancelled = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/cancel",
        headers=auth,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["can_resume"] is False
    async with SessionLocal() as session:
        resumed_run = await session.get(AgentRun, UUID(resumed_run_id))
        goal_row = await session.get(AIGoal, UUID(goal["id"]))
        assert resumed_run is not None and goal_row is not None
        assert resumed_run.status == "cancelled"
        assert goal_row.active_slot is None

    cannot_resume = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={},
    )
    assert cannot_resume.status_code == 409


async def test_goal_lead_changes_requested_pauses_with_feedback_and_can_resume(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(
        client,
        auth,
        project["id"],
        objective="Verify the existing project brief",
    )
    lease = await _lease(client)
    await _complete(client, lease, result={
        "summary": "The existing project brief satisfies the objective.",
        "goal_status": "objective_met",
        "meaningful_progress": True,
        "next_action": "Request lead review.",
        "evidence": [{
            "claim": "The project brief exists in the versioned state.",
            "project_state_ref": f"version:{goal['last_project_version_id']}",
        }],
    })
    awaiting = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert awaiting["status"] == "awaiting_review"
    review_response = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{awaiting['final_version_id']}/reviews",
        headers=auth,
        json={"reviewer_id": project["owner_id"], "is_lead": True},
    )
    assert review_response.status_code == 201, review_response.text
    review = review_response.json()
    feedback = "Add measurable acceptance evidence before approval."
    decision = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{awaiting['final_version_id']}/reviews/{review['id']}",
        headers=auth,
        json={"status": "changes_requested", "comment": feedback},
    )
    assert decision.status_code == 200, decision.text
    paused = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert paused["status"] == "paused"
    assert paused["pause_reason"] == feedback
    resumed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "active"
    continuation = await _lease(client)
    assert feedback in continuation["run"]["instructions"]
    assert any(
        event["event_type"] == "goal.changes_requested" and event["message"] == feedback
        for event in resumed.json()["events"]
    )


async def test_goal_cumulative_cap_is_recomputed_and_resume_only_queues_remaining_budget(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"], cap=1)
    first = await _lease(client)
    assert first["run"]["credit_budget"] == 1
    await _complete(
        client,
        first,
        result={
            "summary": "Made useful analytical progress.",
            "goal_status": "in_progress",
            "meaningful_progress": True,
            "next_action": "Continue.",
            "evidence": [],
        },
        usage_reports=[{
            "provider": PROVIDER,
            "model_name": MODEL,
            "provider_request_id": "goal-cap-first-request",
            "input_tokens": 10,
            "output_tokens": 0,
            "cached_input_tokens": 0,
        }],
    )
    capped = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert capped["status"] == "budget_limited"
    assert capped["credits_consumed"] == 1
    assert capped["credits_remaining"] == 0

    resumed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={"user_credit_cap": 2},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "active"
    second = await _lease(client)
    assert second["run"]["credit_budget"] == 1


async def test_goal_provider_preflight_honors_a_policy_cap_reduced_while_leased(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"], cap=6)
    lease = await _lease(client)
    endpoint = f"/api/v1/agent-worker/runs/{lease['run']['id']}/provider-call-preflight"

    async def bounded_preflight():
        prepared = await client.post(endpoint, headers=WORKER_HEADERS, json={
            "lease_token": lease["lease_token"],
            "role": "docs",
            "step_key": "specialist_docs",
            "credit_envelope": 2,
            "stage": "resolve",
        })
        if prepared.status_code != 200:
            return prepared
        selection = prepared.json()
        return await client.post(endpoint, headers=WORKER_HEADERS, json={
            "lease_token": lease["lease_token"],
            "role": "docs",
            "step_key": "specialist_docs",
            "credit_envelope": 2,
            "stage": "admit",
            "preparation_token": selection["preparation_token"],
            "expected_provider": selection["provider"],
            "expected_model_name": selection["model_name"],
            "input_tokens": 1436,
            "max_output_tokens": 500,
        })

    first = await bounded_preflight()
    assert first.status_code == 200, first.text

    async with SessionLocal() as session:
        project_row = await session.get(Project, UUID(project["id"]))
        assert project_row is not None
        organization = await session.get(Organization, project_row.organization_id)
        assert organization is not None
        organization.ai_policy = {
            "is_enabled": True,
            "allowed_modes": ["advisor", "plan", "agent", "goal"],
            "max_credit_budget": 2,
            "allow_file_uploads": True,
        }
        await session.commit()

    blocked = await bounded_preflight()
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == {
        "code": "goal_call_budget_exhausted",
        "message": "The remaining effective Goal credit cap cannot admit another provider call.",
        "effective_goal_credit_cap": 2,
        "goal_credits_consumed": 0,
        "run_credit_envelopes_started": 2,
    }
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["effective_credit_cap"] == 2


async def test_goal_billed_failed_attempts_clamp_retry_budget_to_the_cumulative_cap(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"], cap=3)
    first = await _lease(client)
    failed = await client.post(
        f"/api/v1/agent-worker/runs/{first['run']['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": first["lease_token"],
            "outcome": "failed",
            "error": "Provider returned a billed incomplete response",
            "usage_reports": [{
                "provider": PROVIDER,
                "model_name": MODEL,
                "provider_request_id": "goal-billed-failure-one",
                "input_tokens": 1_000,
                "output_tokens": 0,
                "cached_input_tokens": 0,
            }],
        },
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "queued"
    assert failed.json()["credit_budget"] == 2

    retry = await _lease(client, worker="billed-retry-worker")
    assert retry["run"]["id"] == first["run"]["id"]
    assert retry["run"]["credit_budget"] == 2
    capped = await client.post(
        f"/api/v1/agent-worker/runs/{retry['run']['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": retry["lease_token"],
            "outcome": "failed",
            "error": "Second billed incomplete response",
            "usage_reports": [{
                "provider": PROVIDER,
                "model_name": MODEL,
                "provider_request_id": "goal-billed-failure-two",
                "input_tokens": 2_000,
                "output_tokens": 0,
                "cached_input_tokens": 0,
            }],
        },
    )
    assert capped.status_code == 200, capped.text
    assert capped.json()["status"] == "failed"
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "budget_limited"
    assert state["credits_consumed"] == 3
    assert state["credits_remaining"] == 0


async def test_goal_suppresses_result_after_member_goal_access_is_revoked(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    registration = await client.post("/api/v1/auth/register", json={
        "email": "goal-editor@example.com",
        "password": "strong-editor-password",
        "display_name": "Goal Editor",
    })
    assert registration.status_code == 201, registration.text
    editor = registration.json()["user"]
    editor_auth = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    async with SessionLocal() as session:
        session.add(OrganizationMembership(
            organization_id=UUID(project["organization_id"]),
            user_id=UUID(editor["id"]),
            role="member",
        ))
        membership = ProjectMembership(
            project_id=UUID(project["id"]),
            user_id=UUID(editor["id"]),
            role="editor",
        )
        session.add(membership)
        await session.commit()
        await session.refresh(membership)
        membership_id = str(membership.id)

    _conversation, goal = await _start_goal(client, editor_auth, project["id"])
    lease = await _lease(client)
    blocked = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{membership_id}/ai-access",
        headers=auth,
        json={"ai_access": "allowed", "goal_access": "blocked"},
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["effective_goal_access"] == "blocked"
    await _complete(
        client,
        lease,
        result={
            "summary": "Attempted a now-revoked change.",
            "goal_status": "in_progress",
            "meaningful_progress": True,
            "next_action": "Continue.",
            "evidence": [],
        },
        proposal={
            "operation": "create_model_object",
            "summary": "Create forbidden item",
            "payload": {"name": "Forbidden item"},
            "idempotency_key": "goal-revoked-proposal",
        },
    )
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=editor_auth,
    )).json()
    assert state["status"] == "paused"
    assert "blocked" in state["pause_reason"].lower()
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Forbidden item",
            ModelObject.deleted_at.is_(None),
        )) == 0
        assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
            ProjectChangeProposal.goal_id == UUID(goal["id"]),
        )) == 0


async def test_goal_provider_revocation_blocks_the_lease_boundary(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    async with SessionLocal() as session:
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == PROVIDER,
        ))
        assert provider is not None
        provider.is_active = False
        await session.commit()

    lease = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "revoked-provider-worker", "lease_seconds": 120},
    )
    assert lease.status_code == 204, lease.text
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "paused"
    assert "provider" in state["pause_reason"].lower()
    async with SessionLocal() as session:
        run = await session.get(AgentRun, UUID(goal["last_run_id"]))
        assert run is not None
        assert run.status == "cancelled"
        assert run.lease_token_hash is None


async def test_dedicated_goal_start_rejects_a_model_removed_from_project_policy(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    conversation_response = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={
            "mode": "goal",
            "provider": PROVIDER,
            "model_name": MODEL,
            "reasoning_effort": "low",
        },
    )
    assert conversation_response.status_code == 201, conversation_response.text

    async with SessionLocal() as session:
        config = await session.scalar(select(ProjectAIConfiguration).where(
            ProjectAIConfiguration.project_id == UUID(project["id"]),
        ))
        assert config is not None
        config.allowed_model_ids = ["openai:gpt-5.6-terra"]
        config.allowed_model_names = []
        await session.commit()

    response = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation_response.json()['id']}/goals",
        headers=auth,
        json={"objective": "Create a governed target", "reasoning_effort": "low"},
    )
    assert response.status_code == 422, response.text
    assert "disabled for the project" in str(response.json()["detail"]).lower()
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(AIGoal.id)).where(
            AIGoal.project_id == UUID(project["id"]),
        )) == 0


async def test_active_goal_pauses_when_its_model_is_removed_from_project_policy(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    async with SessionLocal() as session:
        config = await session.scalar(select(ProjectAIConfiguration).where(
            ProjectAIConfiguration.project_id == UUID(project["id"]),
        ))
        assert config is not None
        config.allowed_model_ids = ["openai:gpt-5.6-terra"]
        config.allowed_model_names = []
        await session.commit()

    lease = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "model-policy-worker", "lease_seconds": 120},
    )
    assert lease.status_code == 204, lease.text
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "paused"
    assert "model" in state["pause_reason"].lower()
    assert "policy" in state["pause_reason"].lower()
    async with SessionLocal() as session:
        run = await session.get(AgentRun, UUID(goal["last_run_id"]))
        assert run is not None
        assert run.status == "cancelled"


async def test_member_ai_restrictions_layer_organization_over_project(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await _create_project(client, auth)
    registration = await client.post("/api/v1/auth/register", json={
        "email": "layered-ai-editor@example.com",
        "password": "strong-editor-password",
        "display_name": "Layered AI Editor",
    })
    assert registration.status_code == 201, registration.text
    editor = registration.json()["user"]
    editor_auth = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    async with SessionLocal() as session:
        organization_membership = OrganizationMembership(
            organization_id=UUID(project["organization_id"]),
            user_id=UUID(editor["id"]),
            role="member",
        )
        project_membership = ProjectMembership(
            project_id=UUID(project["id"]),
            user_id=UUID(editor["id"]),
            role="editor",
        )
        session.add_all([organization_membership, project_membership])
        await session.commit()
        await session.refresh(organization_membership)
        await session.refresh(project_membership)
        organization_membership_id = str(organization_membership.id)
        project_membership_id = str(project_membership.id)

    org_block = await client.patch(
        f"/api/v1/organizations/{project['organization_id']}/members/{organization_membership_id}/ai-access",
        headers=auth,
        json={"ai_access": "allowed", "goal_access": "blocked"},
    )
    assert org_block.status_code == 200, org_block.text
    project_allow = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{project_membership_id}/ai-access",
        headers=auth,
        json={"ai_access": "allowed", "goal_access": "allowed"},
    )
    assert project_allow.status_code == 200, project_allow.text
    assert project_allow.json()["effective_ai_access"] == "allowed"
    assert project_allow.json()["effective_goal_access"] == "blocked"
    assert project_allow.json()["restriction_source"] == "organization"
    goal_denied = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=editor_auth,
        json={"mode": "goal", "provider": PROVIDER, "model_name": MODEL},
    )
    assert goal_denied.status_code == 403

    org_allow = await client.patch(
        f"/api/v1/organizations/{project['organization_id']}/members/{organization_membership_id}/ai-access",
        headers=auth,
        json={"ai_access": "allowed", "goal_access": "allowed"},
    )
    assert org_allow.status_code == 200, org_allow.text
    project_block = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{project_membership_id}/ai-access",
        headers=auth,
        json={"ai_access": "blocked", "goal_access": "allowed"},
    )
    assert project_block.status_code == 200, project_block.text
    assert project_block.json()["effective_ai_access"] == "blocked"
    assert project_block.json()["effective_goal_access"] == "blocked"
    assert project_block.json()["restriction_source"] == "project"
    advisor_denied = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=editor_auth,
        json={"mode": "advisor", "provider": PROVIDER, "model_name": MODEL},
    )
    assert advisor_denied.status_code == 403


async def test_goal_rejects_stale_evidence_and_project_conflicts(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    lease = await _lease(client)
    await _complete(client, lease, result={
        "summary": "Claimed completion against an unknown state.",
        "goal_status": "objective_met",
        "meaningful_progress": True,
        "next_action": "Review.",
        "evidence": [{"claim": "Done", "project_state_ref": "version:00000000-0000-0000-0000-000000000000"}],
    })
    invalid = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert invalid["status"] == "paused"
    assert invalid["final_version_id"] is None
    resumed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={},
    )
    assert resumed.status_code == 200, resumed.text
    conflict_lease = await _lease(client)
    async with SessionLocal() as session:
        row = await session.get(Project, UUID(project["id"]))
        assert row is not None
        row.description = "A concurrent human edit changed canonical project state."
        await session.commit()
    await _complete(
        client,
        conflict_lease,
        result={
            "summary": "Would mutate stale state.",
            "goal_status": "in_progress",
            "meaningful_progress": True,
            "next_action": "Continue.",
            "evidence": [],
        },
        proposal={
            "operation": "create_model_object",
            "summary": "Create stale item",
            "payload": {"name": "Stale item"},
            "idempotency_key": "goal-stale-proposal",
        },
    )
    conflicted = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert conflicted["status"] == "paused"
    assert "changed" in conflicted["pause_reason"].lower()
    undo_without_review = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/undo",
        headers=auth,
        json={"confirmation": "UNDO", "acknowledge_intervening_changes": False},
    )
    assert undo_without_review.status_code == 409
    assert undo_without_review.json()["detail"]["code"] == "goal_undo_intervening_changes"
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Stale item",
            ModelObject.deleted_at.is_(None),
        )) == 0
        goal_row = await session.get(AIGoal, UUID(goal["id"]))
        assert goal_row is not None
        queued = await session.scalar(select(func.count(AgentRun.id)).where(
            AgentRun.goal_id == goal_row.id,
            AgentRun.status == "queued",
        ))
        assert queued == 0


async def test_goal_server_blocks_bpmn_completion_without_current_canonical_conformance(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(
        client,
        auth,
        project["id"],
        objective="Create a standards-compliant BPMN process",
    )
    lease = await _lease(client)
    await _complete(client, lease, result={
        "summary": "The model claims the BPMN objective is complete.",
        "goal_status": "objective_met",
        "meaningful_progress": True,
        "next_action": "Request lead review.",
        "goal_progress": {
            "goal_id": goal["id"],
            "order": ["bpmn"],
            "verified": {"bpmn": f"version:{goal['last_project_version_id']}"},
            "pending": [],
            "remaining": [],
        },
        "evidence": [{
            "claim": "The provider says BPMN is complete.",
            "project_state_ref": f"version:{goal['last_project_version_id']}",
        }],
    })
    blocked = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert blocked["status"] == "paused"
    assert blocked["final_version_id"] is None
    assert "canonical current-version validation gate" in blocked["pause_reason"]
    assert "bpmn_process_modeling_conformance_not_ready" in blocked["pause_reason"]

    async with SessionLocal() as session:
        goal_row = await session.get(AIGoal, UUID(goal["id"]))
        assert goal_row is not None
        assert goal_row.active_slot is True

    resumed = await client.post(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/resume",
        headers=auth,
        json={},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "active"

    second_conversation = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={
            "mode": "goal",
            "provider": PROVIDER,
            "model_name": MODEL,
            "reasoning_effort": "low",
        },
    )
    assert second_conversation.status_code == 201, second_conversation.text
    second_goal = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{second_conversation.json()['id']}/goals",
        headers=auth,
        json={"objective": "Start a conflicting second Goal", "reasoning_effort": "low"},
    )
    assert second_goal.status_code == 409, second_goal.text
    assert second_goal.json()["detail"]["code"] == "active_goal_exists"


async def test_bpmn_goal_completion_scope_cannot_be_narrowed_by_provider_evidence(monkeypatch):
    pre_version_id = UUID("11111111-1111-4111-8111-111111111111")
    current_version_id = UUID("22222222-2222-4222-8222-222222222222")
    evidenced_definition_id = UUID("33333333-3333-4333-8333-333333333333")
    changed_definition_id = UUID("44444444-4444-4444-8444-444444444444")
    unchanged_definition_id = UUID("55555555-5555-4555-8555-555555555555")
    created_definition_id = UUID("77777777-7777-4777-8777-777777777777")
    canvas_changed_definition_id = UUID("88888888-8888-4888-8888-888888888888")
    process_object_id = UUID("99999999-9999-4999-8999-999999999999")
    process_container_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    task_node_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")

    versions = {
        pre_version_id: type("Version", (), {"id": pre_version_id})(),
        current_version_id: type("Version", (), {"id": current_version_id})(),
    }

    class ScopeSession:
        async def get(self, _model, value):
            return versions.get(value)

    async def reconstructed(_session, version):
        unchanged = {"id": str(unchanged_definition_id), "revision": 1}
        canvas_definition = {
            "id": str(canvas_changed_definition_id),
            "process_model_object_id": str(process_object_id),
            "revision": 1,
        }
        container = {
            "id": str(process_container_id),
            "model_object_id": str(process_object_id),
            "node_type": "bpmnContainer",
            "payload": {"bpmn_process_container_id": str(process_container_id)},
            "x": 0,
        }
        task = {
            "id": str(task_node_id),
            "model_object_id": None,
            "node_type": "bpmnTask",
            "payload": {"bpmn_process_container_id": str(process_container_id)},
            "x": 10 if version.id == pre_version_id else 999,
        }
        if version.id == pre_version_id:
            return {"sections": {"bpmn_definitions": {
                str(changed_definition_id): {"id": str(changed_definition_id), "revision": 1},
                str(unchanged_definition_id): unchanged,
                str(canvas_changed_definition_id): canvas_definition,
            }, "canvas_nodes": {
                str(process_container_id): container,
                str(task_node_id): task,
            }, "canvas_edges": {}}}
        return {"sections": {"bpmn_definitions": {
            str(changed_definition_id): {"id": str(changed_definition_id), "revision": 2},
            str(unchanged_definition_id): unchanged,
            str(created_definition_id): {"id": str(created_definition_id), "revision": 0},
            str(canvas_changed_definition_id): canvas_definition,
        }, "canvas_nodes": {
            str(process_container_id): container,
            str(task_node_id): task,
        }, "canvas_edges": {}}}

    monkeypatch.setattr(ai_goals_router, "reconstruct_version_state", reconstructed)
    goal = type("Goal", (), {"pre_goal_version_id": pre_version_id})()
    affected = await ai_goals_router._server_bpmn_goal_completion_scope(
        ScopeSession(),
        goal,
        current_version_id=current_version_id,
        evidenced_definition_ids={evidenced_definition_id},
    )
    assert affected == {
        evidenced_definition_id,
        changed_definition_id,
        created_definition_id,
        canvas_changed_definition_id,
    }
    with pytest.raises(ValueError, match="not mapped to a canonical definition"):
        ai_goals_router._changed_bpmn_definition_ids(
            {"sections": {"bpmn_definitions": {}, "canvas_nodes": {}, "canvas_edges": {}}},
            {"sections": {
                "bpmn_definitions": {},
                "canvas_nodes": {
                    str(task_node_id): {
                        "id": str(task_node_id),
                        "node_type": "bpmnTask",
                        "payload": {"bpmn_process_container_id": str(process_container_id)},
                    },
                },
                "canvas_edges": {},
            }},
        )
    deleted_definition_id = UUID("66666666-6666-4666-8666-666666666666")
    with pytest.raises(ValueError, match="definition deletion is not supported"):
        ai_goals_router._changed_bpmn_definition_ids(
            {"sections": {
                "bpmn_definitions": {
                    str(deleted_definition_id): {"id": str(deleted_definition_id), "revision": 1},
                },
                "canvas_nodes": {},
                "canvas_edges": {},
            }},
            {"sections": {"bpmn_definitions": {}, "canvas_nodes": {}, "canvas_edges": {}}},
        )


async def test_goal_bpmn_gate_activates_from_server_diff_without_provider_bpmn_label(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    changed_definition_id = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    scope_calls: list[set[UUID]] = []
    gate_calls: list[set[UUID]] = []

    async def server_scope(_session, _goal, *, current_version_id, evidenced_definition_ids):
        assert current_version_id is not None
        scope_calls.append(set(evidenced_definition_ids))
        return {changed_definition_id}

    async def completion_gate(_session, *, project_id, current_version_id, affected_definition_ids):
        assert project_id is not None
        assert current_version_id is not None
        gate_calls.append(set(affected_definition_ids or []))
        return type("Gate", (), {
            "allowed": False,
            "blocker_codes": ["server_derived_bpmn_gate"],
            "details": {"source": "immutable_version_diff"},
        })()

    monkeypatch.setattr(ai_goals_router, "_server_bpmn_goal_completion_scope", server_scope)
    monkeypatch.setattr(ai_goals_router, "evaluate_bpmn_goal_completion_gate", completion_gate)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(
        client,
        auth,
        project["id"],
        objective="Complete the requested project outcome",
    )
    lease = await _lease(client)
    await _complete(client, lease, result={
        "summary": "The provider claims a generic objective is complete.",
        "goal_status": "objective_met",
        "meaningful_progress": True,
        "next_action": "Request review.",
        "evidence": [{
            "claim": "The current project version contains the result.",
            "project_state_ref": f"version:{goal['last_project_version_id']}",
        }],
    })
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert scope_calls == [set()]
    assert gate_calls == [{changed_definition_id}]
    assert state["status"] == "paused"
    assert "server_derived_bpmn_gate" in state["pause_reason"]


async def test_goal_completion_explicitly_forbids_canonical_bpmn_definition_deletion(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)

    async def deleted_scope(_session, _goal, *, current_version_id, evidenced_definition_ids):
        assert current_version_id is not None
        assert not evidenced_definition_ids
        raise ValueError("Canonical BPMN definition deletion is not supported by Goal completion.")

    monkeypatch.setattr(ai_goals_router, "_server_bpmn_goal_completion_scope", deleted_scope)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    lease = await _lease(client)
    await _complete(client, lease, result={
        "summary": "The provider omitted the deleted canonical definition.",
        "goal_status": "objective_met",
        "meaningful_progress": True,
        "next_action": "Request review.",
        "evidence": [{
            "claim": "The current project version exists.",
            "project_state_ref": f"version:{goal['last_project_version_id']}",
        }],
    })
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "paused"
    assert "bpmn_definition_deletion_not_supported" in state["pause_reason"]


async def test_goal_server_rejects_objective_met_with_outstanding_mutation(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    lease = await _lease(client)
    run = await _complete(
        client,
        lease,
        result={
            "summary": "Incorrectly claimed completion while proposing a change.",
            "goal_status": "objective_met",
            "meaningful_progress": True,
            "next_action": "Apply the mutation.",
            "evidence": [{
                "claim": "Baseline exists.",
                "project_state_ref": f"version:{goal['last_project_version_id']}",
            }],
        },
        proposal={
            "operation": "create_model_object",
            "summary": "Must not be applied",
            "payload": {"name": "Invalid completion item"},
            "idempotency_key": "goal-objective-met-with-mutation",
        },
    )
    assert run["status"] == "failed"
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "paused"
    assert "outstanding mutation" in state["pause_reason"]
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
            ProjectChangeProposal.goal_id == UUID(goal["id"]),
        )) == 0
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Invalid completion item",
            ModelObject.deleted_at.is_(None),
        )) == 0


async def test_goal_rechecks_project_state_after_acquiring_the_mutation_boundary(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    lease = await _lease(client)

    import app.routers.ai_goals as goal_router

    checks = 0

    async def changes_after_initial_check(_session, _goal):
        nonlocal checks
        checks += 1
        return checks == 1

    monkeypatch.setattr(goal_router, "_project_matches_goal_version", changes_after_initial_check)
    completed = await _complete(
        client,
        lease,
        result={
            "summary": "Prepared a now-stale bounded mutation.",
            "goal_status": "in_progress",
            "meaningful_progress": True,
            "next_action": "Verify the change.",
            "evidence": [],
        },
        proposal={
            "operation": "create_model_object",
            "summary": "Create raced item",
            "payload": {"name": "Raced item", "object_type": "system", "metadata": {}},
            "idempotency_key": "goal-raced-proposal",
        },
    )
    assert completed["status"] == "completed"
    assert checks == 2
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "paused"
    assert "mutation boundary" in state["pause_reason"].lower()
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Raced item",
            ModelObject.deleted_at.is_(None),
        )) == 0
        proposal = await session.scalar(select(ProjectChangeProposal).where(
            ProjectChangeProposal.goal_id == UUID(goal["id"]),
        ))
        assert proposal is not None
        assert proposal.status == "failed"
        assert proposal.result["suppressed_at_boundary"] is True


async def test_goal_mutation_and_step_snapshot_rollback_together_on_fault(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    lease = await _lease(client)

    import app.routers.ai_goals as goal_router

    original_create_version = goal_router.create_project_version
    injected = False

    async def fail_first_step_snapshot(*args, **kwargs):
        nonlocal injected
        label = args[3] if len(args) > 3 else ""
        if not injected and str(label).startswith("Goal step"):
            injected = True
            raise RuntimeError("injected step-snapshot fault")
        return await original_create_version(*args, **kwargs)

    monkeypatch.setattr(goal_router, "create_project_version", fail_first_step_snapshot)
    completion_body = {
        "lease_token": lease["lease_token"],
        "outcome": "completed",
        "result": {
            "summary": "Prepared the atomic target item.",
            "goal_status": "in_progress",
            "meaningful_progress": True,
            "next_action": "Verify the item.",
            "evidence": [],
        },
        "proposal": {
            "operation": "create_model_object",
            "summary": "Create atomic target item",
            "payload": {"name": "Atomic target item", "object_type": "system", "metadata": {}},
            "idempotency_key": "goal-atomic-target-item",
        },
    }
    with pytest.raises(RuntimeError, match="injected step-snapshot fault"):
        await client.post(
            f"/api/v1/agent-worker/runs/{lease['run']['id']}/complete",
            headers=WORKER_HEADERS,
            json=completion_body,
        )

    async with SessionLocal() as session:
        run = await session.get(AgentRun, UUID(lease["run"]["id"]))
        goal_row = await session.get(AIGoal, UUID(goal["id"]))
        assert run is not None and goal_row is not None
        assert run.status == "leased"
        assert run.lease_token_hash is not None
        assert goal_row.status == "active"
        assert goal_row.step_count == 0
        assert str(goal_row.last_project_version_id) == goal["last_project_version_id"]
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Atomic target item",
            ModelObject.deleted_at.is_(None),
        )) == 0
        assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
            ProjectChangeProposal.goal_id == UUID(goal["id"]),
        )) == 0
        assert await session.scalar(select(func.count(IdempotencyRecord.id))) == 0
        assert await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) == 1

    retried = await client.post(
        f"/api/v1/agent-worker/runs/{lease['run']['id']}/complete",
        headers=WORKER_HEADERS,
        json=completion_body,
    )
    assert retried.status_code == 200, retried.text
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Atomic target item",
            ModelObject.deleted_at.is_(None),
        )) == 1
        assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
            ProjectChangeProposal.goal_id == UUID(goal["id"]),
        )) == 1
        assert await session.scalar(select(func.count(IdempotencyRecord.id))) == 1
        assert await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) == 2


async def test_goal_terminal_lease_expiry_transitions_goal_instead_of_stranding_it(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    _conversation, goal = await _start_goal(client, auth, project["id"])
    async with SessionLocal() as session:
        run = await session.get(AgentRun, UUID(goal["last_run_id"]))
        assert run is not None
        run.status = "leased"
        run.attempt = run.max_attempts
        run.worker_id = "lost-worker"
        run.lease_token_hash = "0" * 64
        run.lease_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        await session.commit()
    no_work = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": "recovery-worker", "lease_seconds": 120},
    )
    assert no_work.status_code == 204, no_work.text
    state = (await client.get(
        f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
    )).json()
    assert state["status"] == "failed"
    assert "lease expired" in state["pause_reason"].lower()


async def test_legacy_guided_alias_is_plan_and_two_turn_plan_history_is_read_only(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_project(client, auth)
    conversation_response = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations",
        headers=auth,
        json={
            "mode": "guided",
            "provider": PROVIDER,
            "model_name": MODEL,
            "reasoning_effort": "low",
        },
    )
    assert conversation_response.status_code == 201, conversation_response.text
    conversation = conversation_response.json()
    assert conversation["mode"] == "plan"
    first_request = "Help me plan a security control for the correct board."
    sent = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": first_request, "credit_budget": 5},
    )
    assert sent.status_code == 201, sent.text
    first = await _lease(client, "plan-worker-one")
    assert first["run"]["checkpoint"]["chat_mode"] == "plan"
    question = "Which board should the security-control plan target?"
    completed = await _complete(
        client,
        first,
        result={"summary": question},
        proposal={
            "operation": "create_model_object",
            "summary": "Plan must not mutate",
            "payload": {"name": "Plan-only forbidden item"},
            "idempotency_key": "plan-read-only-proposal",
        },
    )
    assert completed["status"] == "completed"
    assert completed["result"]["proposal_ignored"] is True

    answer = "Use the Architecture board and keep the plan advisory only."
    follow_up = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations/{conversation['id']}/messages",
        headers=auth,
        json={"content": answer, "credit_budget": 5},
    )
    assert follow_up.status_code == 201, follow_up.text
    second = await _lease(client, "plan-worker-two")
    instructions = second["run"]["instructions"]
    assert f"User: {first_request}" in instructions
    assert f"Assistant: {question}" in instructions
    assert answer in instructions
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
            ProjectChangeProposal.agent_run_id == UUID(first["run"]["id"]),
        )) == 0
        assert await session.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == UUID(project["id"]),
            ModelObject.name == "Plan-only forbidden item",
            ModelObject.deleted_at.is_(None),
        )) == 0
