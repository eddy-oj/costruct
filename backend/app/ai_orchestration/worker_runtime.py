from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from typing import Any

from .composer import DraftComposer
from .context_broker import ContextBroker
from .coordinator import RecoverableSpecialistGenerationError, SpecialistOrchestrator
from .router import IntentRouter, RouterConfigurationError
from .turn_routing import (
    TurnRouteDecision,
    deterministic_turn_gate,
    enforce_turn_route,
    explicit_domains,
    explicit_document_artifact_request,
    item_folder_organization_request,
    router_failure_fallback,
)
from .types import ContextPack, IntentDecision, OperationDraft, SpecialistDraft, SpecialistRequest


# Normal structured responses reserve about 2k output tokens. Graph-heavy
# BPMN/DBML responses start at 4k, and their one repair can grow to 6k after
# validation or measured provider truncation. Provider usage is still charged
# from reported tokens; these envelopes are hard admission ceilings.
NORMAL_CALL_CREDIT_ENVELOPE = 4
NORMAL_OUTPUT_TOKENS = 2_000
ROUTER_CALL_CREDIT_ENVELOPE = 1
ROUTER_OUTPUT_TOKENS = 400
GRAPH_CALL_CREDIT_ENVELOPE = 6
GRAPH_OUTPUT_TOKENS = 4_000
GRAPH_REPAIR_CREDIT_ENVELOPE = 8
GRAPH_REPAIR_OUTPUT_TOKENS = 6_000
STRUCTURED_OUTPUT_HARD_CEILING = 6_000
GRAPH_STRUCTURED_DOMAINS = frozenset({"bpmn", "dbml"})


def _structured_output_policy(
    domain: str,
    *,
    attempt: int,
    validation_errors: tuple[str, ...],
) -> tuple[int, int, str]:
    if domain not in GRAPH_STRUCTURED_DOMAINS:
        return NORMAL_CALL_CREDIT_ENVELOPE, NORMAL_OUTPUT_TOKENS, "normal"
    if attempt > 1 or validation_errors:
        return (
            GRAPH_REPAIR_CREDIT_ENVELOPE,
            GRAPH_REPAIR_OUTPUT_TOKENS,
            "graph_repair",
        )
    return GRAPH_CALL_CREDIT_ENVELOPE, GRAPH_OUTPUT_TOKENS, "graph"

DOMAIN_OPERATIONS: dict[str, tuple[str, ...]] = {
    "bpmn": ("create_bpmn_process_v2", "patch_bpmn_process"),
    "org_chart": ("create_org_chart", "patch_org_chart"),
    "dbml": ("create_dbml_database", "apply_dbml_schema_patch"),
    "timeline": ("create_timeline", "patch_timeline", "delete_timeline"),
    "docs": (
        "create_document", "patch_document", "delete_document",
        "create_board_guide", "revise_board_guide",
    ),
    "generic_canvas": (
        "create_generic_canvas", "patch_generic_canvas", "organize_board_folders",
        "organize_item_folders",
    ),
}

BOARD_REVISION_FIELD_BY_OPERATION = {
    "create_bpmn_process_v2": "expected_board_revision",
    "patch_bpmn_process": "expected_board_revision",
    "create_org_chart": "base_revision",
    "patch_org_chart": "base_revision",
    "create_dbml_database": "base_revision",
    "apply_dbml_schema_patch": "base_revision",
    "create_timeline": "base_revision",
    "patch_timeline": "base_revision",
    "delete_timeline": "base_revision",
    "create_generic_canvas": "base_revision",
    "patch_generic_canvas": "expected_revision",
    "create_board_guide": "expected_board_revision",
    "revise_board_guide": "expected_board_revision",
}

NEW_BOARD_REF = "$board:new_board"
BOARD_SCOPED_CREATE_OPERATIONS = {
    "create_bpmn_process",
    "create_bpmn_process_v2",
    "create_org_chart",
    "create_dbml_database",
    "create_timeline",
    "create_generic_canvas",
}

GOAL_PROGRESS_PREFIX = "<!--costruct-goal-progress:"
GOAL_PROGRESS_SUFFIX = "-->"
ACCEPTED_PLAN_PREFIX = "The user explicitly accepted this structured Plan."
SPECIALIST_ORCHESTRATION_ENV = "AI_SPECIALIST_ORCHESTRATION_ENABLED"
CANONICAL_BPMN_ENV = "AI_CANONICAL_BPMN_ENABLED"


def _enabled_feature(name: str) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return True
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(
        f"{name} must be one of true,false,1,0,yes,no,on,off; refusing an ambiguous rollout state"
    )


def _rebase_board_revisions(
    operations: list[dict[str, Any]],
    *,
    active_board_id: str | None,
    authoritative_revision_by_board: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Make independently drafted same-board operations exact and sequential.

    Every specialist validates against the same leased snapshot. The atomic
    applier increments a board revision once per operation, so later operations
    must expect the prior operation's deterministic revision rather than the
    shared snapshot revision.
    """
    next_revision_by_board: dict[str, int] = {}
    result: list[dict[str, Any]] = []
    for item in operations:
        operation = str(item.get("operation") or "")
        revision_field = BOARD_REVISION_FIELD_BY_OPERATION.get(operation)
        payload = dict(item.get("payload") or {})
        if revision_field:
            board_id = str(payload.get("board_id") or active_board_id or "").strip()
            raw_revision = payload.get(revision_field)
            if not board_id:
                raise ValueError(f"{operation} does not identify its target board")
            if isinstance(raw_revision, bool) or not isinstance(raw_revision, int) or raw_revision < 0:
                raise ValueError(f"{operation}.{revision_field} must be the snapshot board revision")
            if board_id in next_revision_by_board:
                payload[revision_field] = next_revision_by_board[board_id]
            elif board_id in (authoritative_revision_by_board or {}):
                payload[revision_field] = authoritative_revision_by_board[board_id]
            next_revision_by_board[board_id] = int(payload[revision_field]) + 1
        result.append({**item, "payload": payload})
    return result


def _apply_resolved_board_target(
    operations: list[dict[str, Any]],
    *,
    board_target: dict[str, Any],
) -> list[dict[str, Any]]:
    kind = str(board_target.get("kind") or "")
    target_board_id = str(board_target.get("board_id") or "").strip()
    if kind in {"current_board", "existing_board"} and target_board_id:
        result: list[dict[str, Any]] = []
        for item in operations:
            payload = dict(item.get("payload") or {})
            operation_board_id = str(payload.get("board_id") or "").strip()
            if operation_board_id and operation_board_id != target_board_id:
                raise ValueError(
                    f"{item.get('operation')} targets board {operation_board_id}, but the resolved destination is "
                    f"{target_board_id}"
                )
            result.append({**item, "payload": payload})
        return result
    if kind != "new_board":
        return operations

    rewritten: list[dict[str, Any]] = []
    for item in operations:
        operation = str(item.get("operation") or "")
        payload = dict(item.get("payload") or {})
        if "board_id" not in payload:
            rewritten.append({**item, "payload": payload})
            continue
        if operation not in BOARD_SCOPED_CREATE_OPERATIONS:
            raise ValueError(f"{operation} cannot target a newly created board")
        payload["board_id"] = NEW_BOARD_REF
        revision_field = BOARD_REVISION_FIELD_BY_OPERATION.get(operation)
        if revision_field:
            payload[revision_field] = 0
        rewritten.append({**item, "payload": payload})
    return [{
        "domain": "generic_canvas",
        "operation": "create_board",
        "payload": {
            "name": str(board_target.get("board_name") or "New board")[:200],
            "_result_ref": "new_board",
        },
        "summary": f"Create board: {str(board_target.get('board_name') or 'New board')[:200]}",
    }, *rewritten]


def _focused_goal(run: dict[str, Any]) -> str:
    instructions = str(run.get("instructions") or "").strip()
    if ACCEPTED_PLAN_PREFIX in instructions:
        accepted = instructions.split(ACCEPTED_PLAN_PREFIX, 1)[-1].strip()
        boundaries = [
            index
            for marker in ("\n\nPrior conversation turns", "\n\nUser request:\n")
            if (index := accepted.find(marker)) >= 0
        ]
        plan = accepted[: min(boundaries) if boundaries else len(accepted)].strip()
        request = (
            instructions.rsplit("User request:\n", 1)[-1].strip()
            if "User request:\n" in instructions
            else "Implement the accepted plan."
        )
        # Keep the authoritative plan's title/objective and leading steps in
        # scope; a trailing generic implementation request must not erase the
        # semantic domain chosen during Plan mode.
        return (
            f"Accepted structured Plan:\n{plan[:10_000]}\n\n"
            f"Implementation request:\n{request[:1_800]}"
        )[:12_000]
    if "User request:\n" in instructions:
        return instructions.rsplit("User request:\n", 1)[-1].strip()[:12_000]
    for line in instructions.splitlines():
        if line.startswith("Objective: "):
            return line.removeprefix("Objective: ").strip()[:12_000]
    return instructions[:12_000]


def _domain_names(values: Any) -> list[str]:
    result: list[str] = []
    for value in values if isinstance(values, (list, tuple)) else []:
        name = str(value or "").strip()
        if name in DOMAIN_OPERATIONS and name not in result:
            result.append(name)
    return result


def _normalized_goal_progress(value: Any, *, goal_id: str) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    raw_goal_id = str(raw.get("goal_id") or "").strip()
    if raw_goal_id and goal_id and raw_goal_id != goal_id:
        return {"goal_id": goal_id, "order": [], "verified": {}, "pending": [], "remaining": []}
    order = _domain_names(raw.get("order"))
    verified = {
        domain: str(reference)[:300]
        for domain, reference in (
            raw.get("verified").items()
            if isinstance(raw.get("verified"), dict)
            else []
        )
        if domain in DOMAIN_OPERATIONS and str(reference).strip()
    }
    pending = [domain for domain in _domain_names(raw.get("pending")) if domain not in verified]
    remaining = [
        domain
        for domain in _domain_names(raw.get("remaining"))
        if domain not in verified and domain not in pending
    ]
    for domain in [*verified, *pending, *remaining]:
        if domain not in order:
            order.append(domain)
    return {
        "goal_id": goal_id or raw_goal_id,
        "order": order,
        "verified": verified,
        "pending": pending,
        "remaining": remaining,
    }


def _goal_progress_from_run(run: dict[str, Any]) -> dict[str, Any]:
    checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
    goal_id = str(checkpoint.get("goal_id") or "").strip()
    direct = checkpoint.get("goal_domain_progress")
    if isinstance(direct, dict):
        return _normalized_goal_progress(direct, goal_id=goal_id)
    orchestration = checkpoint.get("orchestration")
    if isinstance(orchestration, dict):
        metadata = orchestration.get("router_metadata")
        if isinstance(metadata, dict) and isinstance(metadata.get("goal_progress_before"), dict):
            return _normalized_goal_progress(metadata["goal_progress_before"], goal_id=goal_id)

    instructions = str(run.get("instructions") or "")
    # Only trust progress emitted in an assistant turn of the server-built
    # bounded Goal history. This avoids treating objective prose as a durable
    # orchestration checkpoint.
    history = instructions.split("Prior conversation turns (oldest to newest):", 1)
    if len(history) != 2:
        return _normalized_goal_progress({}, goal_id=goal_id)
    candidates: list[dict[str, Any]] = []
    for line in history[-1].splitlines():
        if not line.startswith("Assistant: ") or GOAL_PROGRESS_PREFIX not in line:
            continue
        start = line.rfind(GOAL_PROGRESS_PREFIX) + len(GOAL_PROGRESS_PREFIX)
        end = line.find(GOAL_PROGRESS_SUFFIX, start)
        if end < 0:
            continue
        try:
            value = json.loads(line[start:end])
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            candidates.append(value)
    return _normalized_goal_progress(candidates[-1] if candidates else {}, goal_id=goal_id)


def _goal_progress_summary(summary: str, progress: dict[str, Any]) -> str:
    compact = {
        "goal_id": str(progress.get("goal_id") or "")[:80],
        "order": _domain_names(progress.get("order")),
        "verified": {
            domain: str(reference)[:120]
            for domain, reference in (
                progress.get("verified").items()
                if isinstance(progress.get("verified"), dict)
                else []
            )
            if domain in DOMAIN_OPERATIONS and str(reference).strip()
        },
        "pending": _domain_names(progress.get("pending")),
        "remaining": _domain_names(progress.get("remaining")),
    }
    marker = GOAL_PROGRESS_PREFIX + json.dumps(compact, separators=(",", ":")) + GOAL_PROGRESS_SUFFIX
    human = " ".join(str(summary or "Goal domain progress updated.").split())
    return f"{human[: max(1, 1199 - len(marker))]} {marker}"[:1200]


def _context_identifiers(value: Any) -> set[str]:
    identifiers: set[str] = set()

    def visit(item: Any, key: str = "") -> None:
        if isinstance(item, dict):
            for child_key, child in item.items():
                visit(child, str(child_key))
            return
        if isinstance(item, list):
            for child in item:
                visit(child, key)
            return
        if isinstance(item, (str, int)) and (
            key == "id"
            or key.endswith("_id")
            or key.endswith("Id")
            or key in {"source", "target"}
        ):
            text = str(item).strip()
            if text:
                identifiers.add(text)

    visit(value)
    return identifiers


def _goal_result_errors(
    draft: SpecialistDraft,
    context: ContextPack,
) -> tuple[str, ...]:
    raw = draft.diagnostics.get("goal_result")
    if not isinstance(raw, dict):
        return ("The Goal specialist omitted its structured Goal result.",)
    status = str(raw.get("goal_status") or "").strip()
    if status not in {"in_progress", "needs_input", "objective_met", "failed"}:
        return ("The Goal specialist returned an unsupported goal_status.",)
    if draft.operations:
        if status != "in_progress":
            return ("A Goal mutation must use goal_status=in_progress.",)
        return ()
    if status == "in_progress":
        return (
            "A non-mutating Goal specialist must verify objective_met with current evidence, "
            "request structured input, or fail explicitly.",
        )
    if status == "objective_met":
        evidence = raw.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            return ("objective_met requires non-empty current project-state evidence.",)
        identifiers = _context_identifiers(context.data)
        for item in evidence:
            if not isinstance(item, dict):
                return ("Every Goal evidence item must be an object.",)
            claim = str(item.get("claim") or "").strip()
            reference = str(item.get("project_state_ref") or "").strip()
            reference_id = reference.split(":", 1)[-1] if ":" in reference else ""
            if not claim or not reference_id or reference_id not in identifiers:
                return (
                    "objective_met evidence must cite an identifier present in the current specialist context.",
                )
        return ()
    if status == "needs_input":
        clarification = raw.get("clarification")
        options = clarification.get("options") if isinstance(clarification, dict) else None
        if not isinstance(options, list) or len(options) != 3:
            return ("needs_input requires one structured clarification with exactly three options.",)
    return ()


def _compact_contract(domain: str) -> str:
    if domain == "bpmn":
        from ..bpmn import bpmn_specialist_contract

        return bpmn_specialist_contract()
    if domain == "org_chart":
        return (
            "Organisation-chart specialist. Return create_org_chart for a new chart with payload "
            "{board_id,base_revision,name,x?,y?,roles:[{key,name,model_object_id?,description?,icon?,order?,metadata?}],"
            "reporting_lines:[{manager_key,report_key}]}; or patch_org_chart with "
            "{chart_node_id,base_revision,expected_revision,name?,x?,y?,roles?,reporting_lines?}. Use the board revision "
            "from context as base_revision. Infer a useful role hierarchy. "
            "For create, omit x/y unless the user requests a placement; coordinates are preferred anchors and may be nudged clear. "
            "Role keys/names must be unique; each report has at most one manager; reporting must be acyclic. "
            "Any roles or reporting_lines list supplied on patch is the full desired replacement list."
        )
    if domain == "dbml":
        return (
            "DBML specialist. Return create_dbml_database with {board_id,base_revision,name,dialect?,description?,x?,y?,"
            "tables:[{schema_name?,name,columns:[{name,data_type,not_null?,primary_key?,unique?,increment?,default_value?}]}],"
            "relationships?:[{from_table,from_columns,to_table,to_columns,cardinality?}],enums?,table_groups?}; "
            "or apply_dbml_schema_patch with {database_node_id,base_revision,expected_revision,name?,dialect?,description?,"
            "x?,y?,tables?,relationships?,enums?,table_groups?}. Use the board revision from context as base_revision. "
            "dialect is one of postgres|mysql|sqlite|mssql|oracle|snowflake|databricks|generic. "
            "Include primary keys and type-compatible foreign keys. Each relationship represents exactly one foreign "
            "key: from_columns and to_columns must have the same non-zero length, neither list may contain duplicates, "
            "and a join table must use separate many-to-one relationships for its separate foreign keys. Never merge "
            "two independent foreign keys into one many-to-many relationship. "
            "Use exact existing qualified names and IDs when patching; never create orphan DBML canvas objects. "
            "Any tables, relationships, enums, or table_groups list supplied on patch is the full desired replacement list."
            " For create, omit x/y unless the user requests a placement; coordinates are preferred anchors and may be nudged clear."
        )
    if domain == "timeline":
        return (
            "Timeline specialist. Return create_timeline with {board_id,base_revision,name,x?,y?,width?,height?,range_start?,"
            "range_end?,display_config?,lanes:[{key,label,order?}],activities:[{key,title,lane_key,start_date,"
            "finish_date,progress?,sibling_order?,parent_key?,is_milestone?}],dependencies?:"
            "[{predecessor_key,successor_key,dependency_type?,lag_days?}]}; or patch_timeline with "
            "{timeline_id,board_id,base_revision,expected_revision and changed fields}. Use the board revision from "
            "context as base_revision. Dates are ISO YYYY-MM-DD; dependency_type is finish_to_start|start_to_start|"
            "finish_to_finish|start_to_finish. "
            "dependencies must be acyclic and endpoints must exist. For create, omit x/y unless the user requests a placement; "
            "coordinates are preferred anchors and may be nudged clear. Any lanes, activities, or dependencies list supplied "
            "on patch is the full desired replacement list. Only when the user's explicit request is to delete the "
            "timeline, return delete_timeline with {timeline_id,board_id,base_revision,expected_revision,"
            "confirmed_user_intent:'delete_timeline',confirm_delete:true,deletion_reason}. Never infer deletion from "
            "a vague cleanup request."
        )
    if domain == "docs":
        return (
            "Documentation specialist. Return create_document with {project_id,title,content,model_object_id?,"
            "}; or patch_document with {document_id,expected_updated_at?,title?,content?,"
            "content_mode?:replace|append,model_object_id?}. Only when the user's explicit request is to delete the "
            "document, return delete_document with {document_id,expected_updated_at,"
            "confirmed_user_intent:'delete_document',confirm_delete:true,deletion_reason}. Produce readable Markdown "
            "by default and never infer deletion from a vague cleanup request."
        )
    return (
        "Generic-canvas and project-organization specialist. For board organization return organize_board_folders "
        "with {folders:[{key,name,existing_folder_id?,parent_key?,sort_order?}],assignments:[{board_id,folder_key?}]}. "
        "Use exact board and existing-folder IDs from context, include every board that should change, and infer a useful "
        "hierarchy from board names and project purpose. For Project Explorer item organization return "
        "organize_item_folders with {folders:[{key,name,existing_folder_id?,parent_key?,sort_order?}],"
        "assignments:[{item_id,folder_key?}]}. Include every supplied item exactly once, use only exact item and "
        "existing-folder IDs from context, preserve built-in rootGroup folders, and infer a useful nested hierarchy "
        "from item names and types. Otherwise return create_generic_canvas with {board_id,base_revision,x?,y?,folders?:"
        "[{key,name,existing_folder_id?,sort_order?}],nodes:[{key,node_type,label,x?,y?,width?,height?,style?,payload?,"
        "order?,model_object_id?|object_type+object_name?,folder_key?}],edges?:[{key,source_key,target_key,label?,directed?,"
        "routing?,style?,order?}]}; or patch_generic_canvas with {board_id,expected_revision,x?,y?,folders?,nodes?,edges?}. "
        "For patch_generic_canvas expected_revision is the current board revision. "
        "Folders are flat Explorer folders, never nested; folder keys are stable symbolic references and an "
        "existing_folder_id must belong to this project. Any folders, nodes, or edges list supplied on patch is the "
        "full desired replacement list for that field. For create, omit top-level x/y unless the user requests a placement; "
        "coordinates are preferred anchors and the complete graph may be nudged clear. "
        "For a semantic node, omitted/null folder_key explicitly "
        "unfiles it when nodes are replaced; removing a folder declaration does not delete the shared Explorer "
        "folder itself. Visual parent_key containment is separate from Explorer folders. "
        "Use generic node types only; never emulate BPMN, organisation charts, DBML, timelines, or documents."
    )


def _read_only_contract(domain: str, mode: str) -> str:
    focus = {
        "bpmn": (
            "BPMN 2.0.2 process semantics, participants, pools, nested role lanes, event/task/gateway correctness, "
            "sequence versus message-flow boundaries, data/human-interaction constructs, and validation/DI evidence"
        ),
        "org_chart": (
            "reusable roles, departments/groups, memberships, single-manager reporting lines, cycle prevention, "
            "multiple-root warnings, and readable hierarchy layout"
        ),
        "dbml": (
            "normalized tables/columns/keys/groups, qualified-name uniqueness, type-compatible foreign keys, "
            "cardinality, canonical DBML, stable identities, and destructive-change risks"
        ),
        "timeline": (
            "lanes, WBS hierarchy, schedules, milestones, dependency types, date constraints, and hierarchy/dependency cycles"
        ),
        "docs": "clear Markdown documentation grounded in the supplied project and real model-object references",
        "generic_canvas": (
            "ordinary canvas model objects, nodes, connections, containers, layout, and styling without emulating "
            "BPMN, organisation-chart, DBML, timeline, or documentation-managed content"
        ),
    }[domain]
    action = (
        "Give concise, grounded advice. Do not propose or claim a mutation."
        if mode == "advisor"
        else "Produce a concrete structured implementation plan, but do not propose or apply any mutation."
    )
    return f"Act as the read-only {domain.replace('_', ' ')} specialist. Focus on {focus}. {action}"


def _validate_read_only_draft(
    decision: IntentDecision,
    draft: SpecialistDraft,
    _context: ContextPack,
) -> Sequence[str]:
    if len(draft.operations) != 1 or draft.operations[0].operation not in {
        "read_only_advice",
        "read_only_plan",
    }:
        return ("The read-only specialist did not return its bounded result envelope.",)
    result = draft.operations[0].payload.get("result")
    if not isinstance(result, dict):
        return ("The read-only specialist result is malformed.",)
    if not str(result.get("summary") or "").strip() and not isinstance(result.get("clarification"), dict):
        return (f"The {decision.key} specialist returned no useful answer.",)
    if draft.operations[0].operation == "read_only_plan" and not (
        isinstance(result.get("plan"), dict) or isinstance(result.get("clarification"), dict)
    ):
        return (f"The {decision.key} specialist returned neither a plan nor a clarification.",)
    return ()


def _compose_read_only_result(
    *,
    mode: str,
    goal: str,
    drafts: Sequence[SpecialistDraft],
    orchestration_metadata: dict[str, Any],
) -> dict[str, Any]:
    values = [
        operation.payload.get("result")
        for draft in drafts
        for operation in draft.operations
        if isinstance(operation.payload.get("result"), dict)
    ]
    results = [dict(value) for value in values if isinstance(value, dict)]
    for value in results:
        clarification = value.get("clarification")
        if isinstance(clarification, dict):
            return {
                "summary": str(value.get("summary") or "I need one decision before continuing.")[:1200],
                "clarification": clarification,
                "orchestration": orchestration_metadata,
            }
    if mode == "advisor":
        sections = [
            f"### {draft.intent.replace('_', ' ').title()}\n\n{draft.summary.strip()}"
            for draft in drafts
            if draft.summary.strip()
        ]
        return {
            "summary": ("\n\n".join(sections) or "No grounded advisory answer was produced.")[:12_000],
            "orchestration": orchestration_metadata,
        }

    plans = [value.get("plan") for value in results if isinstance(value.get("plan"), dict)]
    if len(plans) == 1:
        return {
            "summary": str(results[0].get("summary") or "A routed implementation plan is ready.")[:1200],
            "plan": plans[0],
            "orchestration": orchestration_metadata,
        }
    steps: list[dict[str, Any]] = []
    dependencies: list[str] = []
    risks: list[str] = []
    acceptance: list[str] = []
    for draft, value in zip(drafts, results, strict=False):
        plan = value.get("plan")
        if not isinstance(plan, dict):
            continue
        domain_title = draft.intent.replace("_", " ").title()
        for raw_step in plan.get("steps") or []:
            if isinstance(raw_step, dict) and len(steps) < 12:
                title = str(raw_step.get("title") or "").strip()
                steps.append({
                    "title": f"{domain_title}: {title}"[:200],
                    "description": str(raw_step.get("description") or "")[:1200],
                    "acceptance_checks": [
                        str(item)[:500] for item in (raw_step.get("acceptance_checks") or [])[:6]
                    ],
                })
        dependencies.extend(str(item)[:500] for item in (plan.get("dependencies") or []))
        risks.extend(str(item)[:500] for item in (plan.get("risks") or []))
        acceptance.extend(str(item)[:500] for item in (plan.get("acceptance_criteria") or []))
    if len(steps) < 2:
        raise ValueError("The routed Plan did not contain enough implementation steps")
    combined_plan = {
        "title": "Multi-domain implementation plan",
        "objective": goal[:1200],
        "steps": steps[:12],
        "dependencies": list(dict.fromkeys(dependencies))[:10],
        "risks": list(dict.fromkeys(risks))[:10],
        "acceptance_criteria": list(dict.fromkeys(acceptance))[:12],
    }
    if not combined_plan["acceptance_criteria"]:
        combined_plan["acceptance_criteria"] = ["Every routed domain passes its server-side validation checks."]
    return {
        "summary": "A routed, multi-domain implementation plan is ready for review.",
        "plan": combined_plan,
        "orchestration": orchestration_metadata,
    }


def _issue_text(issue: Any) -> str:
    path = str(getattr(issue, "path", "") or "").strip()
    message = str(getattr(issue, "message", issue) or "").strip()
    return f"{path}: {message}" if path else message


def _complete_bpmn_message_declarations(operation: str, payload: dict[str, Any]) -> None:
    """Materialize message declarations already referenced by a new document.

    A reference supplies the semantic key; adding the matching declaration is
    deterministic and preserves the provider's intent. Existing-process patches
    are excluded because their declarations may already exist outside the patch.
    """
    if operation != "create_bpmn_process_v2":
        return
    document = payload.get("document")
    if not isinstance(document, dict):
        return
    raw_messages = document.get("messages")
    messages = raw_messages if isinstance(raw_messages, list) else []
    declared = {
        str(item.get("key") or "").strip()
        for item in messages
        if isinstance(item, dict) and str(item.get("key") or "").strip()
    }
    referenced: list[str] = []
    for node in document.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if node.get("event_definition") == "message":
            reference = str(node.get("event_reference") or "").strip()
            if reference and reference not in referenced:
                referenced.append(reference)
        for definition in node.get("event_definitions") or []:
            if not isinstance(definition, dict) or definition.get("definition") != "message":
                continue
            reference = str(definition.get("reference") or "").strip()
            if reference and reference not in referenced:
                referenced.append(reference)
    for reference in referenced:
        if reference not in declared:
            messages.append({"key": reference, "name": reference})
            declared.add(reference)
    if messages or raw_messages is not None:
        document["messages"] = messages


def _normalize_generic_canvas_operation(
    operation: str,
    payload: dict[str, Any],
    context: ContextPack,
) -> tuple[str, dict[str, Any]]:
    """Turn a full replacement patch into create when no managed state exists."""
    if operation != "patch_generic_canvas":
        return operation, payload
    has_managed_state = any(
        isinstance(node, dict)
        and isinstance(node.get("payload"), dict)
        and node["payload"].get("specialistDomain") == "generic_canvas"
        for node in (context.data.get("nodes") or [])
    )
    if has_managed_state or not isinstance(payload.get("nodes"), list):
        return operation, payload
    converted = {
        key: value
        for key, value in payload.items()
        if key != "expected_revision" and value is not None
    }
    converted["base_revision"] = payload.get("expected_revision", 0)
    converted.setdefault("folders", [])
    converted.setdefault("edges", [])
    return "create_generic_canvas", converted


def _normalize_dbml_operation(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    if operation not in {"create_dbml_database", "apply_dbml_schema_patch"}:
        return payload
    raw = str(payload.get("dialect") or "").strip().casefold()
    aliases = {
        "postgresql": "postgres",
        "postgres sql": "postgres",
        "sql server": "mssql",
        "microsoft sql server": "mssql",
        "ms sql": "mssql",
        "generic sql": "generic",
    }
    if raw in aliases:
        payload["dialect"] = aliases[raw]
    return payload


def _normalize_timeline_operation(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    if operation not in {"create_timeline", "patch_timeline"}:
        return payload
    aliases = {
        "fs": "finish_to_start",
        "finish-start": "finish_to_start",
        "finish to start": "finish_to_start",
        "ss": "start_to_start",
        "start-start": "start_to_start",
        "start to start": "start_to_start",
        "ff": "finish_to_finish",
        "finish-finish": "finish_to_finish",
        "finish to finish": "finish_to_finish",
        "sf": "start_to_finish",
        "start-finish": "start_to_finish",
        "start to finish": "start_to_finish",
    }
    for dependency in payload.get("dependencies") or []:
        if not isinstance(dependency, dict):
            continue
        raw = str(dependency.get("dependency_type") or "").strip().casefold()
        if raw in aliases:
            dependency["dependency_type"] = aliases[raw]
    return payload


def _validate_domain_draft(
    decision: IntentDecision,
    draft: SpecialistDraft,
    context: ContextPack,
) -> Sequence[str]:
    from ..schemas import AgentWorkerOperation

    goal_result = draft.diagnostics.get("goal_result")
    if isinstance(goal_result, dict):
        goal_errors = _goal_result_errors(draft, context)
        if goal_errors:
            return goal_errors
        if not draft.operations:
            return ()
    elif not draft.operations:
        return ("The specialist returned no bounded mutation operation.",)
    if len(draft.operations) != 1:
        return ("Each specialist may return exactly one semantic operation.",)
    operation = draft.operations[0]
    if operation.operation not in DOMAIN_OPERATIONS[decision.key]:
        return (f"{operation.operation} is not allowed for {decision.key}.",)
    if operation.operation == "organize_item_folders":
        supplied_items = {
            str(item.get("id") or "")
            for item in (context.data.get("model_objects") or [])
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        assigned_items = {
            str(item.get("item_id") or "")
            for item in (operation.payload.get("assignments") or [])
            if isinstance(item, dict) and str(item.get("item_id") or "")
        }
        if assigned_items != supplied_items:
            return (
                "Explorer item organization must assign every supplied item exactly once using its exact ID.",
            )
        existing_folders = {
            str(item.get("id") or ""): item
            for item in (context.data.get("item_folders") or [])
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        for folder in operation.payload.get("folders") or []:
            if not isinstance(folder, dict) or not folder.get("existing_folder_id"):
                continue
            folder_id = str(folder["existing_folder_id"])
            existing = existing_folders.get(folder_id)
            if existing is None:
                return ("Explorer item organization referenced an unavailable existing folder ID.",)
            if existing.get("rootGroup") and folder.get("parent_key"):
                return ("Built-in Explorer root-group folders cannot be nested under another folder.",)
    if decision.key == "bpmn":
        _complete_bpmn_message_declarations(operation.operation, operation.payload)
        if operation.operation == "create_bpmn_process_v2":
            document = operation.payload.get("document")
            if isinstance(document, dict):
                node_count = len(document.get("nodes") or [])
                flow_count = len(document.get("flows") or [])
                compactness_errors: list[str] = []
                if node_count > 14:
                    compactness_errors.append(
                        f"Ordinary AI BPMN creates are limited to 14 nodes; this draft has {node_count}. "
                        "Combine adjacent activities and remove invented exception handling."
                    )
                if flow_count > 18:
                    compactness_errors.append(
                        f"Ordinary AI BPMN creates are limited to 18 flows; this draft has {flow_count}. "
                        "Use nearby merge gateways and remove duplicate or looping paths."
                    )
                if compactness_errors:
                    return tuple(compactness_errors)
    try:
        AgentWorkerOperation.model_validate({
            "domain": decision.key,
            "operation": operation.operation,
            "payload": operation.payload,
            "summary": draft.summary,
        })
    except Exception as error:
        return (str(error)[:2000],)
    if decision.key == "bpmn":
        from ..bpmn import validate_bpmn_operation

        return tuple(validate_bpmn_operation(operation.operation, operation.payload))
    try:
        from ..domain_specialists.registry import validate_specialist_operation
    except ImportError:
        return ("The server-side domain validator is unavailable.",)
    issues = validate_specialist_operation(operation.operation, operation.payload)
    return tuple(_issue_text(issue)[:2000] for issue in issues if _issue_text(issue))


def _routing_value(summary: str) -> list[dict[str, Any]]:
    text = summary.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0]
    value = json.loads(text)
    if isinstance(value, dict):
        value = value.get("intents")
    if not isinstance(value, list):
        raise ValueError("Router summary did not contain an intent list")
    return [dict(item) for item in value if isinstance(item, dict)]


def _turn_routing_value(summary: str) -> TurnRouteDecision:
    text = summary.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0]
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Turn router summary did not contain an object")
    return TurnRouteDecision.from_dict(value)


def _dedupe_usage(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for report in reports:
        key = (
            str(report.get("provider") or ""),
            str(report.get("provider_request_id") or ""),
        )
        if not key[0] or not key[1] or key in seen:
            continue
        seen.add(key)
        result.append(report)
    return result


async def execute_orchestrated_run(
    *,
    lease: dict[str, Any],
    api: Any,
    provider_resolver: Any,
    fallback_provider: Any,
    lease_seconds: int,
) -> Any:
    """Execute one bounded Agent/Goal turn and return an Agent ProviderResult."""
    from ..agent_worker import ProviderExecutionError, ProviderResult

    try:
        specialist_orchestration_enabled = _enabled_feature(SPECIALIST_ORCHESTRATION_ENV)
        canonical_bpmn_enabled = _enabled_feature(CANONICAL_BPMN_ENV)
    except ValueError as error:
        raise ProviderExecutionError(str(error)) from error
    if not specialist_orchestration_enabled:
        raise ProviderExecutionError(
            f"Specialist orchestration is disabled by {SPECIALIST_ORCHESTRATION_ENV}; "
            "enable it or route this request through an explicitly supported non-orchestrated workflow"
        )

    run = lease["run"]
    run_id = str(run["id"])
    lease_token = str(lease["lease_token"])
    goal = _focused_goal(run)
    checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
    chat_mode = str(checkpoint.get("chat_mode") or "agent").strip()
    read_only_mode = chat_mode in {"advisor", "plan"}
    goal_mode = chat_mode == "goal"
    raw_preclassified_route = checkpoint.get("turn_route")
    preclassified_action = str(
        raw_preclassified_route.get("action")
        if isinstance(raw_preclassified_route, dict)
        else ""
    )
    raw_board_target = checkpoint.get("board_target")
    board_target = dict(raw_board_target) if isinstance(raw_board_target, dict) else {}
    if board_target.get("kind") == "needs_input" and (
        preclassified_action == "mutate" or IntentRouter.looks_like_write(goal)
    ):
        current_name = str(board_target.get("board_name") or "Current board")
        previous_name = str(board_target.get("previous_board_name") or "Previous board")
        clarification = {
            "question": "Where should I place this content?",
            "options": [
                {
                    "label": f"Current board — {current_name}",
                    "description": "Place the requested content on the board currently open in the workspace.",
                },
                {
                    "label": "New separate board",
                    "description": "Create a new board and place the requested content there atomically.",
                },
                {
                    "label": f"Previous board — {previous_name}",
                    "description": "Continue on the board most recently used by this conversation.",
                },
            ],
            "recommended_option": 0,
            "recommendation_reason": (
                "The currently viewed board is the safest default when the request does not identify a destination."
            ),
        }
        result: dict[str, Any] = {
            "summary": "I need one destination decision before making a board-scoped change.",
            "clarification": clarification,
            "board_target": board_target,
        }
        if goal_mode:
            result.update({
                "goal_status": "needs_input",
                "meaningful_progress": False,
                "next_action": "Use the selected board destination for the next Goal turn.",
                "evidence": [],
            })
        return ProviderResult(result=result, proposal=None, usage_reports=[], change_set=None)
    goal_progress_before = _goal_progress_from_run(run) if goal_mode else {}
    initial_state = checkpoint.get("orchestration") if isinstance(checkpoint.get("orchestration"), dict) else None
    latest_state: dict[str, Any] = dict(initial_state or {})
    router_usage: list[dict[str, Any]] = []
    router_provenance: dict[str, Any] = {}
    step_provenance: dict[str, dict[str, Any]] = {}
    leased_steps = {
        str(item.get("step_key") or ""): item
        for item in (run.get("orchestration_steps") or [])
        if isinstance(item, dict)
    }

    async def resolved_provider(
        role: str,
        step_key: str,
        *,
        will_count_input: bool,
        credit_envelope: int,
        output_token_target: int,
        output_tier: str,
    ) -> tuple[Any, dict[str, Any], bool, bool, str]:
        try:
            admission = await api.preflight_provider_call(
                run_id,
                lease_token,
                role=role,
                step_key=step_key,
                credit_envelope=credit_envelope,
                stage="resolve",
                will_count_input=will_count_input,
            )
        except Exception as error:
            if role == "intent_router":
                raise RouterConfigurationError(
                    "Intent-router provider admission failed; check the configured orchestration override, "
                    "model approval, pricing, and remaining credit envelope"
                ) from error
            raise
        synthetic = {
            **lease,
            "run": {
                **run,
                "provider": admission["provider"],
                "model_name": admission["model_name"],
                "model_selection_id": admission.get("model_selection_id") or run.get("model_selection_id", ""),
                "credential_source": admission.get("credential_source") or run.get("credential_source", "platform"),
                "reasoning_effort": admission.get("reasoning_effort"),
                "credit_budget": credit_envelope,
                "checkpoint": {
                    "structured_output_max_tokens": min(
                        STRUCTURED_OUTPUT_HARD_CEILING,
                        output_token_target,
                    ),
                    "structured_output_tier": output_tier,
                },
            },
            "vision_attachments": [],
        }
        factory = getattr(provider_resolver, "provider_for", None)
        requires_bounded_admission = bool(
            admission.get("requires_token_envelope") is True
            or admission.get("admission_complete") is False
        )
        preparation_token = str(admission.get("preparation_token") or "")
        if factory is None:
            return (
                fallback_provider,
                synthetic,
                False,
                requires_bounded_admission,
                preparation_token,
            )
        try:
            provider = await factory(synthetic)
        except Exception as error:
            if role == "intent_router":
                raise RouterConfigurationError(
                    "Intent-router provider resolution failed; the configured override will not fall back to a "
                    "generic mutation"
                ) from error
            raise
        expected_credential_binding = str(admission.get("credential_binding") or "")
        actual_credential_binding = str(
            getattr(provider, "credential_binding", "") or ""
        )
        if (
            expected_credential_binding
            and actual_credential_binding != expected_credential_binding
        ):
            if provider is not fallback_provider:
                await provider.close()
            raise ProviderExecutionError(
                "Provider credential changed between billing admission and dispatch",
                retryable=False,
                code="provider_account_binding_mismatch",
            )
        return (
            provider,
            synthetic,
            provider is not fallback_provider,
            requires_bounded_admission,
            preparation_token,
        )

    async def run_provider_turn(
        *,
        role: str,
        step_key: str,
        domain: str,
        instructions: str,
        context: dict[str, Any],
        attempt: int,
        validation_errors: tuple[str, ...] = (),
        turn_mode: str = "agent",
        credit_envelope_override: int | None = None,
        output_token_target_override: int | None = None,
        output_tier_override: str | None = None,
    ) -> Any:
        saved = leased_steps.get(step_key)
        saved_checkpoint = saved.get("checkpoint") if isinstance(saved, dict) else None
        response_checkpoint = dict(saved_checkpoint) if isinstance(saved_checkpoint, dict) else {}
        saved_result = saved.get("result") if isinstance(saved, dict) else None
        cached_call = (
            saved_result.get("provider_call")
            if isinstance(saved_result, dict)
            and isinstance(saved_result.get("provider_call"), dict)
            else None
        )
        saved_attempt = int(saved.get("attempt") or 0) if isinstance(saved, dict) else -1
        # A crash can leave the server-side step in ``running``. The restored
        # coordinator normalizes that state back to pending and increments its
        # in-memory attempt before invoking this turn again, so the durable
        # provider result can legitimately belong to either the current
        # attempt or the immediately preceding restored attempt.
        if cached_call is not None and saved_attempt in {attempt, attempt - 1}:
            cached_result = cached_call.get("result")
            cached_proposal = cached_call.get("proposal")
            cached_change_set = cached_call.get("change_set")
            cached_usage = cached_call.get("usage_reports")
            if (
                isinstance(cached_result, dict)
                and (cached_proposal is None or isinstance(cached_proposal, dict))
                and (cached_change_set is None or isinstance(cached_change_set, dict))
                and isinstance(cached_usage, list)
            ):
                step_provenance[step_key] = {
                    "provider": str(saved.get("provider") or ""),
                    "model_name": str(saved.get("model_name") or ""),
                    "reasoning_effort": saved.get("reasoning_effort"),
                }
                return ProviderResult(
                    result=dict(cached_result),
                    proposal=dict(cached_proposal) if cached_proposal is not None else None,
                    usage_reports=[dict(item) for item in cached_usage if isinstance(item, dict)],
                    change_set=dict(cached_change_set) if cached_change_set is not None else None,
                )

        if validation_errors:
            response_checkpoint.pop("provider_response_id", None)
        credit_envelope, output_token_target, output_tier = _structured_output_policy(
            domain,
            attempt=attempt,
            validation_errors=validation_errors,
        )
        if credit_envelope_override is not None:
            credit_envelope = credit_envelope_override
        if output_token_target_override is not None:
            output_token_target = output_token_target_override
        if output_tier_override is not None:
            output_tier = output_tier_override
        (
            provider,
            synthetic,
            dynamic,
            requires_bounded_admission,
            preparation_token,
        ) = await resolved_provider(
            role,
            step_key,
            will_count_input=not bool(response_checkpoint.get("provider_response_id")),
            credit_envelope=credit_envelope,
            output_token_target=output_token_target,
            output_tier=output_tier,
        )
        synthetic_run = synthetic["run"]
        synthetic_run["title"] = f"{domain.replace('_', ' ').title()} specialist"
        synthetic_run["instructions"] = instructions[:16_000]
        specialist_domain = role if role == "intent_router" or not read_only_mode else ""
        synthetic_run["checkpoint"] = {
            **response_checkpoint,
            "chat_mode": "advisor" if role == "intent_router" else turn_mode,
            "specialist_domain": specialist_domain,
            "structured_output_max_tokens": min(
                STRUCTURED_OUTPUT_HARD_CEILING,
                output_token_target,
            ),
            "structured_output_tier": output_tier,
        }
        synthetic["project_context"] = context

        if requires_bounded_admission and not response_checkpoint.get("provider_response_id"):
            prepare_admission = getattr(provider, "prepare_admission", None)
            if not callable(prepare_admission):
                raise ProviderExecutionError(
                    "Release-gate provider does not support authoritative request token counting"
                )
            reservation = await prepare_admission(synthetic)
            try:
                bounded_admission = await api.preflight_provider_call(
                    run_id,
                    lease_token,
                    role=role,
                    step_key=step_key,
                    credit_envelope=credit_envelope,
                    stage="admit",
                    preparation_token=preparation_token,
                    expected_provider=str(synthetic_run["provider"]),
                    expected_model_name=str(synthetic_run["model_name"]),
                    input_tokens=int(reservation["input_tokens"]),
                    max_output_tokens=int(reservation["max_output_tokens"]),
                )
            except Exception as error:
                if role == "intent_router":
                    raise RouterConfigurationError(
                        "Intent-router provider admission failed after authoritative token counting"
                    ) from error
                raise
            if (
                bounded_admission.get("provider") != synthetic_run["provider"]
                or bounded_admission.get("model_name") != synthetic_run["model_name"]
            ):
                raise ProviderExecutionError(
                    "Provider selection changed between request counting and final admission"
                )

        async def provider_heartbeat(provider_checkpoint: dict[str, Any], progress: int, message: str) -> None:
            response_checkpoint.clear()
            response_checkpoint.update(provider_checkpoint)
            step_provenance[step_key] = {
                "provider": provider.name,
                "model_name": synthetic_run["model_name"],
                "reasoning_effort": synthetic_run.get("reasoning_effort"),
            }
            await api.checkpoint_step(run_id, step_key, lease_token, {
                "sequence": 0 if role == "intent_router" else 1,
                "role": role,
                "domain": domain,
                "status": "running",
                "attempt": min(10, attempt),
                **step_provenance[step_key],
                "checkpoint": provider_checkpoint,
                "result": {},
                "validation_report": {"errors": list(validation_errors)},
                "error": "",
            })

        try:
            try:
                result = await provider.execute(synthetic, provider_heartbeat)
            except Exception as error:
                reports = [
                    {**item, "step_key": step_key}
                    for item in getattr(error, "usage_reports", [])
                    if isinstance(item, dict)
                ]
                if reports:
                    await api.ingest_usage(run_id, lease_token, reports)
                recoverable = str(
                    getattr(error, "recoverable_validation_error", "") or ""
                ).strip()
                if recoverable:
                    raise RecoverableSpecialistGenerationError(
                        recoverable,
                        usage_reports=reports,
                    ) from error
                raise
            reports = [
                {**item, "step_key": step_key}
                for item in result.usage_reports
                if isinstance(item, dict)
            ]
            if reports:
                await api.ingest_usage(run_id, lease_token, reports)
            result = ProviderResult(
                result=result.result,
                proposal=result.proposal,
                usage_reports=reports,
                change_set=result.change_set,
            )
            # Persist the decoded provider result before acknowledgement can
            # delete a stored OpenAI response. If the worker dies between this
            # checkpoint and specialist validation, the next lease replays the
            # cached bounded result without another billable provider call.
            await api.checkpoint_step(run_id, step_key, lease_token, {
                "sequence": 0 if role == "intent_router" else 1,
                "role": role,
                "domain": domain,
                "status": "running",
                "attempt": min(10, attempt),
                **step_provenance.get(step_key, {
                    "provider": provider.name,
                    "model_name": synthetic_run["model_name"],
                    "reasoning_effort": synthetic_run.get("reasoning_effort"),
                }),
                "checkpoint": response_checkpoint,
                "result": {
                    "provider_call": {
                        "result": result.result,
                        "proposal": result.proposal,
                        "change_set": result.change_set,
                        "usage_reports": result.usage_reports,
                    },
                },
                "validation_report": {"errors": list(validation_errors)},
                "error": "",
            })
            await provider.acknowledge(result)
            return result
        finally:
            if dynamic:
                await provider.close()

    async def classify_turn_route(request_goal: str) -> tuple[TurnRouteDecision, dict[str, Any]]:
        nonlocal router_usage, router_provenance
        previous = checkpoint.get("previous_turn")
        previous_context = dict(previous) if isinstance(previous, dict) else {}
        deterministic: TurnRouteDecision | None = None
        if isinstance(raw_preclassified_route, dict):
            try:
                deterministic = TurnRouteDecision.from_dict(raw_preclassified_route)
            except ValueError:
                deterministic = None
        accepted_plan_domains = explicit_domains(request_goal) if ACCEPTED_PLAN_PREFIX in str(run.get("instructions") or "") else ()
        if accepted_plan_domains:
            deterministic = TurnRouteDecision(
                "mutate",
                "follow_up",
                accepted_plan_domains,
                "current_board",
                1.0,
                "EXPLICIT_DOMAIN_MUTATION",
            )
        if deterministic is None:
            deterministic = deterministic_turn_gate(
                request_goal,
                mode=str(checkpoint.get("conversation_mode") or chat_mode),
                previous=previous_context,
            )
        if deterministic is not None:
            return deterministic, {
                "mode": "deterministic",
                "model_called": False,
                "decision": deterministic.to_dict(),
            }

        raw_context = checkpoint.get("context")
        conversation_context = raw_context if isinstance(raw_context, dict) else {}
        active_snapshot = (lease.get("project_context") or {}).get("activeBoardSnapshot")
        snapshot_board = active_snapshot.get("board") if isinstance(active_snapshot, dict) else None
        routing_context = {
            "current_mode": str(checkpoint.get("conversation_mode") or chat_mode),
            "user_message": request_goal[:4000],
            "previous_turn": previous_context,
            "current_board": (
                {
                    "id": str(snapshot_board.get("id") or ""),
                    "name": str(snapshot_board.get("name") or "")[:200],
                    "revision": snapshot_board.get("revision"),
                }
                if isinstance(snapshot_board, dict)
                else None
            ),
            "selection": {
                "node_ids": [str(item) for item in (conversation_context.get("selected_node_ids") or [])[:30]],
                "edge_ids": [str(item) for item in (conversation_context.get("selected_edge_ids") or [])[:30]],
            },
            "previous_domain": str(previous_context.get("previous_domain") or ""),
            "previous_operation": str(previous_context.get("previous_operation") or ""),
            "previous_artifact": previous_context.get("applied_artifact"),
            "failure_codes": previous_context.get("failure_codes") or [],
            "validation_codes": previous_context.get("validation_codes") or [],
        }
        try:
            result = await run_provider_turn(
                role="intent_router",
                step_key="intent_router",
                domain="",
                instructions=(
                    "Classify this Costruct turn. Return summary as one minified JSON object only with exactly: "
                    "action (answer|mutate|plan|clarify|goal_control), relation "
                    "(new_request|follow_up|explain_failure|locate_result|repair|feedback), domains (zero or more "
                    "of org_chart,bpmn,timeline,docs,generic_canvas,dbml), target_source "
                    "(selection|current_board|previous_artifact|explicit), confidence (0..1), and reason_code "
                    "MODEL_CLASSIFICATION. Select docs only for an explicit document artifact. Do not return a "
                    "proposal and do not infer a mutation from a question.\n\nRouting context:\n"
                    + json.dumps(routing_context, ensure_ascii=False, separators=(",", ":"))[:12_000]
                ),
                context={},
                attempt=1,
                turn_mode="advisor",
                credit_envelope_override=ROUTER_CALL_CREDIT_ENVELOPE,
                output_token_target_override=ROUTER_OUTPUT_TOKENS,
                output_tier_override="router",
            )
            router_usage = list(result.usage_reports)
            router_provenance = step_provenance.get("intent_router", {})
            routed = _turn_routing_value(str(result.result.get("summary") or ""))
            metadata = {"mode": "model", "model_called": True}
        except RouterConfigurationError:
            routed = router_failure_fallback(
                "ROUTER_UNAVAILABLE",
                mode=str(checkpoint.get("conversation_mode") or chat_mode),
                message=request_goal,
                previous=previous_context,
            )
            metadata = {"mode": "router_unavailable", "model_called": True}
        except Exception:
            routed = router_failure_fallback(
                "MODEL_MALFORMED",
                mode=str(checkpoint.get("conversation_mode") or chat_mode),
                message=request_goal,
                previous=previous_context,
            )
            metadata = {"mode": "model_malformed", "model_called": True}

        target_source = routed.target_source
        target_resolvable = True
        project_level_organization = bool(
            item_folder_organization_request(request_goal)
            or re.search(r"\b(?:boards?\b.*\bfolders?|folders?\b.*\bboards?)\b", request_goal, re.I)
        )
        if routed.action == "mutate":
            if target_source == "selection":
                target_resolvable = bool(
                    conversation_context.get("selected_node_ids")
                    or conversation_context.get("selected_edge_ids")
                )
            elif target_source == "previous_artifact":
                target_resolvable = bool(
                    previous_context.get("anything_changed")
                    and previous_context.get("applied_artifact")
                )
            elif "docs" not in routed.domains and not project_level_organization:
                target_resolvable = bool(
                    board_target.get("kind") == "new_board"
                    or (
                        board_target.get("kind") in {"current_board", "existing_board"}
                        and board_target.get("board_id")
                    )
                )
        enforced = enforce_turn_route(
            routed,
            mode=str(checkpoint.get("conversation_mode") or chat_mode),
            deterministic_action=deterministic.action if deterministic else None,
            target_resolvable=target_resolvable,
            document_explicit=bool(
                checkpoint.get("explicit_document_artifact")
                or explicit_document_artifact_request(request_goal)
            ),
        )
        return enforced, {**metadata, "decision": enforced.to_dict()}

    async def generate(request: SpecialistRequest) -> SpecialistDraft:
        step_key = f"specialist_{request.decision.key}"
        contract = (
            _read_only_contract(request.decision.key, chat_mode)
            if read_only_mode
            else _compact_contract(request.decision.key)
        )
        repair = (
            "\n\nThe prior draft failed server validation. Correct every issue and return a full replacement:\n- "
            + "\n- ".join(request.validation_errors)
            if request.validation_errors
            else ""
        )
        operation_instruction = (
            "Return no proposal."
            if read_only_mode
            else f"Allowed operation names: {', '.join(DOMAIN_OPERATIONS[request.decision.key])}."
        )
        goal_turn_instruction = ""
        if goal_mode:
            pending_verification = request.decision.key in set(
                _domain_names(goal_progress_before.get("pending"))
            )
            goal_turn_instruction = (
                "\nThis is a Goal specialist turn. Return exactly one of: a validated proposal with "
                "goal_status=in_progress; objective_met with no proposal and non-empty evidence referencing an "
                "identifier in the supplied current context; or needs_input with no proposal and exactly three "
                "clarification options. Never return a no-op in_progress result."
            )
            if pending_verification:
                goal_turn_instruction += (
                    " This domain was mutated in the preceding Goal turn and is pending verification. Inspect the "
                    "current context first; verify it when satisfied, and propose another mutation only when the "
                    "current state still demonstrably fails the objective."
                )
        provider_role = "advisor" if chat_mode == "advisor" else request.decision.key
        item_folder_organization = (
            request.decision.key == "generic_canvas"
            and item_folder_organization_request(request.goal)
        )
        board_folder_organization = not item_folder_organization and request.decision.key == "generic_canvas" and bool(re.search(
            r"\b(?:boards?\b.*\bfolders?|folders?\b.*\bboards?)\b",
            request.goal,
            re.I,
        ))
        if item_folder_organization:
            target_instruction = (
                "\nThis is project-level Project Explorer item organization, not a canvas mutation. The active "
                "board is only the conversation anchor. Organize every supplied item exactly once, preserve built-in "
                "root-group folders, and use nested folders where the item names and types support them."
            )
        elif board_folder_organization:
            target_instruction = (
                "\nThis is project-level Board organization, not a canvas mutation. The active board is only the "
                "conversation anchor. Assign any exact board IDs supplied in context and do not restrict assignments "
                "to the active board."
            )
        elif board_target.get("kind") == "new_board" and read_only_mode:
            target_instruction = (
                f"\nBoard destination context: the user intends a new empty board named "
                f"{str(board_target.get('board_name') or 'New board')!r}. Analyse or plan for that destination "
                "without producing a mutation."
            )
        elif board_target.get("kind") == "new_board":
            target_instruction = (
                f"\nBoard destination: create the requested content for a new empty board named "
                f"{str(board_target.get('board_name') or 'New board')!r}. Draft a create operation, using the "
                "supplied active board ID only as a temporary schema-valid placeholder; the server will replace it "
                "with an atomic new-board reference after validation. Do not return a patch or delete operation."
            )
        elif board_target.get("board_id"):
            target_instruction = (
                f"\nResolved board destination: {board_target.get('board_name') or 'board'} "
                f"({board_target.get('board_id')}). Every board_id in the proposal must equal this ID."
            )
        else:
            target_instruction = ""
        provider_context = request.context.data
        if item_folder_organization:
            provider_context = {
                "project": request.context.data.get("project") or {},
                "items": request.context.data.get("model_objects") or [],
                "item_folders": request.context.data.get("item_folders") or [],
                "item_count": request.context.data.get("item_folder_assignment_count") or 0,
            }
        elif board_folder_organization:
            provider_context = {
                "project": request.context.data.get("project") or {},
                "boards": [{
                    "id": board.get("id"),
                    "name": board.get("name"),
                    "folder_id": board.get("folder_id"),
                    "revision": board.get("revision"),
                } for board in request.context.data.get("boards") or [] if isinstance(board, dict)],
                "board_folders": request.context.data.get("board_folders") or [],
            }
        result = await run_provider_turn(
            role=provider_role,
            step_key=step_key,
            domain=request.decision.key,
            instructions=(
                f"{contract}\n\nUser objective: {request.goal}\n"
                f"{operation_instruction}{goal_turn_instruction}{target_instruction}{repair}"
            ),
            context=provider_context,
            attempt=request.attempt,
            validation_errors=request.validation_errors,
            turn_mode=chat_mode if read_only_mode or goal_mode else "agent",
            credit_envelope_override=8 if board_folder_organization or item_folder_organization else None,
            output_token_target_override=4_000 if board_folder_organization or item_folder_organization else None,
            output_tier_override="graph" if board_folder_organization or item_folder_organization else None,
        )
        proposal = result.proposal
        if read_only_mode:
            if proposal is not None or result.change_set is not None:
                raise ProviderExecutionError(f"The read-only {request.decision.key} specialist returned a mutation")
            operations = (OperationDraft(
                operation="read_only_advice" if chat_mode == "advisor" else "read_only_plan",
                payload={"result": dict(result.result)},
            ),)
        else:
            if not proposal:
                operations = ()
            else:
                operation_name = str(proposal.get("operation") or "")
                operation_payload = dict(proposal.get("payload") or {})
                if request.decision.key == "generic_canvas":
                    operation_name, operation_payload = _normalize_generic_canvas_operation(
                        operation_name,
                        operation_payload,
                        request.context,
                    )
                elif request.decision.key == "dbml":
                    operation_payload = _normalize_dbml_operation(
                        operation_name,
                        operation_payload,
                    )
                elif request.decision.key == "timeline":
                    operation_payload = _normalize_timeline_operation(
                        operation_name,
                        operation_payload,
                    )
                operations = (OperationDraft(
                    operation=operation_name,
                    payload=operation_payload,
                ),)
        provenance = step_provenance.get(step_key, {})
        diagnostics: dict[str, Any] = {"provider": provenance}
        if goal_mode:
            diagnostics["goal_result"] = dict(result.result)
        return SpecialistDraft(
            intent=request.decision.key,
            summary=str(result.result.get("summary") or (proposal or {}).get("summary") or "")[:1200],
            operations=operations,
            review_section={
                "key": request.decision.key,
                "title": request.decision.key.replace("_", " ").title(),
                "summary": str((proposal or {}).get("summary") or result.result.get("summary") or "")[:1200],
                "operation_count": len(operations),
            },
            diagnostics=diagnostics,
            usage_reports=tuple(result.usage_reports),
        )

    async def persist_state(state: dict[str, Any]) -> None:
        nonlocal latest_state
        latest_state = state
        await api.heartbeat(
            run_id,
            lease_token,
            progress=85 if state.get("phase") == "composed" else 45,
            checkpoint={"phase": "orchestration", "orchestration": state},
            message=f"Orchestration {state.get('phase', 'running')}",
            lease_seconds=lease_seconds,
            provider=str(run.get("provider") or "multi"),
            model_name=str(run.get("model_name") or "provider-catalog"),
        )
        if state.get("intents"):
            await api.checkpoint_step(run_id, "intent_router", lease_token, {
                "sequence": 0,
                "role": "intent_router",
                "domain": "",
                "status": "completed",
                "attempt": 1 if state.get("router_metadata", {}).get("model_called") else 0,
                **router_provenance,
                "checkpoint": {},
                "result": {
                    "intents": state.get("intents", []),
                    "metadata": state.get("router_metadata", {}),
                },
                "validation_report": {},
                "error": "",
            })
        specialists = state.get("specialists") if isinstance(state.get("specialists"), dict) else {}
        for sequence, intent in enumerate(state.get("intents") or [], start=1):
            domain = str(intent.get("key") or "") if isinstance(intent, dict) else ""
            item = specialists.get(domain) if isinstance(specialists, dict) else None
            if not domain or not isinstance(item, dict):
                continue
            raw_status = str(item.get("status") or "pending")
            status = "failed" if raw_status == "invalid" else raw_status
            if status not in {"pending", "running", "completed", "failed", "cancelled"}:
                status = "pending"
            step_key = f"specialist_{domain}"
            persisted_role = "advisor" if chat_mode == "advisor" else domain
            await api.checkpoint_step(run_id, step_key, lease_token, {
                "sequence": sequence,
                "role": persisted_role,
                "domain": domain,
                "status": status,
                "attempt": min(10, int(item.get("attempt") or 0)),
                **step_provenance.get(step_key, {}),
                "checkpoint": {"repair_count": int(item.get("repair_count") or 0)},
                "result": item.get("draft") if status == "completed" and isinstance(item.get("draft"), dict) else {},
                "validation_report": {"errors": item.get("validation_errors") or []},
                "error": str(item.get("error_type") or "")[:2000],
            })
        if state.get("phase") == "composed":
            await api.checkpoint_step(run_id, "compose", lease_token, {
                "sequence": 100,
                "role": "compose",
                "domain": "",
                "status": "completed",
                "attempt": 0,
                "provider": "",
                "model_name": "",
                "reasoning_effort": None,
                "checkpoint": {},
                "result": state.get("composed") if isinstance(state.get("composed"), dict) else {},
                "validation_report": {},
                "error": "",
            })

    turn_decision, turn_routing_metadata = await classify_turn_route(goal)
    read_only_mode = turn_decision.action != "mutate" or chat_mode in {"advisor", "plan"}

    if (
        turn_decision.action == "mutate"
        and item_folder_organization_request(goal)
        and bool((lease.get("project_context") or {}).get("itemFolderLimitExceeded"))
    ):
        item_count = int((lease.get("project_context") or {}).get("itemFolderAssignmentCount") or 0)
        return ProviderResult(
            result={
                "summary": (
                    f"I found {item_count} visible Explorer items, but one Agent folder operation is limited to "
                    "500 items. No project change was made; narrow the request to a smaller set."
                ),
                "orchestration": {"routing": turn_routing_metadata},
            },
            proposal=None,
            usage_reports=_dedupe_usage(router_usage),
            change_set=None,
        )

    if turn_decision.action in {"clarify", "goal_control"}:
        reason_messages = {
            "MODEL_LOW_CONFIDENCE": "I could not classify this safely enough to make a project change.",
            "MODEL_MALFORMED": "The routing response was malformed, so I did not make a project change.",
            "ROUTER_UNAVAILABLE": "The intent router is unavailable, so I did not make a project change.",
            "MUTATION_TARGET_UNRESOLVED": "I could not resolve an authoritative mutation target.",
            "MUTATION_DOMAIN_UNRESOLVED": "I could not resolve a supported mutation domain.",
            "DOCS_NOT_EXPLICIT": "I will not create a document unless you explicitly request a document artifact.",
        }
        summary = reason_messages.get(
            turn_decision.reason_code,
            "I need a little more information before I can route this safely.",
        )
        technical_router_failure = turn_decision.reason_code in {"MODEL_MALFORMED", "ROUTER_UNAVAILABLE"}
        if technical_router_failure:
            return ProviderResult(
                result={
                    "summary": summary,
                    "orchestration": {"routing": turn_routing_metadata},
                },
                proposal=None,
                usage_reports=_dedupe_usage(router_usage),
                change_set=None,
            )
        clarification = (
            {
                "question": "What exact project item or area should I change, and what should happen?",
                "options": [],
                "recommended_option": None,
                "recommendation_reason": (
                    "Agent mode needs a concrete change and target before it can safely modify the project."
                ),
            }
            if chat_mode == "agent"
            else {
                "question": "What project area should I use for this request?",
                "options": [],
                "recommended_option": None,
                "recommendation_reason": "A concrete project area is needed to continue safely.",
            }
        )
        return ProviderResult(
            result={
                "summary": summary,
                "clarification": clarification,
                "orchestration": {"routing": turn_routing_metadata},
            },
            proposal=None,
            usage_reports=_dedupe_usage(router_usage),
            change_set=None,
        )

    if turn_decision.action in {"answer", "plan"}:
        previous = checkpoint.get("previous_turn")
        previous_context = dict(previous) if isinstance(previous, dict) else {}
        response_mode = "plan" if turn_decision.action == "plan" else "advisor"
        response_domain = turn_decision.domains[0] if len(turn_decision.domains) == 1 else ""
        response_role = (
            response_domain
            if turn_decision.action == "plan" and response_domain
            else "advisor"
        )
        response_context = ContextBroker(
            lease.get("project_context") or {},
            active_board_id=str(checkpoint.get("active_board_id") or "") or None,
        ).build(response_domain or "generic_canvas").data
        response = await run_provider_turn(
            role=response_role,
            step_key=f"specialist_{response_domain}" if response_domain else "read_only_responder",
            domain=response_domain,
            instructions=(
                "Answer the current user turn read-only. Do not return a proposal, mutation, substitute document, "
                "or canvas operation. Use exact preceding diagnostics for failure explanations and exact board/artifact "
                "identifiers for location answers. If the request asks for an unsupported mutation, explain the "
                "capability boundary honestly.\n\n"
                f"Turn route: {json.dumps(turn_decision.to_dict(), separators=(',', ':'))}\n"
                f"Previous turn: {json.dumps(previous_context, ensure_ascii=False, separators=(',', ':'))[:12_000]}\n"
                f"User message: {goal[:4000]}"
            ),
            context=response_context,
            attempt=1,
            turn_mode=response_mode,
        )
        if response.proposal is not None or response.change_set is not None:
            raise ProviderExecutionError("The read-only responder returned a mutation", retryable=False)
        response_result = dict(response.result)
        if turn_decision.action == "answer" and response_domain and response_result.get("summary"):
            response_result["summary"] = (
                f"{response_domain.replace('_', ' ').title()}: "
                f"{str(response_result['summary']).strip()}"
            )[:1200]
        response_result["orchestration"] = {"routing": turn_routing_metadata}
        return ProviderResult(
            result=response_result,
            proposal=None,
            usage_reports=_dedupe_usage(router_usage + list(response.usage_reports)),
            change_set=None,
        )

    routed_decisions = [
        IntentDecision(
            domain,
            turn_decision.confidence,
            f"Turn route: {turn_decision.reason_code}",
        )
        for domain in turn_decision.domains
    ]

    class RuntimeIntentRouter:
        async def route(self, routed_goal: str) -> tuple[list[IntentDecision], dict[str, Any]]:
            decisions = list(routed_decisions)
            metadata = {
                **turn_routing_metadata,
                "detected_domains": [item.key for item in decisions],
                "selected_domains": [item.key for item in decisions[:4]],
                "omitted_domains": [item.key for item in decisions[4:]],
                "selected_intents": [item.to_dict() for item in decisions[:4]],
                "omitted_intents": [item.to_dict() for item in decisions[4:]],
                "truncated": len(decisions) > 4,
            }
            detected: list[IntentDecision] = []
            for raw in metadata.get("detected_intents") or []:
                if not isinstance(raw, dict):
                    continue
                try:
                    decision = IntentDecision.from_dict(raw)
                except ValueError:
                    continue
                if decision.key not in {item.key for item in detected}:
                    detected.append(decision)
            for decision in decisions:
                if decision.key not in {item.key for item in detected}:
                    detected.append(decision)

            if goal_mode:
                verified = set(
                    goal_progress_before.get("verified", {})
                    if isinstance(goal_progress_before.get("verified"), dict)
                    else {}
                )
                prior_order = _domain_names(goal_progress_before.get("order"))
                order = list(prior_order)
                for decision in detected:
                    if decision.key not in order:
                        order.append(decision.key)
                by_domain = {decision.key: decision for decision in detected}
                for domain in order:
                    by_domain.setdefault(domain, IntentDecision.from_dict({
                        "key": domain,
                        "confidence": 1.0,
                        "reason": "Resumed from durable Goal domain progress.",
                    }))
                pending = [
                    domain
                    for domain in _domain_names(goal_progress_before.get("pending"))
                    if domain in by_domain and domain not in verified
                ]
                remaining_hint = [
                    domain
                    for domain in _domain_names(goal_progress_before.get("remaining"))
                    if domain in by_domain and domain not in verified and domain not in pending
                ]
                unresolved_order = [
                    *pending,
                    *remaining_hint,
                    *(
                        domain
                        for domain in order
                        if domain not in verified
                        and domain not in pending
                        and domain not in remaining_hint
                    ),
                ]
                selected = [by_domain[domain] for domain in unresolved_order[:4]]
                omitted = [by_domain[domain] for domain in unresolved_order[4:]]
                if not canonical_bpmn_enabled and any(item.key == "bpmn" for item in selected):
                    raise ProviderExecutionError(
                        f"Canonical BPMN execution is disabled by {CANONICAL_BPMN_ENV}; "
                        "the BPMN domain will not be remapped to a generic canvas operation"
                    )
                metadata.update({
                    "detected_domains": order,
                    "selected_domains": [item.key for item in selected],
                    "omitted_domains": [item.key for item in omitted],
                    "selected_intents": [item.to_dict() for item in selected],
                    "omitted_intents": [item.to_dict() for item in omitted],
                    "truncated": bool(omitted),
                    "goal_domain_order": order,
                    "goal_progress_before": goal_progress_before,
                    "goal_pending_verification": pending,
                })
                return selected, metadata

            if not canonical_bpmn_enabled and any(item.key == "bpmn" for item in decisions):
                raise ProviderExecutionError(
                    f"Canonical BPMN execution is disabled by {CANONICAL_BPMN_ENV}; "
                    "the BPMN domain will not be remapped to a generic canvas operation"
                )
            if chat_mode == "agent" and metadata.get("omitted_domains"):
                # Keep the full route in metadata but schedule no specialist:
                # ordinary Agent needs an explicit scope decision before any
                # specialist call when the four-domain bound would omit work.
                metadata["clarification_required"] = True
                return [], metadata
            return decisions, metadata

    def validate_targeted_draft(
        decision: IntentDecision,
        draft: SpecialistDraft,
        context: ContextPack,
    ) -> Sequence[str]:
        errors = tuple(_validate_read_only_draft(decision, draft, context)) if read_only_mode else tuple(
            _validate_domain_draft(decision, draft, context)
        )
        if errors or read_only_mode or not draft.operations:
            return errors
        operation = draft.operations[0]
        if operation.operation in {"create_board_guide", "revise_board_guide"} and (
            chat_mode != "agent" or ACCEPTED_PLAN_PREFIX not in str(run.get("instructions") or "")
        ):
            return (
                "Board guide changes require Agent mode after the user accepts the structured Plan.",
            )
        payload_board_id = str(operation.payload.get("board_id") or "").strip()
        target_kind = str(board_target.get("kind") or "")
        target_board_id = str(board_target.get("board_id") or "").strip()
        if target_kind in {"current_board", "existing_board"} and target_board_id:
            if payload_board_id and payload_board_id != target_board_id:
                return (
                    f"The proposal targets board {payload_board_id}; replace it with the resolved destination "
                    f"{target_board_id}.",
                )
        if target_kind == "new_board" and payload_board_id and operation.operation not in BOARD_SCOPED_CREATE_OPERATIONS:
            return (f"{operation.operation} cannot be used for a new-board destination; return a create operation.",)
        return ()

    orchestrator = SpecialistOrchestrator(
        router=RuntimeIntentRouter(),
        generate=generate,
        validate=validate_targeted_draft,
        composer=DraftComposer(),
        checkpoint_callback=persist_state,
    )
    try:
        orchestration = await orchestrator.run(
            goal=goal,
            project_context=lease.get("project_context") or {},
            active_board_id=str(checkpoint.get("active_board_id") or "") or None,
            checkpoint=initial_state,
        )
    except Exception as error:
        reports = _dedupe_usage(router_usage + [
            report
            for item in (latest_state.get("specialists") or {}).values()
            if isinstance(item, dict)
            for report in (item.get("usage_reports") or [])
            if isinstance(report, dict)
        ])
        raise ProviderExecutionError(str(error), usage_reports=reports) from error

    all_usage = _dedupe_usage(router_usage + list(orchestration.metadata.get("usage_reports") or []))
    raw_routing = orchestration.checkpoint.get("router_metadata")
    routing_metadata = dict(raw_routing) if isinstance(raw_routing, dict) else {}
    orchestration_metadata = {
        **orchestration.metadata,
        "routing": routing_metadata,
    }
    composed = orchestration.composed

    if chat_mode == "agent" and routing_metadata.get("clarification_required"):
        detected = _domain_names(routing_metadata.get("detected_domains"))
        selected = _domain_names(routing_metadata.get("selected_domains"))
        omitted = _domain_names(routing_metadata.get("omitted_domains"))
        labels = {domain: domain.replace("_", " ").title() for domain in DOMAIN_OPERATIONS}
        return ProviderResult(
            result={
                "summary": (
                    f"This request spans {len(detected)} specialist domains, which exceeds Agent's "
                    "four-domain safety bound. Choose how to narrow or sequence it."
                ),
                "clarification": {
                    "question": (
                        "How should I handle the full multi-domain request without silently omitting "
                        f"{', '.join(labels[item] for item in omitted)}?"
                    ),
                    "options": [
                        {
                            "label": "Use Goal",
                            "description": "Sequence every detected domain autonomously across bounded verified turns.",
                        },
                        {
                            "label": "Split request",
                            "description": "Let me divide the work into smaller Agent requests you can run separately.",
                        },
                        {
                            "label": "First four only",
                            "description": (
                                "Proceed only with "
                                + ", ".join(labels[item] for item in selected)
                                + "."
                            ),
                        },
                    ],
                    "recommended_option": 0,
                    "recommendation_reason": (
                        "Goal is the safest option because it preserves all detected domains and verifies each "
                        "bounded mutation before completion."
                    ),
                },
                "orchestration": orchestration_metadata,
            },
            proposal=None,
            usage_reports=all_usage,
            change_set=None,
        )

    def build_change_set() -> dict[str, Any] | None:
        if composed is None:
            return None
        domain_for_operation = {
            operation: domain
            for domain, operation_names in DOMAIN_OPERATIONS.items()
            for operation in operation_names
        }
        summary_for_domain = {draft.intent: draft.summary for draft in orchestration.drafts}
        operations = [{
            "domain": domain_for_operation[item.operation],
            "operation": item.operation,
            "payload": item.payload,
            "summary": summary_for_domain.get(domain_for_operation[item.operation], "")[:300],
        } for item in composed.operations]
        operations = _apply_resolved_board_target(operations, board_target=board_target)
        snapshot = (lease.get("project_context") or {}).get("activeBoardSnapshot")
        snapshot_board = snapshot.get("board") if isinstance(snapshot, dict) else None
        authoritative_revisions: dict[str, int] = {}
        if isinstance(snapshot_board, dict):
            snapshot_board_id = str(snapshot_board.get("id") or "").strip()
            snapshot_revision = snapshot_board.get("revision")
            if (
                snapshot_board_id
                and isinstance(snapshot_revision, int)
                and not isinstance(snapshot_revision, bool)
                and snapshot_revision >= 0
            ):
                authoritative_revisions[snapshot_board_id] = snapshot_revision
        operations = _rebase_board_revisions(
            operations,
            active_board_id=str(checkpoint.get("active_board_id") or "") or None,
            authoritative_revision_by_board=authoritative_revisions,
        )
        return {
            "summary": composed.summary[:300],
            "operations": operations,
            "idempotency_key": f"orchestration-{run_id}-{int(run.get('attempt') or 0)}",
            "validation_reports": [
                {"domain": draft.intent, "valid": True, "diagnostics": draft.diagnostics}
                for draft in orchestration.drafts
            ],
            "review_sections": list(composed.review_sections),
            "diagnostics": composed.diagnostics,
        }

    if goal_mode:
        progress_before = _normalized_goal_progress(
            routing_metadata.get("goal_progress_before") or goal_progress_before,
            goal_id=str(checkpoint.get("goal_id") or ""),
        )
        order = _domain_names(routing_metadata.get("goal_domain_order"))
        for domain in [
            *_domain_names(progress_before.get("order")),
            *_domain_names(routing_metadata.get("detected_domains")),
        ]:
            if domain not in order:
                order.append(domain)
        verified = dict(progress_before.get("verified") or {})
        newly_verified: list[str] = []
        mutation_domains: list[str] = []
        needs_input: list[tuple[str, dict[str, Any]]] = []
        failed_domains: list[str] = []
        for draft in orchestration.drafts:
            raw_goal_result = draft.diagnostics.get("goal_result")
            goal_result = raw_goal_result if isinstance(raw_goal_result, dict) else {}
            status = str(goal_result.get("goal_status") or "")
            if draft.operations:
                mutation_domains.append(draft.intent)
                verified.pop(draft.intent, None)
                continue
            if status == "objective_met":
                evidence = goal_result.get("evidence")
                first = evidence[0] if isinstance(evidence, list) and evidence else {}
                reference = str(
                    first.get("project_state_ref") if isinstance(first, dict) else ""
                ).strip()
                if reference:
                    verified[draft.intent] = reference
                    newly_verified.append(draft.intent)
            elif status == "needs_input":
                clarification = goal_result.get("clarification")
                if isinstance(clarification, dict):
                    needs_input.append((draft.intent, dict(clarification)))
            elif status == "failed":
                failed_domains.append(draft.intent)

        change_set = build_change_set()
        if change_set is None:
            mutation_domains = []
        pending = [domain for domain in order if domain in mutation_domains]
        remaining = [
            domain
            for domain in order
            if domain not in verified and domain not in pending
        ]
        progress = {
            "goal_id": str(checkpoint.get("goal_id") or ""),
            "order": order,
            "verified": verified,
            "pending": pending,
            "remaining": remaining,
        }
        goal_evidence = [
            {
                "claim": f"{domain.replace('_', ' ').title()} is verified in the current project state.",
                "project_state_ref": verified[domain],
            }
            for domain in order
            if domain in verified
        ]
        invalid = orchestration.metadata.get("invalid_specialists") or {}

        if change_set is not None:
            unresolved_note = (
                " Remaining domains still require work: "
                + ", ".join(domain.replace("_", " ") for domain in remaining)
                + "."
                if remaining
                else ""
            )
            summary = _goal_progress_summary(
                (composed.summary if composed else "Applied the next bounded Goal mutation.")
                + unresolved_note,
                progress,
            )
            return ProviderResult(
                result={
                    "summary": summary,
                    "goal_status": "in_progress",
                    "evidence": goal_evidence,
                    "next_action": (
                        "Verify the applied semantic changes against current project state, then continue every "
                        "remaining domain."
                    ),
                    "meaningful_progress": True,
                    "goal_progress": progress,
                    "orchestration": orchestration_metadata,
                },
                proposal=None,
                usage_reports=all_usage,
                change_set=change_set,
            )

        if invalid or needs_input:
            invalid_domains = _domain_names(list(invalid))
            blocked_domains = list(dict.fromkeys([
                *invalid_domains,
                *(domain for domain, _clarification in needs_input),
                *remaining,
            ]))
            if needs_input:
                clarification = needs_input[0][1]
            else:
                clarification = {
                    "question": "How should I resolve the specialist validation blockers before continuing this Goal?",
                    "options": [
                        {
                            "label": "Refine requirements",
                            "description": "Provide corrected semantic details for the blocked domains.",
                        },
                        {
                            "label": "Use safe defaults",
                            "description": "Retry the blocked domains using conservative server-supported defaults.",
                        },
                        {
                            "label": "Stop Goal",
                            "description": "Keep verified project state and stop without omitting work silently.",
                        },
                    ],
                    "recommended_option": 0,
                    "recommendation_reason": "Corrected requirements are safest after semantic validation fails.",
                }
            summary = _goal_progress_summary(
                "Goal input is required for: "
                + ", ".join(domain.replace("_", " ") for domain in blocked_domains),
                progress,
            )
            return ProviderResult(
                result={
                    "summary": summary,
                    "goal_status": "needs_input",
                    "evidence": goal_evidence,
                    "next_action": "Resolve every listed domain blocker before Goal execution resumes.",
                    "meaningful_progress": bool(newly_verified),
                    "clarification": clarification,
                    "goal_progress": progress,
                    "orchestration": orchestration_metadata,
                },
                proposal=None,
                usage_reports=all_usage,
                change_set=None,
            )

        if failed_domains:
            summary = _goal_progress_summary(
                "Goal specialist failure in: "
                + ", ".join(domain.replace("_", " ") for domain in failed_domains),
                progress,
            )
            return ProviderResult(
                result={
                    "summary": summary,
                    "goal_status": "failed",
                    "evidence": goal_evidence,
                    "next_action": "Review the failed specialist domains before retrying.",
                    "meaningful_progress": bool(newly_verified),
                    "goal_progress": progress,
                    "orchestration": orchestration_metadata,
                },
                proposal=None,
                usage_reports=all_usage,
                change_set=None,
            )

        if order and all(domain in verified for domain in order):
            summary = _goal_progress_summary(
                "Every routed Goal domain is verified against the current project state.",
                progress,
            )
            return ProviderResult(
                result={
                    "summary": summary,
                    "goal_status": "objective_met",
                    "evidence": goal_evidence,
                    "next_action": "Submit the verified Goal result for review.",
                    "meaningful_progress": bool(newly_verified),
                    "goal_progress": progress,
                    "orchestration": orchestration_metadata,
                },
                proposal=None,
                usage_reports=all_usage,
                change_set=None,
            )

        summary = _goal_progress_summary(
            "Verified this bounded Goal batch; continuing with remaining domains: "
            + ", ".join(domain.replace("_", " ") for domain in remaining),
            progress,
        )
        return ProviderResult(
            result={
                "summary": summary,
                "goal_status": "in_progress",
                "evidence": goal_evidence,
                "next_action": "Run the next bounded batch without revisiting verified domains.",
                "meaningful_progress": bool(newly_verified),
                "goal_progress": progress,
                "orchestration": orchestration_metadata,
            },
            proposal=None,
            usage_reports=all_usage,
            change_set=None,
        )

    if composed is None:
        invalid = orchestration.metadata.get("invalid_specialists") or {}
        summary = (
            "The requested change could not pass the domain validator. I need a correction before applying anything."
            if invalid
            else "No safe project mutation was produced."
        )
        # Agent mode promises an applied, validated mutation. A terminally
        # invalid specialist draft is therefore a failed run, not a completed
        # no-op. Raising preserves the real validation diagnostics and lets the
        # worker publish a truthful failed terminal status (and Retry action).
        details = "; ".join(
            f"{domain}: {', '.join(str(item) for item in errors)}"
            for domain, errors in sorted(invalid.items())
            if isinstance(errors, list)
        )
        raise ProviderExecutionError(
            f"{summary}{f' {details}' if details else ''}",
            usage_reports=all_usage,
            retryable=False,
        )

    if read_only_mode:
        result = _compose_read_only_result(
            mode=chat_mode,
            goal=goal,
            drafts=orchestration.drafts,
            orchestration_metadata=orchestration_metadata,
        )
        return ProviderResult(
            result=result,
            proposal=None,
            usage_reports=all_usage,
            change_set=None,
        )

    change_set = build_change_set()
    return ProviderResult(
        result={
            "summary": composed.summary[:1200],
            "orchestration": orchestration_metadata,
        },
        proposal=None,
        usage_reports=all_usage,
        change_set=change_set,
    )
