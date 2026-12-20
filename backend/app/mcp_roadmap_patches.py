from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from .mcp_content import write_mcp_mutation
from .mcp_roadmaps import (
    MAX_DOCUMENT_CHARS,
    MAX_ROADMAP_PAYLOAD_BYTES,
    apply_managed_roadmap_in_session,
    read_managed_roadmap,
    validate_roadmap_payload,
)

MAX_PATCH_OPERATIONS = 1_000


class RoadmapPatchOperationInput(BaseModel):
    """MCP-visible discriminators and preconditions for one roadmap edit."""

    model_config = ConfigDict(extra="forbid")

    entity: Literal[
        "document", "timeline", "diagram_node", "diagram_edge", "lane", "task",
        "deliverable", "dependency",
    ]
    action: Literal["create", "update", "delete", "reorder"]
    external_key: str | None = None
    task_key: str | None = None
    if_match: str | None = None
    collection_if_match: str | None = None
    changes: dict[str, Any] | None = None
    value: dict[str, Any] | None = None
    order: list[str] | None = None

_COLLECTIONS = {
    "diagram_node": ("diagram_nodes",),
    "diagram_edge": ("diagram_edges",),
    "lane": ("timeline", "lanes"),
    "task": ("timeline", "tasks"),
    "dependency": ("timeline", "dependencies"),
}
_ORDERED_COLLECTIONS = frozenset(_COLLECTIONS)


class RoadmapPatchConflict(ValueError):
    def __init__(self, conflicts: list[dict[str, Any]]) -> None:
        self.conflicts = conflicts
        labels = ", ".join(
            f"{item['target']}:{item.get('externalKey') or 'collection'}"
            for item in conflicts
        )
        super().__init__(f"Managed roadmap ETag conflict: {labels}")


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _etag(target: str, value: Any) -> str:
    digest = hashlib.sha256(f"{target}\n{_canonical_json(value)}".encode()).hexdigest()
    return f'"sha256:{digest}"'


def _collection(spec: dict[str, Any], entity: str) -> list[dict[str, Any]]:
    path = _COLLECTIONS[entity]
    value: Any = spec
    for part in path:
        value = value[part]
    return value


def _entity_map(spec: dict[str, Any], entity: str) -> dict[str, dict[str, Any]]:
    return {str(item["external_key"]): item for item in _collection(spec, entity)}


def roadmap_etags(spec: dict[str, Any]) -> dict[str, Any]:
    """Return opaque versions for independently editable managed-roadmap state."""

    timeline = spec["timeline"]
    timeline_value = {
        key: value
        for key, value in timeline.items()
        if key not in {"lanes", "tasks", "dependencies"}
    }
    result: dict[str, Any] = {
        "document": _etag("document", {
            "title": spec["title"],
            "document_markdown": spec["document_markdown"],
        }),
        "timeline": _etag("timeline", timeline_value),
        "collections": {},
        "entities": {},
        "deliverableCollections": {},
    }
    for entity in _COLLECTIONS:
        items = _collection(spec, entity)
        result["collections"][entity] = _etag(
            f"collection:{entity}", [item["external_key"] for item in items],
        )
        result["entities"][entity] = {}
        for item in items:
            value = dict(item)
            if entity == "task":
                value.pop("deliverables", None)
            result["entities"][entity][item["external_key"]] = _etag(
                f"{entity}:{item['external_key']}", value,
            )
    for task in timeline["tasks"]:
        task_key = task["external_key"]
        deliverables = list(task.get("deliverables") or [])
        result["deliverableCollections"][task_key] = _etag(
            f"collection:deliverable:{task_key}",
            [item["external_key"] for item in deliverables],
        )
        result["entities"].setdefault("deliverable", {})[task_key] = {
            item["external_key"]: _etag(
                f"deliverable:{task_key}:{item['external_key']}", item,
            )
            for item in deliverables
        }
    return result


def _affected_etags(
    versions: dict[str, Any], operations: list[dict[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "document": None,
        "timeline": None,
        "collections": {},
        "entities": {},
        "deliverableCollections": {},
    }
    for operation in operations:
        entity = operation["entity"]
        action = operation["action"]
        key = operation["external_key"]
        if entity in {"document", "timeline"}:
            result[entity] = versions[entity]
            continue
        if entity == "deliverable":
            task_key = operation["task_key"]
            result["deliverableCollections"][task_key] = versions[
                "deliverableCollections"
            ].get(task_key)
            if action != "reorder":
                result["entities"].setdefault("deliverable", {}).setdefault(task_key, {})[
                    key
                ] = versions["entities"]["deliverable"].get(task_key, {}).get(key)
            continue
        if action != "reorder":
            result["entities"].setdefault(entity, {})[key] = versions["entities"][entity].get(key)
        if action in {"create", "delete", "reorder"}:
            result["collections"][entity] = versions["collections"][entity]
    return {
        key: value for key, value in result.items()
        if value not in (None, {}, [])
    }


def validate_roadmap_patch_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("roadmap patch payload must be an object")
    roadmap_key = str(payload.get("roadmap_key") or "").strip()
    # The full roadmap validator remains the authority for the exact key grammar.
    if not roadmap_key or len(roadmap_key) > 80:
        raise ValueError("roadmap_key is required and must be at most 80 characters")
    operations = payload.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations must contain at least one operation")
    if len(operations) > MAX_PATCH_OPERATIONS:
        raise ValueError(f"operations must contain at most {MAX_PATCH_OPERATIONS} items")
    canonical: list[dict[str, Any]] = []
    for index, raw in enumerate(operations):
        if not isinstance(raw, dict):
            raise ValueError(f"operations[{index}] must be an object")
        entity = str(raw.get("entity") or "").strip()
        action = str(raw.get("action") or "").strip()
        if entity not in {*_COLLECTIONS, "deliverable", "document", "timeline"}:
            raise ValueError(f"operations[{index}].entity is not supported")
        allowed_actions = {"update"} if entity in {"document", "timeline"} else {
            "create", "update", "delete", "reorder",
        }
        if action not in allowed_actions:
            raise ValueError(f"operations[{index}].action is not supported for {entity}")
        if action == "reorder" and entity not in {*_ORDERED_COLLECTIONS, "deliverable"}:
            raise ValueError(f"operations[{index}] cannot reorder {entity}")
        item = {
            "entity": entity,
            "action": action,
            "external_key": str(raw.get("external_key") or "").strip() or None,
            "task_key": str(raw.get("task_key") or "").strip() or None,
            "if_match": str(raw.get("if_match") or "").strip() or None,
            "collection_if_match": str(raw.get("collection_if_match") or "").strip() or None,
            "changes": deepcopy(raw.get("changes")) if "changes" in raw else None,
            "value": deepcopy(raw.get("value")) if "value" in raw else None,
            "order": deepcopy(raw.get("order")) if "order" in raw else None,
        }
        if entity == "deliverable" and not item["task_key"]:
            raise ValueError(f"operations[{index}].task_key is required for deliverables")
        if action not in {"reorder"} and entity not in {"document", "timeline"} and not item["external_key"]:
            raise ValueError(f"operations[{index}].external_key is required")
        if action == "create" and not isinstance(item["value"], dict):
            raise ValueError(f"operations[{index}].value is required for create")
        if action == "update" and not isinstance(item["changes"], dict):
            raise ValueError(f"operations[{index}].changes is required for update")
        if action == "reorder" and not isinstance(item["order"], list):
            raise ValueError(f"operations[{index}].order is required for reorder")
        canonical.append(item)
    result = {"roadmap_key": roadmap_key, "operations": canonical}
    if len(_canonical_json(result).encode()) > MAX_ROADMAP_PAYLOAD_BYTES:
        raise ValueError(
            f"roadmap patch payload must serialize to at most {MAX_ROADMAP_PAYLOAD_BYTES} bytes"
        )
    return result


def _conflict(
    conflicts: list[dict[str, Any]],
    *,
    target: str,
    external_key: str | None,
    expected: str | None,
    current: str | None,
) -> None:
    if expected != current:
        conflicts.append({
            "target": target,
            "externalKey": external_key,
            "expectedEtag": expected,
            "currentEtag": current,
        })


def _check_preconditions(
    spec: dict[str, Any],
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    versions = roadmap_etags(spec)
    conflicts: list[dict[str, Any]] = []
    task_map = _entity_map(spec, "task")
    created_task_keys = {
        str(item["external_key"])
        for item in operations
        if item["entity"] == "task" and item["action"] == "create"
    }
    for operation in operations:
        entity = operation["entity"]
        action = operation["action"]
        external_key = operation["external_key"]
        if entity in {"document", "timeline"}:
            _conflict(
                conflicts,
                target=entity,
                external_key=None,
                expected=operation["if_match"],
                current=versions[entity],
            )
            continue
        if entity == "deliverable":
            task_key = operation["task_key"]
            if task_key not in task_map and task_key not in created_task_keys:
                conflicts.append({
                    "target": "task",
                    "externalKey": task_key,
                    "expectedEtag": None,
                    "currentEtag": None,
                })
                continue
            current_collection = versions["deliverableCollections"].get(task_key)
            current_entity = versions["entities"]["deliverable"].get(task_key, {}).get(external_key)
            if action in {"create", "delete", "reorder"}:
                _conflict(
                    conflicts,
                    target="deliverable_collection",
                    external_key=task_key,
                    expected=operation["collection_if_match"],
                    current=current_collection,
                )
            if action in {"update", "delete"}:
                _conflict(
                    conflicts,
                    target="deliverable",
                    external_key=f"{task_key}:{external_key}",
                    expected=operation["if_match"],
                    current=current_entity,
                )
            if action == "create" and current_entity is not None:
                _conflict(
                    conflicts,
                    target="deliverable",
                    external_key=f"{task_key}:{external_key}",
                    expected=None,
                    current=current_entity,
                )
            continue
        current_collection = versions["collections"][entity]
        current_entity = versions["entities"][entity].get(external_key)
        if action in {"create", "delete", "reorder"}:
            _conflict(
                conflicts,
                target=f"{entity}_collection",
                external_key=None,
                expected=operation["collection_if_match"],
                current=current_collection,
            )
        if action in {"update", "delete"}:
            _conflict(
                conflicts,
                target=entity,
                external_key=external_key,
                expected=operation["if_match"],
                current=current_entity,
            )
        if action == "create" and current_entity is not None:
            _conflict(
                conflicts,
                target=entity,
                external_key=external_key,
                expected=None,
                current=current_entity,
            )
    if conflicts:
        raise RoadmapPatchConflict(conflicts)
    return versions


def _apply_entity_operation(spec: dict[str, Any], operation: dict[str, Any]) -> None:
    entity = operation["entity"]
    action = operation["action"]
    external_key = operation["external_key"]
    collection = _collection(spec, entity)
    by_key = {item["external_key"]: item for item in collection}
    if action == "create":
        value = dict(operation["value"])
        if value.get("external_key") not in (None, external_key):
            raise ValueError(f"{entity}.external_key cannot differ from the operation target")
        value["external_key"] = external_key
        collection.append(value)
    elif action == "update":
        changes = dict(operation["changes"])
        if "external_key" in changes:
            raise ValueError(f"{entity}.external_key is immutable")
        by_key[external_key].update(changes)
    elif action == "delete":
        collection[:] = [item for item in collection if item["external_key"] != external_key]
    else:
        order = operation["order"]
        current = [item["external_key"] for item in collection]
        if len(order) != len(set(order)) or set(order) != set(current):
            raise ValueError(f"{entity} reorder must contain every current external_key exactly once")
        collection[:] = [by_key[key] for key in order]


def _apply_deliverable_operation(spec: dict[str, Any], operation: dict[str, Any]) -> None:
    task = _entity_map(spec, "task")[operation["task_key"]]
    deliverables = task.setdefault("deliverables", [])
    by_key = {item["external_key"]: item for item in deliverables}
    action = operation["action"]
    external_key = operation["external_key"]
    if action == "create":
        value = dict(operation["value"])
        if value.get("external_key") not in (None, external_key):
            raise ValueError("deliverable.external_key cannot differ from the operation target")
        value["external_key"] = external_key
        deliverables.append(value)
    elif action == "update":
        changes = dict(operation["changes"])
        if "external_key" in changes:
            raise ValueError("deliverable.external_key is immutable")
        by_key[external_key].update(changes)
    elif action == "delete":
        task["deliverables"] = [
            item for item in deliverables if item["external_key"] != external_key
        ]
    else:
        order = operation["order"]
        current = [item["external_key"] for item in deliverables]
        if len(order) != len(set(order)) or set(order) != set(current):
            raise ValueError(
                "deliverable reorder must contain every current external_key exactly once"
            )
        task["deliverables"] = [by_key[key] for key in order]
        for sort_order, item in enumerate(task["deliverables"]):
            item["sort_order"] = sort_order


def apply_patch_to_spec(
    spec: dict[str, Any],
    operations: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    before = deepcopy(spec)
    before_versions = _check_preconditions(before, operations)
    desired = deepcopy(before)
    ordered_operations = sorted(
        enumerate(operations),
        key=lambda item: (
            2 if item[1]["action"] == "reorder"
            else 1 if item[1]["entity"] == "deliverable"
            else 0,
            item[0],
        ),
    )
    for _index, operation in ordered_operations:
        entity = operation["entity"]
        if entity == "document":
            changes = operation["changes"]
            unknown = set(changes) - {"title", "document_markdown"}
            if unknown:
                raise ValueError(f"document changes contain unsupported fields: {sorted(unknown)}")
            desired.update(changes)
        elif entity == "timeline":
            changes = operation["changes"]
            unknown = set(changes) & {"external_key", "lanes", "tasks", "dependencies"}
            if unknown:
                raise ValueError(f"timeline changes contain immutable fields: {sorted(unknown)}")
            desired["timeline"].update(changes)
        elif entity == "deliverable":
            _apply_deliverable_operation(desired, operation)
        else:
            _apply_entity_operation(desired, operation)
    desired["expected_board_revision"] = before["expected_board_revision"]
    desired["expected_timeline_revision"] = before["expected_timeline_revision"]
    canonical = validate_roadmap_payload(desired)
    return canonical, before_versions


async def apply_managed_roadmap_patch_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:
    data = validate_roadmap_patch_payload(payload)
    # write_mcp_mutation (or proposal approval) holds the Project serialization
    # lock before entering here. A separate read session therefore observes the
    # latest committed roadmap while later project writers wait.
    current = await read_managed_roadmap(
        project_id,
        data["roadmap_key"],
        include_sync_spec=True,
        document_char_limit=MAX_DOCUMENT_CHARS,
    )
    if not current.get("found") or not isinstance(current.get("syncSpec"), dict):
        raise ValueError("Managed roadmap not found")
    before = current["syncSpec"]
    desired, _before_versions = apply_patch_to_spec(before, data["operations"])
    comparable_before = deepcopy(before)
    comparable_desired = deepcopy(desired)
    for item in (comparable_before, comparable_desired):
        item.pop("expected_board_revision", None)
        item.pop("expected_timeline_revision", None)
    if comparable_before == comparable_desired:
        versions = roadmap_etags(before)
        return {
            "roadmapKey": data["roadmap_key"],
            "noOp": True,
            "_mcpNoOp": True,
            "etags": _affected_etags(versions, data["operations"]),
            "changes": {"operations": 0},
        }
    result = await apply_managed_roadmap_in_session(
        session,
        project_id=project_id,
        user_id=user_id,
        payload=desired,
        request_id=request_id,
    )
    refreshed_spec = deepcopy(desired)
    refreshed_spec["expected_board_revision"] = result["boardRevision"]
    refreshed_spec["expected_timeline_revision"] = result["timelineRevision"]
    result["etags"] = _affected_etags(
        roadmap_etags(refreshed_spec), data["operations"],
    )
    result["noOp"] = False
    result["changes"]["operations"] = len(data["operations"])
    return result


async def patch_managed_roadmap(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    data = validate_roadmap_patch_payload(payload)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_managed_roadmap_patch_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            payload=data,
            request_id=idempotency_key,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="apply_managed_roadmap_patch",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


__all__ = (
    "RoadmapPatchOperationInput",
    "RoadmapPatchConflict",
    "apply_managed_roadmap_patch_in_session",
    "apply_patch_to_spec",
    "patch_managed_roadmap",
    "roadmap_etags",
    "validate_roadmap_patch_payload",
)
