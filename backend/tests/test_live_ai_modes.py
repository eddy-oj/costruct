"""Opt-in, billable end-to-end smoke test for the administered Anthropic runtime.

Run only after the regular backend suite passes::

    COSTRUCT_RUN_LIVE_AI=1 \
    COSTRUCT_ANTHROPIC_ENV_FILE=/path/to/legacy/.env \
    COSTRUCT_TEST_DATABASE_URL=sqlite+aiosqlite:///:memory: \
    COSTRUCT_TEST_DATABASE_CONFIRM=reset-test-database \
    pytest -q -s tests/test_live_ai_modes.py

The credential is read into memory, encrypted through the normal admin API, and
never printed. The test database is supplied by the standard test harness and is
destroyed after the run.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.agent_worker import AgentApiClient, AgentWorker
from app.ai_provider_factory import DatabaseAgentProviderResolver
from app.billing_catalog_seed import AI_MODEL_PRICING_SEEDS
from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models import (
    AIGoalEvent,
    AIUsageEvent,
    AgentRun,
    CreditBalance,
    ModelObject,
    Organization,
    Project,
    ProjectChangeProposal,
    ProjectVersion,
    User,
)


LIVE_ENABLED = os.environ.get("COSTRUCT_RUN_LIVE_AI") == "1"
WORKER_SECRET = "live-smoke-worker-secret-with-more-than-thirty-two-characters"
EPHEMERAL_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


def _current_anthropic_pricing() -> dict[str, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    return {
        str(row["model_id"]): dict(row)
        for row in AI_MODEL_PRICING_SEEDS
        if row["provider"] == "anthropic"
        and row["effective_from"] <= now
        and (row["effective_to"] is None or row["effective_to"] > now)
    }


MODEL_PRICING = _current_anthropic_pricing()


def _read_anthropic_key() -> str:
    path_value = os.environ.get("COSTRUCT_ANTHROPIC_ENV_FILE", "").strip()
    if not path_value:
        pytest.fail("COSTRUCT_ANTHROPIC_ENV_FILE is required for the live AI smoke test")
    path = Path(path_value)
    if not path.is_file():
        pytest.fail("The configured Anthropic environment file does not exist")
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in {"CLAUDE_API_KEY", "ANTHROPIC_API_KEY"}:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if value:
            values[key] = value
    result = values.get("CLAUDE_API_KEY") or values.get("ANTHROPIC_API_KEY") or ""
    if not result:
        pytest.fail("No CLAUDE_API_KEY or ANTHROPIC_API_KEY was found in the configured file")
    return result


async def _configure_anthropic_credential(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    """Keep plaintext credential lifetime inside one redaction-safe frame."""
    api_key = _read_anthropic_key()
    try:
        configured = await client.put(
            "/api/v1/admin/ai/providers/anthropic",
            headers=auth,
            json={
                "api_key": api_key,
                "is_active": True,
                "is_default": False,
                "default_model_name": "",
                "support_model_name": "",
            },
        )
        if configured.status_code != 200:
            pytest.fail(
                f"Provider credential configuration failed with HTTP {configured.status_code}; "
                "response body omitted to avoid exposing credential-bearing validation input"
            )
        assert configured.json()["credential_configured"] is True
        if api_key in configured.text:
            pytest.fail("The provider configuration response exposed the submitted credential")
    finally:
        api_key = ""


async def _mark_user_as_platform_admin() -> User:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert user is not None
        user.is_platform_admin = True
        await session.commit()
        await session.refresh(user)
        return user


async def _fund_project(project_id: str) -> None:
    async with SessionLocal() as session:
        project = await session.get(Project, UUID(project_id))
        assert project is not None
        organization = await session.get(Organization, project.organization_id)
        assert organization is not None
        organization.plan_key = "enterprise"
        organization.plan_source = "manual"
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == organization.id,
        ))
        assert balance is not None
        balance.balance = Decimal("50")
        await session.commit()


async def _conversation_runs(conversation_id: str) -> list[AgentRun]:
    async with SessionLocal() as session:
        return list(await session.scalars(select(AgentRun).where(
            AgentRun.conversation_id == UUID(conversation_id),
        ).order_by(AgentRun.created_at, AgentRun.id)))


@pytest.mark.skipif(not LIVE_ENABLED, reason="billable live LLM smoke test is opt-in")
async def test_live_anthropic_plan_agent_and_goal(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if settings.database_url != EPHEMERAL_DATABASE_URL:
        pytest.fail(
            "The live AI smoke test requires an in-memory SQLite test database so provider "
            "credential material and disposable project data cannot persist after the process exits"
        )
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    await _mark_user_as_platform_admin()

    # Refresh requires an active provider, but no unapproved model is configured
    # as its default and no message request is made until after approval.
    await _configure_anthropic_credential(client, auth)

    connection = await client.post(
        "/api/v1/admin/ai/providers/anthropic/test", headers=auth,
    )
    assert connection.status_code == 200, connection.text
    assert connection.json()["status"] == "healthy"

    refreshed = await client.post(
        "/api/v1/admin/ai/providers/anthropic/refresh-models", headers=auth,
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["discovered"] + refreshed.json()["updated"] > 0
    models_response = await client.get(
        "/api/v1/admin/ai/models?provider=anthropic", headers=auth,
    )
    assert models_response.status_code == 200, models_response.text
    models = models_response.json()
    priced_candidates = [
        item for item in models
        if item["model_name"] in MODEL_PRICING and item["is_available"]
    ]
    assert priced_candidates, "The current Anthropic catalogue did not expose a priced cheap model"
    cheapest = min(
        priced_candidates,
        key=lambda item: Decimal(MODEL_PRICING[item["model_name"]]["rates"]["input_uncached"])
        + Decimal(MODEL_PRICING[item["model_name"]]["rates"]["output"]),
    )
    model_name = cheapest["model_name"]
    supported_efforts = list(cheapest["supported_reasoning_efforts"])
    selected_effort = supported_efforts[0] if supported_efforts else None

    blocked_approval = await client.patch(
        f"/api/v1/admin/ai/models/{cheapest['id']}",
        headers=auth,
        json={"status": "approved"},
    )
    assert blocked_approval.status_code == 422

    pricing = await client.post(
        "/api/v1/admin/data-objects/ai-model-pricing",
        headers=auth,
        json={"values": {
            "provider": "anthropic",
            "model_id": model_name,
            "service_tier": "standard",
            "rates": MODEL_PRICING[model_name]["rates"],
            "source": MODEL_PRICING[model_name]["source"],
            "effective_from": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "is_active": True,
            "notes": MODEL_PRICING[model_name]["notes"],
        }},
    )
    assert pricing.status_code == 201, pricing.text
    approved = await client.patch(
        f"/api/v1/admin/ai/models/{cheapest['id']}",
        headers=auth,
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    activated = await client.put(
        "/api/v1/admin/ai/providers/anthropic",
        headers=auth,
        json={
            "is_active": True,
            "is_default": True,
            "default_model_name": model_name,
            "support_model_name": model_name,
        },
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["default_model_name"] == model_name
    assert "api_key" not in activated.text.casefold()

    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Disposable live AI smoke", "description": "Deleted with the test database"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    await _fund_project(project["id"])
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Delivery"},
    )
    assert board_response.status_code == 201, board_response.text
    board = board_response.json()

    worker_http = httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Costruct-Worker-Secret": WORKER_SECRET},
        timeout=90,
    )
    worker_api = AgentApiClient("http://test", WORKER_SECRET, client=worker_http)
    worker = AgentWorker(
        worker_api,
        DatabaseAgentProviderResolver(),
        worker_id="live-anthropic-smoke",
        concurrency=1,
        poll_seconds=0.25,
        heartbeat_seconds=10,
        lease_seconds=120,
    )

    evidence: dict[str, object] = {
        "provider": "anthropic",
        "model": model_name,
        "effort": selected_effort or "provider_default",
        "provider_connection": "healthy",
        "catalogue_refresh": refreshed.json(),
        "model_selection": {
            "priced_available_candidate_count": len(priced_candidates),
            "price_metric": "input_uncached_plus_output_usd_per_million_tokens",
            "input_uncached_rate": MODEL_PRICING[model_name]["rates"]["input_uncached"],
            "output_rate": MODEL_PRICING[model_name]["rates"]["output"],
            "supported_reasoning_efforts": supported_efforts,
            "selected_lowest_effort": selected_effort or "provider_default",
            "approval_blocked_before_exact_pricing": True,
        },
    }
    try:
        # Plan turn one: ambiguity must yield a focused question and no proposal.
        plan_conversation_response = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations",
            headers=auth,
            json={
                "mode": "plan",
                "provider": "anthropic",
                "model_name": model_name,
                **({"reasoning_effort": selected_effort} if selected_effort else {}),
                "active_board_id": board["id"],
            },
        )
        assert plan_conversation_response.status_code == 201, plan_conversation_response.text
        plan_conversation = plan_conversation_response.json()
        first_plan_message = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations/{plan_conversation['id']}/messages",
            headers=auth,
            json={
                "content": "Plan the launch. Ask exactly one focused clarification question and nothing else.",
                "credit_budget": 2,
            },
        )
        assert first_plan_message.status_code == 201, first_plan_message.text
        assert await worker.run_cycle() is True
        plan_runs = await _conversation_runs(plan_conversation["id"])
        assert len(plan_runs) == 1
        assert plan_runs[0].status == "completed"
        focused_question = str(plan_runs[0].result.get("summary") or "").strip()
        assert focused_question.count("?") == 1
        assert plan_runs[0].provider == "anthropic"
        assert plan_runs[0].model_name == model_name
        assert plan_runs[0].reasoning_effort == selected_effort
        async with SessionLocal() as session:
            assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
                ProjectChangeProposal.agent_run_id == plan_runs[0].id,
            )) == 0

        second_plan_message = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations/{plan_conversation['id']}/messages",
            headers=auth,
            json={
                "content": (
                    "Use the Delivery board. The outcome is one internal security-readiness review next Friday, "
                    "owned by the delivery lead. That resolves the ambiguity; produce the concrete read-only plan "
                    "now and do not ask another question. In the summary, include the exact headings Outcome:, "
                    "Steps:, Owner:, and Timing:."
                ),
                "credit_budget": 2,
            },
        )
        assert second_plan_message.status_code == 201, second_plan_message.text
        assert await worker.run_cycle() is True
        plan_runs = await _conversation_runs(plan_conversation["id"])
        assert len(plan_runs) == 2
        assert plan_runs[1].status == "completed"
        structured_plan = str(plan_runs[1].result.get("summary") or "")
        assert all(heading in structured_plan for heading in ("Outcome:", "Steps:", "Owner:", "Timing:"))
        assert plan_runs[1].provider == "anthropic"
        assert plan_runs[1].model_name == model_name
        assert plan_runs[1].reasoning_effort == selected_effort
        async with SessionLocal() as session:
            assert await session.scalar(select(func.count(ProjectChangeProposal.id)).where(
                ProjectChangeProposal.agent_run_id == plan_runs[1].id,
            )) == 0
        evidence["plan"] = {
            "run_ids": [str(run.id) for run in plan_runs],
            "focused_question_count": focused_question.count("?"),
            "structured_sections": ["Outcome", "Steps", "Owner", "Timing"],
            "proposal_count": 0,
        }

        # Agent: one supported mutation is applied automatically and versioned for undo.
        agent_conversation_response = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations",
            headers=auth,
            json={
                "mode": "agent",
                "provider": "anthropic",
                "model_name": model_name,
                **({"reasoning_effort": selected_effort} if selected_effort else {}),
            },
        )
        assert agent_conversation_response.status_code == 201, agent_conversation_response.text
        agent_conversation = agent_conversation_response.json()
        agent_message = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations/{agent_conversation['id']}/messages",
            headers=auth,
            json={
                "content": (
                    "Create exactly one supported proposal using create_model_object. Name it "
                    "'Live Agent smoke control', use object_type 'item', and metadata "
                    "{\"smoke_test\": true}. Do not merely describe the change."
                ),
                "credit_budget": 2,
            },
        )
        assert agent_message.status_code == 201, agent_message.text
        assert await worker.run_cycle() is True
        agent_runs = await _conversation_runs(agent_conversation["id"])
        assert len(agent_runs) == 1 and agent_runs[0].status == "completed"
        assert agent_runs[0].provider == "anthropic"
        assert agent_runs[0].model_name == model_name
        assert agent_runs[0].reasoning_effort == selected_effort
        async with SessionLocal() as session:
            proposal = await session.scalar(select(ProjectChangeProposal).where(
                ProjectChangeProposal.agent_run_id == agent_runs[0].id,
            ))
            assert proposal is not None and proposal.status == "applied"
            assert proposal.operation == "create_model_object"
            assert proposal.payload["name"] == "Live Agent smoke control"
            assert proposal.payload["object_type"] == "item"
            proposal_id = str(proposal.id)
            assert await session.scalar(select(func.count(ModelObject.id)).where(
                ModelObject.project_id == UUID(project["id"]),
                ModelObject.name == "Live Agent smoke control",
                ModelObject.deleted_at.is_(None),
            )) == 1
        agent_run_response = await client.get(
            f"/api/v1/projects/{project['id']}/agent-runs/{agent_runs[0].id}", headers=auth,
        )
        assert agent_run_response.status_code == 200, agent_run_response.text
        applied_version_id = agent_run_response.json()["result"]["applied_version_id"]
        evidence["agent"] = {
            "run_id": str(agent_runs[0].id),
            "proposal_id": proposal_id,
            "review_gated": False,
            "applied_automatically": True,
            "applied_version_id": applied_version_id,
        }

        # Goal: use the cheapest approved model, lowest effort, a five-credit cap,
        # one automatic mutation, final lead review, and guarded restoration.
        goal_conversation_response = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations",
            headers=auth,
            json={
                "mode": "goal",
                "provider": "anthropic",
                "model_name": model_name,
                **({"reasoning_effort": selected_effort} if selected_effort else {}),
            },
        )
        assert goal_conversation_response.status_code == 201, goal_conversation_response.text
        goal_conversation = goal_conversation_response.json()
        goal_response = await client.post(
            f"/api/v1/projects/{project['id']}/ai/conversations/{goal_conversation['id']}/goals",
            headers=auth,
            json={
                "objective": (
                    "Create exactly one model object named 'Live Goal smoke control' with object_type 'item' "
                    "using the supported create_model_object operation, then verify that exact object exists in "
                    "current project state and finish with evidence."
                ),
                "user_credit_cap": 5,
                **({"reasoning_effort": selected_effort} if selected_effort else {}),
            },
        )
        assert goal_response.status_code == 201, goal_response.text
        goal = goal_response.json()
        assert goal["provider"] == "anthropic"
        assert goal["model_name"] == model_name
        assert goal["reasoning_effort"] == selected_effort
        assert goal["user_credit_cap"] == 5
        assert goal["effective_credit_cap"] == 5
        transitions = [goal["status"]]
        for _ in range(4):
            if goal["status"] != "active":
                break
            assert await worker.run_cycle() is True
            state = await client.get(
                f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
            )
            assert state.status_code == 200, state.text
            goal = state.json()
            if transitions[-1] != goal["status"]:
                transitions.append(goal["status"])
        assert goal["status"] == "awaiting_review", goal
        assert goal["step_count"] == 1
        assert 0 < goal["credits_consumed"] <= 5
        assert goal["final_version_id"]
        assert goal["latest_evidence"]
        async with SessionLocal() as session:
            goal_object = await session.scalar(select(ModelObject).where(
                ModelObject.project_id == UUID(project["id"]),
                ModelObject.name == "Live Goal smoke control",
                ModelObject.deleted_at.is_(None),
            ))
            assert goal_object is not None
            goal_run_rows = list(await session.scalars(select(AgentRun).where(
                AgentRun.goal_id == UUID(goal["id"]),
            ).order_by(AgentRun.created_at, AgentRun.id)))
            assert len(goal_run_rows) >= 2
            assert all(run.provider == "anthropic" for run in goal_run_rows)
            assert all(run.model_name == model_name for run in goal_run_rows)
            assert all(run.reasoning_effort == selected_effort for run in goal_run_rows)
            goal_run_ids = [str(run.id) for run in goal_run_rows]
            goal_proposal = await session.scalar(select(ProjectChangeProposal).where(
                ProjectChangeProposal.goal_id == UUID(goal["id"]),
            ))
            assert goal_proposal is not None
            assert goal_proposal.status == "applied"
            assert goal_proposal.operation == "create_model_object"
            goal_proposal_id = str(goal_proposal.id)
            goal_versions = list(await session.scalars(select(ProjectVersion).where(
                ProjectVersion.goal_id == UUID(goal["id"]),
            ).order_by(ProjectVersion.sequence)))
            goal_version_kinds = [
                str(version.ai_provenance.get("kind") or "")
                for version in goal_versions
            ]
            assert {"pre_goal", "step", "final"}.issubset(goal_version_kinds)
            assert any(
                str(version.id) == goal["final_version_id"]
                and version.ai_provenance.get("kind") == "final"
                for version in goal_versions
            )

        lead_review_response = await client.post(
            f"/api/v1/projects/{project['id']}/versions/{goal['final_version_id']}/reviews",
            headers=auth,
            json={"reviewer_id": project["owner_id"], "comment": "Live Goal lead", "is_lead": True},
        )
        assert lead_review_response.status_code == 201, lead_review_response.text
        lead_review = lead_review_response.json()
        assert lead_review["is_lead"] is True
        assert lead_review["goal_id"] == goal["id"]
        lead_approval = await client.patch(
            f"/api/v1/projects/{project['id']}/versions/{goal['final_version_id']}/reviews/{lead_review['id']}",
            headers=auth,
            json={"status": "approved", "comment": "Live objective and evidence verified"},
        )
        assert lead_approval.status_code == 200, lead_approval.text
        completed_goal_response = await client.get(
            f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}", headers=auth,
        )
        assert completed_goal_response.status_code == 200, completed_goal_response.text
        completed_goal = completed_goal_response.json()
        assert completed_goal["status"] == "completed"
        transitions.append("completed")

        undone = await client.post(
            f"/api/v1/projects/{project['id']}/ai/goals/{goal['id']}/undo",
            headers=auth,
            json={"confirmation": "UNDO", "acknowledge_intervening_changes": False},
        )
        assert undone.status_code == 200, undone.text
        assert undone.json()["status"] == "undone"
        transitions.append("undone")
        async with SessionLocal() as session:
            assert await session.scalar(select(func.count(ModelObject.id)).where(
                ModelObject.project_id == UUID(project["id"]),
                ModelObject.name == "Live Goal smoke control",
                ModelObject.deleted_at.is_(None),
            )) == 0
            assert await session.scalar(select(func.count(ModelObject.id)).where(
                ModelObject.project_id == UUID(project["id"]),
                ModelObject.name == "Live Agent smoke control",
                ModelObject.deleted_at.is_(None),
            )) == 1
            usage_rows = list(await session.scalars(select(AIUsageEvent).where(
                AIUsageEvent.project_id == UUID(project["id"]),
                AIUsageEvent.event_type == "consumption",
                AIUsageEvent.provider == "anthropic",
            )))
            assert usage_rows
            assert all(row.model_name == model_name for row in usage_rows)
            assert all(
                row.cached_input_tokens + row.cache_creation_input_tokens <= row.input_tokens
                and row.cache_creation_5m_input_tokens + row.cache_creation_1h_input_tokens
                <= row.cache_creation_input_tokens
                for row in usage_rows
            )
            total_input_tokens = sum(row.input_tokens for row in usage_rows)
            total_output_tokens = sum(row.output_tokens for row in usage_rows)
            total_cached_input_tokens = sum(row.cached_input_tokens for row in usage_rows)
            total_cache_creation_tokens = sum(row.cache_creation_input_tokens for row in usage_rows)
            total_cache_creation_5m_tokens = sum(row.cache_creation_5m_input_tokens for row in usage_rows)
            total_cache_creation_1h_tokens = sum(row.cache_creation_1h_input_tokens for row in usage_rows)
            assert total_input_tokens + total_output_tokens > 0
            provider_request_ids = [row.provider_request_id for row in usage_rows]
            assert all(provider_request_ids)
            goal_events = list(await session.scalars(select(AIGoalEvent).where(
                AIGoalEvent.goal_id == UUID(goal["id"]),
            ).order_by(AIGoalEvent.created_at, AIGoalEvent.id)))
            goal_event_types = [event.event_type for event in goal_events]
            assert {
                "goal.started", "goal.step_applied", "goal.awaiting_review",
                "goal.completed", "goal.undone",
            }.issubset(goal_event_types)
            goal_versions_after_undo = list(await session.scalars(select(ProjectVersion).where(
                ProjectVersion.goal_id == UUID(goal["id"]),
            ).order_by(ProjectVersion.sequence)))
            goal_version_kinds_after_undo = [
                str(version.ai_provenance.get("kind") or "")
                for version in goal_versions_after_undo
            ]
            assert {"undo_safety", "undo"}.issubset(goal_version_kinds_after_undo)
        evidence["goal"] = {
            "goal_id": goal["id"],
            "run_ids": goal_run_ids,
            "transitions": transitions,
            "event_transitions": goal_event_types,
            "credits_consumed": completed_goal["credits_consumed"],
            "cap": 5,
            "step_count": completed_goal["step_count"],
            "final_version_id": completed_goal["final_version_id"],
            "proposal_id": goal_proposal_id,
            "evidence": completed_goal["latest_evidence"],
            "version_kinds": goal_version_kinds_after_undo,
            "lead_review_id": lead_review["id"],
            "lead_approved": True,
            "undo_restored_pre_goal_state": True,
        }
        evidence["usage"] = {
            "provider_request_count": len(provider_request_ids),
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "cached_input_tokens": total_cached_input_tokens,
            "cache_creation_input_tokens": total_cache_creation_tokens,
            "cache_creation_5m_input_tokens": total_cache_creation_5m_tokens,
            "cache_creation_1h_input_tokens": total_cache_creation_1h_tokens,
            "billed_usage_recorded": True,
        }
        evidence["assertions"] = [
            "Plan asked one focused question and returned no proposal",
            "Plan follow-up produced a read-only plan",
            "Agent applied one bounded proposal automatically and produced a version",
            "Goal auto-applied one bounded mutation within five credits",
            "Goal entered final review, received lead approval, and completed",
            "Undo restored pre-Goal state while preserving the prior Agent change",
            "Anthropic credential, mapping, structured parsing, and usage accounting passed",
        ]
        print("LIVE_AI_SMOKE=" + json.dumps(evidence, sort_keys=True))
    finally:
        await worker_http.aclose()
