from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .board_revisions import claim_board_revision
from .mcp_content import write_mcp_mutation
from .models import Board, CanvasEdge, CanvasNode
from .routers.boards import board_view, node_view

MAX_OPERATIONS = 20
MAX_COORDINATE = 10_000_000
MAX_SIZE = 20_000
PRESENTATION_NODE_TYPES = frozenset({"image", "text", "rect"})
DELETABLE_ANNOTATION_TYPES = PRESENTATION_NODE_TYPES | {"code"}


def _uuid(value: Any, field: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a UUID") from None


def _integer(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{field} must be an integer of at least {minimum}")
    return value


def _number(value: Any, field: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    result = float(value)
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f"{field} is outside its allowed range")
    return result


def validate_board_presentation_patch(operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
        raise ValueError(f"operations must contain 1–{MAX_OPERATIONS} edits")
    clean: list[dict[str, Any]] = []
    for raw in operations:
        if not isinstance(raw, dict):
            raise ValueError("Each presentation edit must be an object")
        kind = raw.get("kind")
        if kind == "edit_annotation":
            allowed = {"kind", "node_id", "expected_node_revision", "x", "y", "width", "height", "layer_index", "text", "font_size", "text_align", "decorative"}
            changes = allowed - {"kind", "node_id", "expected_node_revision"}
            if set(raw) - allowed or not changes.intersection(raw):
                raise ValueError("edit_annotation accepts only geometry, layer, text and font size changes")
            edit: dict[str, Any] = {
                "kind": kind,
                "node_id": str(_uuid(raw.get("node_id"), "node_id")),
                "expected_node_revision": _integer(raw.get("expected_node_revision"), "expected_node_revision"),
            }
            for field in ("x", "y"):
                if field in raw:
                    edit[field] = _number(raw[field], field, minimum=-MAX_COORDINATE, maximum=MAX_COORDINATE)
            for field in ("width", "height"):
                if field in raw:
                    edit[field] = _number(raw[field], field, minimum=20, maximum=MAX_SIZE)
            if "layer_index" in raw:
                edit["layer_index"] = _integer(raw["layer_index"], "layer_index")
            if "text" in raw:
                if not isinstance(raw["text"], str) or len(raw["text"]) > 300:
                    raise ValueError("text must be at most 300 characters")
                edit["text"] = raw["text"]
            if "font_size" in raw:
                edit["font_size"] = _number(raw["font_size"], "font_size", minimum=12, maximum=32)
            if "text_align" in raw:
                if raw["text_align"] not in {"left", "center", "right"}:
                    raise ValueError("text_align must be left, center or right")
                edit["text_align"] = raw["text_align"]
            if "decorative" in raw:
                if not isinstance(raw["decorative"], bool):
                    raise ValueError("decorative must be a boolean")
                edit["decorative"] = raw["decorative"]
            clean.append(edit)
        elif kind == "edit_model_object_placement":
            allowed = {"kind", "node_id", "expected_node_revision", "x", "y", "width", "height", "layer_index", "text", "font_size", "text_align"}
            changes = allowed - {"kind", "node_id", "expected_node_revision"}
            if set(raw) - allowed or not changes.intersection(raw):
                raise ValueError("edit_model_object_placement accepts only geometry, layer, text and font changes")
            edit = {
                "kind": kind,
                "node_id": str(_uuid(raw.get("node_id"), "node_id")),
                "expected_node_revision": _integer(raw.get("expected_node_revision"), "expected_node_revision"),
            }
            for field in ("x", "y"):
                if field in raw:
                    edit[field] = _number(raw[field], field, minimum=-MAX_COORDINATE, maximum=MAX_COORDINATE)
            for field in ("width", "height"):
                if field in raw:
                    edit[field] = _number(raw[field], field, minimum=20, maximum=MAX_SIZE)
            if "layer_index" in raw:
                edit["layer_index"] = _integer(raw["layer_index"], "layer_index")
            if "text" in raw:
                if not isinstance(raw["text"], str) or len(raw["text"]) > 800:
                    raise ValueError("text must be at most 800 characters")
                edit["text"] = raw["text"]
            if "font_size" in raw:
                edit["font_size"] = _number(raw["font_size"], "font_size", minimum=12, maximum=32)
            if "text_align" in raw:
                if raw["text_align"] not in {"left", "center", "right"}:
                    raise ValueError("text_align must be left, center or right")
                edit["text_align"] = raw["text_align"]
            clean.append(edit)
        elif kind == "delete_annotation":
            if set(raw) != {"kind", "node_id", "expected_node_revision"}:
                raise ValueError("delete_annotation accepts only its node ID and revision")
            clean.append({
                "kind": kind,
                "node_id": str(_uuid(raw["node_id"], "node_id")),
                "expected_node_revision": _integer(raw["expected_node_revision"], "expected_node_revision"),
            })
        elif kind == "delete_connector":
            if set(raw) != {"kind", "edge_id", "expected_edge_revision"}:
                raise ValueError("delete_connector accepts only its edge ID and revision")
            clean.append({
                "kind": kind,
                "edge_id": str(_uuid(raw["edge_id"], "edge_id")),
                "expected_edge_revision": _integer(raw["expected_edge_revision"], "expected_edge_revision"),
            })
        elif kind == "set_layer":
            allowed = {"kind", "layer_id", "name", "hidden", "default"}
            if set(raw) - allowed or not {"name", "hidden", "default"}.intersection(raw):
                raise ValueError("set_layer accepts only a name, visibility or default change")
            edit = {"kind": kind, "layer_id": str(_uuid(raw.get("layer_id"), "layer_id"))}
            if "name" in raw:
                if not isinstance(raw["name"], str) or not 1 <= len(raw["name"].strip()) <= 80:
                    raise ValueError("layer name must be 1–80 characters")
                edit["name"] = raw["name"].strip()
            if "hidden" in raw:
                if not isinstance(raw["hidden"], bool):
                    raise ValueError("hidden must be a boolean")
                edit["hidden"] = raw["hidden"]
            if "default" in raw:
                if raw["default"] is not True:
                    raise ValueError("default can only be set to true on the chosen layer")
                edit["default"] = True
            clean.append(edit)
        elif kind == "set_camera":
            if set(raw) != {"kind", "focusX", "focusY", "zoom"}:
                raise ValueError("set_camera requires focusX, focusY and zoom")
            clean.append({
                "kind": kind,
                "focusX": _number(raw["focusX"], "focusX", minimum=-MAX_COORDINATE, maximum=MAX_COORDINATE),
                "focusY": _number(raw["focusY"], "focusY", minimum=-MAX_COORDINATE, maximum=MAX_COORDINATE),
                "zoom": _number(raw["zoom"], "zoom", minimum=0.02, maximum=8),
            })
        elif kind == "set_board_name":
            if set(raw) != {"kind", "name"} or not isinstance(raw["name"], str):
                raise ValueError("set_board_name requires a name")
            name = raw["name"].strip()
            if not 1 <= len(name) <= 200:
                raise ValueError("Board name must be 1–200 characters")
            clean.append({"kind": kind, "name": name})
        else:
            raise ValueError("Unsupported board presentation edit")
    node_ids = [edit["node_id"] for edit in clean if "node_id" in edit]
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("A canvas annotation may be edited only once per patch")
    edge_ids = [edit["edge_id"] for edit in clean if "edge_id" in edit]
    if len(edge_ids) != len(set(edge_ids)):
        raise ValueError("A connector may be deleted only once per patch")
    return clean


async def apply_board_presentation_patch(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    expected_board_revision: int,
    operations: list[dict[str, Any]],
    idempotency_key: str,
) -> dict[str, Any]:
    board_uuid = _uuid(board_id, "board_id")
    expected = _integer(expected_board_revision, "expected_board_revision")
    edits = validate_board_presentation_patch(operations)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await session.scalar(select(Board).where(
            Board.id == board_uuid,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ).with_for_update().execution_options(populate_existing=True))
        if board is None:
            raise ValueError("Board not found in this project")
        if board.revision != expected:
            raise ValueError(f"Board revision conflict: expected {expected}, current {board.revision}")

        layers = [dict(layer) for layer in (board.layers or [])]
        camera = dict(board.camera or {})
        board_name = board.name
        changed_nodes: list[CanvasNode] = []
        deleted_nodes: list[CanvasNode] = []
        deleted_edges: list[CanvasEdge] = []
        for edit in edits:
            kind = edit["kind"]
            if kind in {"edit_annotation", "delete_annotation"}:
                node = await session.scalar(select(CanvasNode).where(
                    CanvasNode.id == UUID(edit["node_id"]),
                    CanvasNode.board_id == board.id,
                    CanvasNode.deleted_at.is_(None),
                ).with_for_update())
                if node is None:
                    raise ValueError("Canvas annotation not found on this board")
                if node.revision != edit["expected_node_revision"]:
                    raise ValueError("Canvas annotation revision conflict")
                payload = node.payload or {}
                allowed_type = node.node_type in PRESENTATION_NODE_TYPES or (
                    kind == "delete_annotation" and node.node_type in DELETABLE_ANNOTATION_TYPES
                )
                if (node.model_object_id is not None or node.source_model_object_id is not None
                        or not allowed_type or node.locked
                        or node.parent_node_id is not None
                        or any(key.startswith("_costruct_mcp_") for key in payload)
                        or payload.get("modelObjectReference") is True):
                    raise ValueError("Only ordinary unlocked image and text annotations can be edited")
                has_child = await session.scalar(select(CanvasNode.id).where(
                    CanvasNode.parent_node_id == node.id,
                    CanvasNode.deleted_at.is_(None),
                ).limit(1))
                if has_child:
                    raise ValueError("Annotations with child content cannot be edited")
                if kind == "delete_annotation":
                    has_edge = await session.scalar(select(CanvasEdge.id).where(
                        CanvasEdge.board_id == board.id,
                        CanvasEdge.deleted_at.is_(None),
                        or_(CanvasEdge.source_node_id == node.id, CanvasEdge.target_node_id == node.id),
                    ).limit(1))
                    if has_edge or (node.payload or {}).get("contentLinks"):
                        raise ValueError("Remove annotation links and dependants before deletion")
                    deleted_nodes.append(node)
                    continue
                changes = {field: edit[field] for field in ("x", "y", "width", "height", "layer_index") if field in edit}
                if "layer_index" in changes and changes["layer_index"] >= max(1, len(layers)):
                    raise ValueError("Target layer does not exist")
                node_changed = False
                for field, value in changes.items():
                    if getattr(node, field) != value:
                        setattr(node, field, value)
                        node_changed = True
                if "text" in edit and (node.label or {}).get("text") != edit["text"]:
                    node.label = {**(node.label or {}), "text": edit["text"]}
                    node_changed = True
                if "font_size" in edit:
                    if node.node_type != "text":
                        raise ValueError("font_size is only supported for text annotations")
                    if (node.label or {}).get("fontSize") != edit["font_size"]:
                        node.label = {**(node.label or {}), "fontSize": edit["font_size"]}
                        node_changed = True
                if "text_align" in edit:
                    if node.node_type != "text":
                        raise ValueError("text_align is only supported for text annotations")
                    if (node.label or {}).get("textAlign") != edit["text_align"]:
                        node.label = {**(node.label or {}), "textAlign": edit["text_align"]}
                        node_changed = True
                if "decorative" in edit and payload.get("decorative") is not edit["decorative"]:
                    node.payload = {**payload, "decorative": edit["decorative"]}
                    node_changed = True
                if node_changed:
                    changed_nodes.append(node)
            elif kind == "edit_model_object_placement":
                node = await session.scalar(select(CanvasNode).where(
                    CanvasNode.id == UUID(edit["node_id"]),
                    CanvasNode.board_id == board.id,
                    CanvasNode.deleted_at.is_(None),
                ).with_for_update())
                if node is None:
                    raise ValueError("Model object placement not found on this board")
                if node.revision != edit["expected_node_revision"]:
                    raise ValueError("Model object placement revision conflict")
                payload = node.payload or {}
                if (node.node_type != "icon" or node.model_object_id is None
                        or payload.get("modelObjectReference") is not True
                        or node.source_model_object_id is not None or node.locked
                        or node.parent_node_id is not None):
                    raise ValueError("Only ordinary unlocked model object icon placements can be edited")
                changes = {field: edit[field] for field in ("x", "y", "width", "height", "layer_index") if field in edit}
                if "layer_index" in changes and changes["layer_index"] >= max(1, len(layers)):
                    raise ValueError("Target layer does not exist")
                node_changed = False
                for field, value in changes.items():
                    if getattr(node, field) != value:
                        setattr(node, field, value)
                        node_changed = True
                if "text" in edit and (node.label or {}).get("text") != edit["text"]:
                    node.label = {**(node.label or {}), "text": edit["text"]}
                    node_changed = True
                if "font_size" in edit and (node.label or {}).get("fontSize") != edit["font_size"]:
                    node.label = {**(node.label or {}), "fontSize": edit["font_size"]}
                    node_changed = True
                if "text_align" in edit and (node.label or {}).get("textAlign") != edit["text_align"]:
                    node.label = {**(node.label or {}), "textAlign": edit["text_align"]}
                    node_changed = True
                if node_changed:
                    changed_nodes.append(node)
            elif kind == "delete_connector":
                edge = await session.scalar(select(CanvasEdge).where(
                    CanvasEdge.id == UUID(edit["edge_id"]),
                    CanvasEdge.board_id == board.id,
                    CanvasEdge.deleted_at.is_(None),
                ).with_for_update())
                if edge is None:
                    raise ValueError("Connector not found on this board")
                if edge.revision != edit["expected_edge_revision"]:
                    raise ValueError("Connector revision conflict")
                style = edge.style or {}
                if any(style.get(marker) is True for marker in ("bpmnFlow", "dbmlRelationship", "hierarchyRelationship")):
                    raise ValueError("Structured BPMN, database and hierarchy connectors cannot be deleted as presentation connectors")
                deleted_edges.append(edge)
            elif kind == "set_layer":
                indexes = [index for index, layer in enumerate(layers) if layer.get("id") == edit["layer_id"]]
                if len(indexes) != 1:
                    raise ValueError("Layer not found on this board")
                layer = layers[indexes[0]]
                if "name" in edit:
                    layer["name"] = edit["name"]
                if "hidden" in edit:
                    if edit["hidden"]:
                        layer["hidden"] = True
                    else:
                        layer.pop("hidden", None)
                if edit.get("default"):
                    for candidate in layers:
                        candidate.pop("isDefault", None)
                    layer["isDefault"] = True
            elif kind == "set_camera":
                camera.update({
                    **{key: edit[key] for key in ("focusX", "focusY", "zoom")},
                    "panX": 0, "panY": 0, "pitch": math.pi / 2, "yaw": 0,
                })
            else:
                board_name = edit["name"]

        if board_name.casefold() != board.name.casefold():
            collision = await session.scalar(select(Board.id).where(
                Board.project_id == project_id,
                Board.id != board.id,
                Board.deleted_at.is_(None),
                func.lower(Board.name) == board_name.lower(),
            ).limit(1))
            if collision is not None:
                raise ValueError("Another board in this project already uses that name")

        if layers and not any(layer.get("hidden") is not True for layer in layers):
            raise ValueError("At least one layer must remain visible")
        if any(layer.get("isDefault") is True and layer.get("hidden") is True for layer in layers):
            raise ValueError("The opening layer must be visible")
        changed = bool(changed_nodes or deleted_nodes or deleted_edges or layers != (board.layers or []) or camera != (board.camera or {}) or board_name != board.name)
        if not changed:
            return {"boardId": str(board.id), "boardRevision": board.revision, "changedNodeIds": [], "deletedNodeIds": [], "_mcpNoOp": True}
        await claim_board_revision(session, board_id=board.id, project_id=project_id, expected_revision=expected)
        board.layers = layers
        board.camera = camera
        board.name = board_name
        for node in changed_nodes:
            node.revision += 1
        for node in deleted_nodes:
            node.deleted_at = datetime.now(timezone.utc)
            node.revision += 1
        for edge in deleted_edges:
            edge.deleted_at = datetime.now(timezone.utc)
            edge.revision += 1
        record_project_event(
            session, project_id=project_id, actor_id=user_id,
            event_type="mcp.board.presentation.updated", entity_type="board",
            entity_id=board.id, source="mcp", request_id=idempotency_key,
            data={"tokenId": str(token_id), "operations": [edit["kind"] for edit in edits]},
        )
        return {
            "boardId": str(board.id),
            "boardRevision": board.revision,
            "board": board_view(board),
            "changedNodes": [node_view(node) for node in changed_nodes],
            "changedNodeIds": [str(node.id) for node in changed_nodes],
            "deletedNodeIds": [str(node.id) for node in deleted_nodes],
            "deletedEdgeIds": [str(edge.id) for edge in deleted_edges],
        }

    return await write_mcp_mutation(
        project_id=project_id, user_id=user_id, token_id=token_id,
        operation="apply_board_presentation_patch", idempotency_key=idempotency_key,
        payload={"board_id": str(board_uuid), "expected_board_revision": expected, "operations": edits},
        mutation=mutate,
    )
