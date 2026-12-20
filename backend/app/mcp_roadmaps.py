from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .canvas_edge_geometry import infer_node_border_endpoints
from .database import SessionLocal
from .mcp_content import write_mcp_mutation
from .model_objects import create_model_object
from .models import (
    Board,
    CanvasEdge,
    CanvasNode,
    ModelObject,
    Project,
    ProjectDocument,
    Task,
    TaskDeliverable,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelinePlacement,
    TimelineTask,
)
from .task_deliverables import (
    DELIVERABLE_FIELDS,
    MAX_DELIVERABLES_PER_TASK,
    MUTABLE_DELIVERABLE_FIELDS,
    canonicalize_deliverable_items,
    validate_deliverable_batches,
)

MANAGED_MARKER_KEY = "_costruct_mcp_roadmap"
MANAGED_MARKER_VERSION = 1
DOCUMENT_MARKER_TEMPLATE = "<!-- costruct-managed:mcp-roadmap:v1:{roadmap_key}:progress -->"

MAX_DOCUMENT_CHARS = 30_000
MAX_DIAGRAM_NODES = 100
MAX_DIAGRAM_EDGES = 200
MAX_LANES = 20
MAX_TASKS = 200
MAX_DEPENDENCIES = 400
MAX_DELIVERABLES = MAX_TASKS * MAX_DELIVERABLES_PER_TASK
MAX_JSON_BYTES = 8_000
MAX_ROADMAP_PAYLOAD_BYTES = 512_000
MAX_OUTPUT_DOCUMENT_CHARS = 12_000

KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
NODE_TYPES = frozenset({"rect", "circle", "text", "container", "icon"})
ROUTING_TYPES = frozenset({"straight", "smoothstep", "curved"})
TASK_STATUSES = frozenset({"not_started", "in_progress", "blocked", "complete"})
DEPENDENCY_TYPES = frozenset({
    "finish_to_start", "start_to_start", "finish_to_finish", "start_to_finish",
})


def _external_key(value: Any, field: str) -> str:
    key = str(value or "").strip()
    if not KEY_PATTERN.fullmatch(key):
        raise ValueError(
            f"{field} must be 1-80 characters using letters, digits, '.', '_', ':', or '-'"
        )
    return key


def _text(value: Any, field: str, maximum: int, *, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ValueError(f"{field} is required")
    if len(text) > maximum:
        raise ValueError(f"{field} must be at most {maximum} characters")
    return text


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    if value < minimum or value > maximum:
        raise ValueError(f"{field} must be between {minimum} and {maximum}")
    return value


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean")
    return value


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < minimum or parsed > maximum:
        raise ValueError(f"{field} must be between {minimum:g} and {maximum:g}")
    return parsed


def _date(value: Any, field: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be an ISO date") from None


def _json_object(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must contain JSON values") from None
    if len(encoded.encode()) > MAX_JSON_BYTES:
        raise ValueError(f"{field} must serialize to at most {MAX_JSON_BYTES} bytes")
    return dict(value)


def _items(value: Any, field: str, maximum: int) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array")
    if len(value) > maximum:
        raise ValueError(f"{field} must contain at most {maximum} items")
    if any(not isinstance(item, dict) for item in value):
        raise ValueError(f"Every {field} item must be an object")
    return value


def _unique(items: list[dict[str, Any]], field: str, collection: str) -> None:
    values = [str(item[field]) for item in items]
    if len(values) != len(set(values)):
        raise ValueError(f"{collection} external_key values must be unique")


def _marker(roadmap_key: str, kind: str, external_key: str) -> dict[str, Any]:
    return {
        "version": MANAGED_MARKER_VERSION,
        "roadmapKey": roadmap_key,
        "kind": kind,
        "externalKey": external_key,
    }


def _is_marker(value: Any, roadmap_key: str, kind: str | None = None) -> bool:
    if not isinstance(value, dict):
        return False
    if (
        value.get("version") != MANAGED_MARKER_VERSION
        or value.get("roadmapKey") != roadmap_key
    ):
        return False
    return kind is None or value.get("kind") == kind


def _stored_marker(container: Any) -> dict[str, Any] | None:
    if not isinstance(container, dict):
        return None
    marker = container.get(MANAGED_MARKER_KEY)
    return marker if isinstance(marker, dict) else None


def _document_marker(roadmap_key: str) -> str:
    return DOCUMENT_MARKER_TEMPLATE.format(roadmap_key=roadmap_key)


def validate_roadmap_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return one bounded, canonical roadmap request or fail before any write."""

    if not isinstance(payload, dict):
        raise ValueError("roadmap payload must be an object")
    roadmap_key = _external_key(payload.get("roadmap_key"), "roadmap_key")
    try:
        board_id = str(UUID(str(payload.get("board_id") or "")))
    except ValueError:
        raise ValueError("board_id must be a valid UUID") from None
    expected_board_revision = _integer(
        payload.get("expected_board_revision"), "expected_board_revision", 0, 2_147_483_647,
    )
    expected_timeline_revision = payload.get("expected_timeline_revision")
    if expected_timeline_revision is not None:
        expected_timeline_revision = _integer(
            expected_timeline_revision, "expected_timeline_revision", 0, 2_147_483_647,
        )

    title = _text(payload.get("title"), "title", 200)
    document_markdown = str(payload.get("document_markdown") or "")
    if len(document_markdown) > MAX_DOCUMENT_CHARS:
        raise ValueError(f"document_markdown must be at most {MAX_DOCUMENT_CHARS} characters")

    diagram_nodes: list[dict[str, Any]] = []
    for index, raw in enumerate(_items(payload.get("diagram_nodes"), "diagram_nodes", MAX_DIAGRAM_NODES)):
        prefix = f"diagram_nodes[{index}]"
        node_type = str(raw.get("node_type") or "rect").strip()
        if node_type not in NODE_TYPES:
            raise ValueError(f"{prefix}.node_type is not supported for managed roadmaps")
        diagram_nodes.append({
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "node_type": node_type,
            "label": _text(raw.get("label"), f"{prefix}.label", 300),
            "x": _number(raw.get("x"), f"{prefix}.x", -100_000, 100_000),
            "y": _number(raw.get("y"), f"{prefix}.y", -100_000, 100_000),
            "width": _number(raw.get("width", 220), f"{prefix}.width", 40, 4_000),
            "height": _number(raw.get("height", 100), f"{prefix}.height", 30, 4_000),
            "status": _text(raw.get("status"), f"{prefix}.status", 32, required=False),
            "progress": _integer(raw.get("progress", 0), f"{prefix}.progress", 0, 100),
            "style": _json_object(raw.get("style"), f"{prefix}.style"),
        })
    if not diagram_nodes:
        raise ValueError("diagram_nodes must contain at least one node")
    _unique(diagram_nodes, "external_key", "diagram_nodes")
    node_keys = {item["external_key"] for item in diagram_nodes}

    diagram_edges: list[dict[str, Any]] = []
    for index, raw in enumerate(_items(payload.get("diagram_edges"), "diagram_edges", MAX_DIAGRAM_EDGES)):
        prefix = f"diagram_edges[{index}]"
        source_key = _external_key(raw.get("source_key"), f"{prefix}.source_key")
        target_key = _external_key(raw.get("target_key"), f"{prefix}.target_key")
        if source_key == target_key or source_key not in node_keys or target_key not in node_keys:
            raise ValueError(f"{prefix} must reference two distinct diagram_nodes")
        routing = str(raw.get("routing") or "smoothstep").strip()
        if routing not in ROUTING_TYPES:
            raise ValueError(f"{prefix}.routing is not supported")
        diagram_edges.append({
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "source_key": source_key,
            "target_key": target_key,
            "label": _text(raw.get("label"), f"{prefix}.label", 500, required=False),
            "directed": _boolean(raw.get("directed", True), f"{prefix}.directed"),
            "routing": routing,
            "style": _json_object(raw.get("style"), f"{prefix}.style"),
        })
    _unique(diagram_edges, "external_key", "diagram_edges")

    timeline = payload.get("timeline")
    if not isinstance(timeline, dict):
        raise ValueError("timeline must be an object")
    timeline_key = _external_key(timeline.get("external_key"), "timeline.external_key")
    range_start = _date(timeline.get("range_start"), "timeline.range_start")
    range_end = _date(timeline.get("range_end"), "timeline.range_end")
    if range_end < range_start:
        raise ValueError("timeline.range_end must be on or after range_start")

    lanes: list[dict[str, Any]] = []
    for index, raw in enumerate(_items(timeline.get("lanes"), "timeline.lanes", MAX_LANES)):
        prefix = f"timeline.lanes[{index}]"
        lanes.append({
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "label": _text(raw.get("label"), f"{prefix}.label", 200),
            "collapsed": _boolean(raw.get("collapsed", False), f"{prefix}.collapsed"),
            "base_height": _integer(raw.get("base_height", 56), f"{prefix}.base_height", 32, 500),
        })
    if not lanes:
        raise ValueError("timeline.lanes must contain at least one lane")
    _unique(lanes, "external_key", "timeline.lanes")
    lane_keys = {item["external_key"] for item in lanes}

    tasks: list[dict[str, Any]] = []
    for index, raw in enumerate(_items(timeline.get("tasks"), "timeline.tasks", MAX_TASKS)):
        prefix = f"timeline.tasks[{index}]"
        lane_key = _external_key(raw.get("lane_key"), f"{prefix}.lane_key")
        if lane_key not in lane_keys:
            raise ValueError(f"{prefix}.lane_key must reference timeline.lanes")
        start_date = _date(raw.get("start_date"), f"{prefix}.start_date")
        finish_date = _date(raw.get("finish_date"), f"{prefix}.finish_date")
        if finish_date < start_date:
            raise ValueError(f"{prefix}.finish_date must be on or after start_date")
        if start_date < range_start or finish_date > range_end:
            raise ValueError(f"{prefix} schedule must be inside the timeline range")
        status = str(raw.get("status") or "not_started").strip()
        if status not in TASK_STATUSES:
            raise ValueError(f"{prefix}.status is not supported")
        parent_key = raw.get("parent_key")
        task_spec = {
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "title": _text(raw.get("title"), f"{prefix}.title", 300),
            "description": _text(raw.get("description"), f"{prefix}.description", 4_000, required=False),
            "status": status,
            "progress": _integer(raw.get("progress", 0), f"{prefix}.progress", 0, 100),
            "is_milestone": _boolean(raw.get("is_milestone", False), f"{prefix}.is_milestone"),
            "lane_key": lane_key,
            "parent_key": (
                _external_key(parent_key, f"{prefix}.parent_key")
                if parent_key not in (None, "") else None
            ),
            "start_date": start_date.isoformat(),
            "finish_date": finish_date.isoformat(),
            "metadata": _json_object(raw.get("metadata"), f"{prefix}.metadata"),
        }
        if "deliverables" in raw:
            try:
                deliverables = canonicalize_deliverable_items(raw["deliverables"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"{prefix}.deliverables: {error}") from None
            task_spec["deliverables"] = [{
                field: (str(value) if isinstance(value, UUID) else value)
                for field, value in item.items()
            } for item in deliverables]
        tasks.append(task_spec)
    _unique(tasks, "external_key", "timeline.tasks")
    if not tasks:
        raise ValueError("timeline.tasks must contain at least one task")
    task_by_key = {item["external_key"]: item for item in tasks}
    for item in tasks:
        parent_key = item["parent_key"]
        if parent_key is None:
            continue
        parent = task_by_key.get(parent_key)
        if parent is None or parent_key == item["external_key"]:
            raise ValueError("timeline task parent_key must reference a different task")
        if parent["lane_key"] != item["lane_key"]:
            raise ValueError("timeline child tasks must use their parent's lane")
        if item["start_date"] < parent["start_date"] or item["finish_date"] > parent["finish_date"]:
            raise ValueError("timeline child task schedules must be inside their parent schedule")
        seen = {item["external_key"]}
        cursor = parent
        while cursor["parent_key"] is not None:
            if cursor["external_key"] in seen:
                raise ValueError("timeline task hierarchy must not contain a cycle")
            seen.add(cursor["external_key"])
            next_cursor = task_by_key.get(cursor["parent_key"])
            if next_cursor is None:
                raise ValueError("timeline task parent_key must reference timeline.tasks")
            cursor = next_cursor

    dependencies: list[dict[str, Any]] = []
    task_keys = set(task_by_key)
    endpoint_pairs: set[tuple[str, str]] = set()
    for index, raw in enumerate(_items(
        timeline.get("dependencies"), "timeline.dependencies", MAX_DEPENDENCIES,
    )):
        prefix = f"timeline.dependencies[{index}]"
        predecessor_key = _external_key(raw.get("predecessor_key"), f"{prefix}.predecessor_key")
        successor_key = _external_key(raw.get("successor_key"), f"{prefix}.successor_key")
        if (
            predecessor_key == successor_key
            or predecessor_key not in task_keys
            or successor_key not in task_keys
        ):
            raise ValueError(f"{prefix} must reference two distinct timeline.tasks")
        pair = (predecessor_key, successor_key)
        if pair in endpoint_pairs:
            raise ValueError("timeline.dependencies endpoint pairs must be unique")
        endpoint_pairs.add(pair)
        dependency_type = str(raw.get("dependency_type") or "finish_to_start").strip()
        if dependency_type not in DEPENDENCY_TYPES:
            raise ValueError(f"{prefix}.dependency_type is not supported")
        dependencies.append({
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "predecessor_key": predecessor_key,
            "successor_key": successor_key,
            "dependency_type": dependency_type,
            "lag_days": _integer(raw.get("lag_days", 0), f"{prefix}.lag_days", -3_650, 3_650),
        })
    _unique(dependencies, "external_key", "timeline.dependencies")

    canonical = {
        "roadmap_key": roadmap_key,
        "board_id": board_id,
        "expected_board_revision": expected_board_revision,
        "expected_timeline_revision": expected_timeline_revision,
        "title": title,
        "document_markdown": document_markdown,
        "diagram_nodes": diagram_nodes,
        "diagram_edges": diagram_edges,
        "timeline": {
            "external_key": timeline_key,
            "name": _text(timeline.get("name"), "timeline.name", 200),
            "range_start": range_start.isoformat(),
            "range_end": range_end.isoformat(),
            "x": _number(timeline.get("x"), "timeline.x", -100_000, 100_000),
            "y": _number(timeline.get("y"), "timeline.y", -100_000, 100_000),
            "width": _number(timeline.get("width", 900), "timeline.width", 320, 8_000),
            "height": _number(timeline.get("height", 520), "timeline.height", 180, 8_000),
            "display_config": _json_object(timeline.get("display_config"), "timeline.display_config"),
            "lanes": lanes,
            "tasks": tasks,
            "dependencies": dependencies,
        },
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode()) > MAX_ROADMAP_PAYLOAD_BYTES:
        raise ValueError(
            f"roadmap payload must serialize to at most {MAX_ROADMAP_PAYLOAD_BYTES} bytes"
        )
    return canonical


async def _managed_timeline(
    session: AsyncSession,
    project_id: UUID,
    roadmap_key: str,
    *,
    lock: bool = False,
) -> Timeline | None:
    query = select(Timeline).where(
        Timeline.project_id == project_id,
        Timeline.deleted_at.is_(None),
        Timeline.display_config[MANAGED_MARKER_KEY]["version"].as_integer()
        == MANAGED_MARKER_VERSION,
        Timeline.display_config[MANAGED_MARKER_KEY]["roadmapKey"].as_string()
        == roadmap_key,
        Timeline.display_config[MANAGED_MARKER_KEY]["kind"].as_string()
        == "timeline",
    ).order_by(Timeline.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    matches = [
        item for item in await session.scalars(query)
        if _is_marker(_stored_marker(item.display_config), roadmap_key, "timeline")
    ]
    if len(matches) > 1:
        raise ValueError("Multiple managed timelines use this roadmap_key")
    return matches[0] if matches else None


async def _managed_document(
    session: AsyncSession,
    project_id: UUID,
    roadmap_key: str,
    *,
    lock: bool = False,
) -> ProjectDocument | None:
    marker = _document_marker(roadmap_key)
    query = select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.document_kind == "ordinary",
        ProjectDocument.deleted_at.is_(None),
        ProjectDocument.content.startswith(marker, autoescape=True),
    ).order_by(ProjectDocument.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    matches = list(await session.scalars(query))
    if len(matches) > 1:
        raise ValueError("Multiple managed documents use this roadmap_key")
    return matches[0] if matches else None


def _managed_map(
    rows: list[Any],
    roadmap_key: str,
    kind: str,
    container,
    label: str,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for row in rows:
        marker = _stored_marker(container(row))
        if not _is_marker(marker, roadmap_key, kind):
            continue
        external_key = str(marker.get("externalKey") or "")
        if not KEY_PATTERN.fullmatch(external_key) or external_key in result:
            raise ValueError(f"Managed {label} markers are invalid or duplicated")
        result[external_key] = row
    return result


def _assign_if_changed(row: Any, values: dict[str, Any]) -> bool:
    changed = False
    for field, value in values.items():
        if getattr(row, field) != value:
            setattr(row, field, value)
            changed = True
    return changed


async def apply_managed_roadmap_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:
    """Atomically reconcile one managed roadmap inside the caller transaction."""

    data = validate_roadmap_payload(payload)
    roadmap_key = data["roadmap_key"]
    board_id = UUID(data["board_id"])
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise ValueError("Project not found")
    board = await session.scalar(
        select(Board)
        .where(
            Board.id == board_id,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise ValueError("The board does not exist")
    if board.revision != data["expected_board_revision"]:
        raise ValueError(
            f"The board revision changed: expected {data['expected_board_revision']}, "
            f"current revision is {board.revision}"
        )
    board_changed = False
    timeline_changed = False

    document = await _managed_document(session, project_id, roadmap_key, lock=True)
    document_content = f"{_document_marker(roadmap_key)}\n{data['document_markdown']}"
    created_counts = {"document": 0, "diagramNodes": 0, "diagramEdges": 0, "timeline": 0, "lanes": 0, "tasks": 0, "dependencies": 0}
    updated_counts = dict.fromkeys(created_counts, 0)
    deleted_counts = {"diagramNodes": 0, "diagramEdges": 0, "lanes": 0, "tasks": 0, "dependencies": 0}
    if document is None:
        document = ProjectDocument(
            project_id=project_id,
            model_object_id=None,
            title=data["title"],
            content=document_content,
            created_by_id=user_id,
            updated_by_id=user_id,
        )
        session.add(document)
        created_counts["document"] += 1
    else:
        if _assign_if_changed(document, {
            "model_object_id": None,
            "title": data["title"],
            "content": document_content,
        }):
            document.updated_by_id = user_id
            updated_counts["document"] += 1
    await session.flush()

    timeline_spec = data["timeline"]
    timeline = await _managed_timeline(session, project_id, roadmap_key, lock=True)
    expected_timeline_revision = data["expected_timeline_revision"]
    if timeline is None:
        if expected_timeline_revision is not None:
            raise ValueError("expected_timeline_revision must be null when creating the managed timeline")
        timeline_object = await create_model_object(
            session,
            project_id=project_id,
            object_type="timeline",
            name=timeline_spec["name"],
            metadata_values={MANAGED_MARKER_KEY: _marker(
                roadmap_key, "timeline", timeline_spec["external_key"],
            )},
        )
        timeline = Timeline(
            model_object_id=timeline_object.id,
            project_id=project_id,
            name=timeline_spec["name"],
            range_start=_date(timeline_spec["range_start"], "timeline.range_start"),
            range_end=_date(timeline_spec["range_end"], "timeline.range_end"),
            display_config={},
            revision=0,
        )
        session.add(timeline)
        await session.flush()
        created_counts["timeline"] += 1
    else:
        if expected_timeline_revision is None:
            raise ValueError("expected_timeline_revision is required for an existing managed timeline")
        if timeline.revision != expected_timeline_revision:
            raise ValueError(
                f"The timeline revision changed: expected {expected_timeline_revision}, current revision is {timeline.revision}"
            )
        marker = _stored_marker(timeline.display_config) or {}
        if marker.get("externalKey") != timeline_spec["external_key"]:
            raise ValueError("timeline.external_key cannot replace an existing managed timeline identity")
        timeline_object = await session.get(ModelObject, timeline.model_object_id, with_for_update=True)
        if (
            timeline_object is None
            or timeline_object.project_id != project_id
            or timeline_object.deleted_at is not None
        ):
            raise ValueError("Managed timeline model object is missing")
    desired_timeline_marker = {
        **(timeline_object.metadata_values or {}),
        MANAGED_MARKER_KEY: _marker(roadmap_key, "timeline", timeline_spec["external_key"]),
    }
    if _assign_if_changed(timeline, {
        "name": timeline_spec["name"],
        "range_start": _date(timeline_spec["range_start"], "timeline.range_start"),
        "range_end": _date(timeline_spec["range_end"], "timeline.range_end"),
    }) | _assign_if_changed(timeline_object, {
        "name": timeline_spec["name"],
        "metadata_values": desired_timeline_marker,
    }):
        timeline_changed = True
        if not created_counts["timeline"]:
            updated_counts["timeline"] += 1

    placements = list(await session.scalars(
        select(TimelinePlacement)
        .where(TimelinePlacement.timeline_id == timeline.id)
        .order_by(TimelinePlacement.board_id, TimelinePlacement.id)
        .with_for_update()
    ))
    if len(placements) > 1 or (placements and placements[0].board_id != board.id):
        raise ValueError("A managed roadmap timeline must have exactly one placement on its roadmap board")
    if placements:
        placement = placements[0]
        timeline_node = await session.get(CanvasNode, placement.canvas_node_id, with_for_update=True)
        if timeline_node is None or timeline_node.deleted_at is not None or timeline_node.board_id != board.id:
            raise ValueError("Managed timeline placement is invalid")
    else:
        timeline_node = CanvasNode(
            model_object_id=timeline.model_object_id,
            board_id=board.id,
            node_type="timeline",
            x=timeline_spec["x"],
            y=timeline_spec["y"],
            width=timeline_spec["width"],
            height=timeline_spec["height"],
            style={},
            label={},
            payload={},
            sort_order=int(await session.scalar(select(func.count(CanvasNode.id)).where(
                CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
            )) or 0),
        )
        session.add(timeline_node)
        await session.flush()
        placement = TimelinePlacement(
            board_id=board.id,
            timeline_id=timeline.id,
            canvas_node_id=timeline_node.id,
        )
        session.add(placement)
        board_changed = True
        timeline_changed = True
    desired_timeline_node = {
        "model_object_id": timeline.model_object_id,
        "node_type": "timeline",
        "x": timeline_spec["x"],
        "y": timeline_spec["y"],
        "width": timeline_spec["width"],
        "height": timeline_spec["height"],
        "style": {"fill": "#ffffff", "stroke": "#94a3b8"},
        "label": {"text": timeline.name, "anchor": "header"},
        "parent_node_id": None,
        "locked": False,
        "hidden": False,
        "payload": {
        "timelineId": str(timeline.id),
        "displayMode": "both",
        MANAGED_MARKER_KEY: _marker(
            roadmap_key, "timeline-placement", timeline_spec["external_key"],
        ),
        },
    }
    if _assign_if_changed(timeline_node, desired_timeline_node):
        timeline_node.revision = (timeline_node.revision or 0) + 1
        board_changed = True
        timeline_changed = True
    await session.flush()

    board_nodes = list(await session.scalars(
        select(CanvasNode)
        .where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
            CanvasNode.payload[MANAGED_MARKER_KEY]["version"].as_integer()
            == MANAGED_MARKER_VERSION,
            CanvasNode.payload[MANAGED_MARKER_KEY]["roadmapKey"].as_string()
            == roadmap_key,
            CanvasNode.payload[MANAGED_MARKER_KEY]["kind"].as_string()
            == "diagram-node",
        )
        .order_by(CanvasNode.id)
        .with_for_update()
    ))
    current_nodes = _managed_map(
        board_nodes, roadmap_key, "diagram-node", lambda item: item.payload, "diagram nodes",
    )
    node_by_key: dict[str, CanvasNode] = {}
    for order, spec in enumerate(data["diagram_nodes"]):
        node = current_nodes.pop(spec["external_key"], None)
        created = node is None
        if node is None:
            node = CanvasNode(board_id=board.id, node_type=spec["node_type"])
            session.add(node)
            created_counts["diagramNodes"] += 1
        changed = _assign_if_changed(node, {
            "model_object_id": None,
            "node_type": spec["node_type"],
            "x": spec["x"],
            "y": spec["y"],
            "width": spec["width"],
            "height": spec["height"],
            "style": spec["style"],
            "label": {"text": spec["label"], "anchor": "inside"},
            "parent_node_id": None,
            "locked": False,
            "hidden": False,
            "payload": {
                MANAGED_MARKER_KEY: _marker(
                    roadmap_key, "diagram-node", spec["external_key"],
                ),
                "roadmapStatus": spec["status"],
                "roadmapProgress": spec["progress"],
            },
            "sort_order": order,
        })
        if changed:
            node.revision = (node.revision or 0) + 1
            board_changed = True
            if not created:
                updated_counts["diagramNodes"] += 1
        node_by_key[spec["external_key"]] = node
    await session.flush()

    board_edges = list(await session.scalars(
        select(CanvasEdge)
        .where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
            CanvasEdge.style[MANAGED_MARKER_KEY]["version"].as_integer()
            == MANAGED_MARKER_VERSION,
            CanvasEdge.style[MANAGED_MARKER_KEY]["roadmapKey"].as_string()
            == roadmap_key,
            CanvasEdge.style[MANAGED_MARKER_KEY]["kind"].as_string()
            == "diagram-edge",
        )
        .order_by(CanvasEdge.id)
        .with_for_update()
    ))
    current_edges = _managed_map(
        board_edges, roadmap_key, "diagram-edge", lambda item: item.style, "diagram edges",
    )
    for order, spec in enumerate(data["diagram_edges"]):
        edge = current_edges.pop(spec["external_key"], None)
        created = edge is None
        if edge is None:
            edge = CanvasEdge(board_id=board.id)
            session.add(edge)
            created_counts["diagramEdges"] += 1
        source_node = node_by_key[spec["source_key"]]
        target_node = node_by_key[spec["target_key"]]
        source, target = infer_node_border_endpoints(source_node, target_node)
        changed = _assign_if_changed(edge, {
            "model_object_id": None,
            "source_node_id": source_node.id,
            "target_node_id": target_node.id,
            "source": source,
            "target": target,
            "waypoints": [],
            "routing": spec["routing"],
            "style": {
                **spec["style"],
                MANAGED_MARKER_KEY: _marker(
                    roadmap_key, "diagram-edge", spec["external_key"],
                ),
            },
            "label": spec["label"],
            "directed": spec["directed"],
            "rewirable": True,
            "sort_order": order,
        })
        if changed:
            edge.revision = (edge.revision or 0) + 1
            board_changed = True
            if not created:
                updated_counts["diagramEdges"] += 1
    now = datetime.now(timezone.utc)
    for edge in current_edges.values():
        edge.deleted_at = now
        edge.revision = (edge.revision or 0) + 1
        deleted_counts["diagramEdges"] += 1
        board_changed = True
    await session.flush()
    removed_node_ids = {node.id for node in current_nodes.values()}
    referencing_edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
        (
            CanvasEdge.source_node_id.in_(removed_node_ids)
            | CanvasEdge.target_node_id.in_(removed_node_ids)
        ),
    ))) if removed_node_ids else []
    for edge in referencing_edges:
        if (
            edge.deleted_at is None
            and (edge.source_node_id in removed_node_ids or edge.target_node_id in removed_node_ids)
            and not _is_marker(_stored_marker(edge.style), roadmap_key, "diagram-edge")
        ):
            raise ValueError(
                "A managed diagram node selected for removal has an unmanaged live connector"
            )
    for node in current_nodes.values():
        node.deleted_at = now
        node.revision = (node.revision or 0) + 1
        deleted_counts["diagramNodes"] += 1
        board_changed = True
    await session.flush()

    timeline_marker = _stored_marker(timeline.display_config) or {}
    registry = timeline_marker.get("registry") if isinstance(timeline_marker.get("registry"), dict) else {}
    lane_registry = registry.get("lanes") if isinstance(registry.get("lanes"), dict) else {}
    task_registry = registry.get("tasks") if isinstance(registry.get("tasks"), dict) else {}
    dependency_registry = registry.get("dependencies") if isinstance(registry.get("dependencies"), dict) else {}

    current_lanes = list(await session.scalars(
        select(TimelineLane)
        .where(TimelineLane.timeline_id == timeline.id)
        .order_by(TimelineLane.id)
        .with_for_update()
    ))
    lane_by_id = {str(item.id): item for item in current_lanes}
    if set(lane_by_id) != set(map(str, lane_registry.values())):
        if current_lanes:
            raise ValueError("Managed timeline contains lanes outside its managed registry")
        lane_registry = {}
    lanes_by_key: dict[str, TimelineLane] = {}
    if len(set(map(str, lane_registry.values()))) != len(lane_registry):
        raise ValueError("Managed timeline lane registry is duplicated")
    for key, identifier in lane_registry.items():
        if key not in {item["external_key"] for item in timeline_spec["lanes"]}:
            continue
        lane = lane_by_id.get(str(identifier))
        if lane is None:
            raise ValueError("Managed timeline lane registry is stale")
        lanes_by_key[str(key)] = lane
    desired_lane_orders = {
        item["external_key"]: order
        for order, item in enumerate(timeline_spec["lanes"])
    }
    lane_reorder_required = any(
        key in desired_lane_orders and lane.sort_order != desired_lane_orders[key]
        for key, lane in lanes_by_key.items()
    ) or set(lane_registry) != set(desired_lane_orders)
    if lane_reorder_required:
        for offset, lane in enumerate(current_lanes):
            lane.sort_order = 10_000 + offset
        await session.flush()
    desired_lane_by_key: dict[str, TimelineLane] = {}
    for order, spec in enumerate(timeline_spec["lanes"]):
        lane = lanes_by_key.get(spec["external_key"])
        created = lane is None
        if lane is None:
            lane = TimelineLane(timeline_id=timeline.id)
            session.add(lane)
            created_counts["lanes"] += 1
        if _assign_if_changed(lane, {
            "label": spec["label"],
            "sort_order": order,
            "collapsed": spec["collapsed"],
            "base_height": spec["base_height"],
        }):
            timeline_changed = True
            if not created:
                updated_counts["lanes"] += 1
        desired_lane_by_key[spec["external_key"]] = lane
    await session.flush()

    schedules = list(await session.scalars(
        select(TimelineTask)
        .where(TimelineTask.timeline_id == timeline.id)
        .order_by(TimelineTask.id)
        .with_for_update()
    ))
    tasks = list(await session.scalars(
        select(Task)
        .where(
            Task.id.in_([item.task_id for item in schedules]),
            Task.project_id == project_id,
            Task.deleted_at.is_(None),
        )
        .order_by(Task.id)
        .with_for_update()
    )) if schedules else []
    task_by_id = {str(item.id): item for item in tasks}
    task_model_objects = list(await session.scalars(
        select(ModelObject)
        .where(ModelObject.id.in_([item.model_object_id for item in tasks]))
        .with_for_update()
    )) if tasks else []
    task_object_by_id = {item.id: item for item in task_model_objects}
    schedule_by_task_id = {str(item.task_id): item for item in schedules}
    if set(schedule_by_task_id) != set(map(str, task_registry.values())):
        if schedules:
            raise ValueError("Managed timeline contains tasks outside its managed registry")
        task_registry = {}
    if len(set(map(str, task_registry.values()))) != len(task_registry):
        raise ValueError("Managed timeline task registry is duplicated")
    current_tasks_by_key: dict[str, tuple[Task, TimelineTask]] = {}
    for key, identifier in task_registry.items():
        task = task_by_id.get(str(identifier))
        schedule = schedule_by_task_id.get(str(identifier))
        if task is None or schedule is None:
            raise ValueError("Managed timeline task registry is stale")
        marker = _stored_marker(task.metadata_values)
        if not _is_marker(marker, roadmap_key, "task") or marker.get("externalKey") != key:
            raise ValueError("Managed timeline task marker does not match its registry")
        current_tasks_by_key[str(key)] = (task, schedule)

    dependencies = list(await session.scalars(
        select(TimelineDependency)
        .where(TimelineDependency.timeline_id == timeline.id)
        .order_by(TimelineDependency.id)
        .with_for_update()
    ))
    dependency_by_id = {str(item.id): item for item in dependencies}
    if set(dependency_by_id) != set(map(str, dependency_registry.values())):
        if dependencies:
            raise ValueError("Managed timeline contains dependencies outside its managed registry")
        dependency_registry = {}
    if len(set(map(str, dependency_registry.values()))) != len(dependency_registry):
        raise ValueError("Managed timeline dependency registry is duplicated")
    desired_dependency_keys = {item["external_key"] for item in timeline_spec["dependencies"]}
    current_dependencies_by_key: dict[str, TimelineDependency] = {}
    for key, identifier in dependency_registry.items():
        dependency = dependency_by_id.get(str(identifier))
        if dependency is None:
            raise ValueError("Managed timeline dependency registry is stale")
        if key in desired_dependency_keys:
            current_dependencies_by_key[str(key)] = dependency
        else:
            await session.delete(dependency)
            deleted_counts["dependencies"] += 1
            timeline_changed = True
    await session.flush()

    desired_task_keys = {item["external_key"] for item in timeline_spec["tasks"]}
    removed_schedule_ids = {
        schedule.id
        for key, (_task, schedule) in current_tasks_by_key.items()
        if key not in desired_task_keys
    }
    for key, dependency in list(current_dependencies_by_key.items()):
        if (
            dependency.predecessor_id in removed_schedule_ids
            or dependency.successor_id in removed_schedule_ids
        ):
            await session.delete(dependency)
            current_dependencies_by_key.pop(key)
            deleted_counts["dependencies"] += 1
            timeline_changed = True
    await session.flush()
    for key, (task, schedule) in list(current_tasks_by_key.items()):
        if key in desired_task_keys:
            continue
        if await session.scalar(select(TimelineTask.id).where(
            TimelineTask.task_id == task.id,
            TimelineTask.timeline_id != timeline.id,
        )) is not None:
            raise ValueError("A managed task selected for removal is scheduled on another timeline")
        if await session.scalar(select(CanvasNode.id).where(
            CanvasNode.model_object_id == task.model_object_id,
            CanvasNode.deleted_at.is_(None),
        )) is not None:
            raise ValueError("A managed task selected for removal has a live canvas placement")
        if await session.scalar(select(ProjectDocument.id).where(
            ProjectDocument.model_object_id == task.model_object_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
        )) is not None:
            raise ValueError("A managed task selected for removal has linked project documentation")
        await session.delete(schedule)
        task.deleted_at = now
        model_object = task_object_by_id.get(task.model_object_id)
        if model_object is not None and model_object.project_id != project_id:
            raise ValueError("Managed task model object belongs to another project")
        if model_object is not None:
            model_object.deleted_at = now
        current_tasks_by_key.pop(key)
        deleted_counts["tasks"] += 1
        timeline_changed = True
    await session.flush()

    desired_task_by_key: dict[str, tuple[Task, TimelineTask]] = {}
    schedule_changed_by_key: dict[str, bool] = {}
    task_changed_by_key: dict[str, bool] = {}
    lane_orders = {item["external_key"]: index for index, item in enumerate(timeline_spec["lanes"])}
    lane_stack: dict[str, int] = {key: 0 for key in lane_orders}
    for sibling_order, spec in enumerate(timeline_spec["tasks"]):
        existing = current_tasks_by_key.get(spec["external_key"])
        created = existing is None
        if existing is None:
            task_object = await create_model_object(
                session,
                project_id=project_id,
                object_type="activity",
                name=spec["title"],
                metadata_values={MANAGED_MARKER_KEY: _marker(
                    roadmap_key, "task", spec["external_key"],
                )},
            )
            task = Task(
                model_object_id=task_object.id,
                project_id=project_id,
                title=task_object.name,
            )
            session.add(task)
            await session.flush()
            schedule = TimelineTask(
                timeline_id=timeline.id,
                task_id=task.id,
                lane_id=desired_lane_by_key[spec["lane_key"]].id,
                start_date=_date(spec["start_date"], "task.start_date"),
                finish_date=_date(spec["finish_date"], "task.finish_date"),
            )
            session.add(schedule)
            created_counts["tasks"] += 1
        else:
            task, schedule = existing
            task_object = task_object_by_id.get(task.model_object_id)
            if (
                task_object is None
                or task_object.project_id != project_id
                or task_object.deleted_at is not None
            ):
                raise ValueError("Managed task model object is missing")
        task_changed = _assign_if_changed(task, {
            "title": spec["title"],
            "description": spec["description"],
            "status": spec["status"],
            "progress": spec["progress"],
            "is_milestone": spec["is_milestone"],
            "metadata_values": {
                **spec["metadata"],
                MANAGED_MARKER_KEY: _marker(roadmap_key, "task", spec["external_key"]),
            },
        })
        object_changed = _assign_if_changed(task_object, {
            "name": spec["title"],
            "metadata_values": {
                **(task_object.metadata_values or {}),
                MANAGED_MARKER_KEY: _marker(roadmap_key, "task", spec["external_key"]),
            },
        })
        stack_index = lane_stack[spec["lane_key"]]
        lane_stack[spec["lane_key"]] += 1
        schedule_changed = _assign_if_changed(schedule, {
            "sibling_order": sibling_order,
            "lane_id": desired_lane_by_key[spec["lane_key"]].id,
            "stack_index": stack_index,
            "start_date": _date(spec["start_date"], "task.start_date"),
            "finish_date": _date(spec["finish_date"], "task.finish_date"),
        })
        task_changed_by_key[spec["external_key"]] = task_changed or object_changed
        schedule_changed_by_key[spec["external_key"]] = schedule_changed or created
        desired_task_by_key[spec["external_key"]] = (task, schedule)
    await session.flush()
    for spec in timeline_spec["tasks"]:
        schedule = desired_task_by_key[spec["external_key"]][1]
        desired_parent_id = (
            desired_task_by_key[spec["parent_key"]][1].id
            if spec["parent_key"] is not None else None
        )
        if schedule.parent_id != desired_parent_id:
            schedule.parent_id = desired_parent_id
            schedule_changed_by_key[spec["external_key"]] = True
    for spec in timeline_spec["tasks"]:
        key = spec["external_key"]
        task, schedule = desired_task_by_key[key]
        if schedule_changed_by_key[key]:
            schedule.revision = (schedule.revision or 0) + 1
        if task_changed_by_key[key] or schedule_changed_by_key[key]:
            timeline_changed = True
            if key in current_tasks_by_key:
                updated_counts["tasks"] += 1
    await session.flush()

    explicit_deliverables = {
        desired_task_by_key[spec["external_key"]][0].id: spec["deliverables"]
        for spec in timeline_spec["tasks"]
        if "deliverables" in spec
    }
    if explicit_deliverables:
        created_counts["deliverables"] = 0
        updated_counts["deliverables"] = 0
        deleted_counts["deliverables"] = 0
        canonical_batches = await validate_deliverable_batches(
            session, project_id, explicit_deliverables,
        )
        existing_deliverables = list(await session.scalars(
            select(TaskDeliverable)
            .where(TaskDeliverable.task_id.in_(canonical_batches))
            .order_by(TaskDeliverable.task_id, TaskDeliverable.sort_order, TaskDeliverable.id)
            .with_for_update()
        ))
        existing_by_task_and_key = {
            (item.task_id, item.external_key): item for item in existing_deliverables
        }
        desired_keys_by_task = {
            task_id: {item["external_key"] for item in items}
            for task_id, items in canonical_batches.items()
        }
        changed_task_ids: set[UUID] = set()
        for item in existing_deliverables:
            if item.external_key not in desired_keys_by_task[item.task_id]:
                await session.delete(item)
                deleted_counts["deliverables"] += 1
                changed_task_ids.add(item.task_id)
        for task_id, items in canonical_batches.items():
            for values in items:
                item = existing_by_task_and_key.get((task_id, values["external_key"]))
                if item is None:
                    session.add(TaskDeliverable(
                        project_id=project_id,
                        task_id=task_id,
                        created_by_id=user_id,
                        updated_by_id=user_id,
                        **values,
                    ))
                    created_counts["deliverables"] += 1
                    changed_task_ids.add(task_id)
                    continue
                if any(getattr(item, field) != values[field] for field in MUTABLE_DELIVERABLE_FIELDS):
                    for field in MUTABLE_DELIVERABLE_FIELDS:
                        setattr(item, field, values[field])
                    item.updated_by_id = user_id
                    updated_counts["deliverables"] += 1
                    changed_task_ids.add(task_id)
        for task_id in changed_task_ids:
            desired_task = next(task for task, _schedule in desired_task_by_key.values() if task.id == task_id)
            desired_task.deliverables_revision = (desired_task.deliverables_revision or 0) + 1
        if changed_task_ids:
            timeline_changed = True
        await session.flush()

    for spec in timeline_spec["dependencies"]:
        dependency = current_dependencies_by_key.get(spec["external_key"])
        if dependency is None:
            continue
        predecessor_id = desired_task_by_key[spec["predecessor_key"]][1].id
        successor_id = desired_task_by_key[spec["successor_key"]][1].id
        if (
            dependency.predecessor_id != predecessor_id
            or dependency.successor_id != successor_id
        ):
            await session.delete(dependency)
            current_dependencies_by_key.pop(spec["external_key"])
            deleted_counts["dependencies"] += 1
            timeline_changed = True
    await session.flush()

    desired_lane_ids = {item.id for item in desired_lane_by_key.values()}
    for lane in current_lanes:
        if lane.id not in desired_lane_ids:
            await session.delete(lane)
            deleted_counts["lanes"] += 1
            timeline_changed = True
    await session.flush()

    desired_dependency_by_key: dict[str, TimelineDependency] = {}
    for spec in timeline_spec["dependencies"]:
        dependency = current_dependencies_by_key.get(spec["external_key"])
        created = dependency is None
        if dependency is None:
            dependency = TimelineDependency(timeline_id=timeline.id)
            session.add(dependency)
            created_counts["dependencies"] += 1
        if _assign_if_changed(dependency, {
            "predecessor_id": desired_task_by_key[spec["predecessor_key"]][1].id,
            "successor_id": desired_task_by_key[spec["successor_key"]][1].id,
            "dependency_type": spec["dependency_type"],
            "lag_days": spec["lag_days"],
        }):
            timeline_changed = True
            if not created:
                updated_counts["dependencies"] += 1
        desired_dependency_by_key[spec["external_key"]] = dependency
    await session.flush()

    desired_display_config = {
        **timeline_spec["display_config"],
        "mode": timeline_spec["display_config"].get("mode", "both"),
        "chartHeight": timeline_spec["height"],
        MANAGED_MARKER_KEY: {
            **_marker(roadmap_key, "timeline", timeline_spec["external_key"]),
            "boardId": str(board.id),
            "registry": {
                "lanes": {key: str(item.id) for key, item in desired_lane_by_key.items()},
                "tasks": {key: str(item[0].id) for key, item in desired_task_by_key.items()},
                "dependencies": {
                    key: str(item.id) for key, item in desired_dependency_by_key.items()
                },
            },
        },
    }
    if timeline.display_config != desired_display_config:
        timeline.display_config = desired_display_config
        timeline_changed = True
        if not created_counts["timeline"] and not updated_counts["timeline"]:
            updated_counts["timeline"] += 1
    if timeline_changed:
        timeline.revision = (timeline.revision or 0) + 1
    if board_changed:
        board.revision = (board.revision or 0) + 1
    await session.flush()

    counts = {
        "diagramNodes": len(data["diagram_nodes"]),
        "diagramEdges": len(data["diagram_edges"]),
        "lanes": len(timeline_spec["lanes"]),
        "tasks": len(timeline_spec["tasks"]),
        "dependencies": len(timeline_spec["dependencies"]),
    }
    if any("deliverables" in spec for spec in timeline_spec["tasks"]):
        counts["deliverables"] = sum(
            len(spec.get("deliverables", ())) for spec in timeline_spec["tasks"]
        )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type="roadmap.synced",
        entity_type="timeline",
        entity_id=timeline.id,
        source="mcp",
        request_id=request_id[:100],
        data={
            "roadmap_key": roadmap_key,
            "board_id": str(board.id),
            "board_revision": board.revision,
            "timeline_revision": timeline.revision,
            "counts": counts,
        },
    )
    return {
        "roadmapKey": roadmap_key,
        "boardId": str(board.id),
        "boardRevision": board.revision,
        "timelineId": str(timeline.id),
        "timelineRevision": timeline.revision,
        "documentId": str(document.id),
        "timelinePlacementNodeId": str(timeline_node.id),
        "counts": counts,
        "changes": {
            "created": created_counts,
            "updated": updated_counts,
            "deleted": deleted_counts,
        },
    }


async def sync_managed_roadmap(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    data = validate_roadmap_payload(payload)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_managed_roadmap_in_session(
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
        operation="sync_managed_roadmap",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


def _bounded(value: int, field: str, maximum: int) -> int:
    return _integer(value, field, 1, maximum)


def _deliverable_output(item: TaskDeliverable, *, camel_case: bool) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in DELIVERABLE_FIELDS:
        value = getattr(item, field)
        if isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, datetime):
            value = value.isoformat()
        key = field
        if camel_case:
            parts = field.split("_")
            key = parts[0] + "".join(part.title() for part in parts[1:])
        result[key] = value
    return result


def _registry_key_by_id(value: Any, field: str) -> dict[UUID, str]:
    if not isinstance(value, dict):
        raise ValueError(f"Managed roadmap {field} registry is missing")
    result: dict[UUID, str] = {}
    for raw_key, raw_id in value.items():
        key = _external_key(raw_key, f"{field} registry key")
        try:
            identifier = UUID(str(raw_id))
        except ValueError:
            raise ValueError(f"Managed roadmap {field} registry contains an invalid UUID") from None
        if identifier in result:
            raise ValueError(f"Managed roadmap {field} registry is duplicated")
        result[identifier] = key
    return result


async def read_managed_roadmap(
    project_id: UUID,
    roadmap_key: str,
    *,
    max_nodes: int = MAX_DIAGRAM_NODES,
    max_edges: int = MAX_DIAGRAM_EDGES,
    max_tasks: int = MAX_TASKS,
    max_dependencies: int = MAX_DEPENDENCIES,
    max_deliverables: int = MAX_DELIVERABLES,
    document_char_limit: int = MAX_OUTPUT_DOCUMENT_CHARS,
    include_sync_spec: bool = False,
) -> dict[str, Any]:
    key = _external_key(roadmap_key, "roadmap_key")
    sync_spec_requested = _boolean(include_sync_spec, "include_sync_spec")
    node_limit = _bounded(max_nodes, "max_nodes", MAX_DIAGRAM_NODES)
    edge_limit = _bounded(max_edges, "max_edges", MAX_DIAGRAM_EDGES)
    task_limit = _bounded(max_tasks, "max_tasks", MAX_TASKS)
    dependency_limit = _bounded(max_dependencies, "max_dependencies", MAX_DEPENDENCIES)
    deliverable_limit = _bounded(max_deliverables, "max_deliverables", MAX_DELIVERABLES)
    content_limit = _bounded(
        document_char_limit, "document_char_limit", MAX_DOCUMENT_CHARS,
    )
    async with SessionLocal() as session:
        project = await session.scalar(select(Project).where(
            Project.id == project_id, Project.deleted_at.is_(None),
        ))
        if project is None:
            raise ValueError("Project not found")
        document = await _managed_document(session, project_id, key)
        timeline = await _managed_timeline(session, project_id, key)
        if document is None and timeline is None:
            return {"roadmapKey": key, "found": False}
        if document is None or timeline is None:
            raise ValueError("Managed roadmap is incomplete")
        timeline_object = await session.scalar(select(ModelObject.id).where(
            ModelObject.id == timeline.model_object_id,
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
        ))
        if timeline_object is None:
            raise ValueError("Managed roadmap timeline model object is missing")
        marker = _stored_marker(timeline.display_config) or {}
        timeline_external_key = _external_key(
            marker.get("externalKey"), "managed timeline external_key",
        )
        board_id_raw = marker.get("boardId")
        try:
            board_id = UUID(str(board_id_raw))
        except ValueError:
            raise ValueError("Managed roadmap board marker is invalid") from None
        board = await session.scalar(select(Board).where(
            Board.id == board_id,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ))
        if board is None:
            raise ValueError("Managed roadmap board is missing")
        placements = list(await session.scalars(select(TimelinePlacement).where(
            TimelinePlacement.timeline_id == timeline.id,
        ).order_by(TimelinePlacement.board_id, TimelinePlacement.id)))
        if len(placements) != 1 or placements[0].board_id != board.id:
            raise ValueError("Managed roadmap timeline placement is missing or on another board")
        timeline_node = await session.get(CanvasNode, placements[0].canvas_node_id)
        placement_marker = _stored_marker(timeline_node.payload) if timeline_node else None
        if (
            timeline_node is None
            or timeline_node.deleted_at is not None
            or timeline_node.board_id != board.id
            or not _is_marker(placement_marker, key, "timeline-placement")
            or placement_marker.get("externalKey") != timeline_external_key
        ):
            raise ValueError("Managed roadmap timeline placement marker is invalid")

        board_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
            CanvasNode.payload[MANAGED_MARKER_KEY]["version"].as_integer()
            == MANAGED_MARKER_VERSION,
            CanvasNode.payload[MANAGED_MARKER_KEY]["roadmapKey"].as_string() == key,
            CanvasNode.payload[MANAGED_MARKER_KEY]["kind"].as_string()
            == "diagram-node",
        ).order_by(CanvasNode.sort_order, CanvasNode.id)))
        diagram_nodes = _managed_map(
            board_nodes, key, "diagram-node", lambda item: item.payload, "diagram nodes",
        )
        board_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
            CanvasEdge.style[MANAGED_MARKER_KEY]["version"].as_integer()
            == MANAGED_MARKER_VERSION,
            CanvasEdge.style[MANAGED_MARKER_KEY]["roadmapKey"].as_string() == key,
            CanvasEdge.style[MANAGED_MARKER_KEY]["kind"].as_string()
            == "diagram-edge",
        ).order_by(CanvasEdge.sort_order, CanvasEdge.id)))
        diagram_edges = _managed_map(
            board_edges, key, "diagram-edge", lambda item: item.style, "diagram edges",
        )
        node_key_by_id = {item.id: external_key for external_key, item in diagram_nodes.items()}
        if any(
            item.source_node_id not in node_key_by_id or item.target_node_id not in node_key_by_id
            for item in diagram_edges.values()
        ):
            raise ValueError("Managed roadmap diagram edge endpoints are stale")

        registry = marker.get("registry") if isinstance(marker.get("registry"), dict) else {}
        lane_registry = registry.get("lanes") if isinstance(registry.get("lanes"), dict) else {}
        task_registry = registry.get("tasks") if isinstance(registry.get("tasks"), dict) else {}
        dependency_registry = registry.get("dependencies") if isinstance(registry.get("dependencies"), dict) else {}
        lanes = list(await session.scalars(select(TimelineLane).where(
            TimelineLane.timeline_id == timeline.id,
        ).order_by(TimelineLane.sort_order, TimelineLane.id)))
        lane_key_by_id = _registry_key_by_id(lane_registry, "lane")
        if {item.id for item in lanes} != set(lane_key_by_id):
            raise ValueError("Managed roadmap lane registry is stale")

        schedules = list(await session.scalars(select(TimelineTask).where(
            TimelineTask.timeline_id == timeline.id,
        ).order_by(TimelineTask.sibling_order, TimelineTask.id)))
        tasks = list(await session.scalars(select(Task).where(
            Task.id.in_([item.task_id for item in schedules]),
            Task.project_id == project_id,
            Task.deleted_at.is_(None),
        ))) if schedules else []
        task_by_id = {item.id: item for item in tasks}
        schedule_by_task_id = {item.task_id: item for item in schedules}
        task_model_object_ids = {item.model_object_id for item in tasks}
        live_task_model_object_ids = set(await session.scalars(select(ModelObject.id).where(
            ModelObject.id.in_(task_model_object_ids),
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
        ))) if task_model_object_ids else set()
        if live_task_model_object_ids != task_model_object_ids:
            raise ValueError("Managed roadmap task model object registry is stale")
        task_key_by_id = _registry_key_by_id(task_registry, "task")
        if set(schedule_by_task_id) != set(task_key_by_id) or set(task_by_id) != set(task_key_by_id):
            raise ValueError("Managed roadmap task registry is stale")
        for task_id, external_key in task_key_by_id.items():
            task_marker = _stored_marker(task_by_id[task_id].metadata_values)
            if (
                not _is_marker(task_marker, key, "task")
                or task_marker.get("externalKey") != external_key
            ):
                raise ValueError("Managed roadmap task marker is invalid")
        schedule_key_by_id = {
            schedule.id: task_key_by_id[schedule.task_id] for schedule in schedules
        }
        task_deliverables = list(await session.scalars(select(TaskDeliverable).where(
            TaskDeliverable.task_id.in_(task_by_id),
            TaskDeliverable.project_id == project_id,
        ).order_by(TaskDeliverable.task_id, TaskDeliverable.sort_order, TaskDeliverable.id))) if task_by_id else []
        deliverables_by_task: dict[UUID, list[TaskDeliverable]] = {}
        for item in task_deliverables:
            deliverables_by_task.setdefault(item.task_id, []).append(item)

        dependencies = list(await session.scalars(select(TimelineDependency).where(
            TimelineDependency.timeline_id == timeline.id,
        ).order_by(TimelineDependency.id)))
        dependency_key_by_id = _registry_key_by_id(dependency_registry, "dependency")
        if {item.id for item in dependencies} != set(dependency_key_by_id):
            raise ValueError("Managed roadmap dependency registry is stale")

        marker_text = _document_marker(key)
        markdown = document.content[len(marker_text):].removeprefix("\n")
        node_values = list(diagram_nodes.items())
        edge_values = list(diagram_edges.items())
        task_values = [
            (task_key_by_id[schedule.task_id], task_by_id[schedule.task_id], schedule)
            for schedule in schedules
        ]
        dependency_values = [
            (dependency_key_by_id[item.id], item) for item in dependencies
        ]
        truncations: list[str] = []
        if len(markdown) > content_limit:
            truncations.append("document_char_limit")
        if len(node_values) > node_limit:
            truncations.append("max_nodes")
        if len(edge_values) > edge_limit:
            truncations.append("max_edges")
        if len(task_values) > task_limit:
            truncations.append("max_tasks")
        if len(dependency_values) > dependency_limit:
            truncations.append("max_dependencies")
        if len(task_deliverables) > deliverable_limit or any(
            len(items) > MAX_DELIVERABLES_PER_TASK for items in deliverables_by_task.values()
        ):
            truncations.append("max_deliverables")
        if sync_spec_requested and truncations:
            raise ValueError(
                "include_sync_spec requires an untruncated managed roadmap; increase: "
                + ", ".join(truncations)
            )

        remaining_deliverables = deliverable_limit
        task_outputs: list[dict[str, Any]] = []
        for external_key, task, schedule in task_values[:task_limit]:
            items = deliverables_by_task.get(task.id, [])[:MAX_DELIVERABLES_PER_TASK]
            visible_items = items[:remaining_deliverables]
            remaining_deliverables -= len(visible_items)
            task_outputs.append({
                "externalKey": external_key,
                "id": str(task.id),
                "timelineTaskId": str(schedule.id),
                "title": task.title,
                "status": task.status,
                "progress": task.progress,
                "laneKey": lane_key_by_id[schedule.lane_id],
                "parentKey": schedule_key_by_id.get(schedule.parent_id),
                "startDate": schedule.start_date.isoformat(),
                "finishDate": schedule.finish_date.isoformat(),
                "deliverablesRevision": task.deliverables_revision,
                "deliverables": [
                    _deliverable_output(item, camel_case=True) for item in visible_items
                ],
            })

        response: dict[str, Any] = {
            "roadmapKey": key,
            "found": True,
            "board": {"id": str(board.id), "name": board.name, "revision": board.revision},
            "document": {
                "id": str(document.id),
                "title": document.title,
                "markdown": markdown[:content_limit],
                "truncated": len(markdown) > content_limit,
            },
            "diagram": {
                "nodes": [{
                    "externalKey": external_key,
                    "id": str(item.id),
                    "nodeType": item.node_type,
                    "label": str((item.label or {}).get("text") or ""),
                    "x": item.x,
                    "y": item.y,
                    "width": item.width,
                    "height": item.height,
                    "status": str((item.payload or {}).get("roadmapStatus") or ""),
                    "progress": int((item.payload or {}).get("roadmapProgress") or 0),
                } for external_key, item in node_values[:node_limit]],
                "edges": [{
                    "externalKey": external_key,
                    "id": str(item.id),
                    "sourceKey": node_key_by_id.get(item.source_node_id),
                    "targetKey": node_key_by_id.get(item.target_node_id),
                    "label": item.label,
                    "directed": item.directed,
                    "routing": item.routing,
                } for external_key, item in edge_values[:edge_limit]],
                "totalNodes": len(node_values),
                "totalEdges": len(edge_values),
                "truncated": len(node_values) > node_limit or len(edge_values) > edge_limit,
            },
            "timeline": {
                "id": str(timeline.id),
                "externalKey": timeline_external_key,
                "name": timeline.name,
                "revision": timeline.revision,
                "rangeStart": timeline.range_start.isoformat() if timeline.range_start else None,
                "rangeEnd": timeline.range_end.isoformat() if timeline.range_end else None,
                "lanes": [{
                    "externalKey": lane_key_by_id[item.id],
                    "id": str(item.id),
                    "label": item.label,
                    "sortOrder": item.sort_order,
                } for item in lanes],
                "tasks": task_outputs,
                "dependencies": [{
                    "externalKey": external_key,
                    "id": str(item.id),
                    "predecessorKey": schedule_key_by_id[item.predecessor_id],
                    "successorKey": schedule_key_by_id[item.successor_id],
                    "dependencyType": item.dependency_type,
                    "lagDays": item.lag_days,
                } for external_key, item in dependency_values[:dependency_limit]],
                "totalTasks": len(task_values),
                "totalDependencies": len(dependency_values),
                "totalDeliverables": len(task_deliverables),
                "truncated": (
                    len(task_values) > task_limit
                    or len(dependency_values) > dependency_limit
                    or len(task_deliverables) > deliverable_limit
                ),
            },
        }
        if sync_spec_requested:
            # Strip only MCP ownership markers. Everything else is canonical
            # user-managed state and must survive read -> edit -> sync.
            edge_specs = [{
                "external_key": external_key,
                "source_key": node_key_by_id[item.source_node_id],
                "target_key": node_key_by_id[item.target_node_id],
                "label": item.label,
                "directed": item.directed,
                "routing": item.routing,
                "style": {
                    field: value
                    for field, value in (item.style or {}).items()
                    if field != MANAGED_MARKER_KEY
                },
            } for external_key, item in edge_values]
            task_specs = [{
                "external_key": external_key,
                "title": task.title,
                "description": task.description,
                "status": task.status,
                "progress": task.progress,
                "is_milestone": task.is_milestone,
                "lane_key": lane_key_by_id[schedule.lane_id],
                "parent_key": schedule_key_by_id.get(schedule.parent_id),
                "start_date": schedule.start_date.isoformat(),
                "finish_date": schedule.finish_date.isoformat(),
                "metadata": {
                    field: value
                    for field, value in (task.metadata_values or {}).items()
                    if field != MANAGED_MARKER_KEY
                },
                "deliverables": [
                    {
                        field: value
                        for field, value in _deliverable_output(item, camel_case=False).items()
                        if field in MUTABLE_DELIVERABLE_FIELDS
                    }
                    for item in deliverables_by_task.get(task.id, [])
                ],
            } for external_key, task, schedule in task_values]
            for task_spec in task_specs:
                if not task_spec["deliverables"]:
                    task_spec.pop("deliverables")
            sync_spec = validate_roadmap_payload({
                "roadmap_key": key,
                "board_id": str(board.id),
                "expected_board_revision": board.revision,
                "expected_timeline_revision": timeline.revision,
                "title": document.title,
                "document_markdown": markdown,
                "diagram_nodes": [{
                    "external_key": external_key,
                    "node_type": item.node_type,
                    "label": str((item.label or {}).get("text") or ""),
                    "x": item.x,
                    "y": item.y,
                    "width": item.width,
                    "height": item.height,
                    "status": str((item.payload or {}).get("roadmapStatus") or ""),
                    "progress": int((item.payload or {}).get("roadmapProgress") or 0),
                    "style": dict(item.style or {}),
                } for external_key, item in node_values],
                "diagram_edges": edge_specs,
                "timeline": {
                    "external_key": timeline_external_key,
                    "name": timeline.name,
                    "range_start": timeline.range_start.isoformat() if timeline.range_start else None,
                    "range_end": timeline.range_end.isoformat() if timeline.range_end else None,
                    "x": timeline_node.x,
                    "y": timeline_node.y,
                    "width": timeline_node.width,
                    "height": timeline_node.height,
                    "display_config": {
                        field: value
                        for field, value in (timeline.display_config or {}).items()
                        if field not in {MANAGED_MARKER_KEY, "chartHeight"}
                    },
                    "lanes": [{
                        "external_key": lane_key_by_id[item.id],
                        "label": item.label,
                        "collapsed": item.collapsed,
                        "base_height": item.base_height,
                    } for item in lanes],
                    "tasks": task_specs,
                    "dependencies": [{
                        "external_key": external_key,
                        "predecessor_key": schedule_key_by_id[item.predecessor_id],
                        "successor_key": schedule_key_by_id[item.successor_id],
                        "dependency_type": item.dependency_type,
                        "lag_days": item.lag_days,
                    } for external_key, item in dependency_values],
                },
            })
            response["syncSpec"] = sync_spec
        return response


__all__ = (
    "MAX_DELIVERABLES",
    "MAX_DEPENDENCIES",
    "MAX_DIAGRAM_EDGES",
    "MAX_DIAGRAM_NODES",
    "MAX_TASKS",
    "apply_managed_roadmap_in_session",
    "read_managed_roadmap",
    "sync_managed_roadmap",
    "validate_roadmap_payload",
)
