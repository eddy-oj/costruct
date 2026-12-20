from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .board_revisions import BoardRevisionConflict, claim_board_revision
from .canvas_semantics import semantic_payload_for_placement
from .canvas_relationships import (
    VISUAL_GROUP_CREATION_DISABLED,
    is_badge_attachment_payload,
    is_visual_group_payload,
)
from .content_links import CONTENT_LINKS_KEY, canonicalize_content_links, validate_content_link_targets
from .database import SessionLocal
from .definition_sync import DefinitionSyncError, pin_definition_placement
from .mcp_content import MCP_CANONICAL_BPMN_PAYLOAD_KEYS, write_mcp_mutation
from .models import (
    Board,
    CanvasEdge,
    CanvasNode,
    DefinitionPlacementBinding,
    ModelObject,
    Project,
    ProjectDocument,
)

MANAGED_MARKER_KEY = "_costruct_mcp_architecture"
MODEL_OBJECT_EXTERNAL_KEY = "_costruct_mcp_architecture_model_object_key"
MANAGED_MARKER_VERSION = 1
DOCUMENT_MARKER_TEMPLATE = (
    "<!-- costruct-managed:mcp-architecture:v1:{architecture_key}:design -->"
)

MAX_DOCUMENT_CHARS = 30_000
MAX_OUTPUT_DOCUMENT_CHARS = 12_000
MAX_NODES = 1_000
MAX_EDGES = 2_000
MAX_WAYPOINTS = 100
MAX_JSON_BYTES = 8_000
MAX_ARCHITECTURE_PAYLOAD_BYTES = 4_194_304

KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
NODE_TYPES = frozenset({"rect", "circle", "icon", "image", "text", "code", "container"})
ROUTING_TYPES = frozenset({"straight", "smoothstep", "curved"})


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


def _json_object(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (RecursionError, TypeError, ValueError):
        raise ValueError(f"{field} must contain JSON values") from None
    if len(encoded.encode("utf-8")) > MAX_JSON_BYTES:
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


def _reject_unknown_fields(value: dict[str, Any], allowed: set[str], field: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError(f"{field} contains unsupported fields: {', '.join(unknown)}")


def _reject_reserved_content(value: dict[str, Any], field: str) -> None:
    if MANAGED_MARKER_KEY in value or MODEL_OBJECT_EXTERNAL_KEY in value:
        raise ValueError(f"{field} cannot supply the managed ownership marker")
    reserved = {
        str(key)
        for key in value
        if str(key).casefold().startswith("bpmn")
    }
    if reserved or MCP_CANONICAL_BPMN_PAYLOAD_KEYS.intersection(value):
        raise ValueError(
            f"{field} cannot contain BPMN-owned fields; use the canonical BPMN tools"
        )


def _optional_sha256(value: Any, field: str) -> str | None:
    if value is None:
        return None
    digest = str(value).strip().lower()
    if not SHA256_PATTERN.fullmatch(digest):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest or null")
    return digest


def _unique(items: list[dict[str, Any]], collection: str) -> None:
    keys = [str(item["external_key"]) for item in items]
    if len(keys) != len(set(keys)):
        raise ValueError(f"{collection} external_key values must be unique")


def _marker(architecture_key: str, kind: str, external_key: str) -> dict[str, Any]:
    return {
        "version": MANAGED_MARKER_VERSION,
        "architectureKey": architecture_key,
        "kind": kind,
        "externalKey": external_key,
    }


def _board_marker(
    architecture_key: str,
    document_id: UUID,
    board_id: UUID,
) -> dict[str, Any]:
    return {
        **_marker(architecture_key, "board", architecture_key),
        "documentId": str(document_id),
        "boardId": str(board_id),
    }


def _stored_marker(container: Any) -> Any:
    return container.get(MANAGED_MARKER_KEY) if isinstance(container, dict) else None


def _assert_exact_marker(
    marker: Any,
    *,
    architecture_key: str,
    kind: str,
    external_key: str,
    document_id: UUID | None = None,
    board_id: UUID | None = None,
) -> None:
    if document_id is not None:
        if board_id is None:
            raise ValueError("Managed architecture board marker is missing its board identity")
        expected = _board_marker(architecture_key, document_id, board_id)
    else:
        expected = _marker(architecture_key, kind, external_key)
    if marker != expected:
        raise ValueError(f"Managed architecture {kind} marker is malformed or stale")


def _document_marker(architecture_key: str) -> str:
    return DOCUMENT_MARKER_TEMPLATE.format(architecture_key=architecture_key)


def _assert_ownership_node(
    node: CanvasNode,
    *,
    architecture_key: str,
    document_id: UUID,
    board_id: UUID,
) -> None:
    marker = _board_marker(architecture_key, document_id, board_id)
    _assert_exact_marker(
        _stored_marker(node.payload),
        architecture_key=architecture_key,
        kind="board",
        external_key=architecture_key,
        document_id=document_id,
        board_id=board_id,
    )
    if (
        node.board_id != board_id
        or node.model_object_id is not None
        or node.node_type != "text"
        or node.x != -100_000
        or node.y != -100_000
        or node.width != 20
        or node.height != 20
        or (node.style or {}) != {}
        or (node.label or {}) != {"text": ""}
        or node.layer_index != 0
        or node.lift != 0
        or node.parent_node_id is not None
        or not node.hidden
        or not node.locked
        or node.payload != {MANAGED_MARKER_KEY: marker}
        or node.sort_order != 2_147_483_647
    ):
        raise ValueError("Managed architecture board ownership node is malformed")


def validate_architecture_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return one bounded canonical architecture-board request or fail closed."""

    if not isinstance(payload, dict):
        raise ValueError("architecture payload must be an object")
    _reject_unknown_fields(payload, {
        "architecture_key",
        "board_name",
        "expected_board_revision",
        "expected_spec_sha256",
        "document_title",
        "document_markdown",
        "nodes",
        "edges",
    }, "architecture payload")
    architecture_key = _external_key(payload.get("architecture_key"), "architecture_key")
    expected_board_revision = payload.get("expected_board_revision")
    if expected_board_revision is not None:
        expected_board_revision = _integer(
            expected_board_revision,
            "expected_board_revision",
            0,
            2_147_483_647,
        )
    expected_spec_sha256 = _optional_sha256(
        payload.get("expected_spec_sha256"),
        "expected_spec_sha256",
    )
    document_markdown = str(payload.get("document_markdown") or "")
    if len(document_markdown) > MAX_DOCUMENT_CHARS:
        raise ValueError(
            f"document_markdown must be at most {MAX_DOCUMENT_CHARS} characters"
        )

    nodes: list[dict[str, Any]] = []
    for index, raw in enumerate(_items(payload.get("nodes"), "nodes", MAX_NODES)):
        prefix = f"nodes[{index}]"
        _reject_unknown_fields(raw, {
            "external_key",
            "semantic_intent",
            "model_object_id",
            "model_object_external_key",
            "node_type",
            "label",
            "label_config",
            "x",
            "y",
            "width",
            "height",
            "style",
            "payload",
            "layer_index",
            "lift",
            "parent_key",
            "locked",
            "hidden",
            "sort_order",
        }, prefix)
        node_type = str(raw.get("node_type") or "rect").strip()
        if node_type not in NODE_TYPES:
            raise ValueError(
                f"{prefix}.node_type must be a generic canvas type, not BPMN or another specialist type"
            )
        style = _json_object(raw.get("style"), f"{prefix}.style")
        node_payload = _json_object(raw.get("payload"), f"{prefix}.payload")
        if CONTENT_LINKS_KEY in node_payload:
            node_payload = {
                **node_payload,
                CONTENT_LINKS_KEY: canonicalize_content_links(node_payload.get(CONTENT_LINKS_KEY)),
            }
        if is_visual_group_payload(node_payload):
            raise ValueError(VISUAL_GROUP_CREATION_DISABLED)
        label_config = _json_object(raw.get("label_config"), f"{prefix}.label_config")
        _reject_reserved_content(style, f"{prefix}.style")
        _reject_reserved_content(node_payload, f"{prefix}.payload")
        _reject_reserved_content(label_config, f"{prefix}.label_config")
        if "text" in label_config:
            raise ValueError(f"{prefix}.label_config cannot replace label text")
        parent_key = raw.get("parent_key")
        if "semantic_intent" not in raw:
            raise ValueError(f"{prefix}.semantic_intent is required")
        semantic_intent = str(raw.get("semantic_intent") or "")
        if semantic_intent not in {"model_object_placement", "canvas_annotation"}:
            raise ValueError(
                f"{prefix}.semantic_intent must be model_object_placement or canvas_annotation"
            )
        raw_model_object_id = raw.get("model_object_id")
        model_object_id = None
        if raw_model_object_id not in (None, ""):
            try:
                model_object_id = str(UUID(str(raw_model_object_id)))
            except (TypeError, ValueError):
                raise ValueError(f"{prefix}.model_object_id must be a valid UUID") from None
        raw_model_object_key = raw.get("model_object_external_key")
        model_object_external_key = (
            _external_key(raw_model_object_key, f"{prefix}.model_object_external_key")
            if raw_model_object_key not in (None, "") else None
        )
        if semantic_intent == "canvas_annotation":
            if model_object_id or model_object_external_key or node_payload.get("modelObjectReference") is True:
                raise ValueError(f"{prefix} canvas_annotation forbids model-object identity")
        elif bool(model_object_id) == bool(model_object_external_key):
            raise ValueError(
                f"{prefix} model_object_placement requires exactly one model_object_id or model_object_external_key"
            )
        nodes.append({
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "semantic_intent": semantic_intent,
            "model_object_id": model_object_id,
            "model_object_external_key": model_object_external_key,
            "node_type": node_type,
            "label": _text(raw.get("label"), f"{prefix}.label", 300),
            "label_config": label_config,
            "x": _number(raw.get("x"), f"{prefix}.x", -100_000, 100_000),
            "y": _number(raw.get("y"), f"{prefix}.y", -100_000, 100_000),
            "width": _number(raw.get("width", 220), f"{prefix}.width", 20, 8_000),
            "height": _number(raw.get("height", 100), f"{prefix}.height", 20, 8_000),
            "style": style,
            "payload": node_payload,
            "layer_index": _integer(
                raw.get("layer_index", 0), f"{prefix}.layer_index", -10_000, 10_000,
            ),
            "lift": _integer(raw.get("lift", 0), f"{prefix}.lift", -10_000, 10_000),
            "parent_key": (
                _external_key(parent_key, f"{prefix}.parent_key")
                if parent_key not in (None, "") else None
            ),
            "locked": _boolean(raw.get("locked", False), f"{prefix}.locked"),
            "hidden": _boolean(raw.get("hidden", False), f"{prefix}.hidden"),
            "sort_order": _integer(
                raw.get("sort_order", index), f"{prefix}.sort_order", 0, 2_147_483_647,
            ),
        })
    if not nodes:
        raise ValueError("nodes must contain at least one node")
    _unique(nodes, "nodes")
    nodes.sort(key=lambda item: (item["sort_order"], item["external_key"]))
    node_by_key = {item["external_key"]: item for item in nodes}
    for item in nodes:
        parent_key = item["parent_key"]
        if parent_key is None:
            continue
        parent = node_by_key.get(parent_key)
        if parent is None or parent_key == item["external_key"]:
            raise ValueError("node parent_key must reference a different managed node")
        badge_attachment = is_badge_attachment_payload(item["payload"])
        if badge_attachment:
            if item["semantic_intent"] != "canvas_annotation":
                raise ValueError("managed badges must be canvas annotations")
            if parent["payload"].get("attachmentRole") == "badge":
                raise ValueError("managed badges cannot be attached to another badge")
            if item["layer_index"] != parent["layer_index"]:
                raise ValueError("managed badges must use the same layer as their parent")
        elif item["payload"].get("attachmentRole") == "badge":
            raise ValueError("managed badge payload is invalid")
        elif parent["node_type"] != "container":
            raise ValueError("node parent_key must reference a container node or a badge host")
        seen = {item["external_key"]}
        cursor = parent
        while cursor["parent_key"] is not None:
            if cursor["external_key"] in seen:
                raise ValueError("node parent hierarchy must not contain a cycle")
            seen.add(cursor["external_key"])
            next_cursor = node_by_key.get(cursor["parent_key"])
            if next_cursor is None:
                raise ValueError("node parent_key must reference nodes")
            cursor = next_cursor

    edges: list[dict[str, Any]] = []
    for index, raw in enumerate(_items(payload.get("edges"), "edges", MAX_EDGES)):
        prefix = f"edges[{index}]"
        _reject_unknown_fields(raw, {
            "external_key",
            "source_key",
            "target_key",
            "source",
            "target",
            "waypoints",
            "routing",
            "style",
            "label",
            "directed",
            "rewirable",
            "sort_order",
        }, prefix)
        source_key = _external_key(raw.get("source_key"), f"{prefix}.source_key")
        target_key = _external_key(raw.get("target_key"), f"{prefix}.target_key")
        if source_key == target_key or source_key not in node_by_key or target_key not in node_by_key:
            raise ValueError(f"{prefix} must reference two distinct managed nodes")
        endpoint_intents = {
            node_by_key[source_key]["semantic_intent"],
            node_by_key[target_key]["semantic_intent"],
        }
        if "model_object_placement" in endpoint_intents and endpoint_intents != {"model_object_placement"}:
            raise ValueError(f"{prefix} semantic relationships cannot use a canvas annotation endpoint")
        routing = str(raw.get("routing") or "smoothstep").strip()
        if routing not in ROUTING_TYPES:
            raise ValueError(f"{prefix}.routing is not supported")
        source = _json_object(raw.get("source"), f"{prefix}.source")
        target = _json_object(raw.get("target"), f"{prefix}.target")
        style = _json_object(raw.get("style"), f"{prefix}.style")
        _reject_reserved_content(source, f"{prefix}.source")
        _reject_reserved_content(target, f"{prefix}.target")
        _reject_reserved_content(style, f"{prefix}.style")
        raw_waypoints = raw.get("waypoints", [])
        if not isinstance(raw_waypoints, list) or len(raw_waypoints) > MAX_WAYPOINTS:
            raise ValueError(f"{prefix}.waypoints must contain at most {MAX_WAYPOINTS} points")
        waypoints: list[dict[str, float]] = []
        for waypoint_index, waypoint in enumerate(raw_waypoints):
            waypoint_field = f"{prefix}.waypoints[{waypoint_index}]"
            if not isinstance(waypoint, dict):
                raise ValueError(f"{waypoint_field} must be an object")
            _reject_unknown_fields(waypoint, {"x", "y"}, waypoint_field)
            waypoints.append({
                "x": _number(waypoint.get("x"), f"{waypoint_field}.x", -100_000, 100_000),
                "y": _number(waypoint.get("y"), f"{waypoint_field}.y", -100_000, 100_000),
            })
        edges.append({
            "external_key": _external_key(raw.get("external_key"), f"{prefix}.external_key"),
            "source_key": source_key,
            "target_key": target_key,
            "source": source,
            "target": target,
            "waypoints": waypoints,
            "routing": routing,
            "style": style,
            "label": _text(raw.get("label"), f"{prefix}.label", 500, required=False),
            "directed": _boolean(raw.get("directed", True), f"{prefix}.directed"),
            "rewirable": _boolean(raw.get("rewirable", True), f"{prefix}.rewirable"),
            "sort_order": _integer(
                raw.get("sort_order", index), f"{prefix}.sort_order", 0, 2_147_483_647,
            ),
        })
    _unique(edges, "edges")
    edges.sort(key=lambda item: (item["sort_order"], item["external_key"]))

    canonical = {
        "architecture_key": architecture_key,
        "board_name": _text(payload.get("board_name"), "board_name", 200),
        "expected_board_revision": expected_board_revision,
        "expected_spec_sha256": expected_spec_sha256,
        "document_title": _text(payload.get("document_title"), "document_title", 200),
        "document_markdown": document_markdown,
        "nodes": nodes,
        "edges": edges,
    }
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    if len(encoded) > MAX_ARCHITECTURE_PAYLOAD_BYTES:
        raise ValueError(
            "architecture payload must serialize to at most "
            f"{MAX_ARCHITECTURE_PAYLOAD_BYTES} bytes"
        )
    return canonical


def architecture_spec_sha256(payload: dict[str, Any]) -> str:
    """Hash only managed content; optimistic-concurrency preconditions are excluded."""

    data = validate_architecture_payload(payload)
    content = {
        key: value
        for key, value in data.items()
        if key not in {"expected_board_revision", "expected_spec_sha256"}
    }
    return hashlib.sha256(json.dumps(
        content,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


async def _managed_board(
    session: AsyncSession,
    project_id: UUID,
    architecture_key: str,
    *,
    lock: bool = False,
) -> tuple[Board, CanvasNode] | None:
    query = select(Board, CanvasNode).join(
        CanvasNode,
        CanvasNode.board_id == Board.id,
    ).where(
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
        CanvasNode.deleted_at.is_(None),
        CanvasNode.payload[MANAGED_MARKER_KEY]["architectureKey"].as_string()
        == architecture_key,
    ).order_by(Board.id, CanvasNode.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    rows = list((await session.execute(query)).all())
    matches: list[tuple[Board, CanvasNode]] = []
    other_board_ids: set[UUID] = set()
    for board, node in rows:
        marker = _stored_marker(node.payload)
        if not isinstance(marker, dict):
            raise ValueError("Managed architecture node marker is malformed or stale")
        if marker.get("kind") == "board":
            try:
                document_id = UUID(str(marker.get("documentId") or ""))
            except ValueError:
                raise ValueError(
                    "Managed architecture board marker is malformed or stale"
                ) from None
            _assert_ownership_node(
                node,
                architecture_key=architecture_key,
                document_id=document_id,
                board_id=board.id,
            )
            matches.append((board, node))
            continue
        external_key = str(marker.get("externalKey") or "")
        _assert_exact_marker(
            marker,
            architecture_key=architecture_key,
            kind="node",
            external_key=external_key,
        )
        if not KEY_PATTERN.fullmatch(external_key):
            raise ValueError("Managed architecture node marker is malformed or stale")
        other_board_ids.add(board.id)
    if len(matches) > 1:
        raise ValueError("Multiple managed architecture boards use this architecture_key")
    if not matches:
        if rows:
            raise ValueError(
                "Managed architecture node markers exist without an ownership marker"
            )
        return None
    if other_board_ids - {matches[0][0].id}:
        raise ValueError("Managed architecture node markers span multiple boards")
    return matches[0]


async def _has_managed_edges(
    session: AsyncSession,
    project_id: UUID,
    architecture_key: str,
) -> bool:
    return bool(await session.scalar(
        select(CanvasEdge.id)
        .join(Board, Board.id == CanvasEdge.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasEdge.deleted_at.is_(None),
            CanvasEdge.style[MANAGED_MARKER_KEY]["architectureKey"].as_string()
            == architecture_key,
        )
        .limit(1)
    ))


async def _managed_document(
    session: AsyncSession,
    project_id: UUID,
    architecture_key: str,
    *,
    lock: bool = False,
) -> ProjectDocument | None:
    marker = _document_marker(architecture_key)
    query = select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.document_kind == "ordinary",
        ProjectDocument.deleted_at.is_(None),
        ProjectDocument.content.startswith(marker, autoescape=True),
    ).order_by(ProjectDocument.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    matches = list(await session.scalars(query))
    malformed = [
        item
        for item in matches
        if item.content != marker and not item.content.startswith(f"{marker}\n")
    ]
    if malformed:
        raise ValueError("Managed architecture document marker is malformed")
    if len(matches) > 1:
        raise ValueError("Multiple managed architecture documents use this architecture_key")
    return matches[0] if matches else None


async def _managed_rows(
    session: AsyncSession,
    board: Board,
    architecture_key: str,
    *,
    ownership_node_id: UUID,
    lock: bool = False,
) -> tuple[dict[str, CanvasNode], dict[str, CanvasEdge]]:
    node_query = select(CanvasNode).join(Board, Board.id == CanvasNode.board_id).where(
        Board.project_id == board.project_id,
        Board.deleted_at.is_(None),
        CanvasNode.deleted_at.is_(None),
        CanvasNode.payload[MANAGED_MARKER_KEY]["architectureKey"].as_string()
        == architecture_key,
    ).order_by(CanvasNode.sort_order, CanvasNode.id)
    edge_query = select(CanvasEdge).join(Board, Board.id == CanvasEdge.board_id).where(
        Board.project_id == board.project_id,
        Board.deleted_at.is_(None),
        CanvasEdge.deleted_at.is_(None),
        CanvasEdge.style[MANAGED_MARKER_KEY]["architectureKey"].as_string()
        == architecture_key,
    ).order_by(CanvasEdge.sort_order, CanvasEdge.id)
    if lock:
        node_query = node_query.with_for_update().execution_options(populate_existing=True)
        edge_query = edge_query.with_for_update().execution_options(populate_existing=True)
    nodes: dict[str, CanvasNode] = {}
    for node in await session.scalars(node_query):
        if node.id == ownership_node_id:
            continue
        if node.board_id != board.id:
            raise ValueError("Managed architecture node markers span multiple boards")
        marker = _stored_marker(node.payload)
        external_key = str(marker.get("externalKey") or "") if isinstance(marker, dict) else ""
        _assert_exact_marker(
            marker,
            architecture_key=architecture_key,
            kind="node",
            external_key=external_key,
        )
        if not KEY_PATTERN.fullmatch(external_key) or external_key in nodes:
            raise ValueError("Managed architecture node markers are invalid or duplicated")
        if node.node_type not in NODE_TYPES:
            raise ValueError("Managed architecture nodes must remain generic canvas node types")
        nodes[external_key] = node
    edges: dict[str, CanvasEdge] = {}
    for edge in await session.scalars(edge_query):
        if edge.board_id != board.id:
            raise ValueError("Managed architecture edge markers span multiple boards")
        marker = _stored_marker(edge.style)
        external_key = str(marker.get("externalKey") or "") if isinstance(marker, dict) else ""
        _assert_exact_marker(
            marker,
            architecture_key=architecture_key,
            kind="edge",
            external_key=external_key,
        )
        if not KEY_PATTERN.fullmatch(external_key) or external_key in edges:
            raise ValueError("Managed architecture edge markers are invalid or duplicated")
        if edge.model_object_id is not None:
            raise ValueError("Managed architecture edges must remain visual-only")
        edges[external_key] = edge
    return nodes, edges


def _canonical_from_rows(
    *,
    architecture_key: str,
    board: Board,
    board_marker_node: CanvasNode,
    document: ProjectDocument,
    nodes: dict[str, CanvasNode],
    edges: dict[str, CanvasEdge],
) -> dict[str, Any]:
    _assert_ownership_node(
        board_marker_node,
        architecture_key=architecture_key,
        document_id=document.id,
        board_id=board.id,
    )
    document_marker = _document_marker(architecture_key)
    if not (
        document.content == document_marker
        or document.content.startswith(f"{document_marker}\n")
    ):
        raise ValueError("Managed architecture document marker is malformed")
    markdown = document.content[len(document_marker):].removeprefix("\n")
    node_key_by_id = {item.id: key for key, item in nodes.items()}
    node_specs: list[dict[str, Any]] = []
    for external_key, node in nodes.items():
        if not all(isinstance(value, dict) for value in (node.label, node.style, node.payload)):
            raise ValueError("Managed architecture node JSON fields are malformed")
        parent_key = None
        if node.parent_node_id is not None:
            parent_key = node_key_by_id.get(node.parent_node_id)
            if parent_key is None:
                raise ValueError("Managed architecture node parent reference is stale")
        source_payload = dict(node.payload or {})
        label_config = {
            key: value for key, value in (node.label or {}).items() if key != "text"
        }
        label_override = source_payload.get("presentationLabelOverride")
        label_managed = source_payload.get("presentationLabelManaged")
        if isinstance(label_override, dict) and isinstance(label_managed, dict):
            label_config.update({
                key: label_managed[key]
                for key in label_override
                if key in label_managed
            })
        status_override = source_payload.get("presentationStatusOverride")
        status = source_payload.get("presentationStatus")
        if isinstance(status_override, dict) and isinstance(status, dict):
            managed_appearance = status.get("managedAppearance")
            if isinstance(managed_appearance, dict):
                source_payload["presentationStatus"] = {
                    **status,
                    **{
                        key: managed_appearance[key]
                        for key in ("fill", "stroke", "textColor", "fontSize", "placement")
                        if key in managed_appearance
                    },
                }
        node_specs.append({
            "external_key": external_key,
            "semantic_intent": (
                "model_object_placement" if node.model_object_id is not None else "canvas_annotation"
            ),
            "model_object_id": (
                str(node.model_object_id)
                if node.model_object_id and not (node.payload or {}).get(MODEL_OBJECT_EXTERNAL_KEY)
                else None
            ),
            "model_object_external_key": (node.payload or {}).get(MODEL_OBJECT_EXTERNAL_KEY),
            "node_type": node.node_type,
            "label": str((node.label or {}).get("text") or ""),
            "label_config": label_config,
            "x": node.x,
            "y": node.y,
            "width": node.width,
            "height": node.height,
            "style": dict(node.style or {}),
            "payload": {
                key: value
                for key, value in source_payload.items()
                if key not in {
                    MANAGED_MARKER_KEY, MODEL_OBJECT_EXTERNAL_KEY,
                    "modelObjectReference", "modelObjectType",
                    "presentationLabelOverride", "presentationLabelManaged",
                    "presentationStatusOverride",
                }
            },
            "layer_index": node.layer_index,
            "lift": node.lift,
            "parent_key": parent_key,
            "locked": node.locked,
            "hidden": node.hidden,
            "sort_order": node.sort_order,
        })
    edge_specs: list[dict[str, Any]] = []
    for external_key, edge in edges.items():
        if (
            not all(isinstance(value, dict) for value in (edge.source, edge.target, edge.style))
            or not isinstance(edge.waypoints, list)
            or any(not isinstance(point, dict) for point in edge.waypoints)
        ):
            raise ValueError("Managed architecture edge JSON fields are malformed")
        source_key = node_key_by_id.get(edge.source_node_id)
        target_key = node_key_by_id.get(edge.target_node_id)
        if source_key is None or target_key is None:
            raise ValueError("Managed architecture edge endpoints are stale")
        edge_specs.append({
            "external_key": external_key,
            "source_key": source_key,
            "target_key": target_key,
            "source": dict(edge.source or {}),
            "target": dict(edge.target or {}),
            "waypoints": [dict(point) for point in (edge.waypoints or [])],
            "routing": edge.routing,
            "style": {
                key: value
                for key, value in (edge.style or {}).items()
                if key != MANAGED_MARKER_KEY
            },
            "label": edge.label,
            "directed": edge.directed,
            "rewirable": edge.rewirable,
            "sort_order": edge.sort_order,
        })
    return validate_architecture_payload({
        "architecture_key": architecture_key,
        "board_name": board.name,
        "expected_board_revision": board.revision,
        "expected_spec_sha256": None,
        "document_title": document.title,
        "document_markdown": markdown,
        "nodes": node_specs,
        "edges": edge_specs,
    })


async def apply_managed_architecture_board_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:
    """Atomically create or reconcile one dedicated native architecture board."""

    data = validate_architecture_payload(payload)
    architecture_key = data["architecture_key"]
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise ValueError("Project not found")
    for spec in data["nodes"]:
        links = spec["payload"].get(CONTENT_LINKS_KEY)
        if links:
            await validate_content_link_targets(
                session,
                project_id=project_id,
                user_id=user_id,
                links=links,
            )
    board_match = await _managed_board(session, project_id, architecture_key, lock=True)
    board = board_match[0] if board_match is not None else None
    board_marker_node = board_match[1] if board_match is not None else None
    document = await _managed_document(session, project_id, architecture_key, lock=True)
    if board is None and document is None and await _has_managed_edges(
        session, project_id, architecture_key,
    ):
        raise ValueError(
            "Managed architecture edge markers exist without an ownership marker"
        )
    if (board is None) != (document is None):
        raise ValueError("Managed architecture board is incomplete")

    created_board = board is None
    current_nodes: dict[str, CanvasNode] = {}
    current_edges: dict[str, CanvasEdge] = {}
    if created_board:
        if data["expected_board_revision"] is not None:
            raise ValueError("expected_board_revision must be null when creating an architecture board")
        if data["expected_spec_sha256"] is not None:
            raise ValueError("expected_spec_sha256 must be null when creating an architecture board")
        duplicate_name = await session.scalar(select(Board.id).where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            func.lower(Board.name) == data["board_name"].casefold(),
        ))
        if duplicate_name is not None:
            raise ValueError("board_name already exists; managed architecture creation never adopts an unmanaged board")
        document = ProjectDocument(
            project_id=project_id,
            model_object_id=None,
            title=data["document_title"],
            content=f"{_document_marker(architecture_key)}\n{data['document_markdown']}",
            created_by_id=user_id,
            updated_by_id=user_id,
        )
        session.add(document)
        await session.flush()
        board = Board(
            project_id=project_id,
            name=data["board_name"],
            camera={},
            layers=[],
            revision=1,
        )
        session.add(board)
        await session.flush()
        board_marker_node = CanvasNode(
            board_id=board.id,
            model_object_id=None,
            node_type="text",
            x=-100_000,
            y=-100_000,
            width=20,
            height=20,
            style={},
            label={"text": ""},
            layer_index=0,
            lift=0,
            parent_node_id=None,
            locked=True,
            hidden=True,
            payload={
                MANAGED_MARKER_KEY: _board_marker(
                    architecture_key,
                    document.id,
                    board.id,
                ),
            },
            sort_order=2_147_483_647,
            revision=1,
        )
        session.add(board_marker_node)
        await session.flush()
    else:
        assert board is not None and board_marker_node is not None and document is not None
        _assert_ownership_node(
            board_marker_node,
            architecture_key=architecture_key,
            document_id=document.id,
            board_id=board.id,
        )
        current_nodes, current_edges = await _managed_rows(
            session,
            board,
            architecture_key,
            ownership_node_id=board_marker_node.id,
            lock=True,
        )
        current_spec = _canonical_from_rows(
            architecture_key=architecture_key,
            board=board,
            board_marker_node=board_marker_node,
            document=document,
            nodes=current_nodes,
            edges=current_edges,
        )
        current_sha256 = architecture_spec_sha256(current_spec)
        if data["expected_spec_sha256"] is None:
            raise ValueError("expected_spec_sha256 is required for an existing architecture board")
        if data["expected_spec_sha256"] != current_sha256:
            raise ValueError(
                "Managed architecture content changed: expected spec SHA-256 "
                f"{data['expected_spec_sha256']}, current is {current_sha256}"
            )
        if data["expected_board_revision"] is None:
            raise ValueError("expected_board_revision is required for an existing architecture board")
        try:
            board = await claim_board_revision(
                session,
                board_id=board.id,
                project_id=project_id,
                expected_revision=data["expected_board_revision"],
            )
        except BoardRevisionConflict as error:
            raise ValueError(str(error)) from error
        duplicate_name = await session.scalar(select(Board.id).where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            Board.id != board.id,
            func.lower(Board.name) == data["board_name"].casefold(),
        ))
        if duplicate_name is not None:
            raise ValueError("board_name is already used by another live board")
        board.name = data["board_name"]
        document.title = data["document_title"]
        document.content = f"{_document_marker(architecture_key)}\n{data['document_markdown']}"
        document.model_object_id = None
        document.updated_by_id = user_id

    assert board is not None and board_marker_node is not None and document is not None
    created_counts = {"board": int(created_board), "document": int(created_board), "nodes": 0, "edges": 0}
    updated_counts = {"board": int(not created_board), "document": int(not created_board), "nodes": 0, "edges": 0}
    deleted_counts = {"nodes": 0, "edges": 0}

    desired_nodes: dict[str, CanvasNode] = {}
    for spec in data["nodes"]:
        node = current_nodes.pop(spec["external_key"], None)
        existing_payload = dict(node.payload or {}) if node is not None else {}
        if node is None:
            node = CanvasNode(board_id=board.id, node_type=spec["node_type"])
            session.add(node)
            created_counts["nodes"] += 1
        else:
            updated_counts["nodes"] += 1
        model_object: ModelObject | None = None
        if spec["semantic_intent"] == "model_object_placement":
            if spec["model_object_id"]:
                model_object = await session.get(ModelObject, UUID(spec["model_object_id"]))
                if (
                    model_object is None
                    or model_object.project_id != project_id
                    or model_object.deleted_at is not None
                ):
                    raise ValueError("Managed architecture model_object_id is not resolvable in this project")
            else:
                object_marker = {
                    "architectureKey": architecture_key,
                    "externalKey": spec["model_object_external_key"],
                }
                candidates = list(await session.scalars(select(ModelObject).where(
                    ModelObject.project_id == project_id,
                    ModelObject.deleted_at.is_(None),
                )))
                matches = [
                    item for item in candidates
                    if (item.metadata_values or {}).get("_costruct_mcp_architecture_object") == object_marker
                ]
                if len(matches) > 1:
                    raise ValueError("Managed architecture model_object_external_key is ambiguous")
                if matches:
                    model_object = matches[0]
                else:
                    model_object = ModelObject(
                        project_id=project_id,
                        object_type="item",
                        name=spec["label"],
                        metadata_values={"_costruct_mcp_architecture_object": object_marker},
                    )
                    session.add(model_object)
                    await session.flush()
        node.model_object_id = model_object.id if model_object else None
        node.node_type = spec["node_type"]
        node.x = spec["x"]
        node.y = spec["y"]
        node.width = spec["width"]
        node.height = spec["height"]
        node.style = spec["style"]
        presentation_label_override = existing_payload.get("presentationLabelOverride")
        presentation_label_managed = existing_payload.get("presentationLabelManaged")
        node.label = {
            "text": spec["label"],
            **spec["label_config"],
            **(
                {
                    key: presentation_label_override[key]
                    for key in (
                        "fontSize", "fontFamily", "textAlign", "verticalAlign", "wrapText",
                        "anchor", "offsetX", "offsetY", "rotation",
                    )
                    if key in presentation_label_override
                }
                if isinstance(presentation_label_override, dict) else {}
            ),
        }
        node.layer_index = spec["layer_index"]
        node.lift = spec["lift"]
        node.parent_node_id = None
        node.locked = spec["locked"]
        node.hidden = spec["hidden"]
        next_payload = {
            **(
                semantic_payload_for_placement(spec["payload"], model_object.object_type)
                if model_object else spec["payload"]
            ),
            MANAGED_MARKER_KEY: _marker(
                architecture_key, "node", spec["external_key"],
            ),
            **(
                {MODEL_OBJECT_EXTERNAL_KEY: spec["model_object_external_key"]}
                if spec["model_object_external_key"] else {}
            ),
        }
        presentation_override = existing_payload.get("presentationStatusOverride")
        if isinstance(presentation_override, dict) and isinstance(next_payload.get("presentationStatus"), dict):
            next_payload["presentationStatus"] = {
                **next_payload["presentationStatus"],
                **{
                    key: presentation_override[key]
                    for key in ("fill", "stroke", "textColor", "fontSize", "placement")
                    if key in presentation_override
                },
            }
            next_payload["presentationStatusOverride"] = presentation_override
        if isinstance(presentation_label_override, dict):
            next_payload["presentationLabelOverride"] = presentation_label_override
            next_payload["presentationLabelManaged"] = (
                presentation_label_managed
                if isinstance(presentation_label_managed, dict)
                else {
                    key: spec["label_config"][key]
                    for key in presentation_label_override
                    if key in spec["label_config"]
                }
            )
        node.payload = next_payload
        node.sort_order = spec["sort_order"]
        node.revision = (node.revision or 0) + 1
        desired_nodes[spec["external_key"]] = node
    await session.flush()
    for spec in data["nodes"]:
        desired_nodes[spec["external_key"]].parent_node_id = (
            desired_nodes[spec["parent_key"]].id
            if spec["parent_key"] is not None else None
        )
    await session.flush()
    for node in desired_nodes.values():
        if node.model_object_id is not None:
            try:
                await pin_definition_placement(
                    session,
                    project_id=project_id,
                    node=node,
                    reject_unavailable=True,
                )
            except DefinitionSyncError as error:
                raise ValueError(str(error)) from error
        else:
            binding = await session.scalar(select(DefinitionPlacementBinding).where(
                DefinitionPlacementBinding.canvas_node_id == node.id,
            ))
            if binding is not None:
                await session.delete(binding)

    desired_edges: dict[str, CanvasEdge] = {}
    for spec in data["edges"]:
        edge = current_edges.pop(spec["external_key"], None)
        if edge is None:
            edge = CanvasEdge(board_id=board.id)
            session.add(edge)
            created_counts["edges"] += 1
        else:
            updated_counts["edges"] += 1
        edge.model_object_id = None
        edge.source_node_id = desired_nodes[spec["source_key"]].id
        edge.target_node_id = desired_nodes[spec["target_key"]].id
        edge.source = spec["source"]
        edge.target = spec["target"]
        edge.waypoints = spec["waypoints"]
        edge.routing = spec["routing"]
        edge.style = {
            **spec["style"],
            MANAGED_MARKER_KEY: _marker(
                architecture_key, "edge", spec["external_key"],
            ),
        }
        edge.label = spec["label"]
        edge.directed = spec["directed"]
        edge.rewirable = spec["rewirable"]
        edge.sort_order = spec["sort_order"]
        edge.revision = (edge.revision or 0) + 1
        desired_edges[spec["external_key"]] = edge
    now = datetime.now(timezone.utc)
    for edge in current_edges.values():
        edge.deleted_at = now
        edge.revision = (edge.revision or 0) + 1
        deleted_counts["edges"] += 1
    await session.flush()

    removed_node_ids = {node.id for node in current_nodes.values()}
    if removed_node_ids:
        referencing_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.deleted_at.is_(None),
            (
                CanvasEdge.source_node_id.in_(removed_node_ids)
                | CanvasEdge.target_node_id.in_(removed_node_ids)
            ),
        )))
        if referencing_edges:
            raise ValueError(
                "A managed architecture node selected for removal has an unmanaged live connector"
            )
        unmanaged_children = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.deleted_at.is_(None),
            CanvasNode.parent_node_id.in_(removed_node_ids),
        )))
        if any(child.id not in removed_node_ids for child in unmanaged_children):
            raise ValueError(
                "A managed architecture node selected for removal has an unmanaged live child"
            )
    for node in current_nodes.values():
        binding = await session.scalar(select(DefinitionPlacementBinding).where(
            DefinitionPlacementBinding.canvas_node_id == node.id,
        ))
        if binding is not None:
            await session.delete(binding)
        node.deleted_at = now
        node.revision = (node.revision or 0) + 1
        deleted_counts["nodes"] += 1
    await session.flush()

    desired_sha256 = architecture_spec_sha256(data)
    counts = {"nodes": len(data["nodes"]), "edges": len(data["edges"])}
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type="architecture.synced",
        entity_type="board",
        entity_id=board.id,
        source="mcp",
        request_id=request_id[:100],
        data={
            "architecture_key": architecture_key,
            "board_id": str(board.id),
            "board_revision": board.revision,
            "ownership_node_id": str(board_marker_node.id),
            "document_id": str(document.id),
            "spec_sha256": desired_sha256,
            "board_created": created_board,
            "counts": counts,
        },
    )
    return {
        "architectureKey": architecture_key,
        "boardId": str(board.id),
        "boardRevision": board.revision,
        "boardCreated": created_board,
        "ownershipNodeId": str(board_marker_node.id),
        "documentId": str(document.id),
        "specSha256": desired_sha256,
        "counts": counts,
        "managedIds": {
            "nodes": {key: str(item.id) for key, item in desired_nodes.items()},
            "edges": {key: str(item.id) for key, item in desired_edges.items()},
        },
        "changes": {
            "created": created_counts,
            "updated": updated_counts,
            "deleted": deleted_counts,
        },
    }


async def sync_managed_architecture_board(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    data = validate_architecture_payload(payload)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_managed_architecture_board_in_session(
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
        operation="sync_managed_architecture_board",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


def _bounded(value: int, field: str, maximum: int) -> int:
    return _integer(value, field, 1, maximum)


async def read_managed_architecture_board(
    project_id: UUID,
    architecture_key: str,
    *,
    max_nodes: int = MAX_NODES,
    max_edges: int = MAX_EDGES,
    document_char_limit: int = MAX_OUTPUT_DOCUMENT_CHARS,
    include_sync_spec: bool = False,
) -> dict[str, Any]:
    key = _external_key(architecture_key, "architecture_key")
    node_limit = _bounded(max_nodes, "max_nodes", MAX_NODES)
    edge_limit = _bounded(max_edges, "max_edges", MAX_EDGES)
    content_limit = _bounded(
        document_char_limit, "document_char_limit", MAX_DOCUMENT_CHARS,
    )
    sync_spec_requested = _boolean(include_sync_spec, "include_sync_spec")
    async with SessionLocal() as session:
        project = await session.scalar(select(Project).where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
        ))
        if project is None:
            raise ValueError("Project not found")
        board_match = await _managed_board(session, project_id, key)
        board = board_match[0] if board_match is not None else None
        board_marker_node = board_match[1] if board_match is not None else None
        document = await _managed_document(session, project_id, key)
        if board is None and document is None and await _has_managed_edges(
            session, project_id, key,
        ):
            raise ValueError(
                "Managed architecture edge markers exist without an ownership marker"
            )
        if board is None and document is None:
            return {"architectureKey": key, "found": False}
        if board is None or board_marker_node is None or document is None:
            raise ValueError("Managed architecture board is incomplete")
        nodes, edges = await _managed_rows(
            session,
            board,
            key,
            ownership_node_id=board_marker_node.id,
        )
        canonical = _canonical_from_rows(
            architecture_key=key,
            board=board,
            board_marker_node=board_marker_node,
            document=document,
            nodes=nodes,
            edges=edges,
        )
        spec_sha256 = architecture_spec_sha256(canonical)
        node_values = canonical["nodes"]
        edge_values = canonical["edges"]
        markdown = canonical["document_markdown"]
        truncations: list[str] = []
        if len(markdown) > content_limit:
            truncations.append("document_char_limit")
        if len(node_values) > node_limit:
            truncations.append("max_nodes")
        if len(edge_values) > edge_limit:
            truncations.append("max_edges")
        if sync_spec_requested and truncations:
            raise ValueError(
                "include_sync_spec requires an untruncated managed architecture board; increase: "
                + ", ".join(truncations)
            )

        response: dict[str, Any] = {
            "architectureKey": key,
            "found": True,
            "specSha256": spec_sha256,
            "board": {
                "id": str(board.id),
                "name": board.name,
                "revision": board.revision,
                "ownershipNodeId": str(board_marker_node.id),
            },
            "document": {
                "id": str(document.id),
                "title": document.title,
                "markdown": markdown[:content_limit],
                "truncated": len(markdown) > content_limit,
            },
            "diagram": {
                "nodes": [{
                    "externalKey": item["external_key"],
                    "id": str(nodes[item["external_key"]].id),
                    "nodeType": item["node_type"],
                    "label": item["label"],
                    "x": item["x"],
                    "y": item["y"],
                    "width": item["width"],
                    "height": item["height"],
                    "parentKey": item["parent_key"],
                } for item in node_values[:node_limit]],
                "edges": [{
                    "externalKey": item["external_key"],
                    "id": str(edges[item["external_key"]].id),
                    "sourceKey": item["source_key"],
                    "targetKey": item["target_key"],
                    "label": item["label"],
                    "directed": item["directed"],
                    "routing": item["routing"],
                } for item in edge_values[:edge_limit]],
                "totalNodes": len(node_values),
                "totalEdges": len(edge_values),
                "truncated": len(node_values) > node_limit or len(edge_values) > edge_limit,
            },
        }
        if sync_spec_requested:
            sync_spec = dict(canonical)
            sync_spec["expected_board_revision"] = board.revision
            sync_spec["expected_spec_sha256"] = spec_sha256
            response["syncSpec"] = validate_architecture_payload(sync_spec)
        return response


__all__ = (
    "MAX_DOCUMENT_CHARS",
    "MAX_EDGES",
    "MAX_NODES",
    "MANAGED_MARKER_KEY",
    "apply_managed_architecture_board_in_session",
    "architecture_spec_sha256",
    "read_managed_architecture_board",
    "sync_managed_architecture_board",
    "validate_architecture_payload",
)
