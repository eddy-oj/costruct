from __future__ import annotations

import asyncio
from collections import Counter
from copy import deepcopy

import pytest

from app.ai_orchestration import (
    ContextBroker,
    IntentDecision,
    IntentRouter,
    OperationDraft,
    OrchestrationExecutionError,
    SpecialistDraft,
    SpecialistOrchestrator,
)
from app.ai_orchestration.router import RouterConfigurationError
from app.ai_orchestration.coordinator import RecoverableSpecialistGenerationError


@pytest.mark.parametrize(
    ("goal", "expected", "expected_model_calls"),
    [
        ("Create an organisational chart for support roles.", "org_chart", 0),
        ("Create a BPMN workflow for claims approval.", "bpmn", 0),
        ("Create a delivery timeline with milestones.", "timeline", 0),
        ("Write docs for the release.", "docs", 0),
        ("Create an application architecture model object.", "generic_canvas", 0),
        ("Create a DBML database schema.", "dbml", 0),
    ],
)
async def test_deterministic_router_covers_all_six_domains_and_only_escalates_ambiguous_writes(
    goal: str,
    expected: str,
    expected_model_calls: int,
) -> None:
    model_calls = 0

    async def fallback(_goal, _deterministic):
        nonlocal model_calls
        model_calls += 1
        return []

    decisions, metadata = await IntentRouter(fallback).route(goal)

    assert [decision.key for decision in decisions] == [expected]
    assert metadata["model_called"] is bool(expected_model_calls)
    assert model_calls == expected_model_calls


@pytest.mark.parametrize(
    ("expected", "prompt"),
    [
        ("bpmn", "Create a BPMN process for a shop customer refund with an eligibility decision and refund and rejection outcomes. Ask no questions."),
        ("bpmn", "Create a BPMN process for online-order payment authorisation, inventory allocation, dispatch, payment failure and out-of-stock outcomes."),
        ("org_chart", "Create an organisation structure for a small bakery with an owner, store manager and functional teams. Show clear reporting lines."),
        ("org_chart", "Create an organisational structure for a growing SaaS company with a CEO and product, engineering, sales, success and finance leadership."),
        ("dbml", "Create a DBML data model for customers, products, orders, order items and payments with primary keys and valid relationships."),
        ("dbml", "Create a DBML data model for workspaces, users, projects, tasks, comments and project membership with valid foreign keys."),
        ("timeline", "Create a two-week timeline for opening a retail shop with planning, supplier setup, staff training and an opening milestone."),
        ("timeline", "Create a six-week software migration timeline with discovery, data migration, testing, cutover and support milestones."),
        ("docs", "Create a concise incident-response runbook with triage, communication, containment, recovery and retrospective sections."),
        ("docs", "Create an employee onboarding guide covering preparation, first-day access, first-week learning and a 30-day review."),
        ("generic_canvas", "Create a system architecture diagram containing a web application, API, worker service, database and message queue."),
        ("generic_canvas", "Create a customer-support journey diagram from contact through triage, self-service, agent escalation and resolution."),
    ],
)
async def test_golden_single_domain_prompts_route_without_model_fallback(
    expected: str,
    prompt: str,
) -> None:
    model_calls = 0

    async def fallback(_goal, _deterministic):
        nonlocal model_calls
        model_calls += 1
        return []

    decisions, metadata = await IntentRouter(fallback).route(prompt)

    assert [decision.key for decision in decisions] == [expected]
    assert metadata["mode"] == "deterministic"
    assert metadata["model_called"] is False
    assert model_calls == 0


async def test_model_router_cannot_drop_explicit_domains_and_is_capped_at_four() -> None:
    model_calls = 0

    async def fallback(_goal, _deterministic):
        nonlocal model_calls
        model_calls += 1
        return [IntentDecision("docs", 0.6, "model choice")]

    goal = (
        "Create an org chart, BPMN workflow, timeline, DBML database, documentation, "
        "and an inventory-backed Application model object."
    )
    decisions, metadata = await IntentRouter(fallback).route(goal)

    assert model_calls == 0
    assert metadata["mode"] == "deterministic_overflow"
    assert metadata["model_called"] is False
    assert [decision.key for decision in decisions] == ["org_chart", "bpmn", "timeline", "dbml"]
    assert metadata["detected_domains"] == [
        "org_chart", "bpmn", "timeline", "dbml", "docs", "generic_canvas",
    ]
    assert metadata["selected_domains"] == ["org_chart", "bpmn", "timeline", "dbml"]
    assert metadata["omitted_domains"] == ["docs", "generic_canvas"]
    assert metadata["omitted_explicit_domains"] == ["docs", "generic_canvas"]
    assert metadata["truncated"] is True


async def test_model_router_also_discloses_domains_omitted_by_the_bound() -> None:
    async def fallback(_goal, _deterministic):
        return [IntentDecision(key, 0.7, "model choice") for key in (
            "docs", "generic_canvas", "timeline", "dbml", "org_chart", "bpmn",
        )]

    decisions, metadata = await IntentRouter(fallback).route("Build the requested project content.")

    assert metadata["mode"] == "model"
    assert metadata["model_called"] is True
    assert [decision.key for decision in decisions] == [
        "docs", "generic_canvas", "timeline", "dbml",
    ]
    assert metadata["omitted_domains"] == ["org_chart", "bpmn"]
    assert [item["key"] for item in metadata["omitted_intents"]] == ["org_chart", "bpmn"]


async def test_router_configuration_failure_is_not_silently_remapped_to_generic() -> None:
    async def fallback(_goal, _deterministic):
        raise RouterConfigurationError("invalid override")

    with pytest.raises(RouterConfigurationError, match="invalid override"):
        await IntentRouter(fallback).route("Build the requested project content.")


def test_context_broker_scopes_active_board_topology_by_domain() -> None:
    project_context = {
        "project": {"id": "project-1", "name": "Architecture"},
        "boards": [
            {"id": "board-other", "name": "Other"},
            {"id": "board-active", "name": "Current"},
        ],
        "modelObjects": [
            {"id": "role-1", "objectType": "role", "name": "Owner"},
            {"id": "app-1", "objectType": "application", "name": "Portal"},
            {"id": "db-1", "objectType": "database", "name": "Core"},
        ],
        "documents": [{"id": "doc-1", "title": "Runbook", "contentPreview": "Safe."}],
        "boardSnapshots": {
            "board-active": {
                "board": {"id": "board-active", "name": "Current"},
                "nodes": [
                    {"id": "bpmn-start", "nodeType": "bpmnStartEvent", "label": "Start"},
                    {"id": "bpmn-task", "nodeType": "bpmnTask", "label": "Review"},
                    {"id": "generic-node", "nodeType": "rect", "label": "Portal"},
                ],
                "edges": [
                    {"id": "flow", "sourceNodeId": "bpmn-start", "targetNodeId": "bpmn-task"},
                    {"id": "cross", "sourceNodeId": "bpmn-task", "targetNodeId": "generic-node"},
                ],
                "timelines": [{"id": "timeline-1"}],
                "timelineTasks": [{"id": "timeline-task-1"}],
            },
        },
    }
    broker = ContextBroker(project_context, active_board_id="board-active")

    bpmn = broker.build("bpmn")
    docs = broker.build("docs")
    generic = broker.build("generic_canvas")

    assert bpmn.data["active_board"]["id"] == "board-active"
    assert [node["id"] for node in bpmn.data["nodes"]] == ["bpmn-start", "bpmn-task"]
    assert [edge["id"] for edge in bpmn.data["edges"]] == ["flow"]
    assert "model_objects" not in bpmn.data
    assert docs.data["documents"][0]["id"] == "doc-1"
    assert "nodes" not in docs.data
    assert len(generic.data["nodes"]) == 3
    assert len(generic.data["edges"]) == 2


def test_context_broker_does_not_substitute_another_board_for_missing_selection() -> None:
    broker = ContextBroker(
        {
            "boards": [{"id": "other-board", "name": "Other"}],
            "activeBoardSnapshot": {
                "board": {"id": "other-board"},
                "nodes": [{"id": "private-to-other-board"}],
            },
        },
        active_board_id="missing-board",
    )

    context = broker.build("generic_canvas")

    assert context.data["active_board"] is None
    assert context.data["nodes"] == []
    assert context.metadata["active_board_id"] == ""


async def test_specialists_fan_out_with_three_call_limit_and_compose_in_router_order() -> None:
    decisions = [
        IntentDecision("org_chart", 0.9),
        IntentDecision("bpmn", 0.9),
        IntentDecision("timeline", 0.9),
        IntentDecision("dbml", 0.9),
    ]

    class StaticRouter:
        async def route(self, _goal):
            return decisions, {"mode": "test"}

    active = 0
    peak = 0
    all_started = asyncio.Event()

    async def generate(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if peak == 3:
            all_started.set()
        await asyncio.wait_for(all_started.wait(), timeout=1)
        await asyncio.sleep(0.01 if request.decision.key == "org_chart" else 0)
        active -= 1
        return SpecialistDraft(
            intent=request.decision.key,
            summary=f"{request.decision.key} ready.",
            operations=(OperationDraft(f"apply_{request.decision.key}_patch", {"key": request.decision.key}),),
        )

    workflow = SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=lambda *_args: [],
    )
    result = await workflow.run(goal="Create four domains", project_context={})

    assert peak == 3
    assert result.metadata["selected_specialists"] == [
        "org_chart", "bpmn", "timeline", "dbml",
    ]
    assert [operation.payload["key"] for operation in result.composed.operations] == [
        "org_chart", "bpmn", "timeline", "dbml",
    ]
    assert [section["key"] for section in result.composed.review_sections] == [
        "org_chart", "bpmn", "timeline", "dbml",
    ]


async def test_specialist_gets_exactly_one_validation_feedback_repair() -> None:
    class StaticRouter:
        async def route(self, _goal):
            return [IntentDecision("dbml", 0.9)], {"mode": "test"}

    requests = []

    async def generate(request):
        requests.append(request)
        operation = "invalid_dbml" if not request.validation_errors else "apply_dbml_schema_patch"
        return SpecialistDraft(
            intent="dbml",
            operations=(OperationDraft(operation, {"database_name": "Core"}),),
            usage_reports=({"request_id": f"request-{len(requests)}", "credits": 1},),
        )

    def validate(_decision, draft, _context):
        return [] if draft.operations[0].operation == "apply_dbml_schema_patch" else ["unsupported operation"]

    result = await SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=validate,
    ).run(goal="Create DBML Core", project_context={})

    assert len(requests) == 2
    assert requests[0].validation_errors == ()
    assert requests[1].validation_errors == ("unsupported operation",)
    assert result.composed.operations[0].operation == "apply_dbml_schema_patch"
    checkpoint = result.checkpoint["specialists"]["dbml"]
    assert checkpoint["repair_count"] == 1
    assert checkpoint["attempt"] == 2
    assert checkpoint["usage_reports"] == [
        {"request_id": "request-1", "credits": 1},
        {"request_id": "request-2", "credits": 1},
    ]
    assert result.metadata["usage_reports"] == checkpoint["usage_reports"]


async def test_provider_truncation_consumes_the_same_single_repair_budget() -> None:
    class StaticRouter:
        async def route(self, _goal):
            return [IntentDecision("bpmn", 0.9)], {"mode": "test"}

    requests = []

    async def generate(request):
        requests.append(request)
        if len(requests) == 1:
            raise RecoverableSpecialistGenerationError(
                "provider_output_truncated: return one complete replacement",
                usage_reports=({"request_id": "truncated", "credits": 3},),
            )
        return SpecialistDraft(
            intent="bpmn",
            operations=(OperationDraft("create_bpmn_process_v2", {"document": {}}),),
            usage_reports=({"request_id": "repair", "credits": 4},),
        )

    result = await SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=lambda *_args: (),
    ).run(goal="Create a BPMN process", project_context={})

    assert len(requests) == 2
    assert requests[1].validation_errors == (
        "provider_output_truncated: return one complete replacement",
    )
    checkpoint = result.checkpoint["specialists"]["bpmn"]
    assert checkpoint["repair_count"] == 1
    assert checkpoint["usage_reports"] == [
        {"request_id": "truncated", "credits": 3},
        {"request_id": "repair", "credits": 4},
    ]


async def test_resume_reuses_completed_sibling_and_only_retries_unfinished_step() -> None:
    route_calls = 0

    class StaticRouter:
        async def route(self, _goal):
            nonlocal route_calls
            route_calls += 1
            return [
                IntentDecision("bpmn", 0.9),
                IntentDecision("dbml", 0.9),
            ], {"mode": "test"}

    calls: Counter[str] = Counter()
    bpmn_finished = asyncio.Event()
    fail_dbml_once = True

    async def generate(request):
        nonlocal fail_dbml_once
        calls[request.decision.key] += 1
        if request.decision.key == "bpmn":
            bpmn_finished.set()
        else:
            await asyncio.wait_for(bpmn_finished.wait(), timeout=1)
            if fail_dbml_once:
                fail_dbml_once = False
                raise RuntimeError("simulated provider crash")
        return SpecialistDraft(
            intent=request.decision.key,
            operations=(OperationDraft(f"apply_{request.decision.key}_patch", {}),),
        )

    persisted: list[dict] = []

    async def checkpoint_callback(value):
        persisted.append(deepcopy(value))

    workflow = SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=lambda *_args: [],
        checkpoint_callback=checkpoint_callback,
    )
    with pytest.raises(
        OrchestrationExecutionError,
        match=r"dbml specialist failed \(RuntimeError\): simulated provider crash",
    ):
        await workflow.run(goal="Create BPMN and DBML", project_context={})

    interrupted = persisted[-1]
    assert interrupted["specialists"]["bpmn"]["status"] == "completed"
    assert interrupted["specialists"]["dbml"]["status"] == "pending"
    assert interrupted["specialists"]["dbml"]["error_type"] == "RuntimeError"
    assert interrupted["specialists"]["dbml"]["error_message"] == "simulated provider crash"

    result = await workflow.run(
        goal="Create BPMN and DBML",
        project_context={},
        checkpoint=interrupted,
    )

    assert route_calls == 1
    assert calls == Counter({"dbml": 2, "bpmn": 1})
    assert [operation.operation for operation in result.composed.operations] == [
        "apply_bpmn_patch", "apply_dbml_patch",
    ]


async def test_specialist_failure_redacts_credentials_but_preserves_safe_provider_diagnostic() -> None:
    class StaticRouter:
        async def route(self, _goal):
            return [IntentDecision("bpmn", 0.9)], {"mode": "test"}

    async def generate(_request):
        raise RuntimeError(
            "Could not count input tokens: OpenAI returned HTTP 401 (invalid_api_key); "
            "Authorization: Bearer sk-example-secret-value"
        )

    persisted: list[dict] = []
    workflow = SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=lambda *_args: [],
        checkpoint_callback=lambda value: _append_checkpoint(persisted, value),
    )

    with pytest.raises(OrchestrationExecutionError) as caught:
        await workflow.run(goal="Create a BPMN process", project_context={})

    message = str(caught.value)
    assert "HTTP 401 (invalid_api_key)" in message
    assert "sk-example" not in message
    assert "[redacted credential]" in message
    checkpoint = persisted[-1]["specialists"]["bpmn"]
    assert checkpoint["error_type"] == "RuntimeError"
    assert "invalid_api_key" in checkpoint["error_message"]
    assert "sk-example" not in checkpoint["error_message"]


async def _append_checkpoint(target: list[dict], value: dict) -> None:
    target.append(deepcopy(value))


async def test_checkpoint_is_goal_bound_and_invalid_specialist_is_not_composed() -> None:
    class StaticRouter:
        async def route(self, _goal):
            return [IntentDecision("timeline", 0.9)], {"mode": "test"}

    calls = 0

    async def generate(request):
        nonlocal calls
        calls += 1
        return SpecialistDraft(
            intent=request.decision.key,
            operations=(OperationDraft("invalid", {}),),
        )

    workflow = SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=lambda *_args: ["invalid timeline operation"],
    )
    result = await workflow.run(goal="Create timeline", project_context={})

    assert calls == 2
    assert result.composed is None
    assert result.metadata["invalid_specialists"] == {
        "timeline": ["invalid timeline operation"],
    }
    assert result.drafts == ()
    with pytest.raises(ValueError, match="does not belong"):
        await workflow.run(
            goal="Different goal",
            project_context={},
            checkpoint=result.checkpoint,
        )


async def test_one_invalid_domain_prevents_a_partial_multi_domain_proposal() -> None:
    class StaticRouter:
        async def route(self, _goal):
            return [
                IntentDecision("bpmn", 0.9),
                IntentDecision("dbml", 0.9),
            ], {"mode": "test"}

    async def generate(request):
        operation = (
            "apply_bpmn_process_patch"
            if request.decision.key == "bpmn"
            else "unsupported_dbml_operation"
        )
        return SpecialistDraft(
            intent=request.decision.key,
            operations=(OperationDraft(operation, {}),),
        )

    def validate(decision, _draft, _context):
        return [] if decision.key == "bpmn" else ["unsupported DBML operation"]

    result = await SpecialistOrchestrator(
        router=StaticRouter(),
        generate=generate,
        validate=validate,
    ).run(goal="Create BPMN and DBML", project_context={})

    assert result.composed is None
    assert [draft.intent for draft in result.drafts] == ["bpmn"]
    assert result.metadata["invalid_specialists"] == {
        "dbml": ["unsupported DBML operation"],
    }
