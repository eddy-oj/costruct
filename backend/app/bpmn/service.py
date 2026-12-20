from __future__ import annotations

from threading import RLock

from collections import OrderedDict
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import heapq
import json
import orjson
import time
from typing import Any, Literal, Mapping
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..canvas_placement import (
    CanvasPlacementPolicy,
    CanvasRect,
    resolve_board_placement,
)
from ..model_objects import create_model_object, unique_model_object_name, load_project_model_object_names
from ..immutable_json import _JsonObject, canonical_json_bytes, document_json_sha256, owned_json_snapshot
from ..models import BpmnDefinition, Board, CanvasEdge, CanvasNode, ModelObject, Project, User
from .agent_classification import (
    classification_only_agent_binding,
    classification_only_semantic_document,
)
from .layout import BpmnLayoutResult, layout_document
from .geometry_translation import translate_bpmn_document_geometry
from .element_edit import update_normative_lane_actor_bindings, validate_lane_actor_patch
from .normalization import BpmnNormalizationResult, normalize_role_lanes
from .normative_codec import (
    normative_import_catalog,
    normative_graph_equivalent,
    normative_semantic_graph_sha256,
    parse_bpmn_normative_document,
)
from .normative_operations import normative_authoring_graph_sha256
from .normative_document import MAX_NORMATIVE_PERSISTED_BYTES
from .compact_metadata import compact_normative_metadata
from .saved_schema_cache import saved_schema_validation_context
from .verified_persistence import remember_native_payload, NORMALIZED_OCCURRENCE_JSON
from .public_errors import truncate_utf8
from .schemas import (
    BpmnDomainError,
    BpmnFlowSpec,
    BpmnLaneSpec,
    BpmnMutationResult,
    BpmnNodeSpec,
    BpmnPoint,
    BpmnPoolSpec,
    BpmnProcessCreate,
    BpmnProcessDocument,
    BpmnProcessPatch,
    BpmnProcessSpec,
    BpmnValidationFinding,
    BpmnValidationReport,
    BpmnXmlValidationResult,
)
from .standard_import import (
    normative_native_projection_equivalent,
    normative_native_projection_payload,
    project_bpmn_normative_document,
)
from .validator import (
    CanvasEdgeSnapshot,
    CanvasNodeSnapshot,
    validate_canvas_state,
    validate_document,
    validate_projected_canvas_state,
)
from .xml_codec import BpmnCanonicalXml, parse_bpmn_document, semantic_document_sha256, serialize_bpmn_document
from .xml_validation import validate_bpmn_xml


BPMN_STRUCTURAL_TYPES = {"bpmnContainer", "bpmnPool", "bpmnLane"}
BPMN_CONTENT_TYPES = {
    "bpmnStartEvent", "bpmnTask", "bpmnSubProcess", "bpmnCallActivity",
    "bpmnIntermediateEvent", "bpmnBoundaryEvent", "bpmnEndEvent",
    "bpmnGateway", "bpmnDataObject", "bpmnDataStore", "bpmnDataInput",
    "bpmnDataOutput", "bpmnAnnotation", "bpmnGroup", "bpmnConversation",
    "bpmnSubConversation", "bpmnCallConversation",
}
BPMN_CONTROLS_ACCESS_ATTR = "bpmn_financial_controls_access"
BPMN_OPERATIONAL_PROFILE_ID = "costruct-bpmn-operational-authoring-v1"
_PERSISTED_DOCUMENT_CACHE_MAX = 4
_PERSISTED_DOCUMENT_CACHE: OrderedDict[
    tuple[str, int, str],
    tuple[float, BpmnProcessDocument],
] = OrderedDict()


@dataclass(frozen=True)
class BpmnValidatedProjection:
    """Reusable evidence for a candidate already validated by its caller."""

    document: BpmnProcessDocument
    pre_report: BpmnValidationReport
    layout: BpmnLayoutResult
    canonical: BpmnCanonicalXml
    xml_result: BpmnXmlValidationResult
    validation_evidence: dict[str, Any]
    post_report: BpmnValidationReport | None = None
    layout_checks_deferred: bool = False

# These are the fields owned by the BPMN graph/native projection.  Business
# metadata can also use a ``bpmn_`` prefix (for example financial controls),
# so prefix filtering would both corrupt that data and make it part of the
# canonical authority accidentally.
BPMN_CANONICAL_NODE_PAYLOAD_KEYS = frozenset({
    "bpmn_kind",
    "bpmn_semantic_key",
    "bpmn_process_container_id",
    "bpmn_profile",
    "bpmn_lane_id",
    "bpmn_task_type",
    "bpmn_gateway_type",
    "bpmn_event_definition",
    "bpmn_event_definitions",
    "bpmn_event_behavior",
    "bpmn_role",
    "bpmn_actor_binding",
    "bpmn_participant_binding",
    "bpmn_participant_name",
    "bpmn_process_view_binding",
    "bpmn_activity_execution_binding",
    "bpmn_agent_activity_binding",
    "bpmn_rank",
    "bpmn_event_reference",
    "bpmn_event_expression",
    "bpmn_timer_expression_type",
    "bpmn_parent_subprocess_key",
    "bpmn_io_owner_key",
    "bpmn_attached_to_key",
    "bpmn_cancel_activity",
    "bpmn_called_element",
    "bpmn_loop_characteristic",
    "bpmn_is_for_compensation",
    "bpmn_is_ad_hoc",
    "bpmn_is_transaction",
    "bpmn_triggered_by_event",
    "bpmn_data_state",
    "bpmn_collection",
    "bpmn_capacity",
    "bpmn_category_value",
    "bpmn_source_qname",
    "bpmn_source_xml_id",
    "bpmn_source_process_xml_id",
    "bpmn_semantic_occurrence_key",
    "bpmn_di_occurrence_key",
    "bpmn_participant_key",
    "bpmn_lane_inferred",
    "bpmn_parent_lane_key",
    "bpmn_owner_subprocess_key",
    "bpmn_conversation_type",
    "bpmn_parent_subconversation_key",
    "bpmn_participant_keys",
})
BPMN_CANONICAL_EDGE_STYLE_KEYS = frozenset({
    "bpmnFlow",
    "bpmnFlowKind",
    "bpmn_semantic_key",
    "bpmnCondition",
    "bpmnConditionLanguage",
    "bpmnDefaultFlow",
    "bpmnAssociationDirection",
    "bpmnActivityItemKey",
    "lineStyle",
})


def _canonical_node_payload(values: dict[str, Any] | None) -> dict[str, Any]:
    return {key: values[key] for key in BPMN_CANONICAL_NODE_PAYLOAD_KEYS.intersection(values or {})}


def _canonical_edge_style(values: dict[str, Any] | None) -> dict[str, Any]:
    return {key: values[key] for key in BPMN_CANONICAL_EDGE_STYLE_KEYS.intersection(values or {})}


_PERSISTED_DOCUMENT_CACHE_LOCK = RLock()


def _remember_persisted_document(key: tuple[str, int, str], now: float, document: BpmnProcessDocument) -> None:
    # Only the last successfully checked revision of each definition is useful
    # for live editing. Older revisions remain in durable version history;
    # retaining their decoded object graphs makes every full GC scan larger.
    # Do this after validation, so a rejected candidate cannot evict good data.
    with _PERSISTED_DOCUMENT_CACHE_LOCK:
        for previous in tuple(_PERSISTED_DOCUMENT_CACHE):
            if previous != key and previous[0] == key[0]:
                _PERSISTED_DOCUMENT_CACHE.pop(previous)
        _PERSISTED_DOCUMENT_CACHE[key] = (now, document)
        _PERSISTED_DOCUMENT_CACHE.move_to_end(key)
        while len(_PERSISTED_DOCUMENT_CACHE) > _PERSISTED_DOCUMENT_CACHE_MAX:
            _PERSISTED_DOCUMENT_CACHE.popitem(last=False)


def _cached_persisted_document(
    definition: BpmnDefinition,
    *,
    verified_document: BpmnProcessDocument | None = None,
    metadata_already_shared: bool = False,
) -> BpmnProcessDocument:
    key = (str(definition.id), definition.revision, document_json_sha256(definition.semantic_document))
    now = time.monotonic()
    if verified_document is not None:
        if not metadata_already_shared:
            compact_normative_metadata(verified_document.normative_document)
        remember_native_payload(verified_document, definition.semantic_document)
        _remember_persisted_document(key, now, verified_document)
        return verified_document
    with _PERSISTED_DOCUMENT_CACHE_LOCK:
        cached = _PERSISTED_DOCUMENT_CACHE.get(key)
        # The key includes the exact saved content and revision. Its age cannot
        # make it stale; bounded LRU eviction controls memory without turning a
        # pause between edits into a full graph parse on the next save.
        if cached is not None:
            _PERSISTED_DOCUMENT_CACHE.move_to_end(key)
            return cached[1]

    payload = classification_only_semantic_document(definition.semantic_document)
    if isinstance(definition.semantic_document, _JsonObject):
        # Saved snapshots already retain their canonical JSON. The JSON parser
        # runs the same model/graph validators without walking every protected
        # Python dictionary accessor in a large, cold occurrence graph. Legacy
        # classification normalization may replace the root; encode that view
        # rather than accidentally restoring the retired metadata field.
        document = BpmnProcessDocument.model_validate_json(
            canonical_json_bytes(payload), context=saved_schema_validation_context(),
        )
    else:
        document = BpmnProcessDocument.model_validate(payload)
    compact_normative_metadata(document.normative_document)
    remember_native_payload(document)
    _remember_persisted_document(key, now, document)
    return document


def _row_value(row: Any, field: str) -> Any:
    return row.get(field) if isinstance(row, dict) else getattr(row, field)


def _canonical_canvas_node_row(row: CanvasNode | dict[str, Any]) -> dict[str, Any]:
    label = _row_value(row, "label")
    return {
        "id": str(_row_value(row, "id")),
        "board_id": str(_row_value(row, "board_id")),
        "model_object_id": (
            str(_row_value(row, "model_object_id"))
            if _row_value(row, "model_object_id")
            else None
        ),
        "type": _row_value(row, "node_type"),
        "parent_id": (
            str(_row_value(row, "parent_node_id"))
            if _row_value(row, "parent_node_id")
            else None
        ),
        "x": _row_value(row, "x"),
        "y": _row_value(row, "y"),
        "width": _row_value(row, "width"),
        "height": _row_value(row, "height"),
        "lift": _row_value(row, "lift"),
        "sort_order": _row_value(row, "sort_order"),
        "label_text": (
            str(label["text"])
            if isinstance(label, dict) and label.get("text") is not None
            else None
        ),
        "payload": _canonical_node_payload(_row_value(row, "payload")),
    }


def _canonical_canvas_edge_row(row: CanvasEdge | dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(_row_value(row, "id")),
        "board_id": str(_row_value(row, "board_id")),
        "model_object_id": (
            str(_row_value(row, "model_object_id"))
            if _row_value(row, "model_object_id")
            else None
        ),
        "source_node_id": str(_row_value(row, "source_node_id")),
        "target_node_id": str(_row_value(row, "target_node_id")),
        "source": _row_value(row, "source") or {},
        "target": _row_value(row, "target") or {},
        "waypoints": _row_value(row, "waypoints") or [],
        "routing": _row_value(row, "routing"),
        "style": _canonical_edge_style(_row_value(row, "style")),
        "label": _row_value(row, "label") or "",
        "directed": _row_value(row, "directed"),
        "rewirable": _row_value(row, "rewirable"),
        "sort_order": _row_value(row, "sort_order"),
    }


def _canonical_model_object_row(row: ModelObject | dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(_row_value(row, "id")),
        "project_id": str(_row_value(row, "project_id")),
        "object_type": _row_value(row, "object_type"),
        "name": _row_value(row, "name"),
        "metadata": _canonical_node_payload(_row_value(row, "metadata_values")),
    }


def bpmn_canonical_persisted_projection(
    process: CanvasNode | dict[str, Any],
    nodes_by_key: dict[str, CanvasNode | dict[str, Any]],
    edges_by_key: dict[str, CanvasEdge | dict[str, Any]],
    model_objects_by_id: dict[UUID | str, ModelObject | dict[str, Any]],
) -> dict[str, Any]:
    """Return the exact graph-owned persisted row projection.

    Access controls, financial-control metadata, and presentation-only style
    fields deliberately remain outside this authority projection.
    """

    return {
        "process_id": str(_row_value(process, "id")),
        "nodes": [
            {"key": key, **_canonical_canvas_node_row(node)}
            for key, node in sorted(nodes_by_key.items())
        ],
        "edges": [
            {"key": key, **_canonical_canvas_edge_row(edge)}
            for key, edge in sorted(edges_by_key.items())
        ],
        "model_objects": [
            _canonical_model_object_row(item)
            for item in sorted(
                model_objects_by_id.values(),
                key=lambda value: str(_row_value(value, "id")),
            )
        ],
    }


def bpmn_canonical_version_projection(
    sections: dict[str, Any],
    live_projection: dict[str, Any],
) -> dict[str, Any]:
    """Rebuild one exact BPMN projection from an immutable version state.

    The related row set is discovered from the process root rather than copied
    from the live IDs, so unexpected historical BPMN descendants/flows are
    rejected instead of being silently ignored.
    """

    if not isinstance(sections, dict):
        raise TypeError("Version sections must be a mapping")
    version_nodes = sections.get("canvas_nodes")
    version_edges = sections.get("canvas_edges")
    version_models = sections.get("model_objects")
    if not all(
        isinstance(value, dict)
        for value in (version_nodes, version_edges, version_models)
    ):
        raise TypeError("Version BPMN row sections must be mappings")
    assert isinstance(version_nodes, dict)
    assert isinstance(version_edges, dict)
    assert isinstance(version_models, dict)
    process_id = str(live_projection["process_id"])
    if process_id not in version_nodes:
        raise KeyError(process_id)
    required_node_fields = {
        "id", "board_id", "model_object_id", "node_type", "parent_node_id",
        "x", "y", "width", "height", "lift", "sort_order", "label", "payload",
    }
    required_edge_fields = {
        "id", "board_id", "model_object_id", "source_node_id",
        "target_node_id", "source", "target", "waypoints", "routing", "style",
        "label", "directed", "rewirable", "sort_order",
    }
    required_model_fields = {
        "id", "project_id", "object_type", "name", "metadata_values",
    }
    if any(
        not isinstance(row, dict)
        or not required_node_fields.issubset(row)
        or not isinstance(row.get("payload"), dict)
        or not isinstance(row.get("label"), dict)
        for row in version_nodes.values()
    ) or any(
        not isinstance(row, dict)
        or not required_edge_fields.issubset(row)
        or not isinstance(row.get("source"), dict)
        or not isinstance(row.get("target"), dict)
        or not isinstance(row.get("waypoints"), list)
        or not isinstance(row.get("style"), dict)
        for row in version_edges.values()
    ) or any(
        not isinstance(row, dict)
        or not required_model_fields.issubset(row)
        or not isinstance(row.get("metadata_values"), dict)
        for row in version_models.values()
    ):
        raise TypeError("Version BPMN rows are malformed")
    related_ids = {process_id}
    changed = True
    while changed:
        changed = False
        for row_id, row in version_nodes.items():
            if row_id in related_ids or not isinstance(row, dict):
                continue
            payload = row.get("payload") or {}
            if (
                str(row.get("parent_node_id") or "") in related_ids
                or str(payload.get("bpmn_process_container_id") or "")
                == process_id
            ):
                related_ids.add(row_id)
                changed = True
    live_node_by_id = {item["id"]: item["key"] for item in live_projection["nodes"]}
    if related_ids != set(live_node_by_id):
        raise ValueError("The immutable version BPMN node set differs from live authority")
    incident_bpmn_edges = {
        row_id
        for row_id, row in version_edges.items()
        if isinstance(row, dict)
        and isinstance(row.get("style"), dict)
        and row["style"].get("bpmnFlow") is True
        and (
            str(row.get("source_node_id")) in related_ids
            or str(row.get("target_node_id")) in related_ids
        )
    }
    crossing_edges = {
        row_id
        for row_id in incident_bpmn_edges
        if not (
            str(version_edges[row_id].get("source_node_id")) in related_ids
            and str(version_edges[row_id].get("target_node_id")) in related_ids
        )
    }
    if crossing_edges:
        raise ValueError(
            "The immutable version contains a canonical BPMN flow crossing the process boundary"
        )
    related_edge_ids = incident_bpmn_edges
    live_edge_by_id = {item["id"]: item["key"] for item in live_projection["edges"]}
    if related_edge_ids != set(live_edge_by_id):
        raise ValueError("The immutable version BPMN edge set differs from live authority")
    model_ids = {
        str(row.get("model_object_id"))
        for row_id, row in version_nodes.items()
        if row_id in related_ids and isinstance(row, dict) and row.get("model_object_id")
    } | {
        str(row.get("model_object_id"))
        for row_id, row in version_edges.items()
        if row_id in related_edge_ids and isinstance(row, dict) and row.get("model_object_id")
    }
    live_model_ids = {item["id"] for item in live_projection["model_objects"]}
    if model_ids != live_model_ids:
        raise ValueError(
            "The immutable version BPMN catalogue-object set differs from live authority"
        )
    return bpmn_canonical_persisted_projection(
        version_nodes[process_id],
        {
            key: version_nodes[row_id]
            for row_id, key in live_node_by_id.items()
        },
        {
            key: version_edges[row_id]
            for row_id, key in live_edge_by_id.items()
        },
        {row_id: version_models[row_id] for row_id in model_ids},
    )


@dataclass(slots=True)
class _CanvasState:
    document: BpmnProcessDocument
    process: CanvasNode
    nodes_by_key: dict[str, CanvasNode]
    edges_by_key: dict[str, CanvasEdge]
    model_objects_by_id: dict[UUID, ModelObject | dict[str, Any]]
    definition: BpmnDefinition | None = None


def _node_style(node_type: str) -> dict[str, Any]:
    structural = node_type in BPMN_STRUCTURAL_TYPES
    border = "#28c76f" if node_type == "bpmnStartEvent" else "#f59e0b" if node_type == "bpmnGateway" else "#94a3b8" if node_type == "bpmnLane" else "#2647ff"
    return {
        "fill": "#09111f" if structural else "#15130e" if node_type == "bpmnAnnotation" else "#ffffff",
        "stroke": border,
        "textColor": "#e9e3d6" if structural or node_type == "bpmnAnnotation" else "#15130e",
        "headerFill": "#15130e",
    }


def _node_lift(node_type: str) -> int:
    return -3 if node_type == "bpmnContainer" else -2 if node_type == "bpmnPool" else -1 if node_type == "bpmnLane" else 0


def _node_label(node_type: str, name: str, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    structural = node_type in BPMN_STRUCTURAL_TYPES
    return {
        **(existing or {}),
        "text": name,
        "anchor": (existing or {}).get("anchor", "header" if structural else "inside"),
        "fontSize": (existing or {}).get("fontSize", 50 if node_type == "bpmnContainer" else 16),
    }


def _subtype_payload(node: BpmnNodeSpec) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if node.task_type:
        values["bpmn_task_type"] = node.task_type
    if node.gateway_type:
        values["bpmn_gateway_type"] = node.gateway_type
    if node.event_definition:
        values["bpmn_event_definition"] = node.event_definition
    if node.event_definitions:
        values["bpmn_event_definitions"] = [item.model_dump(mode="json") for item in node.event_definitions]
    if node.event_behavior:
        values["bpmn_event_behavior"] = node.event_behavior
    if node.role:
        values["bpmn_role"] = node.role
    if node.rank is not None:
        values["bpmn_rank"] = node.rank
    if node.event_reference:
        values["bpmn_event_reference"] = node.event_reference
    if node.event_expression:
        values["bpmn_event_expression"] = node.event_expression
        values["bpmn_timer_expression_type"] = node.timer_expression_type
    if node.parent_subprocess_key:
        values["bpmn_parent_subprocess_key"] = node.parent_subprocess_key
    if node.io_owner_key:
        values["bpmn_io_owner_key"] = node.io_owner_key
    if node.attached_to_key:
        values["bpmn_attached_to_key"] = node.attached_to_key
        values["bpmn_cancel_activity"] = node.cancel_activity
    if node.called_element:
        values["bpmn_called_element"] = node.called_element
    if node.loop_characteristic != "none":
        values["bpmn_loop_characteristic"] = node.loop_characteristic
    if node.is_for_compensation:
        values["bpmn_is_for_compensation"] = True
    if node.is_ad_hoc:
        values["bpmn_is_ad_hoc"] = True
    if node.is_transaction:
        values["bpmn_is_transaction"] = True
    if node.triggered_by_event is not None:
        values["bpmn_triggered_by_event"] = node.triggered_by_event
    if node.data_state:
        values["bpmn_data_state"] = node.data_state
    if node.collection:
        values["bpmn_collection"] = True
    if node.capacity is not None:
        values["bpmn_capacity"] = node.capacity
    if node.category_value:
        values["bpmn_category_value"] = node.category_value
    if node.execution_binding is not None:
        values["bpmn_activity_execution_binding"] = node.execution_binding.model_dump(mode="json")
    if node.agent_binding is not None:
        values["bpmn_agent_activity_binding"] = node.agent_binding.model_dump(mode="json")
    return values


def _generic_normative_payload(document: BpmnProcessDocument, key: str) -> dict[str, Any]:
    """Expose stable source identity on generic vendor canvas projections."""

    normative = document.normative_document
    if normative is None:
        return {}
    bindings = [
        item for item in document.normative_projection_bindings
        if item.native_key == key
    ]
    semantic_binding = next((item for item in bindings if item.native_kind == "node"), None)
    if semantic_binding is None:
        return {}
    by_key = {item.key: item for item in normative.occurrences}
    occurrence = by_key.get(semantic_binding.occurrence_key)
    if occurrence is None or occurrence.name.namespace == "http://www.omg.org/spec/BPMN/20100524/MODEL":
        return {}
    owner = occurrence
    while owner.parent_key is not None:
        owner = by_key[owner.parent_key]
        if owner.name.clark_name == "{http://www.omg.org/spec/BPMN/20100524/MODEL}process":
            break
    di_binding = next((item for item in bindings if item.native_kind == "shape"), None)
    return {
        "bpmn_source_qname": occurrence.name.clark_name,
        "bpmn_source_xml_id": occurrence.xml_id,
        "bpmn_source_process_xml_id": owner.xml_id if owner.name.local_name == "process" else None,
        "bpmn_semantic_occurrence_key": occurrence.key,
        "bpmn_di_occurrence_key": di_binding.occurrence_key if di_binding is not None else None,
    }


def _semantic_payload(
    *,
    key: str,
    node_type: str,
    process_id: UUID,
    lane_id: UUID | None = None,
    existing: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        **(existing or {}),
        **(extra or {}),
        "bpmn_kind": node_type.removeprefix("bpmn")[:1].lower() + node_type.removeprefix("bpmn")[1:],
        "bpmn_semantic_key": key,
        "bpmn_process_container_id": str(process_id),
        "bpmn_profile": BPMN_OPERATIONAL_PROFILE_ID,
        **({"bpmn_lane_id": str(lane_id)} if lane_id else {}),
    }


def _flow_style(flow: BpmnFlowSpec, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    style = {
        **(existing or {}),
        "stroke": (existing or {}).get("stroke", "#e9e3d6"),
        "strokeWidth": (existing or {}).get("strokeWidth", 2),
        "bpmnFlow": True,
        "bpmnFlowKind": flow.flow_kind,
        "bpmn_semantic_key": flow.key,
        "bpmnCondition": flow.condition,
        "bpmnConditionLanguage": flow.condition_language,
        "bpmnDefaultFlow": flow.is_default,
        "bpmnAssociationDirection": flow.association_direction,
        "bpmnActivityItemKey": flow.activity_item_key,
    }
    if flow.flow_kind == "message":
        style["lineStyle"] = "dashed"
    elif flow.flow_kind in {"association", "data_input", "data_output"}:
        style["lineStyle"] = "dotted"
    else:
        style.pop("lineStyle", None)
    return style


async def _locked_board_and_actor(
    session: AsyncSession,
    *,
    project_id: UUID,
    board_id: UUID,
    user_id: UUID,
    expected_revision: int | None,
    include_deleted_board: bool = False,
) -> tuple[Board, User]:
    predicates = [Board.id == board_id, Board.project_id == project_id]
    if not include_deleted_board:
        predicates.append(Board.deleted_at.is_(None))
    board = await session.scalar(select(Board).where(*predicates).with_for_update())
    if not board:
        raise BpmnDomainError("board_not_found", "The BPMN board was not found in this project")
    if expected_revision is not None and board.revision != expected_revision:
        raise BpmnDomainError(
            "stale_board_revision",
            f"The BPMN operation expected board revision {expected_revision}, but the current revision is {board.revision}",
        )
    actor = await session.get(User, user_id)
    if not actor or not actor.is_active:
        raise BpmnDomainError("actor_inactive", "The BPMN operation creator is no longer active")
    return board, actor


def _require_process_access(process: CanvasNode, user_id: UUID) -> None:
    access = (process.payload or {}).get(BPMN_CONTROLS_ACCESS_ATTR)
    if not isinstance(access, dict) or not bool(access.get("enabled")):
        return
    authorized = {str(value) for value in access.get("authorized_user_ids", []) if value}
    if str(user_id) not in authorized:
        raise BpmnDomainError("bpmn_control_access_denied", "The user is not authorized to edit this governed BPMN process")


def _raise_if_invalid(report, *, code: str) -> None:
    if report.valid:
        return
    errors = [item for item in report.findings if item.severity == "error"]
    samples = [truncate_utf8(item.message, 512) for item in errors[:8]]
    messages = "; ".join(samples)
    if len(errors) > len(samples):
        messages += f"; … {len(errors) - len(samples)} additional errors"
    raise BpmnDomainError(code, messages or "BPMN validation failed", report=report)


ValidationFindingIdentity = tuple[str, tuple[str, ...]]


def _validation_finding_identity(
    finding: BpmnValidationFinding,
) -> ValidationFindingIdentity:
    return finding.code, tuple(finding.element_refs)


def _accepted_findings_as_warnings(
    report,
    accepted_codes: Collection[str] = (),
    accepted_findings: Collection[ValidationFindingIdentity] = (),
):
    """Downgrade explicitly accepted import diagnostics without hiding them."""

    accepted = set(accepted_codes)
    accepted_identities = set(accepted_findings)
    if not accepted and not accepted_identities:
        return report
    findings = [
        item.model_copy(update={"severity": "warning"})
        if item.severity == "error" and (
            item.code in accepted
            or _validation_finding_identity(item) in accepted_identities
        )
        else item
        for item in report.findings
    ]
    error_count = sum(item.severity == "error" for item in findings)
    warning_count = sum(item.severity == "warning" for item in findings)
    return report.model_copy(update={
        "valid": error_count == 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "findings": findings,
    })


def _canonical_validation_evidence(document, canonical, layout, xml_result, *, _parsed_xml=None) -> dict[str, Any]:
    normative = canonical.semantic_document.normative_document
    if _parsed_xml is not None and normative is None:
        raise BpmnDomainError("bpmn_semantic_round_trip_failed", "A strict XML parse proof requires normative authority")
    projection_sha256: str | None = None
    if normative is not None:
        catalog = [
            {
                "namespace": item.namespace,
                "location": item.location,
                "xml": item.validated_xml,
            }
            for item in normative.import_receipts
        ]
        if _parsed_xml is not None:
            from .verified_xml import VerifiedNormativeXml
            if not isinstance(_parsed_xml,VerifiedNormativeXml) or not _parsed_xml.matches(canonical.xml):
                raise BpmnDomainError("bpmn_semantic_round_trip_failed", "The checked XML or parsed graph changed before canonical persistence")
            decoded_normative = _parsed_xml.document
        else:
            decoded_normative = parse_bpmn_normative_document(
                canonical.xml, import_catalog=catalog,
            )
        parsed_sha256 = normative_semantic_graph_sha256(decoded_normative)
        round_trip_passed = bool(
            parsed_sha256 == canonical.semantic_sha256
            and normative_graph_equivalent(normative, decoded_normative)
        )
        selection = canonical.semantic_document.normative_projection_selection
        if selection is None:
            round_trip_passed = False
        else:
            round_trip_passed = bool(
                round_trip_passed
                and normative_native_projection_equivalent(
                    canonical.semantic_document,
                    document,
                )
            )
            projection_payload = normative_native_projection_payload(document)
            projection_sha256 = hashlib.sha256(
                json.dumps(
                    projection_payload,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
    else:
        decoded = parse_bpmn_document(canonical.xml)
        parsed_sha256 = semantic_document_sha256(decoded)
        round_trip_passed = bool(
            parsed_sha256 == canonical.semantic_sha256
            and decoded.model_dump(mode="json") == canonical.document.model_dump(mode="json")
        )
    if not round_trip_passed:
        raise BpmnDomainError(
            "bpmn_semantic_round_trip_failed",
            "Canonical BPMN XML did not decode to the exact native semantic document",
        )
    di_error_codes = {
        item.code
        for item in xml_result.report.findings
        if item.severity == "error"
        and (item.code.startswith("di_") or item.code == "flow_di_missing")
    }
    semantic_round_trip: dict[str, object] = {
        "passed": True,
        "semantic_sha256": canonical.semantic_sha256,
        "parsed_sha256": parsed_sha256,
    }
    if projection_sha256 is not None:
        semantic_round_trip["native_projection_sha256"] = projection_sha256
    return {
        "di_validation": {
            "passed": not di_error_codes,
            "shape_count": len(layout.nodes) + len(layout.participants),
            "edge_count": len(layout.flows) + len(layout.conversation_links),
            "error_codes": sorted(di_error_codes),
            "sha256": canonical.diagram_sha256,
        },
        "semantic_round_trip": semantic_round_trip,
    }


def _ordered_content_nodes(document: BpmnProcessDocument) -> list[BpmnNodeSpec]:
    """Parents precede subprocess children; boundary events follow attachments."""

    nodes = {node.key: node for node in document.nodes}

    def depth(node: BpmnNodeSpec) -> tuple[int, int, str]:
        value = 0
        cursor = node
        seen: set[str] = set()
        while cursor.parent_subprocess_key and cursor.parent_subprocess_key in nodes and cursor.parent_subprocess_key not in seen:
            seen.add(cursor.parent_subprocess_key)
            value += 1
            cursor = nodes[cursor.parent_subprocess_key]
        return value, 1 if node.node_type == "bpmnBoundaryEvent" else 0, node.key

    return sorted(document.nodes, key=depth)


def _ordered_lanes(document: BpmnProcessDocument) -> list[BpmnLaneSpec]:
    lanes = {lane.key: lane for lane in document.lanes}

    def depth(lane: BpmnLaneSpec) -> tuple[str, int, int, str]:
        value = 0
        cursor = lane
        seen: set[str] = set()
        while cursor.parent_lane_key and cursor.parent_lane_key in lanes and cursor.parent_lane_key not in seen:
            seen.add(cursor.parent_lane_key)
            value += 1
            cursor = lanes[cursor.parent_lane_key]
        participant = cursor.pool_key or ""
        return f"{participant}:{cursor.owner_subprocess_key or ''}", value, lane.order, lane.key

    return sorted(document.lanes, key=depth)


def _lane_owner_subprocess(document: BpmnProcessDocument, lane_key: str) -> str | None:
    lanes = {lane.key: lane for lane in document.lanes}
    lane = lanes.get(lane_key)
    seen: set[str] = set()
    while lane and lane.key not in seen:
        seen.add(lane.key)
        if lane.owner_subprocess_key:
            return lane.owner_subprocess_key
        lane = lanes.get(lane.parent_lane_key or "")
    return None


def _canvas_parent_key(document: BpmnProcessDocument, node: BpmnNodeSpec) -> str:
    if node.node_type == "bpmnBoundaryEvent":
        return node.attached_to_key or document.process.key
    if node.lane_key and _lane_owner_subprocess(document, node.lane_key) == node.parent_subprocess_key:
        return node.lane_key
    return node.parent_subprocess_key or node.lane_key or node.pool_key or document.process.key


def _ordered_canvas_elements(
    document: BpmnProcessDocument,
) -> list[tuple[str, BpmnLaneSpec | BpmnNodeSpec]]:
    """Order parents before children without rescanning every remaining node."""

    pending = {}
    children = {}
    available = {document.process.key, *[pool.key for pool in document.pools]}
    ready = []
    fallback = []
    for kind, items in (("lane", document.lanes), ("node", document.nodes)):
        for item in items:
            priority = (0, item.order, item.key) if kind == "lane" else (1, item.rank or 0, item.key)
            token = (priority, kind, item.key)
            pending[(kind, item.key)] = item
            heapq.heappush(fallback, token)
            parent = (item.parent_lane_key or item.owner_subprocess_key or item.pool_key or document.process.key) if kind == "lane" else _canvas_parent_key(document, item)
            if parent in available:
                heapq.heappush(ready, token)
            else:
                children.setdefault(parent, []).append(token)
    result = []
    while pending:
        queue = ready if ready else fallback
        _priority, kind, key = heapq.heappop(queue)
        item = pending.pop((kind, key), None)
        if item is None:
            continue
        result.append((kind, item))
        if key not in available:
            available.add(key)
            for child in children.pop(key, []):
                heapq.heappush(ready, child)
    return result


def _conversation_canvas_type(conversation_type: str) -> str:
    return {
        "conversation": "bpmnConversation",
        "subConversation": "bpmnSubConversation",
        "callConversation": "bpmnCallConversation",
    }[conversation_type]


def _ordered_conversations(document: BpmnProcessDocument):
    pending = {item.key: item for item in document.conversations}
    available: set[str] = set()
    result = []
    while pending:
        ready = sorted(
            (
                item for item in pending.values()
                if item.parent_subconversation_key is None
                or item.parent_subconversation_key in available
            ),
            key=lambda item: item.key,
        )
        if not ready:
            ready = sorted(pending.values(), key=lambda item: item.key)
        item = ready[0]
        result.append(item)
        available.add(item.key)
        pending.pop(item.key)
    return result


async def create_bpmn_process_v2(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    command: BpmnProcessCreate,
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
    requested_anchor: tuple[float, float] | None = None,
    accepted_validation_codes: Collection[str] = (),
) -> BpmnMutationResult:
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
    )
    if project is None:
        raise BpmnDomainError("project_not_found", "The BPMN project was not found")
    board, _actor = await _locked_board_and_actor(
        session,
        project_id=project_id,
        board_id=command.board_id,
        user_id=user_id,
        expected_revision=command.expected_board_revision,
    )
    normalized = normalize_role_lanes(command.document)
    pre_report = validate_document(normalized.document, additional_findings=normalized.findings)
    _raise_if_invalid(pre_report, code="bpmn_pre_validation_failed")
    layout = layout_document(normalized.document)
    geometries = [*layout.nodes.values(), *layout.participants.values()]
    left = min(item.x for item in geometries)
    top = min(item.y for item in geometries)
    right = max(item.x + item.width for item in geometries)
    bottom = max(item.y + item.height for item in geometries)
    placement = await resolve_board_placement(
        session,
        board,
        CanvasRect(left, top, right - left, bottom - top),
        policy=placement_policy,
        requested_anchor=(
            requested_anchor
            if placement_policy == CanvasPlacementPolicy.AVOID_OVERLAP
            else (left, top)
        ),
    )
    if placement.moved:
        normalized = BpmnNormalizationResult(
            document=translate_bpmn_document_geometry(
                normalized.document,
                dx=placement.dx,
                dy=placement.dy,
            ),
            inferred_lane_keys=normalized.inferred_lane_keys,
            findings=normalized.findings,
        )
        pre_report = validate_document(normalized.document, additional_findings=normalized.findings)
        _raise_if_invalid(pre_report, code="bpmn_pre_validation_failed")
        layout = layout_document(normalized.document)

    created_nodes: list[UUID] = []
    created_edges: list[UUID] = []
    async with session.begin_nested():
        process_id = uuid4()
        process_title = (
            normalized.document.process.process_element_name
            or normalized.document.process.name
        )
        node_order = int(await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
        )) or 0)
        edge_order = int(await session.scalar(select(func.count()).select_from(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        )) or 0)
        nodes_by_key: dict[str, CanvasNode] = {}

        process_object = await create_model_object(
            session,
            project_id=project_id,
            object_type="bpmnContainer",
            name=process_title,
            metadata_values={"bpmn_semantic_key": normalized.document.process.key, "bpmn_profile": BPMN_OPERATIONAL_PROFILE_ID},
        )
        process_geometry = layout.nodes[normalized.document.process.key]
        process = CanvasNode(
            id=process_id,
            model_object_id=process_object.id,
            board_id=board.id,
            node_type="bpmnContainer",
            x=process_geometry.x,
            y=process_geometry.y,
            width=process_geometry.width,
            height=process_geometry.height,
            style=_node_style("bpmnContainer"),
            # ModelObject catalogue names are project-wide unique and may gain
            # a suffix when the same BPMN label is imported more than once.
            # Canvas labels remain the exact authoritative BPMN projection.
            # A collaboration's participant name describes who takes part. The
            # process element name describes which manual or assisted journey
            # this canvas container represents. Keep the participant in the
            # canonical BPMN definition and show the process name on the board.
            label=_node_label("bpmnContainer", process_title),
            lift=-3,
            payload=_semantic_payload(
                key=normalized.document.process.key,
                node_type="bpmnContainer",
                process_id=process_id,
                extra={
                    BPMN_CONTROLS_ACCESS_ATTR: {"enabled": False, "authorized_user_ids": []},
                    "bpmn_participant_binding": (
                        normalized.document.process.participant_binding.model_dump(mode="json")
                        if normalized.document.process.participant_binding is not None
                        else None
                    ),
                    "bpmn_participant_name": (
                        normalized.document.process.primary_participant_name
                    ),
                    "bpmn_process_view_binding": (
                        normalized.document.process.view_binding.model_dump(mode="json")
                        if normalized.document.process.view_binding is not None
                        else None
                    ),
                    "bpmn_process_catalogue_binding": (
                        normalized.document.process.catalogue_binding.model_dump(mode="json")
                        if normalized.document.process.catalogue_binding is not None
                        else None
                    ),
                },
            ),
            sort_order=node_order,
        )
        session.add(process)
        nodes_by_key[normalized.document.process.key] = process
        created_nodes.append(process.id)
        await session.flush()

        for offset, pool_spec in enumerate(sorted(normalized.document.pools, key=lambda item: (item.order, item.key)), start=1):
            geometry = layout.nodes[pool_spec.key]
            item = await _new_node(
                session,
                project_id=project_id,
                board_id=board.id,
                process_id=process_id,
                semantic_key=pool_spec.key,
                node_type="bpmnPool",
                name=pool_spec.name,
                geometry=geometry,
                parent_id=process_id,
                lane_id=None,
                layer_index=process.layer_index,
                sort_order=node_order + offset,
                extra_payload={
                    "bpmn_participant_key": pool_spec.key,
                    "bpmn_participant_binding": (
                        pool_spec.participant_binding.model_dump(mode="json")
                        if pool_spec.participant_binding is not None else None
                    ),
                },
            )
            nodes_by_key[pool_spec.key] = item
            created_nodes.append(item.id)
        await session.flush()

        element_offset = 1 + len(normalized.document.pools)
        for offset, (kind, spec) in enumerate(
            _ordered_canvas_elements(normalized.document), start=element_offset,
        ):
            if kind == "lane":
                lane_spec = spec
                assert isinstance(lane_spec, BpmnLaneSpec)
                parent_key = (
                    lane_spec.parent_lane_key
                    or lane_spec.owner_subprocess_key
                    or lane_spec.pool_key
                    or normalized.document.process.key
                )
                item = await _new_node(
                    session,
                    project_id=project_id,
                    board_id=board.id,
                    process_id=process_id,
                    semantic_key=lane_spec.key,
                    node_type="bpmnLane",
                    name=lane_spec.name,
                    geometry=layout.nodes[lane_spec.key],
                    parent_id=nodes_by_key[parent_key].id,
                    lane_id=None,
                    layer_index=process.layer_index,
                    sort_order=node_order + offset,
                    extra_payload={
                        "bpmn_role": lane_spec.role,
                        "bpmn_actor_binding": (
                            lane_spec.actor_binding.model_dump(mode="json")
                            if lane_spec.actor_binding is not None
                            else None
                        ),
                        "bpmn_lane_inferred": lane_spec.inferred,
                        "bpmn_parent_lane_key": lane_spec.parent_lane_key,
                        "bpmn_owner_subprocess_key": lane_spec.owner_subprocess_key,
                    },
                )
            else:
                node_spec = spec
                assert isinstance(node_spec, BpmnNodeSpec)
                lane = nodes_by_key.get(node_spec.lane_key) if node_spec.lane_key else None
                item = await _new_node(
                    session,
                    project_id=project_id,
                    board_id=board.id,
                    process_id=process_id,
                    semantic_key=node_spec.key,
                    node_type=node_spec.node_type,
                    name=node_spec.name,
                    geometry=layout.nodes[node_spec.key],
                    parent_id=nodes_by_key[_canvas_parent_key(normalized.document, node_spec)].id,
                    lane_id=lane.id if lane else None,
                    layer_index=process.layer_index,
                    sort_order=node_order + offset,
                    extra_payload={
                        **_subtype_payload(node_spec),
                        **_generic_normative_payload(normalized.document, node_spec.key),
                    },
                )
            nodes_by_key[spec.key] = item
            created_nodes.append(item.id)
            await session.flush()

        conversation_offset = element_offset + len(normalized.document.lanes) + len(normalized.document.nodes)
        for offset, conversation in enumerate(_ordered_conversations(normalized.document), start=conversation_offset):
            node_type = _conversation_canvas_type(conversation.conversation_type)
            item = await _new_node(
                session,
                project_id=project_id,
                board_id=board.id,
                process_id=process_id,
                semantic_key=conversation.key,
                node_type=node_type,
                name=conversation.name,
                geometry=layout.nodes[conversation.key],
                parent_id=process_id,
                lane_id=None,
                layer_index=process.layer_index,
                sort_order=node_order + offset,
                extra_payload={
                    "bpmn_conversation_type": conversation.conversation_type,
                    "bpmn_parent_subconversation_key": conversation.parent_subconversation_key,
                    "bpmn_participant_keys": conversation.participant_keys,
                },
            )
            nodes_by_key[conversation.key] = item
            created_nodes.append(item.id)
        await session.flush()

        edges_by_key: dict[str, CanvasEdge] = {}
        for offset, flow in enumerate(normalized.document.flows):
            edge = _new_edge(
                board_id=board.id,
                flow=flow,
                layout=layout,
                source_id=nodes_by_key[flow.source_key].id,
                target_id=nodes_by_key[flow.target_key].id,
                sort_order=edge_order + offset,
            )
            session.add(edge)
            edges_by_key[flow.key] = edge
            created_edges.append(edge.id)
        conversation_edge_offset = len(normalized.document.flows)
        for offset, link in enumerate(sorted(normalized.document.conversation_links, key=lambda item: item.key), start=conversation_edge_offset):
            route = layout.conversation_links[link.key]
            edge = _new_routed_edge(
                board_id=board.id,
                semantic_key=link.key,
                flow_kind="conversation_link",
                label="",
                route=route,
                source_id=nodes_by_key[link.participant_key].id,
                target_id=nodes_by_key[link.conversation_key].id,
                sort_order=edge_order + offset,
                directed=False,
                source_point=(
                    (route.source_point.x, route.source_point.y)
                    if route.source_point is not None
                    else _layout_endpoint_point(
                        layout.participants[link.participant_key],
                        route.source_port,
                        route.source_offset,
                    )
                ),
                target_point=(
                    (route.target_point.x, route.target_point.y)
                    if route.target_point is not None
                    else _layout_endpoint_point(
                        layout.nodes[link.conversation_key],
                        route.target_port,
                        route.target_offset,
                    )
                ),
            )
            session.add(edge)
            edges_by_key[link.key] = edge
            created_edges.append(edge.id)
        board.revision += 1
        await session.flush()
        model_objects_by_id = await _load_bpmn_model_objects(
            session,
            nodes=list(nodes_by_key.values()),
            edges=list(edges_by_key.values()),
            lock=False,
        )
        post_report = _accepted_findings_as_warnings(
            _post_report(normalized.document, process, nodes_by_key, edges_by_key),
            accepted_validation_codes,
        )
        _raise_if_invalid(post_report, code="bpmn_post_validation_failed")
        canonical = serialize_bpmn_document(normalized.document, layout)
        import_catalog = (
            normative_import_catalog(normalized.document.normative_document)
            if normalized.document.normative_document is not None
            else None
        )
        xml_result = validate_bpmn_xml(
            canonical.xml,
            import_catalog=import_catalog,
            normative_authority=normalized.document.normative_document is not None,
        )
        xml_report = _accepted_findings_as_warnings(
            xml_result.report,
            accepted_validation_codes,
        )
        _raise_if_invalid(xml_report, code="bpmn_xml_validation_failed")
        validation_evidence = _canonical_validation_evidence(
            normalized.document, canonical, layout, xml_result,
        )
        definition = BpmnDefinition(
            project_id=project_id,
            process_model_object_id=process_object.id,
            standard_version="2.0.2",
            conformance_class="process_modeling",
            revision=1,
            semantic_document=canonical.semantic_document.model_dump(mode="json"),
            canonical_xml=canonical.xml,
            validation_report={
                "normative_json_encoding": NORMALIZED_OCCURRENCE_JSON,
                "pre_validation": pre_report.model_dump(mode="json"),
                "post_validation": post_report.model_dump(mode="json"),
                "xml_validation": xml_report.model_dump(mode="json"),
                "semantic_sha256": canonical.semantic_sha256,
                **(
                    {"normative_authoring_graph_sha256": normative_authoring_graph_sha256(normalized.document.normative_document)}
                    if normalized.document.normative_document is not None
                    else {}
                ),
                "xsd_validation": {
                    "performed": xml_result.xsd_validation_performed,
                    "validator": xml_result.xsd_validator,
                    "normative_schema_url": xml_result.normative_schema_url,
                },
                "canvas_state": bpmn_canvas_validation_evidence(
                    board=board,
                    process=process,
                    nodes_by_key=nodes_by_key,
                    edges_by_key=edges_by_key,
                    model_objects_by_id=model_objects_by_id,
                ),
                **validation_evidence,
            },
            updated_by_id=user_id,
        )
        session.add(definition)
        await session.flush()

    return BpmnMutationResult(
        operation="create",
        board_id=board.id,
        process_id=process_id,
        board_revision=board.revision,
        definition_id=definition.id,
        definition_revision=definition.revision,
        semantic_sha256=canonical.semantic_sha256,
        created_node_ids=created_nodes,
        created_edge_ids=created_edges,
        inferred_lane_keys=list(normalized.inferred_lane_keys),
        pre_validation=pre_report,
        post_validation=post_report,
        xml_validation=xml_report,
        document=normalized.document,
        placement=placement.as_dict(),
    )


async def _new_node(
    session: AsyncSession,
    *,
    project_id: UUID,
    board_id: UUID,
    process_id: UUID,
    semantic_key: str,
    node_type: str,
    name: str,
    geometry,
    parent_id: UUID,
    lane_id: UUID | None,
    layer_index: int,
    sort_order: int,
    extra_payload: dict[str, Any],
) -> CanvasNode:
    metadata = {"bpmn_semantic_key": semantic_key, "bpmn_profile": BPMN_OPERATIONAL_PROFILE_ID, **{key: value for key, value in extra_payload.items() if value is not None}}
    model_object = await create_model_object(
        session,
        project_id=project_id,
        object_type=node_type,
        name=name,
        metadata_values=metadata,
    )
    node = CanvasNode(
        id=uuid4(),
        model_object_id=model_object.id,
        board_id=board_id,
        node_type=node_type,
        x=geometry.x,
        y=geometry.y,
        width=geometry.width,
        height=geometry.height,
        style=_node_style(node_type),
        # Keep the semantic BPMN label independent from the project-wide
        # unique ModelObject catalogue name.
        label=_node_label(node_type, name),
        lift=_node_lift(node_type),
        parent_node_id=parent_id,
        layer_index=layer_index,
        payload=_semantic_payload(
            key=semantic_key,
            node_type=node_type,
            process_id=process_id,
            lane_id=lane_id,
            extra={key: value for key, value in extra_payload.items() if value is not None},
        ),
        sort_order=sort_order,
    )
    session.add(node)
    return node


def _new_edge(
    *,
    board_id: UUID,
    flow: BpmnFlowSpec,
    layout: BpmnLayoutResult,
    source_id: UUID,
    target_id: UUID,
    sort_order: int,
    edge_id: UUID | None = None,
) -> CanvasEdge:
    route = layout.flows[flow.key]
    edge = _new_routed_edge(
        board_id=board_id,
        semantic_key=flow.key,
        flow_kind=flow.flow_kind,
        label=flow.name,
        route=route,
        source_id=source_id,
        target_id=target_id,
        sort_order=sort_order,
        directed=flow.flow_kind != "association" or flow.association_direction != "none",
        edge_id=edge_id,
        source_point=(
            (route.source_point.x, route.source_point.y)
            if route.source_point is not None else None
        ),
        target_point=(
            (route.target_point.x, route.target_point.y)
            if route.target_point is not None else None
        ),
    )
    edge.style = _flow_style(flow)
    return edge


def _endpoint_anchor_offset(endpoint: Any) -> float:
    if not isinstance(endpoint, dict):
        return 0.5
    value = endpoint.get("offset", 0.5)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.5
    normalized = float(value)
    return normalized if normalized in {0.25, 0.5, 0.75} else 0.5


def _layout_endpoint_point(
    geometry,
    port: str,
    offset: float = 0.5,
) -> tuple[float, float]:
    if port == "left":
        return geometry.x, geometry.y + geometry.height * offset
    if port == "right":
        return geometry.x + geometry.width, geometry.y + geometry.height * offset
    if port == "top":
        return geometry.x + geometry.width * offset, geometry.y
    return geometry.x + geometry.width * offset, geometry.y + geometry.height


def _new_routed_edge(
    *,
    board_id: UUID,
    semantic_key: str,
    flow_kind: str,
    label: str,
    route,
    source_id: UUID,
    target_id: UUID,
    sort_order: int,
    directed: bool,
    edge_id: UUID | None = None,
    source_point: tuple[float, float] | None = None,
    target_point: tuple[float, float] | None = None,
) -> CanvasEdge:
    return CanvasEdge(
        id=edge_id or uuid4(),
        model_object_id=None,
        board_id=board_id,
        source_node_id=source_id,
        target_node_id=target_id,
        source={
            "port": route.source_port,
            "offset": route.source_offset,
            **({"x": source_point[0], "y": source_point[1]} if source_point else {}),
        },
        target={
            "port": route.target_port,
            "offset": route.target_offset,
            **({"x": target_point[0], "y": target_point[1]} if target_point else {}),
        },
        waypoints=[point.model_dump() for point in route.waypoints],
        routing=route.routing,
        style={
            "stroke": "#e9e3d6",
            "strokeWidth": 2,
            "bpmnFlow": True,
            "bpmnFlowKind": flow_kind,
            "bpmn_semantic_key": semantic_key,
            **({"lineStyle": "dashed"} if flow_kind in {"message", "conversation_link"} else {}),
        },
        label=label,
        directed=directed,
        rewirable=True,
        sort_order=sort_order,
    )


def legacy_straight_route_keys(document: BpmnProcessDocument, edges_by_key: dict[str, CanvasEdge]) -> set[str]:
    if document.normative_document is None:
        return set()
    layout = layout_document(document)
    return {
        key for key, route in {**layout.flows, **layout.conversation_links}.items()
        if route.routing == "straight" and key in edges_by_key
        and edges_by_key[key].routing == "smoothstep"
    }


def _post_report(
    document: BpmnProcessDocument,
    process: CanvasNode,
    nodes_by_key: dict[str, CanvasNode],
    edges_by_key: dict[str, CanvasEdge],
    *,
    allow_legacy_routing: bool = False,
):
    node_snapshots = {
        key: CanvasNodeSnapshot(
            id=str(node.id),
            semantic_key=key,
            node_type=node.node_type,
            parent_id=str(node.parent_node_id) if node.parent_node_id else None,
            process_id=str((node.payload or {}).get("bpmn_process_container_id")) if (node.payload or {}).get("bpmn_process_container_id") else None,
            lane_id=str((node.payload or {}).get("bpmn_lane_id")) if (node.payload or {}).get("bpmn_lane_id") else None,
            x=node.x,
            y=node.y,
            width=node.width,
            height=node.height,
            label_text=(
                str(node.label.get("text"))
                if isinstance(node.label, dict) and node.label.get("text") is not None
                else None
            ),
        )
        for key, node in nodes_by_key.items()
    }
    id_to_key = {str(node.id): key for key, node in nodes_by_key.items()}
    edge_snapshots = {
        key: CanvasEdgeSnapshot(
            id=str(edge.id),
            semantic_key=key,
            source_key=id_to_key.get(str(edge.source_node_id), ""),
            target_key=id_to_key.get(str(edge.target_node_id), ""),
            source_port=str((edge.source or {}).get("port")) if (edge.source or {}).get("port") else None,
            target_port=str((edge.target or {}).get("port")) if (edge.target or {}).get("port") else None,
            source_offset=_endpoint_anchor_offset(edge.source),
            target_offset=_endpoint_anchor_offset(edge.target),
            waypoints=tuple((float(point["x"]), float(point["y"])) for point in edge.waypoints),
            routing=edge.routing,
            flow_kind=str((edge.style or {}).get("bpmnFlowKind")) if (edge.style or {}).get("bpmnFlowKind") else None,
            source_point=(
                (float(edge.source["x"]), float(edge.source["y"]))
                if isinstance(edge.source, dict) and "x" in edge.source and "y" in edge.source
                else None
            ),
            target_point=(
                (float(edge.target["x"]), float(edge.target["y"]))
                if isinstance(edge.target, dict) and "x" in edge.target and "y" in edge.target
                else None
            ),
            manual_route=(edge.style or {}).get("manualRoute") is True,
        )
        for key, edge in edges_by_key.items()
    }
    if allow_legacy_routing:
        # Change only the legacy representation for validation. Every point,
        # endpoint and waypoint still has to match the canonical DI exactly.
        for key in legacy_straight_route_keys(document, edges_by_key):
            edge_snapshots[key] = replace(edge_snapshots[key], routing="straight")
    return validate_canvas_state(
        document,
        process_id=str(process.id),
        nodes=node_snapshots,
        edges=edge_snapshots,
    )


def bpmn_canvas_projection_digest(
    process, nodes_by_key, edges_by_key, model_objects_by_id, *, encoding="ascii",
) -> str:
    """Hash the exact existing projection contract one row at a time.

    The legacy canvas receipt uses ASCII JSON; v1 binding evidence uses UTF-8
    stdlib JSON; v2 binding evidence uses sorted orjson. Keep all three byte
    contracts while avoiding thousands of temporary row dictionaries living
    together during an otherwise small edit.
    """
    if encoding == "orjson":
        def encode(value):
            return orjson.dumps(value, option=orjson.OPT_SORT_KEYS, default=str)
    elif encoding in {"ascii", "utf8"}:
        encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"), ensure_ascii=encoding == "ascii", default=str)
        def encode(value):
            return encoder.encode(value).encode("utf-8")
    else:
        raise ValueError("Unknown canvas projection JSON encoding")

    def rows(section):
        if section == "edges":
            for key, edge in sorted(edges_by_key.items()):
                yield {"key": key, **_canonical_canvas_edge_row(edge)}
        elif section == "model_objects":
            for item in sorted(model_objects_by_id.values(), key=lambda row: str(_row_value(row, "id"))):
                yield _canonical_model_object_row(item)
        else:
            for key, node in sorted(nodes_by_key.items()):
                yield {"key": key, **_canonical_canvas_node_row(node)}

    digest = hashlib.sha256()
    digest.update(b"{")
    for index, section in enumerate(("edges", "model_objects", "nodes")):
        if index:
            digest.update(b",")
        digest.update(encode(section))
        digest.update(b":[")
        for row_index, row in enumerate(rows(section)):
            if row_index:
                digest.update(b",")
            digest.update(encode(row))
        digest.update(b"]")
    digest.update(b',"process_id":')
    digest.update(encode(str(_row_value(process, "id"))))
    digest.update(b"}")
    return digest.hexdigest()


def bpmn_canvas_state_digest(
    process: CanvasNode,
    nodes_by_key: dict[str, CanvasNode],
    edges_by_key: dict[str, CanvasEdge],
    model_objects_by_id: dict[UUID, ModelObject | dict[str, Any]],
) -> str:
    """Hash canonical-owned persisted canvas fields, excluding UI/access state."""
    return bpmn_canvas_projection_digest(process, nodes_by_key, edges_by_key, model_objects_by_id)


def bpmn_canvas_validation_evidence(
    *,
    board: Board,
    process: CanvasNode,
    nodes_by_key: dict[str, CanvasNode],
    edges_by_key: dict[str, CanvasEdge],
    model_objects_by_id: dict[UUID, ModelObject | dict[str, Any]],
) -> dict[str, Any]:
    """Bind cached validation evidence to the exact mutable canvas state."""

    return {
        "board_id": str(board.id),
        "board_revision": board.revision,
        "process_id": str(process.id),
        "sha256": bpmn_canvas_state_digest(
            process,
            nodes_by_key,
            edges_by_key,
            model_objects_by_id,
        ),
    }


async def _load_bpmn_model_objects(
    session: AsyncSession,
    *,
    nodes: list[CanvasNode],
    edges: list[CanvasEdge],
    lock: bool,
    include_deleted: bool = False,
) -> dict[UUID, dict[str, Any]]:
    model_object_ids = {
        item.model_object_id
        for item in [*nodes, *edges]
        if item.model_object_id is not None
    }
    if not model_object_ids:
        return {}
    from .canvas_query import read_catalogue_rows
    result = await read_catalogue_rows(
        session, model_ids=model_object_ids, lock=lock,
        include_deleted=include_deleted,
    )
    if result.keys() != model_object_ids:
        raise BpmnDomainError(
            "bpmn_canvas_model_object_missing",
            "A canonical BPMN canvas row has no live catalogue object",
        )
    return result


async def _load_canvas_state(
    session: AsyncSession,
    *,
    board: Board,
    process_id: UUID,
    lock: bool = True,
    read_only_rows: bool = False,
    known_definition: BpmnDefinition | None = None,
    include_deleted_model_objects: bool = False,
) -> _CanvasState:
    process_identity_query = select(CanvasNode).where(
        CanvasNode.id == process_id,
        CanvasNode.board_id == board.id,
        CanvasNode.node_type == "bpmnContainer",
        CanvasNode.deleted_at.is_(None),
    )
    process = await session.scalar(process_identity_query)
    if not process:
        raise BpmnDomainError("process_not_found", "The BPMN process was not found on this board")
    definition = known_definition
    if definition is not None and (definition.project_id != board.project_id or definition.process_model_object_id != process.model_object_id):
        raise BpmnDomainError("bpmn_definition_projection_mismatch", "The locked definition does not belong to this process")
    if process.model_object_id and definition is None:
        definition_query = select(BpmnDefinition).where(
            BpmnDefinition.process_model_object_id == process.model_object_id,
            BpmnDefinition.project_id == board.project_id,
        )
        if lock:
            definition_query = definition_query.with_for_update()
        definition = await session.scalar(definition_query)
    if definition is not None:
        from .draft_journal import ensure_no_pending_draft_edits
        await ensure_no_pending_draft_edits(session, project_id=board.project_id, definition_id=definition.id)
    if lock:
        process = await session.scalar(
            process_identity_query.with_for_update().execution_options(
                populate_existing=True
            )
        )
        if process is None:  # pragma: no cover - locked identity invariant
            raise BpmnDomainError(
                "process_not_found",
                "The BPMN process was removed while it was being locked",
            )
    bpmn_node_types = BPMN_STRUCTURAL_TYPES | BPMN_CONTENT_TYPES
    if read_only_rows:
        from .canvas_query import read_process_nodes
        all_nodes = await read_process_nodes(
            session, process_id=process.id, board_id=board.id,
            node_types=bpmn_node_types, lock=lock,
        )
    else:
        from .canvas_query import process_descendant_ids
        descendant_ids = process_descendant_ids()
        explicit_process_scope = (
            CanvasNode.payload["bpmn_process_container_id"].as_string()
            == str(process.id)
        )
        all_nodes_query = select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
            or_(
                CanvasNode.id.in_(select(descendant_ids.c.id)),
                explicit_process_scope,
            ),
            or_(
                CanvasNode.node_type.in_(sorted(bpmn_node_types)),
                explicit_process_scope,
            ),
        ).order_by(CanvasNode.sort_order, CanvasNode.id)
        if lock:
            all_nodes_query = all_nodes_query.with_for_update()
        from .canvas_query import read_canvas_rows
        all_nodes = await read_canvas_rows(
            session, all_nodes_query, CanvasNode, read_only=read_only_rows,
            parameters={"bpmn_scope_process_id": process.id, "bpmn_scope_board_id": board.id},
        )
    # The process is already locked and tracked; keep its shared identity.
    all_nodes = [process if node.id == process.id else node for node in all_nodes]
    descendants = all_nodes
    # A BPMN element may own ordinary presentation children such as task
    # badges. They are part of the canvas hierarchy, not the normative BPMN
    # graph. Only reject an unsupported row when it explicitly claims BPMN
    # process ownership; silently exclude presentation-only descendants.
    unsupported = [
        node
        for node in descendants
        if node.node_type not in bpmn_node_types
        and str((node.payload or {}).get("bpmn_process_container_id") or "")
        == str(process.id)
    ]
    if unsupported:
        raise BpmnDomainError(
            "unsupported_existing_bpmn_node",
            "The existing process contains unsupported canvas node types: " + ", ".join(sorted({node.node_type for node in unsupported})),
        )

    def semantic_key(node: CanvasNode) -> str:
        return str((node.payload or {}).get("bpmn_semantic_key") or node.id)

    nodes_by_key: dict[str, CanvasNode] = {}
    for node in descendants:
        key = semantic_key(node)
        if key in nodes_by_key:
            raise BpmnDomainError("duplicate_persisted_semantic_key", f"Existing BPMN nodes repeat semantic key {key!r}")
        nodes_by_key[key] = node
    process_key = semantic_key(process)
    id_to_key = {node.id: key for key, node in nodes_by_key.items()}
    if definition is not None:
        content_ids = {node.id for node in descendants}
        if read_only_rows:
            from .canvas_query import read_process_edges
            active_edges = await read_process_edges(session, board_id=board.id, node_ids=content_ids, lock=lock)
        else:
            active_edges_query = select(CanvasEdge).where(
                CanvasEdge.board_id == board.id,
                CanvasEdge.deleted_at.is_(None),
                or_(
                    CanvasEdge.source_node_id.in_(content_ids),
                    CanvasEdge.target_node_id.in_(content_ids),
                ),
            ).order_by(CanvasEdge.sort_order, CanvasEdge.id)
            if lock:
                active_edges_query = active_edges_query.with_for_update()
            active_edges = list(await session.scalars(active_edges_query)) if content_ids else []
        edges_by_key: dict[str, CanvasEdge] = {}
        for edge in active_edges:
            style = edge.style or {}
            if style.get("bpmnFlow") is not True:
                continue
            if (
                edge.source_node_id not in content_ids
                or edge.target_node_id not in content_ids
            ):
                raise BpmnDomainError(
                    "bpmn_canvas_flow_scope_invalid",
                    "A canonical BPMN flow crosses the governed process boundary",
                )
            key = str(style.get("bpmn_semantic_key") or edge.id)
            if key in edges_by_key:
                raise BpmnDomainError(
                    "duplicate_persisted_semantic_key",
                    f"Existing BPMN edges repeat semantic key {key!r}",
                )
            edges_by_key[key] = edge
        try:
            canonical_document = _cached_persisted_document(definition)
        except ValidationError as error:
            raise BpmnDomainError(
                "invalid_persisted_bpmn_definition",
                f"The persisted canonical BPMN definition is invalid: {error}",
            ) from error
        model_objects_by_id = await _load_bpmn_model_objects(
            session,
            nodes=descendants,
            # Only graph-owned BPMN edges participate in canonical authority.
            # An ordinary relationship drawn between two BPMN descendants is
            # presentation/business data and must not pull its catalogue object
            # into the canonical definition digest.
            edges=list(edges_by_key.values()),
            lock=lock,
            include_deleted=include_deleted_model_objects,
        )
        return _CanvasState(
            document=canonical_document,
            process=process,
            nodes_by_key=nodes_by_key,
            edges_by_key=edges_by_key,
            model_objects_by_id=model_objects_by_id,
            definition=definition,
        )
    pools = [node for node in descendants if node.node_type == "bpmnPool"]
    lanes = [node for node in descendants if node.node_type == "bpmnLane"]
    lane_by_id = {node.id: node for node in lanes}
    pool_by_id = {node.id: node for node in pools}

    pool_specs = [
        BpmnPoolSpec(
            key=semantic_key(node),
            name=str((node.label or {}).get("text") or "Pool"),
            order=node.sort_order,
            participant_binding=(node.payload or {}).get("bpmn_participant_binding"),
        )
        for node in pools
    ]
    lane_specs: list[BpmnLaneSpec] = []
    for lane in lanes:
        parent_pool = pool_by_id.get(lane.parent_node_id)
        parent_lane = lane_by_id.get(lane.parent_node_id)
        parent_canvas = next((item for item in descendants if item.id == lane.parent_node_id), None)
        persisted_owner_subprocess = (lane.payload or {}).get("bpmn_owner_subprocess_key")
        if not persisted_owner_subprocess and parent_canvas and parent_canvas.node_type == "bpmnSubProcess":
            persisted_owner_subprocess = semantic_key(parent_canvas)
        inherited_pool = None
        cursor = parent_lane
        seen: set[UUID] = set()
        while cursor is not None and cursor.id not in seen:
            seen.add(cursor.id)
            inherited_pool = pool_by_id.get(cursor.parent_node_id)
            if inherited_pool is not None:
                break
            cursor = lane_by_id.get(cursor.parent_node_id)
        lane_specs.append(BpmnLaneSpec(
            key=semantic_key(lane),
            name=str((lane.label or {}).get("text") or "Lane"),
            pool_key=semantic_key(parent_pool or inherited_pool) if (parent_pool or inherited_pool) else None,
            parent_lane_key=semantic_key(parent_lane) if parent_lane else None,
            owner_subprocess_key=str(persisted_owner_subprocess) if persisted_owner_subprocess else None,
            role=str((lane.payload or {}).get("bpmn_role")) if (lane.payload or {}).get("bpmn_role") else None,
            actor_binding=(lane.payload or {}).get("bpmn_actor_binding"),
            order=lane.sort_order,
            inferred=bool((lane.payload or {}).get("bpmn_lane_inferred")),
        ))

    node_specs: list[BpmnNodeSpec] = []
    for node in descendants:
        if node.node_type not in BPMN_CONTENT_TYPES or node.node_type in {
            "bpmnConversation", "bpmnSubConversation", "bpmnCallConversation",
        }:
            continue
        payload = node.payload or {}
        payload_lane_id = payload.get("bpmn_lane_id")
        try:
            payload_lane_uuid = UUID(str(payload_lane_id)) if payload_lane_id else None
        except ValueError:
            payload_lane_uuid = None
        lane = lane_by_id.get(payload_lane_uuid) or lane_by_id.get(node.parent_node_id)
        direct_pool = pool_by_id.get(node.parent_node_id)
        pool = pool_by_id.get(lane.parent_node_id) if lane else direct_pool
        if lane is not None and pool is None:
            cursor = lane_by_id.get(lane.parent_node_id)
            seen_lanes: set[UUID] = set()
            while cursor is not None and cursor.id not in seen_lanes:
                seen_lanes.add(cursor.id)
                pool = pool_by_id.get(cursor.parent_node_id)
                if pool is not None:
                    break
                cursor = lane_by_id.get(cursor.parent_node_id)
        parent_canvas = next((item for item in descendants if item.id == node.parent_node_id), None)
        persisted_parent_subprocess = payload.get("bpmn_parent_subprocess_key")
        if not persisted_parent_subprocess and parent_canvas and parent_canvas.node_type == "bpmnSubProcess":
            persisted_parent_subprocess = semantic_key(parent_canvas)
        persisted_attachment = payload.get("bpmn_attached_to_key")
        if not persisted_attachment and node.node_type == "bpmnBoundaryEvent" and parent_canvas:
            persisted_attachment = semantic_key(parent_canvas)
        event_type = node.node_type in {
            "bpmnStartEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent", "bpmnEndEvent",
        }
        persisted_label = (
            str(node.label.get("text"))
            if isinstance(node.label, dict) and node.label.get("text") is not None
            else ""
        )
        node_specs.append(BpmnNodeSpec(
            key=semantic_key(node),
            node_type=node.node_type,
            name=(
                persisted_label
                if node.node_type == "bpmnAnnotation"
                else persisted_label or node.node_type
            ),
            lane_key=semantic_key(lane) if lane else None,
            pool_key=semantic_key(pool) if pool else None,
            role=str(payload.get("bpmn_role")) if payload.get("bpmn_role") else None,
            task_type=payload.get("bpmn_task_type") if node.node_type == "bpmnTask" else None,
            gateway_type=payload.get("bpmn_gateway_type") if node.node_type == "bpmnGateway" else None,
            event_definition=payload.get("bpmn_event_definition") if event_type else None,
            event_definitions=payload.get("bpmn_event_definitions") or [],
            event_behavior=payload.get("bpmn_event_behavior") if event_type else None,
            event_reference=payload.get("bpmn_event_reference") if event_type else None,
            event_expression=payload.get("bpmn_event_expression") if event_type else None,
            timer_expression_type=payload.get("bpmn_timer_expression_type") or "timeDuration",
            parent_subprocess_key=str(persisted_parent_subprocess) if persisted_parent_subprocess else None,
            io_owner_key=(
                str(payload["bpmn_io_owner_key"])
                if payload.get("bpmn_io_owner_key")
                else None
            ),
            attached_to_key=str(persisted_attachment) if persisted_attachment else None,
            cancel_activity=bool(payload.get("bpmn_cancel_activity", True)),
            called_element=payload.get("bpmn_called_element") if node.node_type == "bpmnCallActivity" else None,
            loop_characteristic=payload.get("bpmn_loop_characteristic") or "none",
            is_for_compensation=bool(payload.get("bpmn_is_for_compensation")),
            is_ad_hoc=bool(payload.get("bpmn_is_ad_hoc")),
            is_transaction=bool(payload.get("bpmn_is_transaction")),
            triggered_by_event=(
                bool(payload["bpmn_triggered_by_event"])
                if "bpmn_triggered_by_event" in payload else None
            ),
            data_state=payload.get("bpmn_data_state"),
            collection=bool(payload.get("bpmn_collection")),
            capacity=(
                int(payload["bpmn_capacity"])
                if isinstance(payload.get("bpmn_capacity"), int) and not isinstance(payload.get("bpmn_capacity"), bool)
                else None
            ),
            category_value=payload.get("bpmn_category_value"),
            rank=int(payload["bpmn_rank"]) if isinstance(payload.get("bpmn_rank"), int) and payload["bpmn_rank"] >= 0 else None,
            execution_binding=payload.get("bpmn_activity_execution_binding"),
            agent_binding=classification_only_agent_binding(
                payload.get("bpmn_agent_activity_binding")
            ),
        ))

    content_ids = {node.id for node in descendants}
    active_edges_query = select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
        CanvasEdge.source_node_id.in_(content_ids),
        CanvasEdge.target_node_id.in_(content_ids),
    ).order_by(CanvasEdge.sort_order, CanvasEdge.id)
    if lock:
        active_edges_query = active_edges_query.with_for_update()
    active_edges = (
        list(await session.scalars(active_edges_query)) if content_ids else []
    )
    edges_by_key: dict[str, CanvasEdge] = {}
    flow_specs: list[BpmnFlowSpec] = []
    node_spec_by_key = {item.key: item for item in node_specs}
    lane_spec_by_key = {item.key: item for item in lane_specs}

    def participant_for_key(key: str) -> str:
        item = node_spec_by_key[key]
        lane_spec = lane_spec_by_key.get(item.lane_key or "")
        seen: set[str] = set()
        while lane_spec and lane_spec.parent_lane_key and lane_spec.parent_lane_key not in seen:
            seen.add(lane_spec.key)
            if lane_spec.pool_key:
                break
            lane_spec = lane_spec_by_key.get(lane_spec.parent_lane_key)
        return (lane_spec.pool_key if lane_spec else item.pool_key) or process_key

    for edge in active_edges:
        style = edge.style or {}
        if style.get("bpmnFlow") is not True:
            continue
        key = str(style.get("bpmn_semantic_key") or edge.id)
        if key in edges_by_key:
            raise BpmnDomainError("duplicate_persisted_semantic_key", f"Existing BPMN flows repeat semantic key {key!r}")
        source_key = id_to_key[edge.source_node_id]
        target_key = id_to_key[edge.target_node_id]
        inferred_kind = "message" if participant_for_key(source_key) != participant_for_key(target_key) else "sequence"
        kind = style.get("bpmnFlowKind") or inferred_kind
        flow_specs.append(BpmnFlowSpec(
            key=key,
            source_key=source_key,
            target_key=target_key,
            flow_kind=kind,
            name=edge.label or "",
            condition=str(style.get("bpmnCondition") or ""),
            condition_language=(
                str(style["bpmnConditionLanguage"])
                if style.get("bpmnConditionLanguage")
                else None
            ),
            is_default=bool(style.get("bpmnDefaultFlow")),
            activity_item_key=(
                str(style.get("bpmnActivityItemKey"))
                if style.get("bpmnActivityItemKey")
                else None
            ),
            source_port=(edge.source or {}).get("port") if (edge.source or {}).get("port") in {"top", "right", "bottom", "left"} else None,
            target_port=(edge.target or {}).get("port") if (edge.target or {}).get("port") in {"top", "right", "bottom", "left"} else None,
            source_offset=_endpoint_anchor_offset(edge.source),
            target_offset=_endpoint_anchor_offset(edge.target),
            waypoints=[
                BpmnPoint.model_validate(point)
                for point in (edge.waypoints or [])
            ],
        ))
        edges_by_key[key] = edge
    document = BpmnProcessDocument(
        process=BpmnProcessSpec(
            key=process_key,
            name=str((process.label or {}).get("text") or "BPMN Process"),
            primary_participant_name=(
                str((process.payload or {}).get("bpmn_participant_name") or "").strip()
                or None
            ),
            participant_binding=(process.payload or {}).get("bpmn_participant_binding"),
            view_binding=(process.payload or {}).get("bpmn_process_view_binding"),
            catalogue_binding=(process.payload or {}).get("bpmn_process_catalogue_binding"),
            x=process.x,
            y=process.y,
            minimum_width=max(360, process.width),
            minimum_height=max(240, process.height),
        ),
        pools=pool_specs,
        lanes=lane_specs,
        nodes=node_specs,
        flows=flow_specs,
    )
    model_objects_by_id = await _load_bpmn_model_objects(
        session,
        nodes=descendants,
        edges=active_edges,
        lock=lock,
        include_deleted=include_deleted_model_objects,
    )
    return _CanvasState(
        document=document,
        process=process,
        nodes_by_key=nodes_by_key,
        edges_by_key=edges_by_key,
        model_objects_by_id=model_objects_by_id,
    )


def _duplicate_patch_keys(command: BpmnProcessPatch) -> list[str]:
    errors: list[str] = []
    for label, values in (
        ("pool", [item.key for item in command.upsert_pools]),
        ("lane", [item.key for item in command.upsert_lanes]),
        ("node", [item.key for item in command.upsert_nodes]),
        ("flow", [item.key for item in command.upsert_flows]),
        ("message", [item.key for item in command.upsert_messages]),
        ("correlation", [item.key for item in command.upsert_correlations]),
        ("resource", [item.key for item in command.upsert_resources]),
        ("performer", [item.key for item in command.upsert_performers]),
        ("conversation", [item.key for item in command.upsert_conversations]),
        ("conversation link", [item.key for item in command.upsert_conversation_links]),
        ("semantic extension", [item.key for item in command.upsert_semantic_extensions]),
        ("native attribute binding", [item.key for item in command.upsert_native_attribute_bindings]),
    ):
        repeated = sorted(key for key in set(values) if values.count(key) > 1)
        if repeated:
            errors.append(f"Patch repeats {label} keys: {', '.join(repeated)}")
    removal_keys = {
        *command.remove.pool_keys,
        *command.remove.lane_keys,
        *command.remove.node_keys,
        *command.remove.flow_keys,
        *command.remove.message_keys,
        *command.remove.correlation_keys,
        *command.remove.resource_keys,
        *command.remove.performer_keys,
        *command.remove.conversation_keys,
        *command.remove.conversation_link_keys,
        *command.remove.semantic_extension_keys,
        *command.remove.native_attribute_binding_keys,
    }
    upsert_keys = {
        *[item.key for item in command.upsert_pools],
        *[item.key for item in command.upsert_lanes],
        *[item.key for item in command.upsert_nodes],
        *[item.key for item in command.upsert_flows],
        *[item.key for item in command.upsert_messages],
        *[item.key for item in command.upsert_correlations],
        *[item.key for item in command.upsert_resources],
        *[item.key for item in command.upsert_performers],
        *[item.key for item in command.upsert_conversations],
        *[item.key for item in command.upsert_conversation_links],
        *[item.key for item in command.upsert_semantic_extensions],
        *[item.key for item in command.upsert_native_attribute_bindings],
    }
    overlap = sorted(removal_keys & upsert_keys)
    if overlap:
        errors.append(f"Patch cannot remove and upsert the same keys: {', '.join(overlap)}")
    return errors


def _is_lane_actor_only_patch(command: BpmnProcessPatch) -> bool:
    return bool(command.upsert_lanes) and not any((
        command.process.name is not None,
        command.process.primary_participant_name is not None,
        command.process.minimum_width is not None,
        command.process.minimum_height is not None,
        command.lane_inference is not None,
        command.upsert_pools,
        command.upsert_nodes,
        command.upsert_flows,
        command.upsert_messages,
        command.upsert_correlations,
        command.upsert_resources,
        command.upsert_performers,
        command.upsert_conversations,
        command.upsert_conversation_links,
        command.upsert_semantic_extensions,
        command.upsert_native_attribute_bindings,
        any(command.remove.model_dump(mode="json").values()),
    ))


def _rebased_normative_occurrence_key(current, candidate, occurrence_key: str) -> str:
    current_occurrence = next(
        (item for item in current.occurrences if item.key == occurrence_key),
        None,
    )
    if current_occurrence is None or not current_occurrence.xml_id:
        raise BpmnDomainError(
            "bpmn_normative_projection_missing",
            "The saved BPMN projection occurrence has no stable XML identity",
        )
    matches = [
        item.key
        for item in candidate.occurrences
        if item.xml_id == current_occurrence.xml_id
        and item.name.clark_name == current_occurrence.name.clark_name
    ]
    if len(matches) != 1:
        raise BpmnDomainError(
            "bpmn_normative_projection_missing",
            "The saved BPMN projection could not be rebound after the lane actor update",
        )
    return matches[0]


def _merge_patch(state: _CanvasState, command: BpmnProcessPatch) -> BpmnProcessDocument:
    duplicate_errors = _duplicate_patch_keys(command)
    if duplicate_errors:
        raise BpmnDomainError("invalid_bpmn_patch", "; ".join(duplicate_errors))
    document = state.document.model_copy(deep=True)
    if command.process.name is not None:
        document.process.name = command.process.name
    if command.process.primary_participant_name is not None:
        document.process.primary_participant_name = command.process.primary_participant_name
    process_title = document.process.process_element_name or document.process.name
    if (
        document.process.primary_participant_name
        and document.process.primary_participant_name.strip().casefold()
        == process_title.strip().casefold()
    ):
        raise BpmnDomainError(
            "bpmn_participant_matches_process_title",
            "The primary pool participant must be different from the process title",
        )
    if command.process.minimum_width is not None:
        document.process.minimum_width = command.process.minimum_width
    if command.process.minimum_height is not None:
        document.process.minimum_height = command.process.minimum_height
    if command.lane_inference is not None:
        document.lane_inference = command.lane_inference.model_copy(deep=True)

    pools = {item.key: item for item in document.pools}
    lanes = {item.key: item for item in document.lanes}
    nodes = {item.key: item for item in document.nodes}
    flows = {item.key: item for item in document.flows}
    messages = {item.key: item for item in document.messages}
    correlations = {item.key: item for item in document.correlations}
    resources = {item.key: item for item in document.resources}
    performers = {item.key: item for item in document.performers}
    conversations = {item.key: item for item in document.conversations}
    conversation_links = {item.key: item for item in document.conversation_links}
    semantic_extensions = {item.key: item for item in document.semantic_extensions}
    native_attribute_bindings = {item.key: item for item in document.native_attribute_bindings}
    for item in command.upsert_pools:
        pools[item.key] = item.model_copy(deep=True)
    for item in command.upsert_lanes:
        validate_lane_actor_patch(lanes.get(item.key), item)
        lanes[item.key] = item.model_copy(deep=True)
    for item in command.upsert_nodes:
        nodes[item.key] = item.model_copy(deep=True)
    for item in command.upsert_flows:
        flows[item.key] = item.model_copy(deep=True)
    for item in command.upsert_messages:
        messages[item.key] = item.model_copy(deep=True)
    for item in command.upsert_correlations:
        correlations[item.key] = item.model_copy(deep=True)
    for item in command.upsert_resources:
        resources[item.key] = item.model_copy(deep=True)
    for item in command.upsert_performers:
        performers[item.key] = item.model_copy(deep=True)
    for item in command.upsert_conversations:
        conversations[item.key] = item.model_copy(deep=True)
    for item in command.upsert_conversation_links:
        conversation_links[item.key] = item.model_copy(deep=True)
    for item in command.upsert_semantic_extensions:
        semantic_extensions[item.key] = item.model_copy(deep=True)
    for item in command.upsert_native_attribute_bindings:
        native_attribute_bindings[item.key] = item.model_copy(deep=True)

    removed_pools = set(command.remove.pool_keys)
    removed_lanes = set(command.remove.lane_keys)
    removed_nodes = set(command.remove.node_keys)
    removed_flows = set(command.remove.flow_keys)
    removed_messages = set(command.remove.message_keys)
    removed_correlations = set(command.remove.correlation_keys)
    removed_resources = set(command.remove.resource_keys)
    removed_performers = set(command.remove.performer_keys)
    removed_conversations = set(command.remove.conversation_keys)
    removed_conversation_links = set(command.remove.conversation_link_keys)
    removed_semantic_extensions = set(command.remove.semantic_extension_keys)
    removed_native_attribute_bindings = set(command.remove.native_attribute_binding_keys)
    missing_removals = [
        *[f"pool:{key}" for key in sorted(removed_pools - set(pools))],
        *[f"lane:{key}" for key in sorted(removed_lanes - set(lanes))],
        *[f"node:{key}" for key in sorted(removed_nodes - set(nodes))],
        *[f"flow:{key}" for key in sorted(removed_flows - set(flows))],
        *[f"message:{key}" for key in sorted(removed_messages - set(messages))],
        *[f"correlation:{key}" for key in sorted(removed_correlations - set(correlations))],
        *[f"resource:{key}" for key in sorted(removed_resources - set(resources))],
        *[f"performer:{key}" for key in sorted(removed_performers - set(performers))],
        *[f"conversation:{key}" for key in sorted(removed_conversations - set(conversations))],
        *[f"conversation_link:{key}" for key in sorted(removed_conversation_links - set(conversation_links))],
        *[f"semantic_extension:{key}" for key in sorted(removed_semantic_extensions - set(semantic_extensions))],
        *[f"native_attribute_binding:{key}" for key in sorted(removed_native_attribute_bindings - set(native_attribute_bindings))],
    ]
    if missing_removals:
        raise BpmnDomainError(
            "bpmn_remove_target_missing",
            "Patch removal targets do not exist: " + ", ".join(missing_removals),
        )
    if command.remove.cascade:
        removed_lanes.update(lane.key for lane in lanes.values() if lane.pool_key in removed_pools)
        changed_lanes = True
        while changed_lanes:
            before = len(removed_lanes)
            removed_lanes.update(
                lane.key for lane in lanes.values() if lane.parent_lane_key in removed_lanes
            )
            changed_lanes = len(removed_lanes) != before
        removed_nodes.update(
            node.key for node in nodes.values()
            if node.lane_key in removed_lanes or node.pool_key in removed_pools
        )
        changed = True
        while changed:
            before = len(removed_nodes)
            removed_nodes.update(
                node.key for node in nodes.values()
                if node.parent_subprocess_key in removed_nodes or node.attached_to_key in removed_nodes
            )
            changed = len(removed_nodes) != before
        removed_lanes.update(
            lane.key for lane in lanes.values()
            if lane.owner_subprocess_key in removed_nodes
        )
        removed_flows.update(
            flow.key for flow in flows.values()
            if flow.source_key in removed_nodes or flow.target_key in removed_nodes
        )
        removed_conversation_links.update(
            link.key for link in conversation_links.values()
            if link.conversation_key in removed_conversations or link.participant_key in removed_pools
        )
        removed_performers.update(
            performer.key for performer in performers.values()
            if performer.activity_key in removed_nodes or performer.resource_key in removed_resources
        )
        removed_anchor_keys = {
            *removed_pools,
            *removed_lanes,
            *removed_nodes,
            *removed_flows,
            *removed_messages,
            *removed_correlations,
            *removed_resources,
            *removed_performers,
            *removed_conversations,
            *removed_conversation_links,
        }
        removed_semantic_extensions.update(
            extension.key for extension in semantic_extensions.values()
            if extension.anchor_key in removed_anchor_keys
        )
        removed_native_attribute_bindings.update(
            binding.key for binding in native_attribute_bindings.values()
            if binding.target_key in removed_anchor_keys
        )
    for key in removed_pools:
        pools.pop(key, None)
    for key in removed_lanes:
        lanes.pop(key, None)
    for key in removed_nodes:
        nodes.pop(key, None)
    for key in removed_flows:
        flows.pop(key, None)
    for key in removed_messages:
        messages.pop(key, None)
    for key in removed_correlations:
        correlations.pop(key, None)
    for key in removed_resources:
        resources.pop(key, None)
    for key in removed_performers:
        performers.pop(key, None)
    for key in removed_conversations:
        conversations.pop(key, None)
    for key in removed_conversation_links:
        conversation_links.pop(key, None)
    for key in removed_semantic_extensions:
        semantic_extensions.pop(key, None)
    for key in removed_native_attribute_bindings:
        native_attribute_bindings.pop(key, None)
    document.pools = sorted(pools.values(), key=lambda item: (item.order, item.key))
    document.lanes = sorted(
        lanes.values(), key=lambda item: (
            item.pool_key or "", item.owner_subprocess_key or "", item.parent_lane_key or "", item.order, item.key,
        ),
    )
    document.nodes = list(nodes.values())
    document.flows = list(flows.values())
    document.messages = list(messages.values())
    document.correlations = list(correlations.values())
    document.resources = list(resources.values())
    document.performers = list(performers.values())
    document.conversations = list(conversations.values())
    document.conversation_links = list(conversation_links.values())
    document.semantic_extensions = list(semantic_extensions.values())
    document.native_attribute_bindings = list(native_attribute_bindings.values())
    return BpmnProcessDocument.model_validate(document.model_dump())


async def _materialize_canvas_rows(session, state, semantic_keys):
    from .canvas_query import CanvasReadRow
    for model, rows, canonical in (
        (CanvasNode, state.nodes_by_key, _canonical_canvas_node_row),
        (CanvasEdge, state.edges_by_key, _canonical_canvas_edge_row),
    ):
        selected = {
            key: row for key, row in rows.items()
            if isinstance(row, CanvasReadRow) and (semantic_keys is None or key in semantic_keys)
        }
        if not selected:
            continue
        loaded = {row.id: row for row in await session.scalars(
            select(model).where(model.id.in_({row.id for row in selected.values()}), model.deleted_at.is_(None))
            .with_for_update().execution_options(populate_existing=True)
        )}
        for key, snapshot in selected.items():
            row = loaded.get(snapshot.id)
            if row is None or canonical(row) != canonical(snapshot):
                raise BpmnDomainError("bpmn_normative_authority_snapshot_conflict", "The BPMN canvas changed while this edit was being prepared")
            rows[key] = row


async def _materialize_canvas_model_objects(session, state, semantic_keys, *, include_deleted=False):
    """Retain fresh ORM catalogue rows before projecting a group of nodes.

    Read-only authority snapshots do not populate the ORM identity map. A
    per-node get otherwise reads and auto-flushes the preceding node on every
    iteration. Keep the complete scoped rows and compare their exact canonical
    images before replacing the verified snapshots.
    """
    selected = {row.model_object_id for key, row in state.nodes_by_key.items()
                if row.model_object_id and (semantic_keys is None or key in semantic_keys)}
    ids = sorted(selected, key=str)
    loaded = {}
    for start in range(0, len(ids), 500):
        rows = await session.scalars(select(ModelObject).where(ModelObject.id.in_(ids[start:start + 500]))
            .with_for_update().execution_options(populate_existing=True))
        loaded.update((row.id, row) for row in rows)
    if set(loaded) != selected:
        raise BpmnDomainError("bpmn_normative_authority_snapshot_conflict", "A BPMN catalogue item was removed while this edit was being prepared")
    for key, row in loaded.items():
        original = state.model_objects_by_id.get(key)
        if original is None or (row.deleted_at is not None and not include_deleted) or _canonical_model_object_row(row) != _canonical_model_object_row(original):
            raise BpmnDomainError("bpmn_normative_authority_snapshot_conflict", "A BPMN catalogue item changed while this edit was being prepared")
    state.model_objects_by_id.update(loaded)


async def patch_bpmn_process(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    command: BpmnProcessPatch,
    authoritative_document: BpmnProcessDocument | None = None,
    expected_definition_revision: int | None = None,
    expected_normative_graph_sha256: str | None = None,
    board_revision_claimed: bool = False,
    allowed_semantic_type_changes: frozenset[tuple[str, str, str]] | None = None,
    accepted_validation_findings: Collection[ValidationFindingIdentity] = (),
    validated_projection: BpmnValidatedProjection | None = None,
    changed_semantic_keys: frozenset[str] | None = None,
    changed_geometry: bool = False,
    preferred_edge_ids: Mapping[str, UUID] | None = None,
    recoverable_edge_ids: frozenset[UUID] = frozenset(),
    created_draft_rows: dict[str, Any] | None = None,
    recoverable_node_ids: frozenset[UUID] = frozenset(),
    verified_canvas_state: _CanvasState | None = None,
    include_deleted_board: bool = False,
) -> BpmnMutationResult:
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
    )
    if project is None:
        raise BpmnDomainError("project_not_found", "The BPMN project was not found")
    board, _actor = await _locked_board_and_actor(
        session,
        project_id=project_id,
        board_id=command.board_id,
        user_id=user_id,
        expected_revision=(
            None if board_revision_claimed else command.expected_board_revision
        ),
        include_deleted_board=include_deleted_board,
    )
    if (
        board_revision_claimed
        and board.revision != command.expected_board_revision + 1
    ):
        raise BpmnDomainError(
            "stale_board_revision",
            "The preclaimed BPMN board revision does not match the mutation envelope",
        )
    if verified_canvas_state is not None:
        if (not board_revision_claimed or validated_projection is None
            or verified_canvas_state.process.id != command.process_id
            or verified_canvas_state.process.board_id != command.board_id):
            raise BpmnDomainError("bpmn_definition_projection_mismatch", "The verified BPMN state does not match this mutation")
        # The normative caller verified and locked these exact database rows in the
        # same transaction. Reuse them instead of loading the diagram twice.
        state = verified_canvas_state
        await _materialize_canvas_rows(session, state, changed_semantic_keys)
        await _materialize_canvas_model_objects(session, state, changed_semantic_keys, include_deleted=include_deleted_board)
    else:
        state = await _load_canvas_state(
            session,
            board=board,
            process_id=command.process_id,
            include_deleted_model_objects=include_deleted_board,
        )
    if changed_geometry and (verified_canvas_state is None or validated_projection is None or changed_semantic_keys is None):
        raise BpmnDomainError("bpmn_definition_projection_mismatch", "Partial geometry requires verified projection authority")
    _require_process_access(state.process, user_id)
    if expected_definition_revision is not None:
        if state.definition is None:
            raise BpmnDomainError(
                "bpmn_definition_not_found",
                "The governed BPMN definition was not found",
            )
        if state.definition.revision != expected_definition_revision:
            raise BpmnDomainError(
                "bpmn_definition_revision_conflict",
                "The BPMN definition revision changed before the normative mutation committed",
            )
    current_normative = state.document.normative_document
    if expected_normative_graph_sha256 is not None:
        if current_normative is None:
            raise BpmnDomainError(
                "bpmn_normative_authority_missing",
                "The BPMN definition has no normative occurrence authority",
            )
        # The normative caller verified this exact graph before claiming the
        # revision and passes the locked rows in the same transaction.
        current_graph_sha256 = expected_normative_graph_sha256 if verified_canvas_state is not None else normative_authoring_graph_sha256(current_normative)
        if current_graph_sha256 != expected_normative_graph_sha256:
            raise BpmnDomainError(
                "bpmn_normative_graph_conflict",
                "The authoritative BPMN occurrence graph changed before commit",
            )
    if authoritative_document is not None:
        if authoritative_document.normative_document is None:
            raise BpmnDomainError(
                "bpmn_normative_candidate_missing",
                "An authoritative graph patch requires a normative candidate document",
            )
        merged = authoritative_document
    elif current_normative is not None and _is_lane_actor_only_patch(command):
        selection = state.document.normative_projection_selection
        if selection is None:
            raise BpmnDomainError(
                "bpmn_normative_projection_missing",
                "The authoritative BPMN lane has no saved projection selection",
            )
        candidate_authority = update_normative_lane_actor_bindings(
            state.document,
            command.upsert_lanes,
        )
        merged = project_bpmn_normative_document(
            candidate_authority,
            selected_process_occurrence_key=_rebased_normative_occurrence_key(
                current_normative,
                candidate_authority,
                selection.process_occurrence_key,
            ),
            selected_diagram_occurrence_key=_rebased_normative_occurrence_key(
                current_normative,
                candidate_authority,
                selection.diagram_occurrence_key,
            ),
        ).document
    elif current_normative is not None:
        # Standard-imported definitions are governed by the normative
        # occurrence graph.  The legacy typed patch merger cannot yet lower
        # edits into exact graph occurrences/references, so applying it would
        # silently diverge the canvas projection from canonical XML.  Fail
        # closed until the identity-aware graph patch compiler is available.
        raise BpmnDomainError(
            "normative_graph_patch_not_supported",
            "This imported BPMN definition must be edited through the normative graph API",
        )
    else:
        merged = _merge_patch(state, command)
    if (verified_canvas_state is not None and validated_projection is not None
        and validated_projection.post_report is not None and not merged.lane_inference.enabled):
        from .normalization import BpmnNormalizationResult
        normalized = BpmnNormalizationResult(merged, (), ())
    else:
        normalized = normalize_role_lanes(merged)
    if validated_projection is not None:
        if normalized.findings or normalized.document != validated_projection.document:
            raise BpmnDomainError(
                "bpmn_prevalidated_projection_mismatch",
                "The prevalidated BPMN projection differs from the persistence candidate",
            )
        pre_report = validated_projection.pre_report
        layout = validated_projection.layout
    else:
        pre_report = _accepted_findings_as_warnings(
            validate_document(
                normalized.document,
                additional_findings=normalized.findings,
            ),
            accepted_findings=accepted_validation_findings,
        )
        _raise_if_invalid(pre_report, code="bpmn_pre_validation_failed")
        layout = layout_document(normalized.document)

    created_nodes: list[UUID] = []
    updated_nodes: list[UUID] = []
    deleted_nodes: list[UUID] = []
    created_edges: list[UUID] = []
    updated_edges: list[UUID] = []
    deleted_edges: list[UUID] = []
    name_allocator = None
    if verified_canvas_state is not None:
        renamed = [spec for spec in (normalized.document.process,*normalized.document.pools,*normalized.document.lanes,
            *normalized.document.nodes,*normalized.document.conversations)
            if (node := state.nodes_by_key.get(spec.key)) is not None
            and str((node.label or {}).get("text") or "") != spec.name]
        if len(renamed) > 1:
            name_allocator = await load_project_model_object_names(session,project_id=project_id)
    async with session.begin_nested():
        if created_draft_rows is not None:
            from .draft_node_creation import revive_created_nodes
            await revive_created_nodes(session,state=state,rows=created_draft_rows,project_id=project_id,board_id=board.id,recoverable_node_ids=recoverable_node_ids)
        process = state.process
        process_spec = normalized.document.process
        process_geometry = layout.nodes[process_spec.key]
        process_changed = False
        if changed_semantic_keys is None or process_spec.key in changed_semantic_keys:
            process_changed = await _update_existing_node(
                session,
                process,
                semantic_key=process_spec.key,
                node_type="bpmnContainer",
                name=process_spec.process_element_name or process_spec.name,
                geometry=process_geometry,
                process_id=process.id,
                parent_id=None,
                lane_id=None,
                layer_index=process.layer_index,
                extra_payload={
                    "bpmn_participant_binding": (
                        process_spec.participant_binding.model_dump(mode="json")
                        if process_spec.participant_binding is not None else None
                    ),
                    "bpmn_participant_name": process_spec.primary_participant_name,
                    "bpmn_process_view_binding": (
                        process_spec.view_binding.model_dump(mode="json")
                        if process_spec.view_binding is not None else None
                    ),
                    "bpmn_process_catalogue_binding": (
                        process_spec.catalogue_binding.model_dump(mode="json")
                        if process_spec.catalogue_binding is not None else None
                    ),
                },
                name_allocator=name_allocator,
            )
        if process_changed:
            updated_nodes.append(process.id)
        # A process-only/primary-participant view can become a collaboration
        # when its first additional white-box pool is created. Keep the canvas
        # root identity while rebinding its semantic key; the old participant
        # then receives its own pool placement.
        previous_root_keys = [key for key, value in state.nodes_by_key.items() if value.id == process.id]
        displaced = state.nodes_by_key.get(process_spec.key)
        if displaced is not None and displaced.id != process.id:
            await _soft_delete_node(session, displaced, datetime.now(timezone.utc))
            deleted_nodes.append(displaced.id)
        for key in previous_root_keys:
            state.nodes_by_key.pop(key, None)
        state.nodes_by_key[process_spec.key] = process
        candidate_node_keys = {
            process_spec.key,
            *[item.key for item in normalized.document.pools],
            *[item.key for item in normalized.document.lanes],
            *[item.key for item in normalized.document.nodes],
            *[item.key for item in normalized.document.conversations],
        }
        now = datetime.now(timezone.utc)
        retired_nodes={node.id for key,node in state.nodes_by_key.items() if key not in candidate_node_keys}
        retired_models={node.model_object_id for node in state.nodes_by_key.values() if node.id in retired_nodes and node.model_object_id}
        live_flow_keys={flow.key for flow in normalized.document.flows}|{link.key for link in normalized.document.conversation_links}
        retired_edges={edge.id for key,edge in state.edges_by_key.items() if key not in live_flow_keys}
        from ..model_object_references import referenced_model_object_ids
        shared_models=await referenced_model_object_ids(session,retired_models,excluded_node_ids=retired_nodes,excluded_edge_ids=retired_edges)
        for key, existing in state.nodes_by_key.items():
            if key == process_spec.key or key in candidate_node_keys:
                continue
            await _soft_delete_node(session, existing, now,preserve_catalogue=existing.model_object_id in shared_models)
            deleted_nodes.append(existing.id)
        candidate_edge_keys = {
            *[flow.key for flow in normalized.document.flows],
            *[link.key for link in normalized.document.conversation_links],
        }
        for key, existing in state.edges_by_key.items():
            if key in candidate_edge_keys:
                continue
            existing.deleted_at = now
            existing.revision += 1
            deleted_edges.append(existing.id)

        node_order = 0 if changed_semantic_keys is not None else int(await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
        )) or 0)
        active_nodes: dict[str, CanvasNode] = {process_spec.key: process}
        offset = 1
        for pool_spec in sorted(normalized.document.pools, key=lambda item: (item.order, item.key)):
            if changed_semantic_keys is not None and pool_spec.key not in changed_semantic_keys:
                node, created, changed = state.nodes_by_key[pool_spec.key], False, False
            else:
                node, created, changed = await _upsert_node(
                    session,
                    state=state,
                    project_id=project_id,
                    board_id=board.id,
                    process_id=process.id,
                    semantic_key=pool_spec.key,
                    node_type="bpmnPool",
                    name=pool_spec.name,
                    geometry=layout.nodes[pool_spec.key],
                    parent_id=process.id,
                    lane_id=None,
                    layer_index=process.layer_index,
                    sort_order=node_order + offset,
                    extra_payload={
                        "bpmn_participant_key": pool_spec.key,
                        "bpmn_participant_binding": (
                            pool_spec.participant_binding.model_dump(mode="json")
                            if pool_spec.participant_binding is not None else None
                        ),
                    },
                    name_allocator=name_allocator,
                )
            active_nodes[pool_spec.key] = node
            if created:
                created_nodes.append(node.id)
            elif changed:
                updated_nodes.append(node.id)
            offset += 1
        if changed_semantic_keys is None:
            await session.flush()
        for kind, spec in _ordered_canvas_elements(normalized.document):
            if changed_semantic_keys is not None and spec.key not in changed_semantic_keys:
                node, created, changed = state.nodes_by_key[spec.key], False, False
            elif kind == "lane":
                lane_spec = spec
                assert isinstance(lane_spec, BpmnLaneSpec)
                parent_key = (
                    lane_spec.parent_lane_key
                    or lane_spec.owner_subprocess_key
                    or lane_spec.pool_key
                    or process_spec.key
                )
                node, created, changed = await _upsert_node(
                    session,
                    state=state,
                    project_id=project_id,
                    board_id=board.id,
                    process_id=process.id,
                    semantic_key=lane_spec.key,
                    node_type="bpmnLane",
                    name=lane_spec.name,
                    geometry=layout.nodes[lane_spec.key],
                    parent_id=active_nodes[parent_key].id,
                    lane_id=None,
                    layer_index=process.layer_index,
                    sort_order=node_order + offset,
                    extra_payload={
                        "bpmn_role": lane_spec.role,
                        "bpmn_actor_binding": (
                            lane_spec.actor_binding.model_dump(mode="json")
                            if lane_spec.actor_binding is not None
                            else None
                        ),
                        "bpmn_lane_inferred": lane_spec.inferred,
                        "bpmn_parent_lane_key": lane_spec.parent_lane_key,
                        "bpmn_owner_subprocess_key": lane_spec.owner_subprocess_key,
                    },
                    name_allocator=name_allocator,
                )
            else:
                node_spec = spec
                assert isinstance(node_spec, BpmnNodeSpec)
                lane = active_nodes.get(node_spec.lane_key) if node_spec.lane_key else None
                node, created, changed = await _upsert_node(
                    session,
                    state=state,
                    project_id=project_id,
                    board_id=board.id,
                    process_id=process.id,
                    semantic_key=node_spec.key,
                    node_type=node_spec.node_type,
                    name=node_spec.name,
                    geometry=layout.nodes[node_spec.key],
                    parent_id=active_nodes[_canvas_parent_key(normalized.document, node_spec)].id,
                    lane_id=lane.id if lane else None,
                    layer_index=process.layer_index,
                    sort_order=node_order + offset,
                    extra_payload={
                        **_subtype_payload(node_spec),
                        **_generic_normative_payload(normalized.document, node_spec.key),
                    },
                    allowed_semantic_type_changes=allowed_semantic_type_changes,
                    name_allocator=name_allocator,
                )
            active_nodes[spec.key] = node
            if created:
                created_nodes.append(node.id)
            elif changed:
                updated_nodes.append(node.id)
            offset += 1
            if changed_semantic_keys is None:
                await session.flush()
        for conversation in _ordered_conversations(normalized.document):
            node_type = _conversation_canvas_type(conversation.conversation_type)
            if changed_semantic_keys is not None and conversation.key not in changed_semantic_keys:
                node, created, changed = state.nodes_by_key[conversation.key], False, False
            else:
                node, created, changed = await _upsert_node(
                session,
                state=state,
                project_id=project_id,
                board_id=board.id,
                process_id=process.id,
                semantic_key=conversation.key,
                node_type=node_type,
                name=conversation.name,
                geometry=layout.nodes[conversation.key],
                parent_id=process.id,
                lane_id=None,
                layer_index=process.layer_index,
                sort_order=node_order + offset,
                extra_payload={
                    "bpmn_conversation_type": conversation.conversation_type,
                    "bpmn_parent_subconversation_key": conversation.parent_subconversation_key,
                    "bpmn_participant_keys": conversation.participant_keys,
                },
                name_allocator=name_allocator,
            )
            active_nodes[conversation.key] = node
            if created:
                created_nodes.append(node.id)
            elif changed:
                updated_nodes.append(node.id)
            offset += 1
        if changed_semantic_keys is None:
            await session.flush()

        edge_order = 0 if changed_semantic_keys is not None else int(await session.scalar(select(func.count()).select_from(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        )) or 0)
        active_edges: dict[str, CanvasEdge] = {}
        for offset, flow in enumerate(normalized.document.flows):
            existing = state.edges_by_key.get(flow.key)
            preferred = (preferred_edge_ids or {}).get(flow.key)
            if existing is None and preferred in recoverable_edge_ids:
                existing = await session.get(CanvasEdge,preferred)
                if existing is None or existing.deleted_at is None or existing.board_id != board.id or (existing.style or {}).get("bpmn_semantic_key") != flow.key:
                    raise BpmnDomainError("bpmn_flow_client_identity_conflict","The restored connector lost its exact scoped row")
                existing.deleted_at = None
                existing.revision += 1
                updated_edges.append(existing.id)
            if changed_semantic_keys is not None and (not changed_geometry or flow.key not in changed_semantic_keys):
                if existing is None:
                    raise BpmnDomainError(
                        "bpmn_edge_projection_missing",
                        "The scalar BPMN edit lost an existing flow projection",
                    )
                if flow.key in changed_semantic_keys and existing.label != flow.name:
                    existing.label = flow.name
                    existing.revision += 1
                    updated_edges.append(existing.id)
                active_edges[flow.key] = existing
                continue
            route = layout.flows[flow.key]
            if existing:
                target_values = {
                    "source_node_id": active_nodes[flow.source_key].id,
                    "target_node_id": active_nodes[flow.target_key].id,
                    "source": {
                    "port": route.source_port,
                    "offset": route.source_offset,
                    **(
                        {"x": route.source_point.x, "y": route.source_point.y}
                        if route.source_point is not None else {}
                    ),
                    },
                    "target": {
                    "port": route.target_port,
                    "offset": route.target_offset,
                    **(
                        {"x": route.target_point.x, "y": route.target_point.y}
                        if route.target_point is not None else {}
                    ),
                    },
                    "waypoints": [point.model_dump() for point in route.waypoints],
                    "routing": route.routing,
                    "style": _flow_style(flow, existing.style),
                    "label": flow.name,
                    "directed": (
                        flow.flow_kind != "association"
                        or flow.association_direction != "none"
                    ),
                    "rewirable": True,
                }
                if any(
                    getattr(existing, field) != value
                    for field, value in target_values.items()
                ):
                    for field, value in target_values.items():
                        setattr(existing, field, value)
                    existing.revision += 1
                    updated_edges.append(existing.id)
                edge = existing
            else:
                edge = _new_edge(
                    board_id=board.id,
                    flow=flow,
                    layout=layout,
                    source_id=active_nodes[flow.source_key].id,
                    target_id=active_nodes[flow.target_key].id,
                    sort_order=edge_order + offset,
                    edge_id=(preferred_edge_ids or {}).get(flow.key),
                )
                session.add(edge)
                created_edges.append(edge.id)
            active_edges[flow.key] = edge
        conversation_edge_offset = len(normalized.document.flows)
        for offset, link in enumerate(sorted(normalized.document.conversation_links, key=lambda item: item.key), start=conversation_edge_offset):
            existing = state.edges_by_key.get(link.key)
            if changed_semantic_keys is not None:
                if existing is None:
                    raise BpmnDomainError(
                        "bpmn_edge_projection_missing",
                        "The scalar BPMN edit lost an existing conversation projection",
                    )
                active_edges[link.key] = existing
                continue
            route = layout.conversation_links[link.key]
            if existing:
                source_point = (
                    (route.source_point.x, route.source_point.y)
                    if route.source_point is not None
                    else _layout_endpoint_point(
                        layout.participants[link.participant_key],
                        route.source_port,
                        route.source_offset,
                    )
                )
                target_point = (
                    (route.target_point.x, route.target_point.y)
                    if route.target_point is not None
                    else _layout_endpoint_point(
                        layout.nodes[link.conversation_key],
                        route.target_port,
                        route.target_offset,
                    )
                )
                target_values = {
                    "source_node_id": active_nodes[link.participant_key].id,
                    "target_node_id": active_nodes[link.conversation_key].id,
                    "source": {
                        "port": route.source_port,
                        "offset": route.source_offset,
                        "x": source_point[0],
                        "y": source_point[1],
                    },
                    "target": {
                        "port": route.target_port,
                        "offset": route.target_offset,
                        "x": target_point[0],
                        "y": target_point[1],
                    },
                    "waypoints": [point.model_dump() for point in route.waypoints],
                    "routing": route.routing,
                    "style": {
                        **(existing.style or {}),
                        "bpmnFlow": True,
                        "bpmnFlowKind": "conversation_link",
                        "bpmn_semantic_key": link.key,
                        "lineStyle": "dashed",
                    },
                    "label": "",
                    "directed": False,
                    "rewirable": True,
                }
                if any(
                    getattr(existing, field) != value
                    for field, value in target_values.items()
                ):
                    for field, value in target_values.items():
                        setattr(existing, field, value)
                    existing.revision += 1
                    updated_edges.append(existing.id)
                edge = existing
            else:
                edge = _new_routed_edge(
                    board_id=board.id,
                    semantic_key=link.key,
                    flow_kind="conversation_link",
                    label="",
                    route=route,
                    source_id=active_nodes[link.participant_key].id,
                    target_id=active_nodes[link.conversation_key].id,
                    sort_order=edge_order + offset,
                    directed=False,
                    edge_id=(preferred_edge_ids or {}).get(link.key),
                    source_point=(
                        (route.source_point.x, route.source_point.y)
                        if route.source_point is not None
                        else _layout_endpoint_point(
                            layout.participants[link.participant_key],
                            route.source_port,
                            route.source_offset,
                        )
                    ),
                    target_point=(
                        (route.target_point.x, route.target_point.y)
                        if route.target_point is not None
                        else _layout_endpoint_point(
                            layout.nodes[link.conversation_key],
                            route.target_port,
                            route.target_offset,
                        )
                    ),
                )
                session.add(edge)
                created_edges.append(edge.id)
            active_edges[link.key] = edge
        if not board_revision_claimed:
            board.revision += 1
        await session.flush()
        if changed_semantic_keys is not None:
            changed_node_ids = set(created_nodes) | set(updated_nodes)
            changed_edge_ids = set(created_edges) | set(updated_edges)
            # Catalogue snapshots must reflect a rename/type change before
            # computing the receipt and the immutable saved-version binding.
            state.model_objects_by_id.update(await _load_bpmn_model_objects(
                session,
                nodes=[node for node in active_nodes.values() if node.id in changed_node_ids],
                edges=[edge for edge in active_edges.values() if edge.id in changed_edge_ids],
                lock=False,
                include_deleted=include_deleted_board,
            ))
        model_objects_by_id = (
            state.model_objects_by_id
            if changed_semantic_keys is not None
            else await _load_bpmn_model_objects(
                session,
                nodes=list(active_nodes.values()),
                edges=list(active_edges.values()),
                lock=False,
                include_deleted=include_deleted_board,
            )
        )
        post_report = (validated_projection.post_report
            if validated_projection is not None and verified_canvas_state is not None and validated_projection.post_report is not None
            else _accepted_findings_as_warnings(
                _post_report(normalized.document, process, active_nodes, active_edges),
                accepted_findings=accepted_validation_findings,
            ))
        _raise_if_invalid(post_report, code="bpmn_post_validation_failed")
        if validated_projection is not None:
            canonical = validated_projection.canonical
            xml_result = validated_projection.xml_result
        else:
            canonical = serialize_bpmn_document(normalized.document, layout)
            import_catalog = (
                normative_import_catalog(normalized.document.normative_document)
                if normalized.document.normative_document is not None
                else None
            )
            xml_result = validate_bpmn_xml(
                canonical.xml,
                import_catalog=import_catalog,
                normative_authority=normalized.document.normative_document is not None,
            )
        xml_report = _accepted_findings_as_warnings(
            xml_result.report,
            accepted_findings=accepted_validation_findings,
        )
        _raise_if_invalid(xml_report, code="bpmn_xml_validation_failed")
        validation_evidence = (
            validated_projection.validation_evidence
            if validated_projection is not None
            else _canonical_validation_evidence(
                normalized.document, canonical, layout, xml_result,
            )
        )
        definition = state.definition
        previous_semantic_snapshot=definition.semantic_document if definition is not None else None
        if definition is None:
            if not process.model_object_id:
                raise BpmnDomainError("bpmn_definition_model_object_missing", "The BPMN process has no model object for its canonical definition")
            definition = BpmnDefinition(
                project_id=project_id,
                process_model_object_id=process.model_object_id,
                standard_version="2.0.2",
                conformance_class="process_modeling",
                revision=0,
            )
            session.add(definition)
        definition.revision += 1
        if verified_canvas_state is not None and validated_projection is not None:
            from .verified_persistence import verified_process_document_payload
            semantic_payload = verified_process_document_payload(
                canonical.semantic_document,
                previous_document=verified_canvas_state.document,
                previous_payload=definition.semantic_document,
                _normalized_previous=(definition.validation_report or {}).get("normative_json_encoding") == NORMALIZED_OCCURRENCE_JSON,
            )
        else:
            semantic_payload = canonical.semantic_document.model_dump(mode="json")
        semantic_snapshot = owned_json_snapshot(semantic_payload)
        authority_payload = semantic_snapshot.get("normative_document")
        if authority_payload is not None and len(canonical_json_bytes(authority_payload)) > MAX_NORMATIVE_PERSISTED_BYTES:
            raise BpmnDomainError(
                "normative_graph_storage_limit_exceeded",
                "Expanded normative graph exceeds the 32 MB persistence safety boundary",
            )
        # The exact encoded authority is also used for its digest below. Size
        # checking here avoids serializing the entire graph twice per edit.
        # Retire the prior cache slot before binding the new revision. A
        # temporary fifth entry must not evict an unrelated board's snapshot.
        if previous_semantic_snapshot is not semantic_snapshot:
            from ..bpmn_json import retire_semantic_snapshot
            retire_semantic_snapshot(previous_semantic_snapshot)
        definition.semantic_document = semantic_snapshot
        definition.canonical_xml = canonical.xml
        definition.validation_report = {
            "normative_json_encoding": NORMALIZED_OCCURRENCE_JSON,
            "layout_validation": {
                "status": "pending" if validated_projection is not None and validated_projection.layout_checks_deferred else "complete",
                "message": "Draft saved. Run Validate to review all layout findings." if validated_projection is not None and validated_projection.layout_checks_deferred else "Layout checks completed.",
            },
            "pre_validation": pre_report.model_dump(mode="json"),
            "post_validation": post_report.model_dump(mode="json"),
            "xml_validation": xml_report.model_dump(mode="json"),
            "semantic_sha256": canonical.semantic_sha256,
            **(
                {"normative_authoring_graph_sha256": document_json_sha256(definition.semantic_document["normative_document"])}
                if normalized.document.normative_document is not None
                else {}
            ),
            "xsd_validation": {
                "performed": xml_result.xsd_validation_performed,
                "validator": xml_result.xsd_validator,
                "normative_schema_url": xml_result.normative_schema_url,
            },
            "canvas_state": bpmn_canvas_validation_evidence(
                board=board,
                process=process,
                nodes_by_key=active_nodes,
                edges_by_key=active_edges,
                model_objects_by_id=model_objects_by_id,
            ),
            **validation_evidence,
            **(
                {"source_import": state.definition.validation_report["source_import"]}
                if state.definition is not None
                and isinstance(state.definition.validation_report, dict)
                and isinstance(
                    state.definition.validation_report.get("source_import"),
                    dict,
                )
                else {}
            ),
        }
        definition.updated_by_id = user_id
        await session.flush()

    return BpmnMutationResult(
        operation="patch",
        board_id=board.id,
        process_id=process.id,
        board_revision=board.revision,
        definition_id=definition.id,
        definition_revision=definition.revision,
        semantic_sha256=canonical.semantic_sha256,
        created_node_ids=created_nodes,
        updated_node_ids=updated_nodes,
        deleted_node_ids=deleted_nodes,
        created_edge_ids=created_edges,
        updated_edge_ids=updated_edges,
        deleted_edge_ids=deleted_edges,
        inferred_lane_keys=list(normalized.inferred_lane_keys),
        pre_validation=pre_report,
        post_validation=post_report,
        xml_validation=xml_report,
        document=normalized.document,
    )


async def _upsert_node(
    session: AsyncSession,
    *,
    state: _CanvasState,
    project_id: UUID,
    board_id: UUID,
    process_id: UUID,
    semantic_key: str,
    node_type: str,
    name: str,
    geometry,
    parent_id: UUID,
    lane_id: UUID | None,
    layer_index: int,
    sort_order: int,
    extra_payload: dict[str, Any],
    allowed_semantic_type_changes: frozenset[tuple[str, str, str]] | None = None,
    name_allocator=None,
) -> tuple[CanvasNode, bool, bool]:
    existing = state.nodes_by_key.get(semantic_key)
    if existing:
        conversation_types = {"bpmnConversation", "bpmnSubConversation", "bpmnCallConversation"}
        compatible_conversation_change = existing.node_type in conversation_types and node_type in conversation_types
        explicitly_allowed = (
            semantic_key,
            existing.node_type,
            node_type,
        ) in (allowed_semantic_type_changes or frozenset())
        if (
            existing.node_type != node_type
            and not compatible_conversation_change
            and not explicitly_allowed
        ):
            raise BpmnDomainError(
                "semantic_type_change_denied",
                f"Semantic key {semantic_key!r} is already persisted as {existing.node_type}; create a new key to change type",
            )
        changed = await _update_existing_node(
            session,
            existing,
            semantic_key=semantic_key,
            node_type=node_type,
            name=name,
            geometry=geometry,
            process_id=process_id,
            parent_id=parent_id,
            lane_id=lane_id,
            layer_index=layer_index,
            extra_payload=extra_payload,
            name_allocator=name_allocator,
        )
        return existing, False, changed
    return await _new_node(
        session,
        project_id=project_id,
        board_id=board_id,
        process_id=process_id,
        semantic_key=semantic_key,
        node_type=node_type,
        name=name,
        geometry=geometry,
        parent_id=parent_id,
        lane_id=lane_id,
        layer_index=layer_index,
        sort_order=sort_order,
        extra_payload=extra_payload,
    ), True, True


async def _update_existing_node(
    session: AsyncSession,
    node: CanvasNode,
    *,
    semantic_key: str,
    node_type: str,
    name: str,
    geometry,
    process_id: UUID,
    parent_id: UUID | None,
    lane_id: UUID | None,
    layer_index: int,
    extra_payload: dict[str, Any],
    name_allocator=None,
) -> bool:
    model_object = await session.get(ModelObject, node.model_object_id) if node.model_object_id else None
    model_object_changed = False
    if model_object:
        target_metadata = {
            **{
                key: value
                for key, value in (model_object.metadata_values or {}).items()
                if key not in BPMN_CANONICAL_NODE_PAYLOAD_KEYS
            },
            "bpmn_semantic_key": semantic_key,
            "bpmn_profile": BPMN_OPERATIONAL_PROFILE_ID,
            **{key: value for key, value in extra_payload.items() if value is not None},
        }
        if model_object.object_type != node_type:
            model_object.object_type = node_type
            model_object_changed = True
        existing_canvas_name = (
            str(node.label.get("text"))
            if isinstance(node.label, dict) and node.label.get("text") is not None
            else ""
        )
        if existing_canvas_name != name:
            target_catalogue_name = (name_allocator.rename(model_object.id,node_type,name)
                if name_allocator is not None else await unique_model_object_name(
                    session, project_id=model_object.project_id, object_type=node_type,
                    name=name, exclude_model_object_id=model_object.id))
            if model_object.name != target_catalogue_name:
                model_object.name = target_catalogue_name
                model_object_changed = True
        if model_object.metadata_values != target_metadata:
            model_object.metadata_values = target_metadata
            model_object_changed = True
    payload = {
        key: value
        for key, value in (node.payload or {}).items()
        if key not in BPMN_CANONICAL_NODE_PAYLOAD_KEYS
    }
    target_values = {
        "node_type": node_type,
        "x": geometry.x,
        "y": geometry.y,
        "width": geometry.width,
        "height": geometry.height,
        "style": {**_node_style(node_type), **(node.style or {})},
        "label": _node_label(node_type, name, node.label),
        "lift": _node_lift(node_type),
        "parent_node_id": parent_id,
        "layer_index": layer_index,
        "payload": _semantic_payload(
            key=semantic_key,
            node_type=node_type,
            process_id=process_id,
            lane_id=lane_id,
            existing=payload,
            # Keep explicit nulls in the canonical canvas payload. New BPMN
            # nodes are created with these optional fields present, so
            # dropping them on the next projection turns a semantic-only
            # mutation into a spurious canvas revision.
            extra=extra_payload,
        ),
    }
    node_changed = any(
        getattr(node, field) != value
        for field, value in target_values.items()
    )
    if node_changed:
        for field, value in target_values.items():
            setattr(node, field, value)
        node.revision += 1
    return node_changed or model_object_changed


async def _soft_delete_node(session: AsyncSession, node: CanvasNode, timestamp: datetime, *, preserve_catalogue: bool | None = None) -> None:
    if preserve_catalogue is None and node.model_object_id:
        from ..model_object_references import referenced_model_object_ids
        preserve_catalogue=node.model_object_id in await referenced_model_object_ids(session,{node.model_object_id},excluded_node_ids={node.id})
    node.deleted_at = timestamp
    node.revision += 1
    model_object = await session.get(ModelObject, node.model_object_id) if node.model_object_id else None
    if model_object and not preserve_catalogue:
        model_object.deleted_at = timestamp


def validate_bpmn_operation(operation: str, payload: dict[str, Any]) -> list[str]:
    """Fast schema/preflight validation for proposal admission.

    Patch validation that depends on current canvas state is intentionally
    repeated in :func:`apply_bpmn_operation` under the caller's transaction.
    """

    try:
        if operation == "create_bpmn_process_v2":
            command = BpmnProcessCreate.model_validate(payload)
            process_title = (
                command.document.process.process_element_name
                or command.document.process.name
            ).strip()
            participant_name = (
                command.document.process.primary_participant_name or ""
            ).strip()
            if not participant_name:
                return [
                    "document.process.primary_participant_name is required: name the team, organisation, system, or external party represented by the primary pool."
                ]
            if participant_name.casefold() == process_title.casefold():
                return [
                    "document.process.primary_participant_name: The primary pool must name who participates, not repeat the process title."
                ]
            normalized = normalize_role_lanes(command.document)
            report = validate_document(normalized.document, additional_findings=normalized.findings)
            errors = [
                _provider_validation_message(item)
                for item in report.findings
                if item.severity == "error"
            ]
            if errors:
                return errors
            projected = validate_projected_canvas_state(
                normalized.document,
                additional_findings=normalized.findings,
            )
            return [
                _provider_validation_message(item)
                for item in projected.findings
                if item.severity == "error"
            ]
        if operation == "patch_bpmn_process":
            command = BpmnProcessPatch.model_validate(payload)
            return _duplicate_patch_keys(command)
        return [f"Unsupported BPMN operation: {operation}"]
    except ValidationError as error:
        return [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors(include_url=False)
        ]


def _provider_validation_message(finding: BpmnValidationFinding) -> str:
    """Preserve actionable element identities in specialist repair feedback."""

    details: list[str] = []
    if finding.element_refs:
        details.append(f"elements: {', '.join(finding.element_refs)}")
    if finding.suggested_fix:
        details.append(f"suggested fix: {finding.suggested_fix}")
    if not details:
        return finding.message
    return f"{finding.message} ({'; '.join(details)})"


async def apply_bpmn_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: Literal["create_bpmn_process_v2", "patch_bpmn_process"] | str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    """Stable transaction-aware entrypoint for Agent/Goal change-set wiring."""

    errors = validate_bpmn_operation(operation, payload)
    if errors:
        raise BpmnDomainError("invalid_bpmn_operation", "; ".join(errors))
    if operation == "create_bpmn_process_v2":
        process_payload = (
            payload.get("document", {}).get("process", {})
            if isinstance(payload.get("document"), dict)
            else {}
        )
        requested_anchor = None
        if isinstance(process_payload, dict):
            x = process_payload.get("x")
            y = process_payload.get("y")
            if (
                isinstance(x, (int, float)) and not isinstance(x, bool)
                and isinstance(y, (int, float)) and not isinstance(y, bool)
            ):
                requested_anchor = (float(x), float(y))
        result = await create_bpmn_process_v2(
            session,
            project_id=project_id,
            user_id=user_id,
            command=BpmnProcessCreate.model_validate(payload),
            placement_policy=placement_policy,
            requested_anchor=requested_anchor,
        )
    elif operation == "patch_bpmn_process":
        result = await patch_bpmn_process(
            session,
            project_id=project_id,
            user_id=user_id,
            command=BpmnProcessPatch.model_validate(payload),
        )
    else:
        raise BpmnDomainError("unsupported_bpmn_operation", f"Unsupported BPMN operation: {operation}")
    return result.model_dump(mode="json")
