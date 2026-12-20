from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import func, select

from app import change_sets
from app.ai_orchestration.model_resolution import ResolvedOrchestrationModel
from app.config import settings
from app.database import SessionLocal
from app.domain_specialists.registry import apply_specialist_operation
from app.models import (
    AIModelCatalogEntry,
    AIModelPricing,
    AIOrchestrationOverride,
    AIProviderConfiguration,
    AIUsageEvent,
    AgentRun,
    AgentRunStep,
    BpmnDefinition,
    Board,
    CanvasEdge,
    CanvasNode,
    CreditBalance,
    CreditReservation,
    CreditTransaction,
    DbmlVersion,
    IdempotencyRecord,
    ModelObject,
    Organization,
    Project,
    ProjectChangeOperation,
    ProjectChangeProposal,
    ProjectDocument,
    ProjectVersion,
    Timeline,
    TimelineDependency,
    TimelinePlacement,
    TimelineTask,
    User,
)
from app.project_versions import reconstruct_version_state, serialize_project_state
from app.routers.agent_runs import admit_real_ai_release_provider_call
from app.schemas import AgentProviderCallPreflight
from tests.test_ai_orchestration_worker_runtime import golden_specialist_case


WORKER_SECRET = "test-worker-secret-with-more-than-thirty-two-characters"
WORKER_HEADERS = {"X-Costruct-Worker-Secret": WORKER_SECRET}
RUN_MODEL = "gpt-5.6-luna"
OVERRIDE_MODEL = "gpt-5.6-terra"


async def _create_ai_project(client: AsyncClient, auth: dict[str, str]) -> dict:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Orchestration boundary project", "description": "Regression fixture"},
    )
    assert response.status_code == 201, response.text
    project = response.json()

    async with SessionLocal() as session:
        project_row = await session.get(Project, UUID(project["id"]))
        assert project_row is not None
        organization = await session.get(Organization, project_row.organization_id)
        assert organization is not None
        organization.plan_key = "pro"
        organization.plan_source = "manual"

        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == organization.id,
        ))
        assert balance is not None
        balance.balance = Decimal("10")

        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai",
        ))
        if provider is None:
            provider = AIProviderConfiguration(provider="openai")
            session.add(provider)
        provider.is_active = True
        provider.is_default = True
        provider.default_model_name = RUN_MODEL
        provider.support_model_name = RUN_MODEL
        for model_name in (RUN_MODEL, OVERRIDE_MODEL):
            catalog_entry = await session.scalar(select(AIModelCatalogEntry).where(
                AIModelCatalogEntry.provider == "openai",
                AIModelCatalogEntry.model_id == model_name,
            ))
            if catalog_entry is None:
                catalog_entry = AIModelCatalogEntry(
                    provider="openai",
                    model_id=model_name,
                    display_name=model_name,
                )
                session.add(catalog_entry)
            catalog_entry.status = "approved"
            catalog_entry.source = "orchestration-boundary-test"
            catalog_entry.is_available = True
            catalog_entry.supported_reasoning_efforts = ["low", "medium", "high"]
            catalog_entry.default_reasoning_effort = "medium"
            catalog_entry.capability_source = "orchestration-boundary-test"

            pricing = await session.scalar(select(AIModelPricing).where(
                AIModelPricing.provider == "openai",
                AIModelPricing.model_id == model_name,
                AIModelPricing.service_tier == "standard",
                AIModelPricing.is_active.is_(True),
            ))
            if pricing is None:
                pricing = AIModelPricing(
                    provider="openai",
                    model_id=model_name,
                    service_tier="standard",
                    effective_from=datetime.now(timezone.utc) - timedelta(days=1),
                    source="orchestration-boundary-test",
                )
                session.add(pricing)
            pricing.rates = {
                "input_uncached": "1",
                "cache_read_input": "0.5",
                "output": "2",
            }
        await session.commit()
    return project


async def _create_run(
    client: AsyncClient,
    auth: dict[str, str],
    project_id: str,
    *,
    credit_budget: int = 6,
    max_attempts: int = 3,
) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/agent-runs",
        headers=auth,
        json={
            "title": "Exercise orchestration boundaries",
            "instructions": "Exercise the durable orchestration API boundary without external calls.",
            "credit_budget": credit_budget,
            "max_attempts": max_attempts,
        },
    )
    assert response.status_code == 201, response.text
    run = response.json()
    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        stored.provider = "openai"
        stored.model_name = RUN_MODEL
        stored.reasoning_effort = "low"
        stored.checkpoint = {
            **dict(stored.checkpoint or {}),
            "chat_mode": "agent",
            "requested_provider": "openai",
            "requested_model_name": RUN_MODEL,
            "reasoning_effort": "low",
        }
        await session.commit()
    return run


async def _lease_run(client: AsyncClient, run_id: str, *, worker_id: str) -> dict:
    response = await client.post(
        "/api/v1/agent-worker/lease",
        headers=WORKER_HEADERS,
        json={"worker_id": worker_id, "lease_seconds": 120},
    )
    assert response.status_code == 200, response.text
    lease = response.json()
    assert lease["run"]["id"] == run_id
    return lease


async def _seed_deletable_content(project_id: str) -> dict[str, str | int]:
    async with SessionLocal() as session:
        project = await session.get(Project, UUID(project_id))
        assert project is not None
        board = Board(
            project_id=project.id,
            name="Deletion boundary board",
            camera={},
            layers=[],
            revision=0,
        )
        session.add(board)
        await session.flush()
        timeline_result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=project.owner_id,
            operation="create_timeline",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "Deletion boundary timeline",
                "lanes": [{"key": "lane", "label": "Lane"}],
            },
        )
        document_result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=project.owner_id,
            operation="create_document",
            payload={
                "project_id": str(project.id),
                "title": "Deletion boundary document",
                "content": "Remove only with explicit proof.",
            },
        )
        timeline = await session.get(Timeline, UUID(timeline_result["entity"]["id"]))
        document = await session.get(ProjectDocument, UUID(document_result["entity"]["id"]))
        assert timeline is not None and document is not None
        result: dict[str, str | int] = {
            "board_id": str(board.id),
            "board_revision": board.revision,
            "timeline_id": str(timeline.id),
            "timeline_revision": timeline.revision,
            "timeline_node_id": timeline_result["data"]["canvas_node_id"],
            "document_id": str(document.id),
            "document_updated_at": document.updated_at.isoformat(),
        }
        await session.commit()
        return result


async def _seed_golden_board(project_id: str, case_name: str) -> dict[str, str | int]:
    async with SessionLocal() as session:
        project = await session.get(Project, UUID(project_id))
        assert project is not None
        board = Board(
            project_id=project.id,
            name=f"Golden {case_name}",
            camera={},
            layers=[],
            revision=0,
        )
        session.add(board)
        await session.commit()
        return {"id": str(board.id), "revision": board.revision}


async def _assert_golden_domain_state(
    session,
    *,
    case_name: str,
    domain: str,
    payload: dict,
    project_id: UUID,
    board_id: UUID,
    applied_version_id: UUID,
) -> None:
    if domain == "bpmn":
        definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
        ))
        assert definition is not None
        assert definition.validated_version_id == applied_version_id
        assert definition.validation_report["xml_validation"]["valid"] is True
        assert definition.validation_report["xsd_validation"]["performed"] is True
        assert definition.validation_report["di_validation"]["passed"] is True
        process_name = payload["document"]["process"]["name"]
        assert process_name in definition.canonical_xml
        for node in payload["document"]["nodes"]:
            assert node["name"] in definition.canonical_xml
        return

    if domain == "org_chart":
        role_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        role_nodes = [
            node for node in role_nodes
            if node.payload.get("specialistDomain") == "org_chart"
            and node.payload.get("orgChartRole") is True
        ]
        assert {str(node.label.get("text") or "") for node in role_nodes} == {
            role["name"] for role in payload["roles"]
        }
        reporting_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        reporting_edges = [
            edge for edge in reporting_edges
            if edge.style.get("specialistDomain") == "org_chart"
        ]
        assert len(reporting_edges) == len(payload["reporting_lines"])
        return

    if domain == "dbml":
        version = await session.scalar(select(DbmlVersion).where(
            DbmlVersion.project_id == project_id,
        ))
        assert version is not None
        assert version.table_count == len(payload["tables"])
        for table in payload["tables"]:
            assert f"Table public.{table['name']}" in version.content
        table_objects = list(await session.scalars(select(ModelObject).where(
            ModelObject.project_id == project_id,
            ModelObject.object_type == "dbmlTable",
            ModelObject.deleted_at.is_(None),
        )))
        assert {item.name.rsplit(".", 1)[-1] for item in table_objects} == {
            table["name"] for table in payload["tables"]
        }
        return

    if domain == "timeline":
        timeline = await session.scalar(select(Timeline).where(
            Timeline.project_id == project_id,
            Timeline.deleted_at.is_(None),
        ))
        assert timeline is not None
        assert timeline.name == payload["name"]
        schedules = list(await session.scalars(select(TimelineTask).where(
            TimelineTask.timeline_id == timeline.id,
        )))
        dependencies = list(await session.scalars(select(TimelineDependency).where(
            TimelineDependency.timeline_id == timeline.id,
        )))
        assert len(schedules) == len(payload["activities"])
        assert len(dependencies) == len(payload["dependencies"])
        return

    if domain == "docs":
        document = await session.scalar(select(ProjectDocument).where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.deleted_at.is_(None),
        ))
        assert document is not None
        assert document.title == payload["title"]
        assert document.content == payload["content"]
        return

    assert domain == "generic_canvas"
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board_id,
        CanvasNode.deleted_at.is_(None),
    )))
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board_id,
        CanvasEdge.deleted_at.is_(None),
    )))
    managed_nodes = [
        node for node in nodes
        if node.payload.get("specialistDomain") == "generic_canvas"
    ]
    managed_edges = [
        edge for edge in edges
        if edge.style.get("specialistDomain") == "generic_canvas"
    ]
    assert {str(node.label.get("text") or "") for node in managed_nodes} == {
        node["label"] for node in payload["nodes"]
    }
    assert len(managed_edges) == len(payload["edges"])


def _step_checkpoint(lease_token: str, *, result: dict | None = None) -> dict:
    return {
        "lease_token": lease_token,
        "sequence": 1,
        "role": "bpmn",
        "domain": "bpmn",
        "status": "completed",
        "attempt": 1,
        "provider": "openai",
        "model_name": RUN_MODEL,
        "reasoning_effort": "low",
        "checkpoint": {"provider_response_id": "response-step-1"},
        "result": result or {"summary": "Validated specialist draft"},
        "validation_report": {"valid": True, "errors": []},
        "error": "",
    }


async def _preflight(
    client: AsyncClient,
    run_id: str,
    lease_token: str,
    *,
    step_key: str,
    envelope: int,
    role: str = "bpmn",
    bounded: bool = True,
    input_tokens: int | None = None,
    max_output_tokens: int | None = None,
):
    if bounded:
        prepared = await client.post(
            f"/api/v1/agent-worker/runs/{run_id}/provider-call-preflight",
            headers=WORKER_HEADERS,
            json={
                "lease_token": lease_token,
                "role": role,
                "step_key": step_key,
                "credit_envelope": envelope,
                "stage": "resolve",
            },
        )
        if prepared.status_code != 200:
            return prepared
        selection = prepared.json()
        # Leave room for the server's bounded provider metering allowance so
        # generic helper calls retain the requested whole-credit envelope.
        input_tokens = input_tokens or envelope * 1000 - 500 - 64
        max_output_tokens = max_output_tokens or 500
        return await client.post(
            f"/api/v1/agent-worker/runs/{run_id}/provider-call-preflight",
            headers=WORKER_HEADERS,
            json={
                "lease_token": lease_token,
                "role": role,
                "step_key": step_key,
                "credit_envelope": envelope,
                "stage": "admit",
                "preparation_token": selection["preparation_token"],
                "expected_provider": selection["provider"],
                "expected_model_name": selection["model_name"],
                "input_tokens": input_tokens,
                "max_output_tokens": max_output_tokens,
            },
        )
    return await client.post(
        f"/api/v1/agent-worker/runs/{run_id}/provider-call-preflight",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease_token,
            "role": role,
            "step_key": step_key,
            "credit_envelope": envelope,
        },
    )


def _usage_report(
    request_id: str,
    *,
    input_tokens: int,
    output_tokens: int,
    step_key: str = "specialist_bpmn",
) -> dict:
    return {
        "step_key": step_key,
        "provider": "openai",
        "model_name": RUN_MODEL,
        "provider_request_id": request_id,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }


def _two_board_change_set(prefix: str) -> dict:
    return {
        "summary": f"Create the {prefix} boards atomically",
        "idempotency_key": f"{prefix}-two-board-change-set",
        "operations": [
            {
                "domain": "generic_canvas",
                "operation": "create_board",
                "summary": f"Create {prefix} board one",
                "payload": {"name": f"{prefix} board one"},
            },
            {
                "domain": "generic_canvas",
                "operation": "create_board",
                "summary": f"Create {prefix} board two",
                "payload": {"name": f"{prefix} board two"},
            },
        ],
        "validation_reports": [{"domain": "generic_canvas", "valid": True}],
    }


async def test_completed_agent_run_step_is_durable_immutable_and_idempotently_replayable(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"])
    lease = await _lease_run(client, run["id"], worker_id="checkpoint-worker")
    endpoint = f"/api/v1/agent-worker/runs/{run['id']}/steps/specialist_bpmn"
    payload = _step_checkpoint(lease["lease_token"])

    created = await client.post(endpoint, headers=WORKER_HEADERS, json=payload)
    assert created.status_code == 200, created.text
    replayed = await client.post(endpoint, headers=WORKER_HEADERS, json=payload)
    assert replayed.status_code == 200, replayed.text
    assert replayed.json() == created.json()

    changed = await client.post(
        endpoint,
        headers=WORKER_HEADERS,
        json=_step_checkpoint(
            lease["lease_token"],
            result={"summary": "A different completed result"},
        ),
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["detail"] == "A completed orchestration step is immutable"

    async with SessionLocal() as session:
        steps = list(await session.scalars(select(AgentRunStep).where(
            AgentRunStep.run_id == UUID(run["id"]),
        )))
        assert len(steps) == 1
        assert str(steps[0].id) == created.json()["id"]
        assert steps[0].status == "completed"
        assert steps[0].result == payload["result"]


async def test_provider_preflight_reads_current_role_override_and_caps_aggregate_envelopes(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"], credit_budget=5)
    lease = await _lease_run(client, run["id"], worker_id="preflight-worker")

    fallback = await _preflight(
        client, run["id"], lease["lease_token"], step_key="bpmn-1", envelope=2,
    )
    assert fallback.status_code == 200, fallback.text
    fallback_body = fallback.json()
    assert {
        key: fallback_body[key]
        for key in (
            "provider", "model_name", "reasoning_effort", "source",
            "credit_envelopes_started",
        )
    } == {
        "provider": "openai",
        "model_name": RUN_MODEL,
        "reasoning_effort": "low",
        "source": "run",
        "credit_envelopes_started": 2,
    }

    async with SessionLocal() as session:
        session.add(AIOrchestrationOverride(
            role_key="bpmn",
            is_enabled=True,
            provider="openai",
            model_name=OVERRIDE_MODEL,
            reasoning_effort="high",
        ))
        await session.commit()

    overridden = await _preflight(
        client, run["id"], lease["lease_token"], step_key="bpmn-2", envelope=2,
    )
    assert overridden.status_code == 200, overridden.text
    overridden_body = overridden.json()
    assert {
        key: overridden_body[key]
        for key in (
            "provider", "model_name", "reasoning_effort", "source",
            "credit_envelopes_started",
        )
    } == {
        "provider": "openai",
        "model_name": OVERRIDE_MODEL,
        "reasoning_effort": "high",
        "source": "override",
        "credit_envelopes_started": 4,
    }

    blocked = await _preflight(
        client, run["id"], lease["lease_token"], step_key="bpmn-3", envelope=2,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == {
        "code": "agent_run_call_budget_exhausted",
        "message": "The remaining run credit cap cannot admit another provider call.",
        "initial_credit_budget": 5,
        "credits_consumed": 0,
        "credit_envelopes_started": 4,
    }

    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        assert stored.checkpoint["provider_calls_started"] == 2
        assert stored.checkpoint["provider_credit_envelopes_started"] == 4


async def test_production_billing_quarantines_missing_usage_and_admin_reconciles_it(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"], credit_budget=4, max_attempts=1)
    lease = await _lease_run(client, run["id"], worker_id="billing-integrity-worker")
    admitted = await _preflight(
        client,
        run["id"],
        lease["lease_token"],
        step_key="specialist_bpmn",
        envelope=2,
    )
    assert admitted.status_code == 200, admitted.text
    admission = admitted.json()
    assert admission["credential_binding"].startswith("platform:openai:openai:")

    missing = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "failed",
            "error": "Provider completed without usable metering evidence",
            "retryable": False,
        },
    )
    assert missing.status_code == 200, missing.text
    assert missing.json()["status"] == "failed"
    assert missing.json()["error"].startswith("billing_reconciliation_required:")
    assert missing.json()["credits_reserved"] > 0

    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        assert "billing_reconciliation_required" in stored.checkpoint
        reservation = await session.scalar(select(CreditReservation).where(
            CreditReservation.reference_id == run["id"],
        ))
        assert reservation is not None
        assert reservation.status == "reserved"
        assert reservation.expires_at.replace(
            tzinfo=reservation.expires_at.tzinfo or timezone.utc
        ) > datetime.now(timezone.utc) + timedelta(days=300)
        user = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert user is not None
        user.is_platform_admin = True
        await session.commit()

    reconciled = await client.post(
        f"/api/v1/admin/ai/billing-reconciliation/{run['id']}",
        headers=auth,
        json={
            "action": "record_usage",
            "note": "Matched against the provider account usage export.",
            "usage_reports": [_usage_report(
                "provider-reconciled-request",
                input_tokens=800,
                output_tokens=100,
                step_key="specialist_bpmn",
            )],
        },
    )
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["status"] == "resolved"
    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        assert "billing_reconciliation_required" not in stored.checkpoint
        assert stored.checkpoint["billing_reconciliation_resolved"]["action"] == "record_usage"
        reservation = await session.scalar(select(CreditReservation).where(
            CreditReservation.reference_id == run["id"],
        ))
        assert reservation is not None
        assert reservation.status == "settled"
        usage_event = await session.scalar(select(AIUsageEvent).where(
            AIUsageEvent.provider_request_id == "provider-reconciled-request",
        ))
        transaction = await session.scalar(select(CreditTransaction).where(
            CreditTransaction.reference_id == "provider-reconciled-request",
        ))
        user = await session.scalar(select(User).where(
            User.email == "planner@example.com",
        ))
        assert usage_event is not None
        assert transaction is not None
        assert user is not None
        assert usage_event.actor_id == user.id
        assert transaction.user_id == user.id
        assert transaction.metadata_values["pricing_rates"] == {
            "input_uncached": "1",
            "cache_read_input": "0.5",
            "output": "2",
        }
        pricing = await session.scalar(select(AIModelPricing).where(
            AIModelPricing.provider == "openai",
            AIModelPricing.model_id == RUN_MODEL,
        ))
        assert pricing is not None
        pricing.rates = {
            "input_uncached": "100",
            "cache_read_input": "50",
            "output": "200",
        }
        await session.commit()

    monitoring = await client.get("/api/v1/admin/ai/configuration", headers=auth)
    assert monitoring.status_code == 200, monitoring.text
    reconciliation = monitoring.json()["monitoring"]["billing_reconciliation"]
    assert reconciliation["unresolved_count"] == 0
    assert reconciliation["ledger_mismatch_count"] == 0


async def test_real_ai_release_gate_blocks_before_suite_caps_and_requires_priced_identity(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    project_id = UUID(project["id"])
    monkeypatch.setattr(settings, "real_ai_release_gate_confirm", "disposable-real-ai-release-gate")
    monkeypatch.setattr(settings, "real_ai_release_gate_project_id", project_id)
    monkeypatch.setattr(settings, "real_ai_release_max_provider_calls", 1)
    monkeypatch.setattr(settings, "real_ai_release_max_suite_credits", 50)
    monkeypatch.setattr(settings, "real_ai_release_max_goal_credits", 10)
    monkeypatch.setattr(settings, "real_ai_release_max_cost_usd", Decimal("0.25"))

    run = await _create_run(client, auth, project["id"], credit_budget=6)
    lease = await _lease_run(client, run["id"], worker_id="release-gate-worker")
    admitted = await _preflight(
        client, run["id"], lease["lease_token"], step_key="release-1", envelope=2,
        bounded=True,
    )
    assert admitted.status_code == 200, admitted.text
    assert admitted.json()["release_gate"] == {
        "provider_calls_started": 1,
        "suite_credits_committed": 2,
        "current_run_credits_committed": 2,
        "goal_credits_committed": 0,
        "suite_cost_committed_usd": "0.004000",
        "call_cost_envelope_usd": "0.004000",
        "call_token_envelope": 2000,
        "call_credit_envelope": 2,
        "pricing_rates": {
            "input_uncached": "1",
            "cache_read_input": "0.5",
            "output": "2",
        },
    }

    unproved_completion = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "failed",
            "error": "Provider returned without billable evidence",
        },
    )
    assert unproved_completion.status_code == 409, unproved_completion.text
    assert unproved_completion.json()["detail"]["code"] == "real_ai_release_usage_evidence_incomplete"

    usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "usage_reports": [_usage_report(
                "release-priced-request", input_tokens=100, output_tokens=100,
                step_key="release-1",
            )],
        },
    )
    assert usage.status_code == 200, usage.text
    assert usage.json()["usage"]["provider_request_count"] == 1
    assert usage.json()["usage"]["positive_cost_record_count"] == 1
    assert usage.json()["usage"]["recorded_provider_cost_usd"] == "0.000300"

    blocked = await _preflight(
        client, run["id"], lease["lease_token"], step_key="release-2", envelope=2,
        bounded=True,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "real_ai_release_provider_call_cap"

    async with SessionLocal() as session:
        event = await session.scalar(select(AIUsageEvent).where(
            AIUsageEvent.provider_request_id == "release-priced-request",
        ))
        assert event is not None
        assert event.actual_cost_usd == Decimal("0.000300")


async def test_real_ai_release_gate_reserves_cost_and_credits_before_next_dispatch(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    project_id = UUID(project["id"])
    monkeypatch.setattr(settings, "real_ai_release_gate_confirm", "disposable-real-ai-release-gate")
    monkeypatch.setattr(settings, "real_ai_release_gate_project_id", project_id)
    monkeypatch.setattr(settings, "real_ai_release_max_provider_calls", 12)
    monkeypatch.setattr(settings, "real_ai_release_max_suite_credits", 3)
    monkeypatch.setattr(settings, "real_ai_release_max_goal_credits", 10)
    monkeypatch.setattr(settings, "real_ai_release_max_cost_usd", Decimal("0.006"))

    run = await _create_run(client, auth, project["id"], credit_budget=6)
    lease = await _lease_run(client, run["id"], worker_id="release-reservation-worker")
    first = await _preflight(
        client, run["id"], lease["lease_token"], step_key="bounded-1", envelope=2,
        bounded=True,
    )
    assert first.status_code == 200, first.text

    # Either configured suite envelope would be exceeded by the next request;
    # the rejection happens before provider_calls_started can increment.
    blocked = await _preflight(
        client, run["id"], lease["lease_token"], step_key="bounded-2", envelope=2,
        bounded=True,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "real_ai_release_suite_credit_cap"
    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        assert stored.checkpoint["provider_calls_started"] == 1
        assert stored.checkpoint["provider_credit_envelopes_started"] == 2
        assert Decimal(stored.checkpoint["provider_cost_envelopes_started_usd"]) == Decimal("0.004000")

    usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "usage_reports": [_usage_report(
                "bounded-first-request", input_tokens=100, output_tokens=100,
                step_key="bounded-1",
            )],
        },
    )
    assert usage.status_code == 200, usage.text
    failed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "failed",
            "error": "real_ai_release_suite_credit_cap: repair was not admitted",
        },
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] in {"queued", "failed"}
    assert "real_ai_release_suite_credit_cap" in failed.json()["error"]


async def test_real_ai_release_gate_consumes_preparation_and_rejects_over_envelope_usage(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    monkeypatch.setattr(
        settings, "real_ai_release_gate_confirm", "disposable-real-ai-release-gate"
    )
    monkeypatch.setattr(settings, "real_ai_release_gate_project_id", UUID(project["id"]))
    monkeypatch.setattr(settings, "real_ai_release_max_provider_token_count_calls", 1)
    run = await _create_run(client, auth, project["id"], credit_budget=6)
    lease = await _lease_run(client, run["id"], worker_id="bounded-usage-worker")

    prepared = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/provider-call-preflight",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "role": "bpmn",
            "step_key": "bounded-usage",
            "credit_envelope": 2,
            "stage": "resolve",
        },
    )
    assert prepared.status_code == 200, prepared.text
    selection = prepared.json()
    final_payload = {
        "lease_token": lease["lease_token"],
        "role": "bpmn",
        "step_key": "bounded-usage",
        "credit_envelope": 2,
        "stage": "admit",
        "preparation_token": selection["preparation_token"],
        "expected_provider": selection["provider"],
        "expected_model_name": selection["model_name"],
        "input_tokens": 1_000,
        "max_output_tokens": 1_000,
    }
    admitted = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/provider-call-preflight",
        headers=WORKER_HEADERS,
        json=final_payload,
    )
    assert admitted.status_code == 200, admitted.text

    duplicate = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/provider-call-preflight",
        headers=WORKER_HEADERS,
        json=final_payload,
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["code"] == "real_ai_release_preparation_stale"

    token_count_cap = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/provider-call-preflight",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "role": "bpmn",
            "step_key": "bounded-usage-second-count",
            "credit_envelope": 2,
            "stage": "resolve",
        },
    )
    assert token_count_cap.status_code == 409, token_count_cap.text
    assert token_count_cap.json()["detail"]["code"] == (
        "real_ai_release_token_count_call_cap"
    )

    over_envelope = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "usage_reports": [_usage_report(
                "over-envelope-provider-request",
                input_tokens=1_065,
                output_tokens=100,
                step_key="bounded-usage",
            )],
        },
    )
    assert over_envelope.status_code == 409, over_envelope.text
    assert over_envelope.json()["detail"]["code"] == (
        "real_ai_release_usage_exceeds_admission"
    )
    async with SessionLocal() as session:
        pricing = await session.scalar(select(AIModelPricing).where(
            AIModelPricing.provider == "openai",
            AIModelPricing.model_id == RUN_MODEL,
            AIModelPricing.is_active.is_(True),
        ))
        assert pricing is not None
        pricing.rates = {
            "input_uncached": "100",
            "cache_read_input": "50",
            "output": "200",
        }
        await session.commit()
    pinned_usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "usage_reports": [_usage_report(
                "pinned-price-provider-request",
                # The provider's completed usage can include a small internal
                # metering delta beyond its own preflight count.
                input_tokens=1_002,
                output_tokens=100,
                step_key="bounded-usage",
            )],
        },
    )
    assert pinned_usage.status_code == 200, pinned_usage.text
    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        assert stored.checkpoint["provider_calls_started"] == 1
        assert stored.checkpoint["provider_token_count_calls_started"] == 1
        admission = stored.checkpoint["provider_call_admissions"][0]
        assert admission["counted_input_tokens"] == 1_000
        assert admission["input_metering_allowance_tokens"] == 64
        assert admission["input_token_limit"] == 1_064
        assert admission["usage_recorded"] is True
        recorded = await session.scalar(select(AIUsageEvent.id).where(
            AIUsageEvent.provider_request_id == "over-envelope-provider-request",
        ))
        assert recorded is None
        pinned_event = await session.scalar(select(AIUsageEvent).where(
            AIUsageEvent.provider_request_id == "pinned-price-provider-request",
        ))
        assert pinned_event is not None
        assert pinned_event.actual_cost_usd == Decimal("0.001202")


async def test_real_ai_release_gate_separates_eight_credit_ordinary_and_ten_credit_goal_caps(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    project_id = UUID(project["id"])
    monkeypatch.setattr(settings, "real_ai_release_gate_confirm", "disposable-real-ai-release-gate")
    monkeypatch.setattr(settings, "real_ai_release_gate_project_id", project_id)
    monkeypatch.setattr(settings, "real_ai_release_max_provider_calls", 24)
    monkeypatch.setattr(settings, "real_ai_release_max_ordinary_credits", 8)
    monkeypatch.setattr(settings, "real_ai_release_max_suite_credits", 96)
    monkeypatch.setattr(settings, "real_ai_release_max_goal_credits", 10)
    monkeypatch.setattr(settings, "real_ai_release_max_cost_usd", Decimal("0.25"))

    ordinary_run = await _create_run(client, auth, project["id"], credit_budget=10)
    ordinary_lease = await _lease_run(
        client, ordinary_run["id"], worker_id="ordinary-eight-credit-worker",
    )
    for sequence in (1, 2):
        admitted = await _preflight(
            client,
            ordinary_run["id"],
            ordinary_lease["lease_token"],
            step_key=f"ordinary-{sequence}",
            envelope=4,
            bounded=True,
        )
        assert admitted.status_code == 200, admitted.text
    ordinary_blocked = await _preflight(
        client,
        ordinary_run["id"],
        ordinary_lease["lease_token"],
        step_key="ordinary-over-eight",
        envelope=1,
        bounded=True,
    )
    assert ordinary_blocked.status_code == 409, ordinary_blocked.text
    assert ordinary_blocked.json()["detail"]["code"] == "real_ai_release_ordinary_credit_cap"

    # Exercise the aggregate Goal branch in isolation from the ordinary-run
    # API policy. A real Goal passes a non-null goal object at this boundary;
    # the synthetic id intentionally matches this fixture run's null goal_id.
    async with SessionLocal() as session:
        goal_run = await session.get(AgentRun, UUID(ordinary_run["id"]))
        assert goal_run is not None
        goal_run.checkpoint = {
            **dict(goal_run.checkpoint or {}),
            "provider_calls_started": 0,
            "provider_credit_envelopes_started": 0,
            "provider_cost_envelopes_started_usd": "0",
        }
        await session.flush()
        resolved = ResolvedOrchestrationModel(
            role_key="bpmn",
            provider="openai",
            model_name=RUN_MODEL,
            reasoning_effort="low",
            source="run",
        )
        synthetic_goal = SimpleNamespace(id=None)
        for sequence, envelope in enumerate((3, 3, 3, 1), start=1):
            payload = AgentProviderCallPreflight(
                lease_token="g" * 32,
                role="bpmn",
                step_key=f"goal-{sequence}",
                credit_envelope=envelope,
            )
            gate = await admit_real_ai_release_provider_call(
                session, goal_run, synthetic_goal, resolved, payload,
            )
            assert gate is not None
            checkpoint = dict(goal_run.checkpoint or {})
            checkpoint["provider_calls_started"] = int(checkpoint.get("provider_calls_started") or 0) + 1
            checkpoint["provider_credit_envelopes_started"] = (
                int(checkpoint.get("provider_credit_envelopes_started") or 0) + envelope
            )
            checkpoint["provider_cost_envelopes_started_usd"] = str(
                Decimal(checkpoint.get("provider_cost_envelopes_started_usd") or "0")
                + Decimal(gate["call_cost_envelope_usd"])
            )
            goal_run.checkpoint = checkpoint
            await session.flush()
        assert gate["goal_credits_committed"] == 10

        with pytest.raises(HTTPException) as caught:
            await admit_real_ai_release_provider_call(
                session,
                goal_run,
                synthetic_goal,
                resolved,
                AgentProviderCallPreflight(
                    lease_token="g" * 32,
                    role="bpmn",
                    step_key="goal-over-ten",
                    credit_envelope=1,
                ),
            )
        assert caught.value.detail["code"] == "real_ai_release_goal_credit_cap"


async def test_real_ai_release_gate_blocks_next_dispatch_on_reserved_usd_cap(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    monkeypatch.setattr(settings, "real_ai_release_gate_confirm", "disposable-real-ai-release-gate")
    monkeypatch.setattr(settings, "real_ai_release_gate_project_id", UUID(project["id"]))
    monkeypatch.setattr(settings, "real_ai_release_max_provider_calls", 12)
    monkeypatch.setattr(settings, "real_ai_release_max_ordinary_credits", 6)
    monkeypatch.setattr(settings, "real_ai_release_max_suite_credits", 50)
    monkeypatch.setattr(settings, "real_ai_release_max_goal_credits", 10)
    monkeypatch.setattr(settings, "real_ai_release_max_cost_usd", Decimal("0.006"))

    run = await _create_run(client, auth, project["id"], credit_budget=10)
    lease = await _lease_run(client, run["id"], worker_id="release-cost-worker")
    for sequence, envelope in enumerate((2, 1), start=1):
        admitted = await _preflight(
            client,
            run["id"],
            lease["lease_token"],
            step_key=f"cost-{sequence}",
            envelope=envelope,
            bounded=True,
        )
        assert admitted.status_code == 200, admitted.text
    blocked = await _preflight(
        client,
        run["id"],
        lease["lease_token"],
        step_key="cost-over-cap",
        envelope=1,
        bounded=True,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "real_ai_release_cost_cap"
    async with SessionLocal() as session:
        stored = await session.get(AgentRun, UUID(run["id"]))
        assert stored is not None
        assert stored.checkpoint["provider_calls_started"] == 2
        assert Decimal(stored.checkpoint["provider_cost_envelopes_started_usd"]) == Decimal("0.006000")


async def test_billable_usage_rounds_sub_micro_cost_up_instead_of_giving_it_away(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"], credit_budget=2)
    lease = await _lease_run(client, run["id"], worker_id="zero-cost-worker")
    async with SessionLocal() as session:
        pricing = await session.scalar(select(AIModelPricing).where(
            AIModelPricing.provider == "openai",
            AIModelPricing.model_id == RUN_MODEL,
            AIModelPricing.is_active.is_(True),
        ))
        assert pricing is not None
        pricing.rates = {"input_uncached": "0.000001", "output": "0.000001"}
        await session.commit()
    admitted = await _preflight(
        client, run["id"], lease["lease_token"], step_key="zero-cost", envelope=2,
    )
    assert admitted.status_code == 200, admitted.text

    recorded = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
                "usage_reports": [_usage_report(
                    "zero-priced-request", input_tokens=1, output_tokens=0,
                    step_key="zero-cost",
            )],
        },
    )
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["usage"]["recorded_provider_cost_usd"] == "0.000001"
    async with SessionLocal() as session:
        event = await session.scalar(select(AIUsageEvent).where(
            AIUsageEvent.provider_request_id == "zero-priced-request",
        ))
        assert event is not None
        assert event.actual_cost_usd == Decimal("0.000001")


async def test_provider_preflight_rechecks_current_project_model_allowlist(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"], credit_budget=3)
    lease = await _lease_run(client, run["id"], worker_id="model-policy-worker")

    narrowed = await client.patch(
        f"/api/v1/projects/{project['id']}/ai/configuration",
        headers=auth,
        json={"allowed_model_ids": [f"openai:{OVERRIDE_MODEL}"]},
    )
    assert narrowed.status_code == 200, narrowed.text

    blocked = await _preflight(
        client,
        run["id"],
        lease["lease_token"],
        step_key="specialist_bpmn",
        envelope=3,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == (
        "The selected AI model is no longer enabled for this project."
    )


async def test_usage_is_ingested_immediately_and_linked_to_its_durable_step(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"], credit_budget=5)
    lease = await _lease_run(client, run["id"], worker_id="usage-worker")
    step = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/steps/specialist_bpmn",
        headers=WORKER_HEADERS,
        json=_step_checkpoint(lease["lease_token"]),
    )
    assert step.status_code == 200, step.text

    ingested = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "usage_reports": [_usage_report(
                "immediate-step-usage", input_tokens=2_500, output_tokens=500,
            )],
        },
    )
    assert ingested.status_code == 200, ingested.text
    assert ingested.json()["credits_recorded"] == 3
    assert ingested.json()["usage"]["credits_consumed"] == 3
    assert ingested.json()["usage"]["credits_reserved"] == 2

    async with SessionLocal() as session:
        event = await session.scalar(select(AIUsageEvent).where(
            AIUsageEvent.agent_run_id == UUID(run["id"]),
            AIUsageEvent.event_type == "consumption",
            AIUsageEvent.provider_request_id == "immediate-step-usage",
        ))
        assert event is not None
        assert event.agent_run_step_id == UUID(step.json()["id"])
        stored_run = await session.get(AgentRun, UUID(run["id"]))
        assert stored_run is not None
        assert stored_run.status == "running"
        assert stored_run.finished_at is None


async def test_two_role_usage_keeps_one_tiny_wallet_hold_and_duplicate_reports_are_idempotent(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    async with SessionLocal() as session:
        project_row = await session.get(Project, UUID(project["id"]))
        assert project_row is not None
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == project_row.organization_id,
        ))
        assert balance is not None
        balance.balance = Decimal("0.010000")
        await session.commit()

    run = await _create_run(
        client, auth, project["id"], credit_budget=5, max_attempts=1,
    )
    lease = await _lease_run(client, run["id"], worker_id="tiny-wallet-worker")
    first_preflight = await _preflight(
        client,
        run["id"],
        lease["lease_token"],
        step_key="specialist_bpmn",
        envelope=3,
        role="bpmn",
    )
    assert first_preflight.status_code == 200, first_preflight.text

    first_report = _usage_report(
        "tiny-wallet-bpmn", input_tokens=2_500, output_tokens=500,
    )
    first_usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={"lease_token": lease["lease_token"], "usage_reports": [first_report]},
    )
    assert first_usage.status_code == 200, first_usage.text
    assert first_usage.json()["credits_recorded"] == 3

    async with SessionLocal() as session:
        reservation = await session.scalar(select(CreditReservation).where(
            CreditReservation.reference_id == run["id"],
        ))
        project_row = await session.get(Project, UUID(project["id"]))
        assert reservation is not None and project_row is not None
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == project_row.organization_id,
        ))
        assert balance is not None
        assert reservation.status == "reserved"
        assert reservation.reserved_amount == Decimal("0.006500")
        assert reservation.settled_amount == Decimal("0.003500")
        assert balance.balance == Decimal("0.006500")
        assert balance.reserved == Decimal("0.006500")

    competing = await client.post(
        f"/api/v1/projects/{project['id']}/agent-runs",
        headers=auth,
        json={
            "title": "Must not double spend the tiny wallet",
            "instructions": "This run must wait for the active monetary hold.",
            "credit_budget": 1,
            "max_attempts": 1,
        },
    )
    assert competing.status_code == 403, competing.text
    assert competing.json()["detail"]["code"] == "insufficient_credits"

    duplicate = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={"lease_token": lease["lease_token"], "usage_reports": [first_report]},
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["credits_recorded"] == 0

    second_preflight = await _preflight(
        client,
        run["id"],
        lease["lease_token"],
        step_key="specialist_docs",
        envelope=2,
        role="docs",
    )
    assert second_preflight.status_code == 200, second_preflight.text
    second_usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "usage_reports": [{
                **_usage_report(
                    "tiny-wallet-docs", input_tokens=1_500, output_tokens=500,
                ),
                "step_key": "specialist_docs",
            }],
        },
    )
    assert second_usage.status_code == 200, second_usage.text
    assert second_usage.json()["credits_recorded"] == 2

    finished = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Two roles completed within one wallet hold."},
        },
    )
    assert finished.status_code == 200, finished.text
    assert finished.json()["status"] == "completed"

    async with SessionLocal() as session:
        reservation = await session.scalar(select(CreditReservation).where(
            CreditReservation.reference_id == run["id"],
        ))
        project_row = await session.get(Project, UUID(project["id"]))
        assert reservation is not None and project_row is not None
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == project_row.organization_id,
        ))
        assert balance is not None
        assert reservation.status == "settled"
        assert reservation.reserved_amount == Decimal("0.000000")
        assert reservation.settled_amount == Decimal("0.006000")
        assert balance.balance == Decimal("0.004000")
        assert balance.reserved == Decimal("0.000000")


async def test_non_goal_billed_retry_clamps_second_attempt_to_remaining_budget(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(
        client, auth, project["id"], credit_budget=5, max_attempts=2,
    )
    first_lease = await _lease_run(client, run["id"], worker_id="retry-worker-1")
    first_preflight = await _preflight(
        client,
        run["id"],
        first_lease["lease_token"],
        step_key="attempt-1-bpmn",
        envelope=3,
    )
    assert first_preflight.status_code == 200, first_preflight.text
    first_usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": first_lease["lease_token"],
                "usage_reports": [_usage_report(
                    "retry-attempt-1", input_tokens=2_500, output_tokens=500,
                    step_key="attempt-1-bpmn",
            )],
        },
    )
    assert first_usage.status_code == 200, first_usage.text
    assert first_usage.json()["credits_recorded"] == 3

    first_failure = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": first_lease["lease_token"],
            "outcome": "failed",
            "error": "Retryable provider failure after billing",
        },
    )
    assert first_failure.status_code == 200, first_failure.text
    assert first_failure.json()["status"] == "queued"
    assert first_failure.json()["credit_budget"] == 2
    assert first_failure.json()["credits_consumed"] == 3
    assert first_failure.json()["credits_reserved"] == 2
    assert first_failure.json()["goal_id"] is None

    second_lease = await _lease_run(client, run["id"], worker_id="retry-worker-2")
    assert second_lease["run"]["attempt"] == 2
    assert second_lease["run"]["credit_budget"] == 2
    second_preflight = await _preflight(
        client,
        run["id"],
        second_lease["lease_token"],
        step_key="attempt-2-bpmn",
        envelope=2,
    )
    assert second_preflight.status_code == 200, second_preflight.text
    assert second_preflight.json()["credit_envelopes_started"] == 5

    over_cap = await _preflight(
        client,
        run["id"],
        second_lease["lease_token"],
        step_key="attempt-2-extra",
        envelope=1,
    )
    assert over_cap.status_code == 409, over_cap.text
    assert over_cap.json()["detail"]["code"] == "agent_run_call_budget_exhausted"

    second_usage = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/usage",
        headers=WORKER_HEADERS,
        json={
            "lease_token": second_lease["lease_token"],
            "usage_reports": [_usage_report(
                "retry-attempt-2", input_tokens=1_500, output_tokens=500,
                step_key="attempt-2-bpmn",
            )],
        },
    )
    assert second_usage.status_code == 200, second_usage.text
    assert second_usage.json()["credits_recorded"] == 2

    final_failure = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": second_lease["lease_token"],
            "outcome": "failed",
            "error": "Final provider failure",
        },
    )
    assert final_failure.status_code == 200, final_failure.text
    assert final_failure.json()["status"] == "failed"
    assert final_failure.json()["attempt"] == 2
    assert final_failure.json()["credit_budget"] == 2
    assert final_failure.json()["credits_consumed"] == 5
    assert final_failure.json()["credits_reserved"] == 0


async def test_two_operation_agent_change_set_applies_atomically(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"])
    lease = await _lease_run(client, run["id"], worker_id="change-set-success-worker")

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Two operations composed"},
            "change_set": _two_board_change_set("successful"),
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"

    async with SessionLocal() as session:
        boards = list(await session.scalars(
            select(Board)
            .where(Board.project_id == UUID(project["id"]), Board.deleted_at.is_(None))
            .order_by(Board.name)
        ))
        assert [board.name for board in boards] == [
            "successful board one",
            "successful board two",
        ]
        proposal = await session.get(
            ProjectChangeProposal, UUID(completed.json()["proposal_id"]),
        )
        assert proposal is not None
        assert proposal.status == "applied"
        operations = list(await session.scalars(
            select(ProjectChangeOperation)
            .where(ProjectChangeOperation.proposal_id == proposal.id)
            .order_by(ProjectChangeOperation.sequence)
        ))
        assert [operation.status for operation in operations] == ["applied", "applied"]
        assert [operation.result["board"]["name"] for operation in operations] == [
            "successful board one",
            "successful board two",
        ]
        idempotency_count = await session.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.operation_type == f"agent-change-set:{proposal.id}")
        )
        assert idempotency_count == 1


@pytest.mark.parametrize(
    ("case_name", "expected_domain"),
    [
        ("bpmn_refund", "bpmn"),
        ("bpmn_order", "bpmn"),
        ("org_retail", "org_chart"),
        ("org_saas", "org_chart"),
        ("dbml_retail", "dbml"),
        ("dbml_projects", "dbml"),
        ("timeline_retail", "timeline"),
        ("timeline_migration", "timeline"),
        ("docs_runbook", "docs"),
        ("docs_onboarding", "docs"),
        ("canvas_architecture", "generic_canvas"),
        ("canvas_journey", "generic_canvas"),
    ],
)
async def test_golden_specialist_change_set_applies_versions_and_reconstructs_exactly(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
    case_name: str,
    expected_domain: str,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    board = await _seed_golden_board(project["id"], case_name)
    domain, operation, payload = golden_specialist_case(
        case_name,
        board_id=str(board["id"]),
        project_id=project["id"],
    )
    assert domain == expected_domain

    run = await _create_run(client, auth, project["id"])
    lease = await _lease_run(
        client,
        run["id"],
        worker_id=f"golden-{case_name}-worker",
    )
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {
                "summary": f"Applied and persisted golden {case_name}",
                "selected_domains": [domain],
            },
            "change_set": {
                "summary": f"Apply golden {case_name}",
                "idempotency_key": f"golden-{case_name}-{run['id']}",
                "operations": [{
                    "domain": domain,
                    "operation": operation,
                    "summary": f"Create golden {case_name}",
                    "payload": payload,
                }],
                "validation_reports": [{
                    "domain": domain,
                    "valid": True,
                    "errors": [],
                }],
            },
        },
    )
    assert completed.status_code == 200, completed.text
    body = completed.json()
    assert body["status"] == "completed", body
    assert body["result"]["selected_domains"] == [domain]

    project_id = UUID(project["id"])
    applied_version_id = UUID(body["result"]["applied_version_id"])
    async with SessionLocal() as session:
        versions = list(await session.scalars(
            select(ProjectVersion)
            .where(ProjectVersion.project_id == project_id)
            .order_by(ProjectVersion.sequence)
        ))
        assert len(versions) == 2
        assert versions[-1].id == applied_version_id
        assert versions[-1].sequence == versions[0].sequence + 1
        assert versions[-1].ai_provenance == {
            "kind": "agent",
            "agent_run_id": run["id"],
            "proposal_id": body["proposal_id"],
        }

        reconstructed = await reconstruct_version_state(session, versions[-1])
        current = await serialize_project_state(
            session,
            await session.get(Project, project_id),
        )
        assert reconstructed == current
        await _assert_golden_domain_state(
            session,
            case_name=case_name,
            domain=domain,
            payload=payload,
            project_id=project_id,
            board_id=UUID(str(board["id"])),
            applied_version_id=applied_version_id,
        )

        proposal = await session.get(
            ProjectChangeProposal,
            UUID(body["proposal_id"]),
        )
        assert proposal is not None and proposal.status == "applied"
        operations = list(await session.scalars(select(ProjectChangeOperation).where(
            ProjectChangeOperation.proposal_id == proposal.id,
        )))
        assert len(operations) == 1
        assert operations[0].status == "applied"
        assert operations[0].domain == domain
        assert operations[0].operation == operation
        if domain != "docs":
            assert operations[0].result["placement"]["policy"] == "avoid_overlap"


async def test_second_operation_failure_rolls_back_the_entire_agent_change_set(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    run = await _create_run(client, auth, project["id"])
    lease = await _lease_run(client, run["id"], worker_id="change-set-failure-worker")
    apply_operation = change_sets._apply_domain_operation
    call_count = 0

    async def fail_second_operation(session, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise ValueError("Injected second-operation failure")
        return await apply_operation(session, **kwargs)

    monkeypatch.setattr(change_sets, "_apply_domain_operation", fail_second_operation)
    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "This change set must roll back"},
            "change_set": _two_board_change_set("rolled-back"),
        },
    )
    assert completed.status_code == 200, completed.text
    assert call_count == 2
    assert completed.json()["status"] == "failed"
    assert completed.json()["error"] == "Injected second-operation failure"

    async with SessionLocal() as session:
        board_count = await session.scalar(
            select(func.count())
            .select_from(Board)
            .where(Board.project_id == UUID(project["id"]), Board.deleted_at.is_(None))
        )
        assert board_count == 0
        proposal = await session.get(
            ProjectChangeProposal, UUID(completed.json()["proposal_id"]),
        )
        assert proposal is not None
        assert proposal.status == "failed"
        operations = list(await session.scalars(
            select(ProjectChangeOperation)
            .where(ProjectChangeOperation.proposal_id == proposal.id)
            .order_by(ProjectChangeOperation.sequence)
        ))
        assert [operation.status for operation in operations] == ["failed", "failed"]
        assert all(
            operation.result == {"error": "Injected second-operation failure"}
            for operation in operations
        )
        idempotency_count = await session.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.operation_type == f"agent-change-set:{proposal.id}")
        )
        assert idempotency_count == 0


async def test_worker_completion_applies_canonical_timeline_and_document_deletes(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    monkeypatch.setattr(settings, "agent_worker_secret", WORKER_SECRET)
    project = await _create_ai_project(client, auth)
    content = await _seed_deletable_content(project["id"])
    run = await _create_run(client, auth, project["id"])
    lease = await _lease_run(client, run["id"], worker_id="delete-boundary-worker")

    completed = await client.post(
        f"/api/v1/agent-worker/runs/{run['id']}/complete",
        headers=WORKER_HEADERS,
        json={
            "lease_token": lease["lease_token"],
            "outcome": "completed",
            "result": {"summary": "Applied two explicitly requested deletions"},
            "change_set": {
                "summary": "Delete the requested timeline and document",
                "idempotency_key": "canonical-delete-boundary",
                "operations": [
                    {
                        "domain": "timeline",
                        "operation": "delete_timeline",
                        "summary": "Delete the obsolete timeline",
                        "payload": {
                            "timeline_id": content["timeline_id"],
                            "board_id": content["board_id"],
                            "base_revision": content["board_revision"],
                            "expected_revision": content["timeline_revision"],
                            "confirmed_user_intent": "delete_timeline",
                            "confirm_delete": True,
                            "deletion_reason": "The user explicitly requested this timeline deletion.",
                        },
                    },
                    {
                        "domain": "docs",
                        "operation": "delete_document",
                        "summary": "Delete the obsolete document",
                        "payload": {
                            "document_id": content["document_id"],
                            "expected_updated_at": content["document_updated_at"],
                            "confirmed_user_intent": "delete_document",
                            "confirm_delete": True,
                            "deletion_reason": "The user explicitly requested this document deletion.",
                        },
                    },
                ],
            },
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"

    async with SessionLocal() as session:
        timeline = await session.get(Timeline, UUID(str(content["timeline_id"])))
        document = await session.get(ProjectDocument, UUID(str(content["document_id"])))
        root = await session.get(CanvasNode, UUID(str(content["timeline_node_id"])))
        assert timeline is not None and timeline.deleted_at is not None
        assert document is not None and document.deleted_at is not None
        assert root is not None and root.deleted_at is not None
        assert int(await session.scalar(select(func.count(TimelinePlacement.id)).where(
            TimelinePlacement.timeline_id == timeline.id,
        )) or 0) == 0
