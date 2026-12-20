from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
from uuid import uuid4

import pytest

import app.ai_orchestration.worker_runtime as worker_runtime
from app.agent_worker import ProviderExecutionError, ProviderResult
from app.ai_orchestration.types import ContextPack, IntentDecision, OperationDraft, SpecialistDraft
from app.ai_orchestration.worker_runtime import (
    _apply_resolved_board_target,
    _normalize_dbml_operation,
    _normalize_generic_canvas_operation,
    _normalize_timeline_operation,
    _rebase_board_revisions,
    _validate_domain_draft,
    execute_orchestrated_run,
)


def pizza_refund_payload(board_id: str) -> dict:
    return {
        "board_id": board_id,
        "expected_board_revision": 0,
        "document": {
            "process": {
                "key": "pizza-refund",
                "name": "Pizza shop sales refund",
                "primary_participant_name": "Pizza shop team",
            },
            "pools": [{"key": "customer", "name": "Customer"}],
            "lanes": [
                {"key": "customer-service", "name": "Customer Service", "role": "Customer Service", "order": 0},
                {"key": "finance", "name": "Finance", "role": "Finance", "order": 1},
            ],
            "nodes": [
                {"key": "shop-start", "node_type": "bpmnStartEvent", "name": "Refund request received", "lane_key": "customer-service", "role": "Customer Service", "event_definition": "message"},
                {"key": "verify", "node_type": "bpmnTask", "name": "Verify purchase and eligibility", "lane_key": "customer-service", "role": "Customer Service", "task_type": "userTask"},
                {"key": "eligible", "node_type": "bpmnGateway", "name": "Refund eligible?", "lane_key": "customer-service", "role": "Customer Service", "gateway_type": "exclusive"},
                {"key": "issue", "node_type": "bpmnTask", "name": "Issue refund", "lane_key": "finance", "role": "Finance", "task_type": "serviceTask"},
                {"key": "notify", "node_type": "bpmnTask", "name": "Notify customer", "lane_key": "customer-service", "role": "Customer Service", "task_type": "sendTask"},
                {"key": "shop-end", "node_type": "bpmnEndEvent", "name": "Refund case closed", "lane_key": "customer-service", "role": "Customer Service"},
            ],
            "flows": [
                {"key": "m1", "source_key": "customer", "target_key": "shop-start", "flow_kind": "message"},
                {"key": "s1", "source_key": "shop-start", "target_key": "verify"},
                {"key": "s2", "source_key": "verify", "target_key": "eligible"},
                {"key": "s3", "source_key": "eligible", "target_key": "issue", "condition": "Eligible", "name": "Yes"},
                {"key": "s4", "source_key": "eligible", "target_key": "notify", "is_default": True, "name": "No"},
                {"key": "s5", "source_key": "issue", "target_key": "notify"},
                {"key": "s6", "source_key": "notify", "target_key": "shop-end"},
                {"key": "m2", "source_key": "notify", "target_key": "customer", "flow_kind": "message"},
            ],
            "lane_inference": {"enabled": False},
        },
    }


def test_bpmn_ai_create_enforces_compact_graph_before_geometry_repair():
    payload = pizza_refund_payload(str(uuid4()))
    payload["document"]["nodes"].extend(
        {
            "key": f"extra-{index}",
            "node_type": "bpmnTask",
            "name": f"Extra {index}",
        }
        for index in range(9)
    )
    payload["document"]["flows"].extend(
        {
            "key": f"extra-flow-{index}",
            "source_key": "verify",
            "target_key": f"extra-{index}",
        }
        for index in range(11)
    )
    draft = SpecialistDraft(
        intent="bpmn",
        summary="Oversized BPMN",
        operations=(OperationDraft("create_bpmn_process_v2", payload),),
    )

    errors = _validate_domain_draft(
        IntentDecision("bpmn"),
        draft,
        ContextPack(intent="bpmn", data={}),
    )

    assert any("limited to 14 nodes" in error and "15" in error for error in errors)
    assert any("limited to 18 flows" in error and "19" in error for error in errors)


def test_new_board_target_prepends_atomic_symbolic_board_creation():
    operations = _apply_resolved_board_target([{
        "domain": "org_chart",
        "operation": "create_org_chart",
        "payload": {"board_id": "viewed-board", "base_revision": 9, "name": "Pizza Shop", "roles": [], "reporting_lines": []},
        "summary": "Create chart",
    }], board_target={"kind": "new_board", "board_name": "Pizza Shop"})

    assert operations[0] == {
        "domain": "generic_canvas",
        "operation": "create_board",
        "payload": {"name": "Pizza Shop", "_result_ref": "new_board"},
        "summary": "Create board: Pizza Shop",
    }
    assert operations[1]["payload"]["board_id"] == "$board:new_board"
    assert operations[1]["payload"]["base_revision"] == 0


async def test_ambiguous_board_target_returns_structured_clarification_without_provider_call():
    result = await execute_orchestrated_run(
        lease={
            "run": {
                "id": str(uuid4()),
                "instructions": "User request:\nPut this on a different board",
                "checkpoint": {
                    "chat_mode": "agent",
                    "board_target": {
                        "kind": "needs_input",
                        "board_name": "New Board",
                        "previous_board_name": "Operations",
                    },
                },
            },
            "lease_token": "lease-token",
            "project_context": {},
        },
        api=None,
        provider_resolver=None,
        fallback_provider=None,
        lease_seconds=120,
    )

    assert result.change_set is None
    assert result.result["clarification"]["recommended_option"] == 0
    assert [item["label"] for item in result.result["clarification"]["options"]] == [
        "Current board — New Board",
        "New separate board",
        "Previous board — Operations",
    ]


async def test_item_folder_organization_fails_clearly_above_500_visible_items():
    result = await execute_orchestrated_run(
        lease={
            "run": {
                "id": str(uuid4()),
                "instructions": (
                    "User request:\nOrganize all reusable items in Project Explorer into nested folders."
                ),
                "checkpoint": {"chat_mode": "agent"},
            },
            "lease_token": "lease-token",
            "project_context": {
                "itemFolderAssignmentCount": 501,
                "itemFolderLimitExceeded": True,
            },
        },
        api=None,
        provider_resolver=None,
        fallback_provider=None,
        lease_seconds=120,
    )

    assert result.change_set is None
    assert "501 visible Explorer items" in result.result["summary"]
    assert "No project change was made" in result.result["summary"]


def test_new_bpmn_document_materializes_referenced_message_declarations() -> None:
    payload = pizza_refund_payload(str(uuid4()))
    payload["document"]["nodes"][0].update({
        "event_definition": "message",
        "event_reference": "RefundRequested",
    })

    worker_runtime._complete_bpmn_message_declarations("create_bpmn_process_v2", payload)

    assert payload["document"]["messages"] == [
        {"key": "RefundRequested", "name": "RefundRequested"},
    ]


def test_bpmn_patch_does_not_invent_declarations_that_may_already_exist() -> None:
    payload = {
        "upsert_nodes": [{
            "key": "event",
            "event_definition": "message",
            "event_reference": "ExistingMessage",
        }],
    }

    worker_runtime._complete_bpmn_message_declarations("patch_bpmn_process", payload)

    assert "upsert_messages" not in payload


class FakeApi:
    def __init__(self) -> None:
        self.preflights: list[dict] = []
        self.steps: dict[str, dict] = {}
        self.heartbeats: list[dict] = []
        self.usage: list[dict] = []

    async def preflight_provider_call(self, _run_id, _lease_token, **value):
        self.preflights.append(value)
        return {
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
        }

    async def checkpoint_step(self, _run_id, step_key, _lease_token, payload):
        self.steps[step_key] = deepcopy(payload)
        return payload

    async def heartbeat(self, _run_id, _lease_token, **payload):
        self.heartbeats.append(deepcopy(payload))

    async def ingest_usage(self, _run_id, _lease_token, reports):
        self.usage.extend(deepcopy(reports))
        return {"credits_recorded": len(reports)}


class FakeBpmnProvider:
    name = "openai"
    model_name = "gpt-5.6-luna"
    reasoning_effort = "low"

    def __init__(self, board_id: str) -> None:
        self.board_id = board_id
        self.calls = 0

    async def execute(self, _lease, heartbeat):
        self.calls += 1
        await heartbeat({"provider_response_id": f"response-{self.calls}"}, 60, "BPMN draft")
        return ProviderResult(
            result={"summary": "Create a role-owned, BPMN-validated pizza refund collaboration."},
            proposal={
                "operation": "create_bpmn_process_v2",
                "summary": "Create the pizza refund BPMN process",
                "payload": pizza_refund_payload(self.board_id),
                "idempotency_key": "provider-placeholder",
            },
            usage_reports=[{
                "provider": "openai",
                "model_name": self.model_name,
                "provider_request_id": f"response-{self.calls}",
                "input_tokens": 600,
                "output_tokens": 500,
            }],
        )

    async def acknowledge(self, _result):
        return None

    async def close(self):
        return None


class FakeGoldenSpecialistProvider:
    name = "openai"
    model_name = "gpt-5.6-luna"
    reasoning_effort = "low"

    def __init__(self, *, domain: str, operation: str, payload: dict) -> None:
        self.domain = domain
        self.operation = operation
        self.payload = deepcopy(payload)
        self.calls = 0
        self.leases: list[dict] = []

    async def execute(self, lease, heartbeat):
        self.calls += 1
        self.leases.append(deepcopy(lease))
        assert lease["run"]["checkpoint"]["specialist_domain"] == self.domain
        request_id = f"gold-{self.domain}-{self.calls}"
        await heartbeat({"provider_response_id": request_id}, 60, f"{self.domain} draft")
        return ProviderResult(
            result={"summary": f"Create the requested {self.domain.replace('_', ' ')} content."},
            proposal={
                "operation": self.operation,
                "summary": f"Create {self.domain.replace('_', ' ')} golden example",
                "payload": deepcopy(self.payload),
            },
            usage_reports=[{
                "provider": "openai",
                "model_name": self.model_name,
                "provider_request_id": request_id,
                "input_tokens": 300,
                "output_tokens": 240,
            }],
        )

    async def acknowledge(self, _result):
        return None

    async def close(self):
        return None


def online_order_payload(board_id: str) -> dict:
    return {
        "board_id": board_id,
        "expected_board_revision": 0,
        "document": {
            "process": {
                "key": "order-fulfilment",
                "name": "Online order fulfilment",
                "primary_participant_name": "Order fulfilment team",
            },
            "pools": [{"key": "customer", "name": "Customer"}],
            "lanes": [
                {"key": "payments", "name": "Payments", "role": "Payments", "order": 0},
                {"key": "warehouse", "name": "Warehouse", "role": "Warehouse", "order": 1},
            ],
            "nodes": [
                {"key": "start", "node_type": "bpmnStartEvent", "name": "Order received", "lane_key": "payments", "role": "Payments", "event_definition": "message"},
                {"key": "authorise", "node_type": "bpmnTask", "name": "Authorise payment", "lane_key": "payments", "role": "Payments", "task_type": "serviceTask"},
                {"key": "payment-ok", "node_type": "bpmnGateway", "name": "Payment authorised?", "lane_key": "payments", "role": "Payments", "gateway_type": "exclusive"},
                {"key": "allocate", "node_type": "bpmnTask", "name": "Allocate inventory", "lane_key": "warehouse", "role": "Warehouse", "task_type": "serviceTask"},
                {"key": "stock-ok", "node_type": "bpmnGateway", "name": "Inventory available?", "lane_key": "warehouse", "role": "Warehouse", "gateway_type": "exclusive"},
                {"key": "dispatch", "node_type": "bpmnTask", "name": "Dispatch order", "lane_key": "warehouse", "role": "Warehouse", "task_type": "sendTask"},
                {"key": "payment-failed", "node_type": "bpmnEndEvent", "name": "Payment failed", "lane_key": "payments", "role": "Payments"},
                {"key": "out-of-stock", "node_type": "bpmnEndEvent", "name": "Order out of stock", "lane_key": "warehouse", "role": "Warehouse"},
                {"key": "dispatched", "node_type": "bpmnEndEvent", "name": "Order dispatched", "lane_key": "warehouse", "role": "Warehouse"},
            ],
            "flows": [
                {"key": "m1", "source_key": "customer", "target_key": "start", "flow_kind": "message"},
                {"key": "s1", "source_key": "start", "target_key": "authorise"},
                {"key": "s2", "source_key": "authorise", "target_key": "payment-ok"},
                {"key": "s3", "source_key": "payment-ok", "target_key": "allocate", "condition": "Authorised", "name": "Yes"},
                {"key": "s4", "source_key": "payment-ok", "target_key": "payment-failed", "is_default": True, "name": "No"},
                {"key": "s5", "source_key": "allocate", "target_key": "stock-ok"},
                {"key": "s6", "source_key": "stock-ok", "target_key": "dispatch", "condition": "Available", "name": "Yes"},
                {"key": "s7", "source_key": "stock-ok", "target_key": "out-of-stock", "is_default": True, "name": "No"},
                {"key": "s8", "source_key": "dispatch", "target_key": "dispatched"},
                {"key": "m2", "source_key": "dispatch", "target_key": "customer", "flow_kind": "message"},
            ],
            "lane_inference": {"enabled": False},
        },
    }


def golden_specialist_case(name: str, *, board_id: str, project_id: str) -> tuple[str, str, dict]:
    values: dict[str, tuple[str, str, dict]] = {
        "bpmn_refund": ("bpmn", "create_bpmn_process_v2", pizza_refund_payload(board_id)),
        "bpmn_order": ("bpmn", "create_bpmn_process_v2", online_order_payload(board_id)),
        "org_retail": ("org_chart", "create_org_chart", {
            "board_id": board_id, "base_revision": 0, "name": "Retail organisation",
            "roles": [
                {"key": "owner", "name": "Owner"}, {"key": "manager", "name": "Store Manager"},
                {"key": "kitchen", "name": "Kitchen Team"}, {"key": "service", "name": "Customer Service Team"},
                {"key": "delivery", "name": "Delivery Team"},
            ],
            "reporting_lines": [
                {"manager_key": "owner", "report_key": "manager"},
                {"manager_key": "manager", "report_key": "kitchen"},
                {"manager_key": "manager", "report_key": "service"},
                {"manager_key": "manager", "report_key": "delivery"},
            ],
        }),
        "org_saas": ("org_chart", "create_org_chart", {
            "board_id": board_id, "base_revision": 0, "name": "SaaS organisation",
            "roles": [
                {"key": "ceo", "name": "CEO"}, {"key": "product", "name": "VP Product"},
                {"key": "engineering", "name": "VP Engineering"}, {"key": "sales", "name": "VP Sales"},
                {"key": "success", "name": "VP Customer Success"}, {"key": "finance", "name": "VP Finance"},
            ],
            "reporting_lines": [
                {"manager_key": "ceo", "report_key": key}
                for key in ("product", "engineering", "sales", "success", "finance")
            ],
        }),
        "dbml_retail": ("dbml", "create_dbml_database", {
            "board_id": board_id, "base_revision": 0, "name": "retail",
            "tables": [
                {"name": "customers", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
                {"name": "products", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
                {"name": "orders", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "customer_id", "data_type": "uuid", "not_null": True}]},
                {"name": "order_items", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "order_id", "data_type": "uuid"}, {"name": "product_id", "data_type": "uuid"}]},
                {"name": "payments", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "order_id", "data_type": "uuid"}]},
            ],
            "relationships": [
                {"from_table": "orders", "from_columns": ["customer_id"], "to_table": "customers", "to_columns": ["id"]},
                {"from_table": "order_items", "from_columns": ["order_id"], "to_table": "orders", "to_columns": ["id"]},
                {"from_table": "order_items", "from_columns": ["product_id"], "to_table": "products", "to_columns": ["id"]},
                {"from_table": "payments", "from_columns": ["order_id"], "to_table": "orders", "to_columns": ["id"]},
            ],
        }),
        "dbml_projects": ("dbml", "create_dbml_database", {
            "board_id": board_id, "base_revision": 0, "name": "project_management",
            "tables": [
                {"name": "workspaces", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
                {"name": "users", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
                {"name": "projects", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "workspace_id", "data_type": "uuid"}]},
                {"name": "project_members", "columns": [{"name": "project_id", "data_type": "uuid", "primary_key": True}, {"name": "user_id", "data_type": "uuid", "primary_key": True}]},
                {"name": "tasks", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "project_id", "data_type": "uuid"}]},
                {"name": "comments", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "task_id", "data_type": "uuid"}, {"name": "author_id", "data_type": "uuid"}]},
            ],
            "relationships": [
                {"from_table": "projects", "from_columns": ["workspace_id"], "to_table": "workspaces", "to_columns": ["id"]},
                {"from_table": "project_members", "from_columns": ["project_id"], "to_table": "projects", "to_columns": ["id"]},
                {"from_table": "project_members", "from_columns": ["user_id"], "to_table": "users", "to_columns": ["id"]},
                {"from_table": "tasks", "from_columns": ["project_id"], "to_table": "projects", "to_columns": ["id"]},
                {"from_table": "comments", "from_columns": ["task_id"], "to_table": "tasks", "to_columns": ["id"]},
                {"from_table": "comments", "from_columns": ["author_id"], "to_table": "users", "to_columns": ["id"]},
            ],
        }),
        "timeline_retail": ("timeline", "create_timeline", {
            "board_id": board_id, "base_revision": 0, "name": "Retail opening",
            "range_start": "2026-09-01", "range_end": "2026-09-14",
            "lanes": [{"key": "launch", "label": "Launch"}],
            "activities": [
                {"key": "plan", "title": "Planning", "lane_key": "launch", "start_date": "2026-09-01", "finish_date": "2026-09-03"},
                {"key": "suppliers", "title": "Supplier setup", "lane_key": "launch", "start_date": "2026-09-04", "finish_date": "2026-09-07"},
                {"key": "training", "title": "Staff training", "lane_key": "launch", "start_date": "2026-09-08", "finish_date": "2026-09-11"},
                {"key": "opening", "title": "Opening day", "lane_key": "launch", "start_date": "2026-09-14", "finish_date": "2026-09-14", "is_milestone": True},
            ],
            "dependencies": [
                {"predecessor_key": "plan", "successor_key": "suppliers"},
                {"predecessor_key": "suppliers", "successor_key": "training"},
                {"predecessor_key": "training", "successor_key": "opening"},
            ],
        }),
        "timeline_migration": ("timeline", "create_timeline", {
            "board_id": board_id, "base_revision": 0, "name": "Software migration",
            "range_start": "2026-10-01", "range_end": "2026-11-12",
            "lanes": [{"key": "delivery", "label": "Delivery"}],
            "activities": [
                {"key": "discovery", "title": "Discovery", "lane_key": "delivery", "start_date": "2026-10-01", "finish_date": "2026-10-07"},
                {"key": "migration", "title": "Data migration", "lane_key": "delivery", "start_date": "2026-10-08", "finish_date": "2026-10-21"},
                {"key": "testing", "title": "Integration and user acceptance testing", "lane_key": "delivery", "start_date": "2026-10-22", "finish_date": "2026-11-04"},
                {"key": "cutover", "title": "Cutover", "lane_key": "delivery", "start_date": "2026-11-05", "finish_date": "2026-11-05", "is_milestone": True},
                {"key": "support", "title": "Post-migration support", "lane_key": "delivery", "start_date": "2026-11-06", "finish_date": "2026-11-12"},
            ],
            "dependencies": [
                {"predecessor_key": "discovery", "successor_key": "migration"},
                {"predecessor_key": "migration", "successor_key": "testing"},
                {"predecessor_key": "testing", "successor_key": "cutover"},
                {"predecessor_key": "cutover", "successor_key": "support"},
            ],
        }),
        "docs_runbook": ("docs", "create_document", {
            "project_id": project_id, "title": "Incident Response Runbook",
            "content": "# Incident Response Runbook\n\n## Severity classification\nClassify impact and urgency.\n\n## Initial triage\nConfirm scope and ownership.\n\n## Communication\nNotify stakeholders.\n\n## Containment\nLimit impact.\n\n## Recovery\nRestore safely.\n\n## Retrospective\nRecord actions and learning.",
        }),
        "docs_onboarding": ("docs", "create_document", {
            "project_id": project_id, "title": "Employee Onboarding Guide",
            "content": "# Employee Onboarding Guide\n\n## Before day one\nPrepare equipment and access.\n\n## First day\nConfirm accounts and introductions.\n\n## First week\nComplete role learning.\n\n## Role objectives\nAgree measurable outcomes.\n\n## 30-day review\nReview progress and support needs.",
        }),
        "canvas_architecture": ("generic_canvas", "create_generic_canvas", {
            "board_id": board_id, "base_revision": 0,
            "nodes": [
                {"key": "web", "label": "Web Application", "object_type": "application", "object_name": "Web Application"},
                {"key": "api", "label": "API", "object_type": "service", "object_name": "API"},
                {"key": "worker", "label": "Worker Service", "object_type": "service", "object_name": "Worker Service"},
                {"key": "database", "label": "Relational Database", "object_type": "database", "object_name": "Relational Database"},
                {"key": "queue", "label": "Message Queue", "object_type": "queue", "object_name": "Message Queue"},
            ],
            "edges": [
                {"key": "web-api", "source_key": "web", "target_key": "api", "label": "HTTPS"},
                {"key": "api-db", "source_key": "api", "target_key": "database", "label": "Reads and writes"},
                {"key": "api-queue", "source_key": "api", "target_key": "queue", "label": "Publishes"},
                {"key": "queue-worker", "source_key": "queue", "target_key": "worker", "label": "Consumes"},
            ],
        }),
        "canvas_journey": ("generic_canvas", "create_generic_canvas", {
            "board_id": board_id, "base_revision": 0,
            "nodes": [
                {"key": "contact", "label": "Initial Contact"}, {"key": "triage", "label": "Triage"},
                {"key": "self-service", "label": "Self-service"}, {"key": "escalation", "label": "Agent Escalation"},
                {"key": "resolution", "label": "Resolution"},
            ],
            "edges": [
                {"key": "contact-triage", "source_key": "contact", "target_key": "triage"},
                {"key": "triage-self", "source_key": "triage", "target_key": "self-service", "label": "Suitable"},
                {"key": "triage-agent", "source_key": "triage", "target_key": "escalation", "label": "Needs help"},
                {"key": "self-resolve", "source_key": "self-service", "target_key": "resolution"},
                {"key": "agent-resolve", "source_key": "escalation", "target_key": "resolution"},
            ],
        }),
    }
    return values[name]


class FakeReadOnlyProvider:
    name = "openai"
    model_name = "gpt-5.6-luna"
    reasoning_effort = "low"

    def __init__(self) -> None:
        self.leases: list[dict] = []

    async def execute(self, lease, heartbeat):
        self.leases.append(deepcopy(lease))
        mode = lease["run"]["checkpoint"]["chat_mode"]
        await heartbeat({"provider_response_id": f"{mode}-{len(self.leases)}"}, 60, "Read-only draft")
        result = {"summary": "Use a Customer pool and role-owned Pizza Shop lanes."}
        if mode == "plan":
            result["plan"] = {
                "title": "Pizza refund BPMN plan",
                "objective": "Create a validated pizza refund collaboration.",
                "steps": [
                    {
                        "title": "Model participants and lanes",
                        "description": "Add Customer and Pizza Shop participants with Customer Service and Finance lanes.",
                        "acceptance_checks": ["Every flow node belongs to a participant and role lane."],
                    },
                    {
                        "title": "Validate flows and routing",
                        "description": "Keep sequence flows inside participants and message flows between them.",
                        "acceptance_checks": ["Server validation and XML/DI checks pass."],
                    },
                ],
                "dependencies": [],
                "risks": ["Unspecified refund policy is inferred conservatively."],
                "acceptance_criteria": ["The diagram has no unassigned flow nodes."],
            }
        return ProviderResult(
            result=result,
            proposal=None,
            usage_reports=[{
                "provider": "openai",
                "model_name": self.model_name,
                "provider_request_id": f"{mode}-{len(self.leases)}",
                "input_tokens": 200,
                "output_tokens": 120,
            }],
        )

    async def acknowledge(self, _result):
        return None

    async def close(self):
        return None


class FakeGoalOrgChartProvider:
    name = "openai"
    model_name = "gpt-5.6-luna"
    reasoning_effort = "low"

    def __init__(self, board_id: str) -> None:
        self.board_id = board_id
        self.leases: list[dict] = []

    async def execute(self, lease, heartbeat):
        self.leases.append(deepcopy(lease))
        call = len(self.leases)
        checkpoint = lease["run"]["checkpoint"]
        assert checkpoint["chat_mode"] == "goal"
        assert checkpoint["specialist_domain"] == "org_chart"
        await heartbeat({"provider_response_id": f"goal-org-{call}"}, 60, "Goal org-chart turn")
        if call == 1:
            return ProviderResult(
                result={
                    "summary": "Create the support reporting hierarchy.",
                    "goal_status": "in_progress",
                    "evidence": [],
                    "next_action": "Verify the created chart.",
                    "meaningful_progress": True,
                },
                proposal={
                    "operation": "create_org_chart",
                    "summary": "Create support organisation chart",
                    "payload": {
                        "board_id": self.board_id,
                        "base_revision": 0,
                        "name": "Support organisation",
                        "roles": [
                            {"key": "support-lead", "name": "Support Lead"},
                            {"key": "support-agent", "name": "Support Agent"},
                        ],
                        "reporting_lines": [{
                            "manager_key": "support-lead",
                            "report_key": "support-agent",
                        }],
                    },
                },
                usage_reports=[{
                    "provider": "openai",
                    "model_name": self.model_name,
                    "provider_request_id": f"goal-org-{call}",
                    "input_tokens": 200,
                    "output_tokens": 120,
                }],
            )
        return ProviderResult(
            result={
                "summary": "The current chart proves the support reporting hierarchy.",
                "goal_status": "objective_met",
                "evidence": [{
                    "claim": "The support organisation chart exists on the current board.",
                    "project_state_ref": f"board:{self.board_id}",
                }],
                "next_action": "Submit the verified result.",
                "meaningful_progress": True,
            },
            proposal=None,
            usage_reports=[{
                "provider": "openai",
                "model_name": self.model_name,
                "provider_request_id": f"goal-org-{call}",
                "input_tokens": 180,
                "output_tokens": 80,
            }],
        )

    async def acknowledge(self, _result):
        return None

    async def close(self):
        return None


class FakeSequencedGoalProvider:
    name = "openai"
    model_name = "gpt-5.6-luna"
    reasoning_effort = "low"

    def __init__(self, *, board_id: str, project_id: str) -> None:
        self.board_id = board_id
        self.project_id = project_id
        self.calls: Counter[str] = Counter()
        self.turn_domains: list[str] = []

    def _proposal(self, domain: str) -> dict:
        values = {
            "org_chart": ("create_org_chart", {"board_id": self.board_id, "base_revision": 0}),
            "bpmn": ("create_bpmn_process_v2", {"board_id": self.board_id, "expected_board_revision": 0}),
            "timeline": ("create_timeline", {"board_id": self.board_id, "base_revision": 0}),
            "dbml": ("create_dbml_database", {"board_id": self.board_id, "base_revision": 0}),
            "docs": ("create_document", {"project_id": self.project_id}),
            "generic_canvas": ("create_generic_canvas", {"board_id": self.board_id, "base_revision": 0}),
        }
        operation, payload = values[domain]
        return {"operation": operation, "summary": f"Create {domain}", "payload": payload}

    async def execute(self, lease, heartbeat):
        domain = lease["run"]["checkpoint"]["specialist_domain"]
        self.calls[domain] += 1
        self.turn_domains.append(domain)
        request_id = f"sequence-{domain}-{self.calls[domain]}"
        await heartbeat({"provider_response_id": request_id}, 60, "Sequenced Goal turn")
        if self.calls[domain] == 1:
            return ProviderResult(
                result={
                    "summary": f"Create the {domain} content.",
                    "goal_status": "in_progress",
                    "evidence": [],
                    "next_action": f"Verify {domain}.",
                    "meaningful_progress": True,
                },
                proposal=self._proposal(domain),
                usage_reports=[{
                    "provider": "openai", "model_name": self.model_name,
                    "provider_request_id": request_id, "input_tokens": 100, "output_tokens": 100,
                }],
            )
        return ProviderResult(
            result={
                "summary": f"The current state verifies {domain}.",
                "goal_status": "objective_met",
                "evidence": [{
                    "claim": f"The current project contains the required {domain} content.",
                    "project_state_ref": f"project:{self.project_id}",
                }],
                "next_action": "Continue remaining domains.",
                "meaningful_progress": True,
            },
            proposal=None,
            usage_reports=[{
                "provider": "openai", "model_name": self.model_name,
                "provider_request_id": request_id, "input_tokens": 100, "output_tokens": 80,
            }],
        )

    async def acknowledge(self, _result):
        return None

    async def close(self):
        return None


async def test_worker_orchestration_routes_real_pizza_prompt_to_valid_bpmn_change_set():
    board_id = str(uuid4())
    run_id = str(uuid4())
    provider = FakeBpmnProvider(board_id)
    api = FakeApi()
    lease = {
        "run": {
            "id": run_id,
            "title": "Pizza refund",
            "instructions": (
                "Agent mode.\n\nUser request:\ncan you create me a bpmn diagram for a pizza shop sales "
                "refund please. i want no questions, just best guess and go for it"
            ),
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {
                "chat_mode": "agent",
                "active_board_id": board_id,
                "initial_credit_budget": 6,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Pizza shop"},
            "boards": [{"id": board_id, "name": "Refund process"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Refund process", "revision": 0},
                "nodes": [],
                "edges": [],
                "modelObjects": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert provider.calls == 1
    assert [item["role"] for item in api.preflights] == ["bpmn"]
    assert api.preflights[0]["credit_envelope"] == 6
    assert result.proposal is None
    assert result.change_set is not None
    assert result.change_set["operations"][0]["domain"] == "bpmn"
    assert result.change_set["operations"][0]["operation"] == "create_bpmn_process_v2"
    document = result.change_set["operations"][0]["payload"]["document"]
    assert [pool["name"] for pool in document["pools"]] == ["Customer"]
    assert [lane["name"] for lane in document["lanes"]] == ["Customer Service", "Finance"]
    assert api.steps["specialist_bpmn"]["status"] == "completed"
    assert api.steps["compose"]["status"] == "completed"
    assert api.usage[0]["step_key"] == "specialist_bpmn"
    assert result.usage_reports[0]["provider_request_id"] == "response-1"


async def test_bpmn_truncation_is_billed_then_repaired_once_with_larger_output_budget():
    class TruncateOnceBpmnProvider(FakeBpmnProvider):
        def __init__(self, board_id: str) -> None:
            super().__init__(board_id)
            self.leases: list[dict] = []

        async def execute(self, lease, heartbeat):
            self.leases.append(deepcopy(lease))
            if not self.calls:
                self.calls += 1
                raise ProviderExecutionError(
                    "OpenAI response did not complete: max_output_tokens",
                    usage_reports=[{
                        "provider": "openai",
                        "model_name": self.model_name,
                        "provider_request_id": "response-truncated",
                        "input_tokens": 700,
                        "output_tokens": 4_000,
                    }],
                    code="provider_output_truncated",
                    recoverable_validation_error=(
                        "provider_output_truncated: the provider reached the structured-output limit; "
                        "return one complete replacement without commentary"
                    ),
                )
            return await super().execute(lease, heartbeat)

    board_id = str(uuid4())
    provider = TruncateOnceBpmnProvider(board_id)
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Rich BPMN",
            "instructions": "User request:\nCreate a detailed BPMN process.",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 25,
            "checkpoint": {
                "chat_mode": "agent",
                "active_board_id": board_id,
                "initial_credit_budget": 25,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Rich process"},
            "boards": [{"id": board_id, "name": "Process"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Process", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert provider.calls == 2
    assert [item["credit_envelope"] for item in api.preflights] == [6, 8]
    assert [
        item["run"]["checkpoint"]["structured_output_max_tokens"]
        for item in provider.leases
    ] == [4_000, 6_000]
    assert [item["provider_request_id"] for item in api.usage] == [
        "response-truncated", "response-2",
    ]
    assert result.change_set is not None


@pytest.mark.parametrize(
    ("case_name", "expected_domain", "prompt"),
    [
        ("bpmn_refund", "bpmn", "Create a BPMN process for a shop customer refund with an eligibility decision, refund path and rejection path. Ask no questions."),
        ("bpmn_order", "bpmn", "Create a BPMN process for an online order with payment authorisation, inventory allocation, dispatch, payment failure and out-of-stock outcomes."),
        ("org_retail", "org_chart", "Create an organisation structure for a small bakery with an owner, store manager and kitchen, service and delivery teams. Show reporting lines."),
        ("org_saas", "org_chart", "Create an organisational structure for a SaaS company with a CEO and product, engineering, sales, success and finance leadership."),
        ("dbml_retail", "dbml", "Create a DBML data model for customers, products, orders, order items and payments with primary keys and relationships."),
        ("dbml_projects", "dbml", "Create a DBML data model for workspaces, users, projects, tasks, comments and project membership with foreign keys."),
        ("timeline_retail", "timeline", "Create a two-week timeline for opening a retail shop with planning, supplier setup, staff training and an opening milestone."),
        ("timeline_migration", "timeline", "Create a six-week software migration timeline with discovery, migration, testing, cutover and support milestones."),
        ("docs_runbook", "docs", "Create an incident-response runbook with severity, triage, communication, containment, recovery and retrospective sections."),
        ("docs_onboarding", "docs", "Create an employee onboarding guide covering preparation, first-day access, first-week learning, role objectives and a 30-day review."),
        ("canvas_architecture", "generic_canvas", "Create a system architecture diagram with a web application, API, worker service, relational database and message queue."),
        ("canvas_journey", "generic_canvas", "Create a customer-support journey diagram from initial contact through triage, self-service, agent escalation and resolution."),
    ],
)
async def test_golden_specialist_examples_pass_production_contract_and_domain_validation(
    case_name: str,
    expected_domain: str,
    prompt: str,
) -> None:
    board_id = str(uuid4())
    project_id = str(uuid4())
    operation_domain, operation, payload = golden_specialist_case(
        case_name,
        board_id=board_id,
        project_id=project_id,
    )
    assert operation_domain == expected_domain
    provider = FakeGoldenSpecialistProvider(
        domain=operation_domain,
        operation=operation,
        payload=payload,
    )
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": f"Golden {case_name}",
            "instructions": f"Agent mode.\n\nUser request:\n{prompt}",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {
                "chat_mode": "agent",
                "active_board_id": board_id,
                "initial_credit_budget": 6,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": project_id, "name": f"Golden {case_name}"},
            "boards": [{"id": board_id, "name": "Golden board"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Golden board", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
            "documents": [],
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert provider.calls == 1
    assert [item["role"] for item in api.preflights] == [expected_domain]
    if expected_domain == "dbml":
        specialist_instructions = provider.leases[0]["run"]["instructions"]
        assert "Each relationship represents exactly one foreign key" in specialist_instructions
        assert "join table must use separate many-to-one relationships" in specialist_instructions
        assert "Never merge two independent foreign keys" in specialist_instructions
    assert result.change_set is not None
    assert len(result.change_set["operations"]) == 1
    drafted = result.change_set["operations"][0]
    assert drafted["domain"] == expected_domain
    assert drafted["operation"] == operation
    assert drafted["payload"] == payload
    assert api.steps[f"specialist_{expected_domain}"]["status"] == "completed"
    assert api.steps[f"specialist_{expected_domain}"]["validation_report"] == {"errors": []}
    assert result.usage_reports[0]["provider_request_id"].startswith(f"gold-{expected_domain}-")


async def test_agent_run_fails_truthfully_when_dbml_draft_and_repair_remain_invalid() -> None:
    board_id = str(uuid4())
    project_id = str(uuid4())
    _, _, payload = golden_specialist_case("dbml_projects", board_id=board_id, project_id=project_id)
    payload["relationships"].append({
        "from_table": "project_members",
        "from_columns": ["project_id", "user_id"],
        "to_table": "users",
        "to_columns": ["id", "id"],
        "cardinality": "many_to_many",
    })
    provider = FakeGoldenSpecialistProvider(
        domain="dbml",
        operation="create_dbml_database",
        payload=payload,
    )
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Invalid DBML",
            "instructions": "Agent mode.\n\nUser request:\nCreate a project management DBML model.",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 8,
            "checkpoint": {
                "chat_mode": "agent",
                "active_board_id": board_id,
                "initial_credit_budget": 8,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": project_id, "name": "Invalid DBML"},
            "boards": [{"id": board_id, "name": "DBML board"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "DBML board", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
        },
    }

    with pytest.raises(
        ProviderExecutionError,
        match="could not pass the domain validator.*relationship column lists must not contain duplicates",
    ) as caught:
        await execute_orchestrated_run(
            lease=lease,
            api=api,
            provider_resolver=object(),
            fallback_provider=provider,
            lease_seconds=120,
        )

    assert provider.calls == 2
    assert len(caught.value.usage_reports) == 2


async def test_provider_result_checkpoint_replays_after_crash_before_acknowledgement():
    class SimulatedWorkerCrash(BaseException):
        pass

    class CrashBeforeAckProvider(FakeBpmnProvider):
        async def acknowledge(self, _result):
            raise SimulatedWorkerCrash()

    board_id = str(uuid4())
    provider = CrashBeforeAckProvider(board_id)
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Durable pizza refund",
            "instructions": "User request:\nCreate a BPMN pizza refund workflow.",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {
                "chat_mode": "agent",
                "active_board_id": board_id,
                "initial_credit_budget": 6,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Pizza shop"},
            "boards": [{"id": board_id, "name": "Refund process"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Refund process", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
        },
    }

    with pytest.raises(ProviderExecutionError):
        await execute_orchestrated_run(
            lease=lease,
            api=api,
            provider_resolver=object(),
            fallback_provider=provider,
            lease_seconds=120,
        )

    cached_step = deepcopy(api.steps["specialist_bpmn"])
    assert cached_step["status"] == "running"
    assert cached_step["result"]["provider_call"]["proposal"]["operation"] == "create_bpmn_process_v2"
    assert provider.calls == 1
    assert len(api.preflights) == 1

    retry = deepcopy(lease)
    retry["run"]["checkpoint"] = {
        **lease["run"]["checkpoint"],
        **api.heartbeats[-1]["checkpoint"],
    }
    retry["run"]["orchestration_steps"] = [
        {"step_key": "specialist_bpmn", **cached_step},
    ]
    result = await execute_orchestrated_run(
        lease=retry,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert result.change_set is not None
    assert provider.calls == 1
    assert len(api.preflights) == 1
    assert len(api.usage) == 1
    assert api.steps["specialist_bpmn"]["status"] == "completed"


def test_independent_same_board_specialists_are_rebased_in_atomic_order():
    board_id = str(uuid4())
    operations = _rebase_board_revisions([
        {
            "domain": "org_chart",
            "operation": "create_org_chart",
            "payload": {"board_id": board_id, "base_revision": 7},
            "summary": "Create chart",
        },
        {
            "domain": "dbml",
            "operation": "create_dbml_database",
            "payload": {"board_id": board_id, "base_revision": 7},
            "summary": "Create schema",
        },
        {
            "domain": "generic_canvas",
            "operation": "patch_generic_canvas",
            "payload": {"board_id": board_id, "expected_revision": 7},
            "summary": "Add notes",
        },
    ], active_board_id=board_id)

    assert operations[0]["payload"]["base_revision"] == 7
    assert operations[1]["payload"]["base_revision"] == 8
    assert operations[2]["payload"]["expected_revision"] == 9


def test_model_supplied_revision_is_rebased_to_authoritative_active_board_snapshot():
    board_id = str(uuid4())
    operations = _rebase_board_revisions([{
        "domain": "generic_canvas",
        "operation": "create_generic_canvas",
        "payload": {"board_id": board_id, "base_revision": 0},
        "summary": "Create architecture",
    }], active_board_id=board_id, authoritative_revision_by_board={board_id: 41})

    assert operations[0]["payload"]["base_revision"] == 41


def test_full_generic_patch_becomes_create_when_board_has_no_managed_canvas_state():
    board_id = str(uuid4())
    operation, payload = _normalize_generic_canvas_operation(
        "patch_generic_canvas",
        {
            "board_id": board_id,
            "expected_revision": 9,
            "nodes": [{"key": "web", "node_type": "rectangle", "label": "Web"}],
            "edges": [],
        },
        ContextPack(intent="generic_canvas", data={"nodes": []}),
    )

    assert operation == "create_generic_canvas"
    assert payload["base_revision"] == 9
    assert "expected_revision" not in payload


def test_generic_patch_remains_patch_when_managed_canvas_state_exists():
    operation, _ = _normalize_generic_canvas_operation(
        "patch_generic_canvas",
        {"expected_revision": 9, "nodes": [{"key": "web"}]},
        ContextPack(intent="generic_canvas", data={
            "nodes": [{"payload": {"specialistDomain": "generic_canvas"}}],
        }),
    )

    assert operation == "patch_generic_canvas"


@pytest.mark.parametrize(("supplied", "canonical"), [
    ("PostgreSQL", "postgres"),
    ("SQL Server", "mssql"),
    ("Generic SQL", "generic"),
])
def test_dbml_dialect_human_aliases_are_normalized(supplied: str, canonical: str):
    payload = _normalize_dbml_operation(
        "create_dbml_database",
        {"dialect": supplied},
    )

    assert payload["dialect"] == canonical


@pytest.mark.parametrize(("supplied", "canonical"), [
    ("FS", "finish_to_start"),
    ("SS", "start_to_start"),
    ("FF", "finish_to_finish"),
    ("SF", "start_to_finish"),
])
def test_timeline_dependency_aliases_are_normalized(supplied: str, canonical: str):
    payload = _normalize_timeline_operation(
        "create_timeline",
        {"dependencies": [{"dependency_type": supplied}]},
    )

    assert payload["dependencies"][0]["dependency_type"] == canonical


async def test_advisor_and_plan_are_routed_scoped_and_strictly_read_only():
    board_id = str(uuid4())
    for mode in ("advisor", "plan"):
        provider = FakeReadOnlyProvider()
        api = FakeApi()
        lease = {
            "run": {
                "id": str(uuid4()),
                "title": "Pizza refund advice",
                "instructions": "User request:\nHow should I model a BPMN pizza refund process?",
                "attempt": 1,
                "provider": "openai",
                "model_name": "gpt-5.6-luna",
                "reasoning_effort": "low",
                "credit_budget": 6,
                "checkpoint": {
                    "chat_mode": mode,
                    "active_board_id": board_id,
                    "initial_credit_budget": 6,
                },
                "orchestration_steps": [],
            },
            "lease_token": "x" * 48,
            "project_context": {
                "project": {"id": str(uuid4()), "name": "Pizza shop"},
                "boards": [{"id": board_id, "name": "Refund process"}],
                "modelObjects": [{"id": "ignored", "object_type": "role", "name": "Cashier"}],
                "activeBoardSnapshot": {
                    "board": {"id": board_id, "name": "Refund process", "revision": 0},
                    "nodes": [
                        {"id": "bpmn", "node_type": "bpmnTask", "label": {"text": "Refund"}},
                        {"id": "ordinary", "node_type": "rect", "label": {"text": "Private generic note"}},
                    ],
                    "edges": [],
                },
            },
        }

        result = await execute_orchestrated_run(
            lease=lease,
            api=api,
            provider_resolver=object(),
            fallback_provider=provider,
            lease_seconds=120,
        )

        assert result.proposal is None
        assert result.change_set is None
        assert provider.leases[0]["project_context"]["nodes"] == [
            {"id": "bpmn", "node_type": "bpmnTask", "label": {"text": "Refund"}},
        ]
        expected_role = "advisor" if mode == "advisor" else "bpmn"
        assert api.preflights[0]["role"] == expected_role
        assert api.steps["specialist_bpmn"]["role"] == expected_role
        if mode == "plan":
            assert result.result["plan"]["steps"][0]["title"] == "Model participants and lanes"
        else:
            assert "Bpmn" in result.result["summary"]


async def test_apostrophe_free_board_question_bypasses_model_router():
    board_id = str(uuid4())
    provider = FakeReadOnlyProvider()
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Board contents",
            "instructions": "User request:\nwhats on the board",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {
                "chat_mode": "agent",
                "active_board_id": board_id,
                "initial_credit_budget": 6,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Data platform"},
            "boards": [{"id": board_id, "name": "Current architecture"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Current architecture", "revision": 3},
                "nodes": [{"id": "service", "node_type": "rect", "label": {"text": "API"}}],
                "edges": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert result.proposal is None
    assert result.change_set is None
    assert [item["role"] for item in api.preflights] == ["advisor"]
    assert provider.leases[0]["project_context"]["active_board"] == {
        "id": board_id,
        "name": "Current architecture",
    }
    assert provider.leases[0]["project_context"]["nodes"] == [
        {"id": "service", "node_type": "rect", "label": {"text": "API"}},
    ]
    assert result.result["orchestration"]["routing"]["mode"] == "deterministic"
    assert result.result["orchestration"]["routing"]["decision"]["action"] == "answer"


async def test_agent_overflow_offers_goal_before_any_billable_provider_call():
    board_id = str(uuid4())
    provider = FakeBpmnProvider(board_id)
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Six-domain request",
            "instructions": (
                "User request:\nCreate an org chart, BPMN workflow, timeline, DBML database, "
                "documentation, and an inventory-backed application architecture model object."
            ),
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 10,
            "checkpoint": {"chat_mode": "agent", "active_board_id": board_id},
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Programme"},
            "boards": [{"id": board_id, "name": "Current"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Current", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert provider.calls == 0
    assert api.preflights == []
    assert api.usage == []
    assert result.usage_reports == []
    assert result.change_set is None
    clarification = result.result["clarification"]
    assert len(clarification["options"]) == 3
    assert clarification["recommended_option"] == 0
    assert clarification["options"][0]["label"] == "Use Goal"
    assert result.result["orchestration"]["routing"]["omitted_domains"] == [
        "docs", "generic_canvas",
    ]


async def test_accepted_plan_remains_in_focus_for_plan_to_agent_implementation():
    board_id = str(uuid4())
    provider = FakeBpmnProvider(board_id)
    api = FakeApi()
    accepted_plan = {
        "title": "Pizza sales BPMN",
        "objective": "Create a BPMN workflow for order, payment, preparation, and dispatch.",
        "steps": [{"title": "Model the BPMN collaboration", "description": "Add pools and lanes."}],
    }
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Implement accepted plan",
            "instructions": (
                "The user explicitly accepted this structured Plan. Implement it as the authoritative scope, "
                "using one safe governed proposal in this turn:\n"
                + json.dumps(accepted_plan, separators=(",", ":"))
                + "\n\nUser request:\nImplement the accepted plan."
            ),
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {"chat_mode": "agent", "active_board_id": board_id},
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Pizza shop"},
            "boards": [{"id": board_id, "name": "Refund process"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Refund process", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert provider.calls == 1
    assert [item["role"] for item in api.preflights] == ["bpmn"]
    assert result.change_set["operations"][0]["domain"] == "bpmn"


def _goal_lease(
    *,
    board_id: str,
    project_id: str,
    goal_id: str,
    objective: str,
    previous_summary: str = "",
) -> dict:
    history = (
        "\nPrior conversation turns (oldest to newest):\nAssistant: " + previous_summary
        if previous_summary
        else ""
    )
    return {
        "run": {
            "id": str(uuid4()),
            "title": "Durable Goal",
            "instructions": (
                f"Durable Goal mode.\nGoal ID: {goal_id}\nObjective: {objective}\n"
                f"Step: 1{history}\nContinuation reason: test"
            ),
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 12,
            "checkpoint": {
                "chat_mode": "goal",
                "goal_id": goal_id,
                "goal_step": 1,
                "active_board_id": board_id,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": project_id, "name": "Programme"},
            "boards": [{"id": board_id, "name": "Current"}],
            "modelObjects": [],
            "documents": [],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Current", "revision": 0},
                "nodes": [], "edges": [], "modelObjects": [],
            },
        },
    }


async def test_goal_mutation_is_followed_by_current_context_verification_and_stops():
    board_id = str(uuid4())
    project_id = str(uuid4())
    goal_id = str(uuid4())
    objective = "Create an organisational chart for support roles."
    provider = FakeGoalOrgChartProvider(board_id)
    api = FakeApi()

    mutation = await execute_orchestrated_run(
        lease=_goal_lease(
            board_id=board_id, project_id=project_id, goal_id=goal_id, objective=objective,
        ),
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )
    assert mutation.change_set is not None
    assert mutation.result["goal_status"] == "in_progress"
    assert mutation.result["goal_progress"]["pending"] == ["org_chart"]

    verification = await execute_orchestrated_run(
        lease=_goal_lease(
            board_id=board_id,
            project_id=project_id,
            goal_id=goal_id,
            objective=objective,
            previous_summary=mutation.result["summary"],
        ),
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert len(provider.leases) == 2
    assert "pending verification" in provider.leases[1]["run"]["instructions"]
    assert verification.change_set is None
    assert verification.result["goal_status"] == "objective_met"
    assert verification.result["evidence"] == [{
        "claim": "Org Chart is verified in the current project state.",
        "project_state_ref": f"board:{board_id}",
    }]
    assert verification.result["goal_progress"]["remaining"] == []
    assert [item["role"] for item in api.preflights] == ["org_chart", "org_chart"]


async def test_goal_sequences_more_than_four_domains_without_redoing_verified_work(monkeypatch):
    monkeypatch.setattr(worker_runtime, "_validate_domain_draft", lambda *_args: ())
    board_id = str(uuid4())
    project_id = str(uuid4())
    goal_id = str(uuid4())
    objective = (
        "Create an org chart, BPMN workflow, timeline, DBML database, documentation, "
        "and an inventory-backed application architecture model object."
    )
    provider = FakeSequencedGoalProvider(board_id=board_id, project_id=project_id)
    previous_summary = ""
    results = []
    roles_by_turn = []

    for _turn in range(4):
        api = FakeApi()
        result = await execute_orchestrated_run(
            lease=_goal_lease(
                board_id=board_id,
                project_id=project_id,
                goal_id=goal_id,
                objective=objective,
                previous_summary=previous_summary,
            ),
            api=api,
            provider_resolver=object(),
            fallback_provider=provider,
            lease_seconds=120,
        )
        results.append(result)
        roles_by_turn.append([item["role"] for item in api.preflights])
        previous_summary = result.result["summary"]

    assert roles_by_turn == [
        ["org_chart", "bpmn", "timeline", "dbml"],
        ["org_chart", "bpmn", "timeline", "dbml"],
        ["docs", "generic_canvas"],
        ["docs", "generic_canvas"],
    ]
    assert [item["domain"] for item in results[0].change_set["operations"]] == [
        "org_chart", "bpmn", "timeline", "dbml",
    ]
    assert results[1].change_set is None
    assert results[1].result["goal_status"] == "in_progress"
    assert results[1].result["goal_progress"]["remaining"] == ["docs", "generic_canvas"]
    assert [item["domain"] for item in results[2].change_set["operations"]] == [
        "docs", "generic_canvas",
    ]
    assert results[3].change_set is None
    assert results[3].result["goal_status"] == "objective_met"
    assert len(results[3].result["evidence"]) == 6
    assert provider.calls == Counter({
        "org_chart": 2,
        "bpmn": 2,
        "timeline": 2,
        "dbml": 2,
        "docs": 2,
        "generic_canvas": 2,
    })


async def test_specialist_rollout_gate_fails_before_provider_resolution(monkeypatch):
    monkeypatch.setenv("AI_SPECIALIST_ORCHESTRATION_ENABLED", "false")

    with pytest.raises(ProviderExecutionError, match="AI_SPECIALIST_ORCHESTRATION_ENABLED"):
        await execute_orchestrated_run(
            lease={},
            api=FakeApi(),
            provider_resolver=object(),
            fallback_provider=object(),
            lease_seconds=120,
        )


async def test_invalid_rollout_gate_value_fails_closed(monkeypatch):
    monkeypatch.setenv("AI_SPECIALIST_ORCHESTRATION_ENABLED", "perhaps")

    with pytest.raises(ProviderExecutionError, match="refusing an ambiguous rollout state"):
        await execute_orchestrated_run(
            lease={},
            api=FakeApi(),
            provider_resolver=object(),
            fallback_provider=object(),
            lease_seconds=120,
        )


async def test_disabled_canonical_bpmn_never_falls_back_to_generic(monkeypatch):
    monkeypatch.setenv("AI_CANONICAL_BPMN_ENABLED", "false")
    board_id = str(uuid4())
    provider = FakeBpmnProvider(board_id)
    api = FakeApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "BPMN gate",
            "instructions": "User request:\nCreate a BPMN workflow for claims approval.",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {"chat_mode": "agent", "active_board_id": board_id},
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Claims"},
            "boards": [{"id": board_id, "name": "Claims"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Claims", "revision": 0},
                "nodes": [], "edges": [],
            },
        },
    }

    with pytest.raises(ProviderExecutionError, match="will not be remapped to a generic canvas"):
        await execute_orchestrated_run(
            lease=lease,
            api=api,
            provider_resolver=object(),
            fallback_provider=provider,
            lease_seconds=120,
        )

    assert provider.calls == 0
    assert api.preflights == []


async def test_invalid_router_override_never_becomes_a_generic_mutation():
    class InvalidOverrideApi(FakeApi):
        async def preflight_provider_call(self, _run_id, _lease_token, **value):
            self.preflights.append(value)
            raise RuntimeError("invalid orchestration override")

    board_id = str(uuid4())
    provider = FakeBpmnProvider(board_id)
    api = InvalidOverrideApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Ambiguous write",
            "instructions": "User request:\nBuild the requested project content.",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {"chat_mode": "agent", "active_board_id": board_id},
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Project"},
            "boards": [{"id": board_id, "name": "Current"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Current", "revision": 0},
                "nodes": [], "edges": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert provider.calls == 0
    assert [item["role"] for item in api.preflights] == ["intent_router"]
    assert api.usage == []
    assert result.change_set is None
    assert result.result["orchestration"]["routing"]["decision"]["action"] == "clarify"
    assert result.result["orchestration"]["routing"]["decision"]["reason_code"] == "ROUTER_UNAVAILABLE"
    assert "clarification" not in result.result


async def test_plan_mode_router_failure_produces_a_plan_without_asking_for_a_route():
    class RouterOnlyFailureApi(FakeApi):
        async def preflight_provider_call(self, _run_id, _lease_token, **value):
            self.preflights.append(value)
            if value.get("role") == "intent_router":
                raise RuntimeError("invalid orchestration override")
            return {
                "provider": "openai",
                "model_name": "gpt-5.6-luna",
                "reasoning_effort": "low",
            }

    board_id = str(uuid4())
    provider = FakeReadOnlyProvider()
    api = RouterOnlyFailureApi()
    lease = {
        "run": {
            "id": str(uuid4()),
            "title": "Plan the improvement",
            "instructions": "User request:\nHelp me improve this project.",
            "attempt": 1,
            "provider": "openai",
            "model_name": "gpt-5.6-luna",
            "reasoning_effort": "low",
            "credit_budget": 6,
            "checkpoint": {
                "chat_mode": "plan",
                "conversation_mode": "plan",
                "active_board_id": board_id,
            },
            "orchestration_steps": [],
        },
        "lease_token": "x" * 48,
        "project_context": {
            "project": {"id": str(uuid4()), "name": "Project"},
            "boards": [{"id": board_id, "name": "Current"}],
            "activeBoardSnapshot": {
                "board": {"id": board_id, "name": "Current", "revision": 0},
                "nodes": [],
                "edges": [],
            },
        },
    }

    result = await execute_orchestrated_run(
        lease=lease,
        api=api,
        provider_resolver=object(),
        fallback_provider=provider,
        lease_seconds=120,
    )

    assert result.change_set is None
    assert result.result["orchestration"]["routing"]["decision"]["action"] == "plan"
    assert result.result["orchestration"]["routing"]["decision"]["reason_code"] == "ROUTER_UNAVAILABLE"
    assert result.result["plan"]["title"] == "Pizza refund BPMN plan"
    assert "clarification" not in result.result
    assert [item["role"] for item in api.preflights] == ["intent_router", "advisor"]
