from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import isclose, isfinite
from typing import Any

from .capabilities import BPMN_MODEL_NS, element_capability
from .conformance import process_modeling_conformance_status
from .schemas import (
    BpmnFlowSpec,
    BpmnProcessDocument,
    BpmnValidationFinding,
    BpmnValidationPhase,
    BpmnValidationReport,
)
from .semantic_rules import (
    embedded_subprocess_direct_io_rule,
    semantic_rule_applies_to_native_child,
)
from .spatial_index import SpatialBounds, StaticSpatialIndex, segment_spatial_bounds
from .xsd_registry import clark, normative_xsd_registry

FLOW_NODE_TYPES = {
    "bpmnStartEvent",
    "bpmnTask",
    "bpmnSubProcess",
    "bpmnCallActivity",
    "bpmnIntermediateEvent",
    "bpmnBoundaryEvent",
    "bpmnEndEvent",
    "bpmnGateway",
}
ACTIVITY_TYPES = {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}
CATCH_EVENT_TYPES = {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent"}
THROW_EVENT_TYPES = {"bpmnIntermediateEvent", "bpmnEndEvent"}
IO_OWNER_TYPES = ACTIVITY_TYPES | CATCH_EVENT_TYPES | THROW_EVENT_TYPES
DATA_NODE_TYPES = {"bpmnDataObject", "bpmnDataStore", "bpmnDataInput", "bpmnDataOutput"}
ARTIFACT_NODE_TYPES = DATA_NODE_TYPES | {"bpmnAnnotation", "bpmnGroup"}
CANONICAL_LANE_GUTTER = 16.0
CANVAS_GEOMETRY_TOLERANCE = 0.01
CANONICAL_PARTICIPANT_HEADER_HEIGHT = 48.0
CANONICAL_PROCESS_ROOT_HEADER_HEIGHT = 48.0
CANONICAL_SUBPROCESS_LANE_HEADER_HEIGHT = 58.0
CANONICAL_LANE_CONTAINER_INSET = 16.0
BOUNDARY_EVENT_MIN_OVERLAP_RATIO = 0.20
BOUNDARY_EVENT_MAX_OVERLAP_RATIO = 0.55


def _native_xml_local_name(document: BpmnProcessDocument, key: str) -> str | None:
    if key == "definitions":
        return "definitions"
    if key == "collaboration":
        return "collaboration"
    if key == document.process.key:
        return "process"
    pool = next((item for item in document.pools if item.key == key), None)
    if pool:
        return "participant"
    lane = next((item for item in document.lanes if item.key == key), None)
    if lane:
        return "lane"
    node = next((item for item in document.nodes if item.key == key), None)
    if node:
        if node.node_type == "bpmnTask":
            return node.task_type or "task"
        if node.node_type == "bpmnSubProcess":
            return "transaction" if node.is_transaction else "adHocSubProcess" if node.is_ad_hoc else "subProcess"
        if node.node_type == "bpmnCallActivity":
            return "callActivity"
        if node.node_type == "bpmnGateway":
            return {
                "exclusive": "exclusiveGateway",
                "parallel": "parallelGateway",
                "inclusive": "inclusiveGateway",
                "event_based": "eventBasedGateway",
                "complex": "complexGateway",
            }[node.gateway_type or "exclusive"]
        if node.node_type == "bpmnStartEvent":
            return "startEvent"
        if node.node_type == "bpmnEndEvent":
            return "endEvent"
        if node.node_type == "bpmnBoundaryEvent":
            return "boundaryEvent"
        if node.node_type == "bpmnIntermediateEvent":
            return "intermediateThrowEvent" if node.event_behavior == "throw" else "intermediateCatchEvent"
        return {
            "bpmnDataObject": "dataObjectReference",
            "bpmnDataStore": "dataStoreReference",
            "bpmnDataInput": "dataInput",
            "bpmnDataOutput": "dataOutput",
            "bpmnAnnotation": "textAnnotation",
            "bpmnGroup": "group",
        }.get(node.node_type)
    flow = next((item for item in document.flows if item.key == key), None)
    if flow:
        return {
            "sequence": "sequenceFlow",
            "message": "messageFlow",
            "association": "association",
            "data_input": "dataInputAssociation",
            "data_output": "dataOutputAssociation",
        }[flow.flow_kind]
    activity_item_flow = next(
        (item for item in document.flows if item.activity_item_key == key), None,
    )
    if activity_item_flow:
        return "dataInput" if activity_item_flow.flow_kind == "data_input" else "dataOutput"
    if any(item.key == key for item in document.messages):
        return "message"
    if any(item.key == key for item in document.correlations):
        return "correlationKey"
    if any(item.key == key for item in document.resources):
        return "resource"
    performer = next((item for item in document.performers if item.key == key), None)
    if performer:
        return performer.performer_type
    conversation = next((item for item in document.conversations if item.key == key), None)
    if conversation:
        return conversation.conversation_type
    if any(item.key == key for item in document.conversation_links):
        return "conversationLink"
    return None


def _server_owned_native_attributes(
    document: BpmnProcessDocument,
    target_key: str,
) -> frozenset[str]:
    """Attributes whose authoritative value comes from the typed document."""

    local_name = _native_xml_local_name(document, target_key)
    owned = {"id", "name"}
    if local_name == "process":
        owned.add("isExecutable")
    if local_name == "participant":
        owned.add("processRef")
    if local_name == "boundaryEvent":
        owned.update({"attachedToRef", "cancelActivity"})
    if local_name == "callActivity":
        owned.add("calledElement")
    if local_name in {
        "task", "userTask", "serviceTask", "manualTask", "scriptTask", "businessRuleTask", "sendTask", "receiveTask",
        "subProcess", "adHocSubProcess", "transaction", "callActivity",
    }:
        owned.update({"isForCompensation", "default"})
    if local_name in {"subProcess", "adHocSubProcess", "transaction"}:
        owned.add("triggeredByEvent")
    if local_name in {"exclusiveGateway", "inclusiveGateway", "complexGateway"}:
        owned.add("default")
    if local_name in {"startEvent", "intermediateCatchEvent", "boundaryEvent"}:
        owned.add("parallelMultiple")
    if local_name in {"dataInput", "dataOutput"}:
        owned.add("isCollection")
    if local_name == "dataObjectReference":
        owned.add("dataObjectRef")
    if local_name == "dataStoreReference":
        owned.add("dataStoreRef")
    if local_name == "group":
        owned.add("categoryValueRef")
    if local_name in {"sequenceFlow", "messageFlow", "association", "conversationLink"}:
        owned.update({"sourceRef", "targetRef"})
    if local_name == "association":
        owned.add("associationDirection")
    if local_name == "callConversation":
        owned.add("calledCollaborationRef")
    return frozenset(owned)


@dataclass(frozen=True, slots=True)
class CanvasNodeSnapshot:
    id: str
    semantic_key: str
    node_type: str
    parent_id: str | None
    process_id: str | None
    lane_id: str | None
    x: float
    y: float
    width: float
    height: float
    label_text: str | None = None


@dataclass(frozen=True, slots=True)
class CanvasEdgeSnapshot:
    id: str
    semantic_key: str
    source_key: str
    target_key: str
    source_port: str | None
    target_port: str | None
    waypoints: tuple[tuple[float, float], ...]
    routing: str
    flow_kind: str | None
    source_offset: float = 0.5
    target_offset: float = 0.5
    source_point: tuple[float, float] | None = None
    target_point: tuple[float, float] | None = None
    manual_route: bool = False


def _finding(
    code: str,
    severity: str,
    message: str,
    *element_refs: str,
    suggested_fix: str = "",
    data: dict[str, Any] | None = None,
) -> BpmnValidationFinding:
    return BpmnValidationFinding(
        code=code,
        severity=severity,
        message=message,
        element_refs=list(element_refs),
        suggested_fix=suggested_fix,
        data=data or {},
    )


LAYOUT_ADVISORY_CODES = frozenset({
    "flow_not_smoothstep",
    "node_overlap", "di_shape_overlap", "di_shape_intersects_label", "di_label_overlap",
    "flow_route_overlap", "flow_route_crossing", "flow_route_intersects_element",
    "conversation_link_route_intersects_element", "di_edge_intersects_label",
    "di_edge_intersects_shape", "di_edge_route_overlap", "di_edge_route_crossing",
    # Draft geometry is editable even while it needs a layout repair. Identity,
    # ownership, finite bounds and canonical graph parity remain hard checks.
    "node_outside_parent", "lane_outside_participant", "sibling_lane_overlap",
    "sibling_lane_band_misaligned", "sibling_lane_partition_gap",
    "di_element_outside_container", "di_lane_outside_container",
    "di_sibling_lane_band_misaligned", "di_sibling_lane_partition_gap",
    "di_lane_header_clearance_invalid", "di_subprocess_lane_clearance_invalid",
    "di_nested_lane_inset_invalid", "di_participant_label_space_invalid",
    "boundary_event_detached", "boundary_event_not_on_perimeter", "boundary_event_overlap_invalid",
    "di_boundary_event_detached", "di_boundary_event_not_on_perimeter", "di_boundary_event_overlap_invalid",
    "bpmn_route_outside_canvas_root", "flow_waypoints_not_orthogonal", "di_route_not_orthogonal",
    "di_edge_source_not_anchored", "di_edge_target_not_anchored",
})

# These transitions retain every element and connector and remain valid XML.
# Let the editor repair BPMN meaning after changing a connected element's type.
DRAFT_MODEL_ADVISORY_CODES = frozenset({
    "start_has_incoming_sequence", "end_has_outgoing_sequence",
    "event_based_gateway_target_invalid", "event_based_gateway_branch_metadata",
})


def validation_report(
    phase: BpmnValidationPhase,
    findings: Iterable[BpmnValidationFinding],
    *,
    validated_version_ref: str | None = None,
) -> BpmnValidationReport:
    items = [finding.model_copy(update={"severity": "warning"})
        if finding.severity == "error" and finding.code in (LAYOUT_ADVISORY_CODES | DRAFT_MODEL_ADVISORY_CODES) else finding
        for finding in findings]
    errors = sum(item.severity == "error" for item in items)
    warnings = sum(item.severity == "warning" for item in items)
    conformance = process_modeling_conformance_status()
    return BpmnValidationReport(
        phase=phase,
        valid=errors == 0,
        error_count=errors,
        warning_count=warnings,
        findings=items,
        validated_version_ref=validated_version_ref,
        process_modeling_conformance_ready=bool(conformance["ready"]),
        conformance_gap_codes=list(conformance["gap_codes"]),
    )


def _duplicates(values: Iterable[str]) -> set[str]:
    seen: set[str] = set()
    repeated: set[str] = set()
    for value in values:
        if value in seen:
            repeated.add(value)
        seen.add(value)
    return repeated


def _participant_for_lane(document: BpmnProcessDocument, lane_key: str) -> str | None:
    lanes = {lane.key: lane for lane in document.lanes}
    nodes = {node.key: node for node in document.nodes}

    key = lane_key
    seen: set[str] = set()
    while True:
        lane = lanes.get(key)
        if lane is None:
            return document.process.key
        if lane.key in seen:
            return None
        if lane.pool_key is not None:
            return lane.pool_key
        seen.add(lane.key)
        if lane.parent_lane_key:
            key = lane.parent_lane_key
            continue
        if lane.owner_subprocess_key:
            owner = nodes.get(lane.owner_subprocess_key)
            if owner:
                if owner.lane_key:
                    key = owner.lane_key
                    continue
                return owner.pool_key or document.process.key
        return document.process.key


def _lane_owner_subprocess(document: BpmnProcessDocument, lane_key: str) -> str | None:
    lanes = {lane.key: lane for lane in document.lanes}
    lane = lanes.get(lane_key)
    seen: set[str] = set()
    while lane is not None and lane.key not in seen:
        seen.add(lane.key)
        if lane.owner_subprocess_key:
            return lane.owner_subprocess_key
        lane = lanes.get(lane.parent_lane_key or "")
    return None


def _participant_for_node(document: BpmnProcessDocument, node_key: str) -> str | None:
    nodes = {node.key: node for node in document.nodes}
    lanes = {lane.key: lane for lane in document.lanes}
    node = nodes.get(node_key)
    if not node:
        return None
    if node.lane_key and node.lane_key in lanes:
        return _participant_for_lane(document, node.lane_key)
    return node.pool_key or document.process.key


def _node_carries_message_event(node: Any) -> bool:
    return node.event_definition == "message" or (
        node.event_definition in {"multiple", "parallel_multiple"}
        and any(item.definition == "message" for item in node.event_definitions)
    )


def _message_flow_endpoint_finding(
    flow: BpmnFlowSpec,
    node: Any | None,
    *,
    direction: str,
) -> BpmnValidationFinding | None:
    if node is None:  # Participant endpoint.
        return None
    refs = (f"flow:{flow.key}", f"node:{node.key}")
    if node.node_type in ACTIVITY_TYPES:
        return None
    if node.node_type not in {
        "bpmnStartEvent", "bpmnEndEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent",
    }:
        return _finding(
            "message_flow_endpoint_kind_invalid", "error",
            "A Message Flow endpoint must be a Participant, Activity, or direction-compatible Message Event; Gateways are not InteractionNodes.",
            *refs,
        )
    permitted_direction = (
        direction == "target"
        and (
            node.node_type in {"bpmnStartEvent", "bpmnBoundaryEvent"}
            or (node.node_type == "bpmnIntermediateEvent" and node.event_behavior == "catch")
        )
    ) or (
        direction == "source"
        and (
            node.node_type == "bpmnEndEvent"
            or (node.node_type == "bpmnIntermediateEvent" and node.event_behavior == "throw")
        )
    )
    if not permitted_direction:
        return _finding(
            "message_flow_event_direction_invalid", "error",
            "Catching Message Events receive Message Flows and throwing Message Events send them.",
            *refs,
        )
    if not _node_carries_message_event(node):
        return _finding(
            "message_flow_event_definition_invalid", "error",
            "An Event used as a Message Flow endpoint must carry a Message EventDefinition.",
            *refs,
        )
    return None


def _semantic_findings(document: BpmnProcessDocument) -> list[BpmnValidationFinding]:
    findings: list[BpmnValidationFinding] = []
    pools = {pool.key: pool for pool in document.pools}
    lanes = {lane.key: lane for lane in document.lanes}
    nodes = {node.key: node for node in document.nodes}
    flows = {flow.key: flow for flow in document.flows}
    virtual_event_io_owner_keys = {
        binding.native_key
        for binding in document.normative_projection_bindings
        if binding.native_kind == "event_io_owner"
    }
    direct_io_rule = embedded_subprocess_direct_io_rule()

    categories = {
        "process": [document.process.key],
        "pool": [item.key for item in document.pools],
        "lane": [item.key for item in document.lanes],
        "node": [item.key for item in document.nodes],
        "flow": [item.key for item in document.flows],
        "message": [item.key for item in document.messages],
        "correlation": [item.key for item in document.correlations],
        "resource": [item.key for item in document.resources],
        "performer": [item.key for item in document.performers],
        "conversation": [item.key for item in document.conversations],
        "conversation_link": [item.key for item in document.conversation_links],
        "semantic_extension": [item.key for item in document.semantic_extensions],
        "native_attribute_binding": [item.key for item in document.native_attribute_bindings],
        "activity_io_item": sorted({
            item.activity_item_key
            for item in document.flows
            if item.activity_item_key is not None
            # A depicted Activity IO item is the same semantic identity as its
            # native DataInput/DataOutput node, not a second phantom category.
            and item.activity_item_key not in nodes
        }),
    }
    for category, values in categories.items():
        for key in sorted(_duplicates(values)):
            findings.append(_finding(
                "duplicate_semantic_key", "error",
                f"The {category} key {key!r} is repeated.", f"{category}:{key}",
                suggested_fix="Use a stable unique key for every semantic element.",
            ))
    global_keys: dict[str, list[str]] = defaultdict(list)
    for category, values in categories.items():
        for value in values:
            global_keys[value].append(category)
    for key, owners in sorted(global_keys.items()):
        if len(owners) > 1:
            findings.append(_finding(
                "cross_category_key_collision", "error",
                f"Semantic key {key!r} is shared by {', '.join(owners)} elements.",
                *[f"{owner}:{key}" for owner in owners],
                suggested_fix="Use one globally unique key per process document.",
            ))

    for lane in document.lanes:
        if lane.pool_key and lane.pool_key not in pools:
            findings.append(_finding(
                "lane_pool_missing", "error",
                f"Lane {lane.name!r} references unknown participant {lane.pool_key!r}.",
                f"lane:{lane.key}", f"pool:{lane.pool_key}",
                suggested_fix="Create the participant or move the lane to the root process.",
            ))
        if lane.parent_lane_key and lane.parent_lane_key not in lanes:
            findings.append(_finding(
                "parent_lane_missing", "error",
                f"Lane {lane.name!r} references unknown parent lane {lane.parent_lane_key!r}.",
                f"lane:{lane.key}", f"lane:{lane.parent_lane_key}",
            ))
            continue
        if lane.owner_subprocess_key:
            owner = nodes.get(lane.owner_subprocess_key)
            if owner is None or owner.node_type != "bpmnSubProcess":
                findings.append(_finding(
                    "lane_owner_subprocess_invalid", "error",
                    f"Lane {lane.name!r} references a missing or non-subprocess owner {lane.owner_subprocess_key!r}.",
                    f"lane:{lane.key}", f"node:{lane.owner_subprocess_key}",
                ))
            elif lane.pool_key and _participant_for_node(document, owner.key) != lane.pool_key:
                findings.append(_finding(
                    "lane_owner_participant_mismatch", "error",
                    f"Lane {lane.key!r} and its subprocess owner belong to different Participants.",
                    f"lane:{lane.key}", f"node:{owner.key}",
                ))
        seen: set[str] = {lane.key}
        cursor = lane
        depth = 0
        while cursor.parent_lane_key:
            parent = lanes.get(cursor.parent_lane_key)
            if parent is None:
                break
            if parent.key in seen:
                findings.append(_finding(
                    "lane_containment_cycle", "error",
                    f"Lane containment for {lane.key!r} contains a cycle.", f"lane:{lane.key}",
                ))
                break
            seen.add(parent.key)
            depth += 1
            if depth > 16:
                findings.append(_finding(
                    "lane_nesting_limit_exceeded", "error",
                    f"Lane {lane.key!r} exceeds the 16-level authoring safety limit.", f"lane:{lane.key}",
                ))
                break
            cursor = parent
        if lane.parent_lane_key:
            parent_participant = _participant_for_lane(document, lane.parent_lane_key)
            lane_participant = _participant_for_lane(document, lane.key)
            if lane_participant != parent_participant:
                findings.append(_finding(
                    "nested_lane_participant_mismatch", "error",
                    f"Nested lane {lane.key!r} belongs to a different participant than its parent.",
                    f"lane:{lane.key}", f"lane:{lane.parent_lane_key}",
                ))

    if not document.nodes and not document.conversations:
        findings.append(_finding(
            "empty_process_model", "error", "The document contains neither process flow nodes nor a conversation model.",
            f"process:{document.process.key}",
        ))

    for node in document.nodes:
        if node.io_owner_key is None:
            direct_callable_owner = nodes.get(
                node.parent_subprocess_key or ""
            )
            if (
                node.node_type in {"bpmnDataInput", "bpmnDataOutput"}
                and direct_callable_owner is not None
                and semantic_rule_applies_to_native_child(
                    direct_io_rule,
                    owner_kind=direct_callable_owner.node_type,
                    child_element_qname=clark(
                        BPMN_MODEL_NS, "ioSpecification"
                    ),
                )
            ):
                findings.append(_finding(
                    "activity_io_embedded_subprocess_forbidden", "error",
                    f"Embedded SubProcess {direct_callable_owner.key!r} must not define direct DataInputs, DataOutputs, or ioSpecification.",
                    f"node:{node.key}", f"node:{direct_callable_owner.key}",
                    data={"normative_rule_id": direct_io_rule.rule_id},
                ))
            continue
        owner = nodes.get(node.io_owner_key)
        if owner is None and node.io_owner_key in virtual_event_io_owner_keys:
            if node.node_type != "bpmnDataInput":
                findings.append(_finding(
                    "event_io_direction_invalid", "error",
                    f"Graph-only ImplicitThrowEvent {node.io_owner_key!r} can own only a DataInput.",
                    f"node:{node.key}",
                    f"event_io_owner:{node.io_owner_key}",
                ))
            continue
        if owner is None or owner.node_type not in IO_OWNER_TYPES:
            findings.append(_finding(
                "activity_io_owner_invalid", "error",
                f"Owner-scoped IO item {node.key!r} references a missing or unsupported owner {node.io_owner_key!r}.",
                f"node:{node.key}", f"node:{node.io_owner_key}",
            ))
            continue
        if owner.node_type not in ACTIVITY_TYPES:
            expected_item_type = (
                "bpmnDataOutput"
                if owner.event_behavior == "catch"
                else "bpmnDataInput"
            )
            if node.node_type != expected_item_type:
                findings.append(_finding(
                    "event_io_direction_invalid", "error",
                    f"Event {owner.key!r} cannot own {node.node_type!r} for its {owner.event_behavior} behavior.",
                    f"node:{node.key}", f"node:{owner.key}",
                ))
            continue
        if semantic_rule_applies_to_native_child(
            direct_io_rule,
            owner_kind=owner.node_type,
            child_element_qname=clark(BPMN_MODEL_NS, "ioSpecification"),
        ):
            findings.append(_finding(
                "activity_io_embedded_subprocess_forbidden", "error",
                f"Embedded SubProcess {owner.key!r} must not define direct DataInputs, DataOutputs, or ioSpecification.",
                f"node:{node.key}", f"node:{owner.key}",
                data={"normative_rule_id": direct_io_rule.rule_id},
            ))
            continue
        if (
            owner.node_type == "bpmnCallActivity"
            and owner.called_element is not None
        ):
            findings.append(_finding(
                "activity_io_call_activity_callable_match_unverified", "error",
                f"CallActivity {owner.key!r} IO cannot be authored until its ioSpecification is proven equal to the referenced CallableElement.",
                f"node:{node.key}", f"node:{owner.key}",
            ))
            continue
        if (
            node.lane_key != owner.lane_key
            or node.pool_key != owner.pool_key
            or node.parent_subprocess_key != owner.parent_subprocess_key
        ):
            findings.append(_finding(
                "activity_io_owner_scope_mismatch", "error",
                f"Activity IO item {node.key!r} must share its Activity owner's participant, lane, and containing subprocess scope.",
                f"node:{node.key}", f"node:{owner.key}",
            ))

    participant_keys = {document.process.key, *pools}
    message_keys = {message.key for message in document.messages}
    correlation_keys = {correlation.key for correlation in document.correlations}
    message_flows = {flow.key: flow for flow in document.flows if flow.flow_kind == "message"}
    conversations = {conversation.key: conversation for conversation in document.conversations}
    links_by_conversation: dict[str, set[str]] = defaultdict(set)

    for conversation in document.conversations:
        parent_key = conversation.parent_subconversation_key
        if parent_key is None:
            continue
        parent = conversations.get(parent_key)
        if parent is None:
            findings.append(_finding(
                "conversation_parent_missing", "error",
                f"Conversation {conversation.key!r} references missing parent SubConversation {parent_key!r}.",
                f"conversation:{conversation.key}", f"conversation:{parent_key}",
            ))
        elif parent.conversation_type != "subConversation":
            findings.append(_finding(
                "conversation_parent_type_invalid", "error",
                f"Conversation {conversation.key!r} must be nested below a SubConversation.",
                f"conversation:{conversation.key}", f"conversation:{parent_key}",
            ))
        seen = {conversation.key}
        cursor = parent
        while cursor is not None:
            if cursor.key in seen:
                findings.append(_finding(
                    "conversation_parent_cycle", "error",
                    f"Conversation containment through {conversation.key!r} forms a cycle.",
                    f"conversation:{conversation.key}",
                ))
                break
            seen.add(cursor.key)
            cursor = conversations.get(cursor.parent_subconversation_key or "")

    anchor_keys = {
        "definitions", "collaboration", document.process.key,
        *pools,
        *lanes,
        *nodes,
        *flows,
        *[item.key for item in document.messages],
        *[item.key for item in document.correlations],
        *[item.key for item in document.resources],
        *[item.key for item in document.performers],
        *[item.key for item in document.conversations],
        *[item.key for item in document.conversation_links],
        *[
            item.activity_item_key for item in document.flows
            if item.activity_item_key is not None
        ],
    }
    extension_element_count = 0
    extension_text_bytes = 0
    xsd_registry = normative_xsd_registry()

    def inspect_extension(
        element,
        *,
        extension_key: str,
        depth: int,
        parent_element_qname: str | None,
        parent_type_qname: str | None,
    ) -> None:
        nonlocal extension_element_count, extension_text_bytes
        extension_element_count += 1
        extension_text_bytes += len((element.text or "").encode())
        if depth > 16:
            findings.append(_finding(
                "semantic_extension_depth_exceeded", "error",
                f"Semantic extension {extension_key!r} exceeds the 16-level safety limit.",
                f"semantic_extension:{extension_key}",
            ))
            return
        if element.namespace != BPMN_MODEL_NS:
            findings.append(_finding(
                "semantic_extension_namespace_invalid", "error",
                f"Semantic extension {extension_key!r} must use the pinned BPMN 2.0 model namespace.",
                f"semantic_extension:{extension_key}",
            ))
        capability = element_capability(element.local_name)
        if capability is None:
            findings.append(_finding(
                "semantic_extension_element_unclassified", "error",
                f"BPMN element {element.local_name!r} is not classified by the pinned XSD capability registry.",
                f"semantic_extension:{extension_key}",
            ))
        elif capability.classification == "excluded_choreography":
            findings.append(_finding(
                "semantic_extension_choreography_excluded", "error",
                f"BPMN Choreography element {element.local_name!r} is outside Process Modeling Conformance.",
                f"semantic_extension:{extension_key}",
            ))
        elif capability.classification == "native":
            findings.append(_finding(
                "semantic_extension_native_element_duplicate", "error",
                f"Native BPMN element {element.local_name!r} must use its typed Costruct schema rather than pass-through.",
                f"semantic_extension:{extension_key}",
            ))
        child_qname = clark(element.namespace, element.local_name)
        resolved = xsd_registry.resolve_child(
            parent_element_qname=parent_element_qname,
            parent_type_qname=parent_type_qname,
            child_element_qname=child_qname,
        )
        if resolved is None:
            parent_label = (
                parent_element_qname.rsplit("}", 1)[-1]
                if parent_element_qname else (parent_type_qname or "unknown parent")
            )
            findings.append(_finding(
                "semantic_extension_context_invalid", "error",
                f"BPMN element {element.local_name!r} is not permitted below {parent_label!r} by the pinned XSD grammar.",
                f"semantic_extension:{extension_key}",
            ))
        elif resolved.abstract:
            findings.append(_finding(
                "semantic_extension_abstract_element", "error",
                f"BPMN element {element.local_name!r} resolves to an abstract XSD declaration/type and cannot be instantiated.",
                f"semantic_extension:{extension_key}",
            ))
        for attribute in element.attributes:
            extension_text_bytes += len(attribute.value.encode())
            if attribute.namespace:
                findings.append(_finding(
                    "semantic_extension_attribute_namespace_invalid", "error",
                    f"Attribute {attribute.local_name!r} uses a namespace outside the fail-closed Process Modeling pass-through.",
                    f"semantic_extension:{extension_key}",
                ))
                continue
            rule = xsd_registry.attribute_rule(
                type_qname=resolved.type_qname if resolved else None,
                namespace=attribute.namespace,
                local_name=attribute.local_name,
            )
            if rule is None:
                findings.append(_finding(
                    "semantic_extension_attribute_unclassified", "error",
                    f"Attribute {attribute.local_name!r} is not declared for BPMN element {element.local_name!r} in this XSD context.",
                    f"semantic_extension:{extension_key}",
                ))
            else:
                value_error = xsd_registry.attribute_value_error(rule, attribute.value)
                if value_error:
                    findings.append(_finding(
                        "semantic_extension_attribute_value_invalid", "error",
                        f"Attribute {attribute.local_name!r} on {element.local_name!r} {value_error}.",
                        f"semantic_extension:{extension_key}",
                    ))
        for child in element.children:
            inspect_extension(
                child,
                extension_key=extension_key,
                depth=depth + 1,
                parent_element_qname=child_qname,
                parent_type_qname=resolved.type_qname if resolved else None,
            )

    # Drop the self-referencing closure even for an empty extension list.
    # Otherwise it retains every temporary finding until a full GC pause.
    try:
        for extension in document.semantic_extensions:
            if extension.anchor_key not in anchor_keys:
                findings.append(_finding(
                    "semantic_extension_anchor_missing", "error",
                    f"Semantic extension {extension.key!r} references missing anchor {extension.anchor_key!r}.",
                    f"semantic_extension:{extension.key}", f"element:{extension.anchor_key}",
                ))
            anchor_local_name = _native_xml_local_name(document, extension.anchor_key)
            inspect_extension(
                extension.element,
                extension_key=extension.key,
                depth=1,
                parent_element_qname=(
                    clark(BPMN_MODEL_NS, anchor_local_name) if anchor_local_name else None
                ),
                parent_type_qname=None,
            )
    finally:
        del inspect_extension
    if extension_element_count > 500:
        findings.append(_finding(
            "semantic_extension_element_limit_exceeded", "error",
            "Semantic pass-through content exceeds the 500-element safety limit.",
            f"process:{document.process.key}",
        ))
    if extension_text_bytes > 512_000:
        findings.append(_finding(
            "semantic_extension_byte_limit_exceeded", "error",
            "Semantic pass-through content exceeds the 512 KB safety limit.",
            f"process:{document.process.key}",
        ))

    binding_targets = anchor_keys - {"definitions", "collaboration"}
    bound_attributes: dict[tuple[str, str, str], str] = {}
    for binding in document.native_attribute_bindings:
        target_local_name = _native_xml_local_name(document, binding.target_key)
        owned_attributes = _server_owned_native_attributes(document, binding.target_key)
        if binding.target_key not in binding_targets:
            findings.append(_finding(
                "native_attribute_target_missing", "error",
                f"Native attribute binding {binding.key!r} references missing target {binding.target_key!r}.",
                f"native_attribute_binding:{binding.key}", f"element:{binding.target_key}",
            ))
        for attribute in binding.attributes:
            identity = (binding.target_key, attribute.namespace, attribute.local_name)
            previous_binding = bound_attributes.get(identity)
            if previous_binding is not None:
                findings.append(_finding(
                    "native_attribute_binding_duplicate", "error",
                    f"Native attribute {attribute.local_name!r} on {binding.target_key!r} is assigned by both {previous_binding!r} and {binding.key!r}.",
                    f"native_attribute_binding:{previous_binding}", f"native_attribute_binding:{binding.key}",
                ))
            else:
                bound_attributes[identity] = binding.key
            if attribute.namespace:
                findings.append(_finding(
                    "native_attribute_namespace_invalid", "error",
                    f"Native attribute {attribute.local_name!r} must be an unqualified BPMN XSD attribute.",
                    f"native_attribute_binding:{binding.key}",
                ))
                continue
            if attribute.local_name in owned_attributes:
                findings.append(_finding(
                    "native_owned_attribute_override_denied", "error",
                    f"Attribute {attribute.local_name!r} is owned by the typed BPMN model and cannot be overridden.",
                    f"native_attribute_binding:{binding.key}",
                ))
                continue
            rule = xsd_registry.attribute_rule(
                element_qname=(clark(BPMN_MODEL_NS, target_local_name) if target_local_name else None),
                namespace=attribute.namespace,
                local_name=attribute.local_name,
            )
            if rule is None:
                findings.append(_finding(
                    "native_attribute_unclassified", "error",
                    f"Attribute {attribute.local_name!r} is not declared for native BPMN element {target_local_name or binding.target_key!r}.",
                    f"native_attribute_binding:{binding.key}",
                ))
                continue
            value_error = xsd_registry.attribute_value_error(rule, attribute.value)
            if value_error:
                findings.append(_finding(
                    "native_attribute_value_invalid", "error",
                    f"Attribute {attribute.local_name!r} on {target_local_name!r} {value_error}.",
                    f"native_attribute_binding:{binding.key}",
                ))
    for link in document.conversation_links:
        if link.conversation_key not in conversations:
            findings.append(_finding(
                "conversation_link_target_missing", "error",
                f"Conversation link {link.key!r} references missing conversation {link.conversation_key!r}.",
                f"conversation_link:{link.key}", f"conversation:{link.conversation_key}",
            ))
        if link.participant_key not in participant_keys:
            findings.append(_finding(
                "conversation_link_participant_missing", "error",
                f"Conversation link {link.key!r} references missing participant {link.participant_key!r}.",
                f"conversation_link:{link.key}", f"participant:{link.participant_key}",
            ))
        links_by_conversation[link.conversation_key].add(link.participant_key)
    for conversation in document.conversations:
        unknown_participants = sorted(set(conversation.participant_keys) - participant_keys)
        if unknown_participants:
            findings.append(_finding(
                "conversation_participant_missing", "error",
                f"Conversation {conversation.key!r} references missing participants: {', '.join(unknown_participants)}.",
                f"conversation:{conversation.key}",
            ))
        unknown_flows = sorted(set(conversation.message_flow_keys) - set(message_flows))
        if unknown_flows:
            findings.append(_finding(
                "conversation_message_flow_missing", "error",
                f"Conversation {conversation.key!r} groups missing or non-message flows: {', '.join(unknown_flows)}.",
                f"conversation:{conversation.key}",
            ))
        unknown_correlations = sorted(set(conversation.correlation_keys) - correlation_keys)
        if unknown_correlations:
            findings.append(_finding(
                "conversation_correlation_missing", "error",
                f"Conversation {conversation.key!r} references missing correlations: {', '.join(unknown_correlations)}.",
                f"conversation:{conversation.key}",
            ))
        linked = links_by_conversation.get(conversation.key, set())
        undeclared_links = sorted(linked - set(conversation.participant_keys))
        if undeclared_links:
            findings.append(_finding(
                "conversation_link_set_mismatch", "error",
                f"Conversation {conversation.key!r} has participant links not declared by participant_keys: {', '.join(undeclared_links)}.",
                f"conversation:{conversation.key}",
            ))

    resources = {resource.key for resource in document.resources}
    for performer in document.performers:
        activity = nodes.get(performer.activity_key)
        if not activity or activity.node_type not in ACTIVITY_TYPES:
            findings.append(_finding(
                "performer_activity_missing", "error",
                f"Performer {performer.key!r} references a missing or non-activity element {performer.activity_key!r}.",
                f"performer:{performer.key}", f"node:{performer.activity_key}",
            ))
        if performer.resource_key and performer.resource_key not in resources:
            findings.append(_finding(
                "performer_resource_missing", "error",
                f"Performer {performer.key!r} references missing resource {performer.resource_key!r}.",
                f"performer:{performer.key}", f"resource:{performer.resource_key}",
            ))

    black_box_pools = {pool.key for pool in document.pools if pool.black_box}
    for lane in document.lanes:
        lane_participant = _participant_for_lane(document, lane.key)
        if lane_participant in black_box_pools:
            findings.append(_finding(
                "black_box_participant_has_lane", "error",
                f"Black-box participant {lane_participant!r} cannot contain lane {lane.key!r}.",
                f"pool:{lane_participant}", f"lane:{lane.key}",
            ))

    lanes_by_participant: dict[str, list[str]] = defaultdict(list)
    for lane in document.lanes:
        participant = _participant_for_lane(document, lane.key)
        if participant:
            lanes_by_participant[participant].append(lane.key)
    if document.nodes and not document.lanes:
        findings.append(_finding(
            "process_without_lanes", "warning",
            "The process has no responsibility lanes.", f"process:{document.process.key}",
            suggested_fix="Supply node roles or explicit lanes to make ownership visible.",
        ))
    for node in document.nodes:
        participant = _participant_for_node(document, node.key) or node.pool_key or document.process.key
        if participant in black_box_pools:
            findings.append(_finding(
                "black_box_participant_has_node", "error",
                f"Black-box participant {participant!r} cannot contain node {node.key!r}.",
                f"pool:{participant}", f"node:{node.key}",
            ))
        if node.lane_key:
            lane = lanes.get(node.lane_key)
            if lane is None:
                findings.append(_finding(
                    "node_lane_missing", "error",
                    f"Node {node.name!r} references unknown lane {node.lane_key!r}.",
                    f"node:{node.key}", f"lane:{node.lane_key}",
                    suggested_fix="Create the lane or choose an existing lane key.",
                ))
            elif node.pool_key is not None and _participant_for_lane(document, lane.key) != node.pool_key:
                findings.append(_finding(
                    "node_participant_conflict", "error",
                    f"Node {node.name!r} names participant {node.pool_key!r} but its lane belongs to {_participant_for_lane(document, lane.key)!r}.",
                    f"node:{node.key}", f"lane:{lane.key}",
                    suggested_fix="Use the participant implied by the selected lane.",
                ))
            elif lane:
                expected_lane_owner = (
                    nodes.get(node.attached_to_key or "").parent_subprocess_key
                    if node.node_type == "bpmnBoundaryEvent" and nodes.get(node.attached_to_key or "")
                    else node.parent_subprocess_key
                )
                actual_lane_owner = _lane_owner_subprocess(document, lane.key)
                if actual_lane_owner != expected_lane_owner:
                    findings.append(_finding(
                        "node_lane_scope_mismatch", "error",
                        f"Node {node.key!r} uses a lane from a different Process/SubProcess scope.",
                        f"node:{node.key}", f"lane:{lane.key}",
                        data={"expected_owner_subprocess_key": expected_lane_owner, "actual_owner_subprocess_key": actual_lane_owner},
                    ))
                if node.role and lane.role and node.role.casefold() != lane.role.casefold():
                    findings.append(_finding(
                        "node_lane_role_mismatch", "warning",
                        f"Node role {node.role!r} differs from lane role {lane.role!r}.",
                        f"node:{node.key}", f"lane:{lane.key}",
                        suggested_fix="Align the node owner role and lane role, or remove the redundant node role.",
                    ))
        elif document.lanes and node.node_type != "bpmnGroup":
            # A Group is an artifact and can never be a lane flowNodeRef.
            expected_lane_owner = (
                nodes.get(node.attached_to_key or "").parent_subprocess_key
                if node.node_type == "bpmnBoundaryEvent" and nodes.get(node.attached_to_key or "")
                else node.parent_subprocess_key
            )
            lanes_in_same_container = [
                lane_key
                for lane_key in lanes_by_participant.get(participant, [])
                if _lane_owner_subprocess(document, lane_key) == expected_lane_owner
            ]
            if not lanes_in_same_container:
                continue
            findings.append(_finding(
                "node_without_lane", "warning",
                f"Node {node.name!r} is not assigned to a lane in its Process/SubProcess partition.",
                f"node:{node.key}",
                suggested_fix="Set lane_key or enable role-based lane inference.",
            ))
    subprocesses = {node.key: node for node in document.nodes if node.node_type == "bpmnSubProcess"}
    for node in document.nodes:
        if not node.parent_subprocess_key:
            continue
        parent = subprocesses.get(node.parent_subprocess_key)
        if not parent:
            findings.append(_finding(
                "parent_subprocess_missing", "error",
                f"Node {node.key!r} references missing subprocess {node.parent_subprocess_key!r}.",
                f"node:{node.key}", f"node:{node.parent_subprocess_key}",
            ))
            continue
        if _participant_for_node(document, parent.key) != _participant_for_node(document, node.key):
            findings.append(_finding(
                "subprocess_participant_mismatch", "error",
                f"Node {node.key!r} and parent subprocess {parent.key!r} belong to different participants.",
                f"node:{node.key}", f"node:{parent.key}",
            ))
        seen: set[str] = {node.key}
        cursor = parent
        depth = 1
        while cursor.parent_subprocess_key:
            if cursor.key in seen:
                findings.append(_finding(
                    "subprocess_containment_cycle", "error",
                    f"Subprocess containment for {node.key!r} contains a cycle.", f"node:{node.key}",
                ))
                break
            seen.add(cursor.key)
            next_parent = subprocesses.get(cursor.parent_subprocess_key)
            if not next_parent:
                break
            cursor = next_parent
            depth += 1
            if depth > 16:
                findings.append(_finding(
                    "subprocess_nesting_limit_exceeded", "error",
                    f"Subprocess containment for {node.key!r} exceeds the 16-level authoring safety limit.",
                    f"node:{node.key}",
                ))
                break

    for node in document.nodes:
        if node.node_type == "bpmnBoundaryEvent":
            attached = nodes.get(node.attached_to_key or "")
            if not attached or attached.node_type not in ACTIVITY_TYPES:
                findings.append(_finding(
                    "boundary_attachment_invalid", "error",
                    f"Boundary event {node.key!r} must attach to an activity.",
                    f"node:{node.key}", f"node:{node.attached_to_key or ''}",
                ))
            elif _participant_for_node(document, node.key) != _participant_for_node(document, attached.key):
                findings.append(_finding(
                    "boundary_attachment_participant_mismatch", "error",
                    f"Boundary event {node.key!r} and attached activity must share a participant.",
                    f"node:{node.key}", f"node:{attached.key}",
                ))
    flow_node_keys = {node.key for node in document.nodes if node.node_type in FLOW_NODE_TYPES}
    sequence_incoming: dict[str, list[str]] = defaultdict(list)
    sequence_outgoing: dict[str, list[str]] = defaultdict(list)
    pair_kinds: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    default_by_source: dict[str, list[str]] = defaultdict(list)
    activity_item_owners: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for flow in document.flows:
        source = nodes.get(flow.source_key)
        target = nodes.get(flow.target_key)
        source_is_participant = flow.source_key in participant_keys
        target_is_participant = flow.target_key in participant_keys
        if (source is None and not source_is_participant) or (target is None and not target_is_participant):
            findings.append(_finding(
                "flow_endpoint_missing", "error",
                f"Flow {flow.key!r} references a missing endpoint.",
                f"flow:{flow.key}", f"element:{flow.source_key}", f"element:{flow.target_key}",
                suggested_fix="Reference existing flow nodes, or Participants for a Message Flow.",
            ))
            continue
        if flow.source_key == flow.target_key:
            findings.append(_finding(
                "flow_self_loop", "error", f"Flow {flow.key!r} connects an element to itself.",
                f"flow:{flow.key}", f"element:{flow.source_key}",
                suggested_fix="Represent the loop through a distinct activity or gateway.",
            ))
        if flow.flow_kind == "sequence" and (
            source is None or target is None
            or source.key not in flow_node_keys or target.key not in flow_node_keys
        ):
            findings.append(_finding(
                "flow_endpoint_not_flow_node", "error",
                f"Sequence flow {flow.key!r} must connect two BPMN flow nodes.",
                f"flow:{flow.key}", f"element:{flow.source_key}", f"element:{flow.target_key}",
                suggested_fix="Use Message Flow for Participant communication or Association for artifacts.",
            ))
            continue
        if flow.flow_kind == "message" and (
            (source is not None and source.key not in flow_node_keys)
            or (target is not None and target.key not in flow_node_keys)
        ):
            findings.append(_finding(
                "message_flow_endpoint_not_interaction_node", "error",
                f"Message flow {flow.key!r} must connect flow nodes or Participants.",
                f"flow:{flow.key}", f"element:{flow.source_key}", f"element:{flow.target_key}",
            ))
            continue
        if flow.flow_kind not in {"sequence", "message"} and (source is None or target is None):
            findings.append(_finding(
                "flow_endpoint_not_node", "error",
                f"{flow.flow_kind.replace('_', ' ').title()} {flow.key!r} must use typed process elements.",
                f"flow:{flow.key}",
            ))
            continue
        source_participant = flow.source_key if source_is_participant else _participant_for_node(document, source.key)
        target_participant = flow.target_key if target_is_participant else _participant_for_node(document, target.key)
        if flow.flow_kind == "sequence":
            assert source is not None and target is not None
            if source_participant != target_participant:
                findings.append(_finding(
                    "sequence_flow_crosses_participant", "error",
                    f"Sequence flow {flow.key!r} crosses participant boundaries.",
                    f"flow:{flow.key}", f"participant:{source_participant}", f"participant:{target_participant}",
                    suggested_fix="Use a message flow for communication between participants.",
                ))
            if source.parent_subprocess_key != target.parent_subprocess_key:
                findings.append(_finding(
                    "sequence_flow_crosses_scope", "error",
                    f"Sequence flow {flow.key!r} crosses a subprocess boundary.",
                    f"flow:{flow.key}",
                    suggested_fix="Connect through the subprocess activity boundary, not directly into or out of its internal flow.",
                ))
            sequence_outgoing[source.key].append(flow.key)
            sequence_incoming[target.key].append(flow.key)
        elif flow.flow_kind == "message":
            source_endpoint_finding = _message_flow_endpoint_finding(
                flow, source, direction="source",
            )
            target_endpoint_finding = _message_flow_endpoint_finding(
                flow, target, direction="target",
            )
            if source_endpoint_finding is not None:
                findings.append(source_endpoint_finding)
            if target_endpoint_finding is not None:
                findings.append(target_endpoint_finding)
            if source_participant == target_participant:
                findings.append(_finding(
                    "message_flow_inside_participant", "error",
                    f"Message flow {flow.key!r} remains inside one participant.",
                    f"flow:{flow.key}", f"participant:{source_participant}",
                    suggested_fix="Use a sequence flow inside a participant.",
                ))
        elif flow.flow_kind == "data_input":
            assert source is not None and target is not None
            visible_item = (
                target
                if target.node_type == "bpmnDataInput"
                and target.io_owner_key is not None
                else None
            )
            activity = nodes.get(visible_item.io_owner_key) if visible_item else target
            virtual_owner_key = (
                visible_item.io_owner_key
                if visible_item is not None
                and visible_item.io_owner_key in virtual_event_io_owner_keys
                else None
            )
            if (
                source.node_type not in DATA_NODE_TYPES
                or (
                    virtual_owner_key is None
                    and (
                        activity is None
                        or activity.node_type not in (
                            ACTIVITY_TYPES | THROW_EVENT_TYPES
                        )
                    )
                )
                or (
                    activity is not None
                    and activity.node_type in THROW_EVENT_TYPES
                    and activity.event_behavior != "throw"
                )
                or (
                    visible_item is not None
                    and flow.activity_item_key != visible_item.key
                )
            ):
                findings.append(_finding(
                    "data_input_association_endpoints", "error",
                    f"Data input association {flow.key!r} must connect a data element to a ThrowEvent/Activity-owned DataInput or a legacy Activity endpoint.", f"flow:{flow.key}",
                ))
            if flow.activity_item_key:
                if virtual_owner_key is not None:
                    activity_item_owners[flow.activity_item_key].add(
                        (virtual_owner_key, "input")
                    )
                elif activity is not None:
                    activity_item_owners[flow.activity_item_key].add(
                        (activity.key, "input")
                    )
        elif flow.flow_kind == "data_output":
            assert source is not None and target is not None
            visible_item = (
                source
                if source.node_type == "bpmnDataOutput"
                and source.io_owner_key is not None
                else None
            )
            activity = nodes.get(visible_item.io_owner_key) if visible_item else source
            if (
                activity is None
                or activity.node_type not in (ACTIVITY_TYPES | CATCH_EVENT_TYPES)
                or (
                    activity.node_type in CATCH_EVENT_TYPES
                    and activity.event_behavior != "catch"
                )
                or target.node_type not in DATA_NODE_TYPES
                or (
                    visible_item is not None
                    and flow.activity_item_key != visible_item.key
                )
            ):
                findings.append(_finding(
                    "data_output_association_endpoints", "error",
                    f"Data output association {flow.key!r} must connect a CatchEvent/Activity-owned DataOutput or legacy Activity endpoint to a data element.", f"flow:{flow.key}",
                ))
            if flow.activity_item_key and activity is not None:
                activity_item_owners[flow.activity_item_key].add((activity.key, "output"))
        if flow.flow_kind in {"association", "data_input", "data_output"} and source_participant != target_participant:
            findings.append(_finding(
                "association_crosses_participant", "error",
                f"{flow.flow_kind.replace('_', ' ').title()} {flow.key!r} crosses participant boundaries.",
                f"flow:{flow.key}",
            ))
        if flow.flow_kind != "sequence" and (flow.condition or flow.is_default):
            findings.append(_finding(
                "non_sequence_flow_metadata", "error",
                f"{flow.flow_kind.replace('_', ' ').title()} flow {flow.key!r} cannot carry sequence-flow condition/default metadata.",
                f"flow:{flow.key}",
                suggested_fix="Remove condition/is_default metadata from the non-sequence flow.",
            ))
        if flow.is_default:
            if source is None:
                findings.append(_finding(
                    "invalid_default_flow", "error",
                    f"Flow {flow.key!r} cannot be a default from a Participant endpoint.",
                    f"flow:{flow.key}",
                ))
                continue
            default_by_source[source.key].append(flow.key)
            default_capable = bool(
                source.node_type in ACTIVITY_TYPES
                or (
                    source.node_type == "bpmnGateway"
                    and source.gateway_type in {"exclusive", "inclusive", "complex"}
                )
            )
            if flow.flow_kind != "sequence" or not default_capable:
                findings.append(_finding(
                    "invalid_default_flow", "error",
                    f"Flow {flow.key!r} is marked default but its source has no BPMN default-flow attribute.",
                    f"flow:{flow.key}", f"node:{source.key}",
                ))
        pair_kinds[(flow.source_key, flow.target_key, flow.flow_kind)].append(flow.key)

    for item_key, owners in sorted(activity_item_owners.items()):
        if len(owners) > 1:
            findings.append(_finding(
                "activity_io_item_owner_conflict", "error",
                f"Activity IO item {item_key!r} is reused across different activities or directions.",
                f"activity_io_item:{item_key}",
                data={"owners": sorted([list(owner) for owner in owners])},
            ))

    for (_, _, _), keys in sorted(pair_kinds.items()):
        if len(keys) > 1:
            findings.append(_finding(
                "duplicate_flow", "warning", "Multiple flows connect the same endpoints with the same flow kind.",
                *[f"flow:{key}" for key in keys],
                suggested_fix="Keep distinct flows only when their business conditions are materially different.",
            ))
    for source_key, keys in sorted(default_by_source.items()):
        if len(keys) > 1:
            findings.append(_finding(
                "multiple_default_flows", "error",
                f"Gateway {source_key!r} has more than one default flow.", f"node:{source_key}",
                *[f"flow:{key}" for key in keys],
            ))

    flow_nodes_by_participant: dict[str, list[Any]] = defaultdict(list)
    for node in document.nodes:
        if node.node_type in FLOW_NODE_TYPES:
            flow_nodes_by_participant[_participant_for_node(document, node.key) or document.process.key].append(node)
    for participant, participant_nodes in sorted(flow_nodes_by_participant.items()):
        starts = [node for node in participant_nodes if node.node_type == "bpmnStartEvent"]
        ends = [node for node in participant_nodes if node.node_type == "bpmnEndEvent"]
        if len(starts) != 1:
            findings.append(_finding(
                "start_event_count", "warning",
                f"Participant {participant!r} has {len(starts)} start events; the Costruct profile recommends exactly one.",
                f"participant:{participant}",
            ))
        if not ends:
            findings.append(_finding(
                "missing_end_event", "warning",
                f"Participant {participant!r} has no end event.", f"participant:{participant}",
            ))

    for node in document.nodes:
        if node.node_type not in FLOW_NODE_TYPES:
            continue
        incoming = sequence_incoming[node.key]
        outgoing = sequence_outgoing[node.key]
        ref = f"node:{node.key}"
        if node.node_type == "bpmnStartEvent" and incoming:
            findings.append(_finding("start_has_incoming_sequence", "error", f"Start event {node.name!r} has incoming sequence flow.", ref, *[f"flow:{key}" for key in incoming]))
        if node.node_type == "bpmnEndEvent" and outgoing:
            findings.append(_finding("end_has_outgoing_sequence", "error", f"End event {node.name!r} has outgoing sequence flow.", ref, *[f"flow:{key}" for key in outgoing]))
        if node.node_type not in {"bpmnStartEvent", "bpmnBoundaryEvent"} and not incoming:
            findings.append(_finding("missing_incoming_sequence", "warning", f"{node.name!r} has no incoming sequence flow.", ref))
        if node.node_type not in {"bpmnEndEvent"} and not outgoing:
            findings.append(_finding("missing_outgoing_sequence", "warning", f"{node.name!r} has no outgoing sequence flow.", ref))
        if node.node_type == "bpmnGateway" and len(outgoing) < 2:
            findings.append(_finding("gateway_branch_count", "warning", f"Gateway {node.name!r} has fewer than two outgoing branches.", ref))
        if node.node_type == "bpmnGateway" and node.gateway_type in {"exclusive", "inclusive"} and len(outgoing) > 1:
            outgoing_flows = [flows[key] for key in outgoing if key in flows]
            for flow in outgoing_flows:
                if not flow.condition and not flow.name and not flow.is_default:
                    findings.append(_finding(
                        "gateway_branch_condition_missing", "warning",
                        f"Gateway branch {flow.key!r} has no condition, label, or default marker.",
                        ref, f"flow:{flow.key}",
                    ))
        if node.node_type == "bpmnGateway" and node.gateway_type == "event_based":
            for flow_key in outgoing:
                flow = flows[flow_key]
                target = nodes.get(flow.target_key)
                valid_target = bool(
                    target
                    and (
                        (target.node_type == "bpmnIntermediateEvent" and target.event_behavior == "catch")
                        or (target.node_type == "bpmnTask" and target.task_type == "receiveTask")
                    )
                )
                if not valid_target:
                    findings.append(_finding(
                        "event_based_gateway_target_invalid", "error",
                        f"Event-based gateway flow {flow.key!r} must target a catching event or receive task.",
                        ref, f"flow:{flow.key}",
                    ))
                if flow.condition or flow.is_default:
                    findings.append(_finding(
                        "event_based_gateway_branch_metadata", "error",
                        f"Event-based gateway flow {flow.key!r} cannot be conditional or default.",
                        ref, f"flow:{flow.key}",
                    ))
        if node.event_definition == "terminate" and node.node_type != "bpmnEndEvent":
            findings.append(_finding("terminate_event_not_end", "error", "Terminate is only supported on end events.", ref))
        if node.event_definition in {"timer", "conditional"} and node.node_type == "bpmnEndEvent":
            findings.append(_finding("catch_definition_on_end", "error", f"{node.event_definition.title()} is not supported as an end-event definition.", ref))
        parent_subprocess = subprocesses.get(node.parent_subprocess_key or "")
        if (
            node.node_type == "bpmnStartEvent"
            and node.event_definition in {"error", "escalation", "compensation"}
            and not bool(parent_subprocess and parent_subprocess.triggered_by_event)
        ):
            findings.append(_finding(
                "unsupported_start_event_definition", "error",
                f"{node.event_definition.title()} start events require a triggered event subprocess.", ref,
            ))
        if node.node_type == "bpmnStartEvent" and node.event_definition == "terminate":
            findings.append(_finding(
                "terminate_start_event_invalid", "error", "Terminate cannot be used as a start-event definition.", ref,
            ))
        if node.node_type == "bpmnBoundaryEvent" and incoming:
            findings.append(_finding(
                "boundary_event_has_incoming", "error",
                f"Boundary event {node.key!r} cannot have incoming sequence flow.", ref,
            ))
        cancel_boundary_valid = bool(
            node.node_type == "bpmnBoundaryEvent"
            and nodes.get(node.attached_to_key or "")
            and nodes[node.attached_to_key or ""].is_transaction
        )
        cancel_end_valid = bool(
            node.node_type == "bpmnEndEvent"
            and parent_subprocess
            and parent_subprocess.is_transaction
        )
        if node.event_definition == "cancel" and not (cancel_boundary_valid or cancel_end_valid):
            findings.append(_finding(
                "cancel_event_context_invalid", "error",
                f"Cancel event {node.key!r} must be a transaction boundary event or an end event within a transaction.", ref,
            ))
        if node.event_definition == "link" and node.node_type != "bpmnIntermediateEvent":
            findings.append(_finding("link_event_not_intermediate", "error", "Link event definitions are intermediate-event only.", ref))
        if (
            node.event_definition == "message"
            and node.event_reference is not None
            and node.event_reference not in message_keys
        ):
            findings.append(_finding(
                "message_event_reference_missing", "error",
                f"Message event {node.key!r} references undeclared message {node.event_reference!r}.",
                ref, f"message:{node.event_reference}",
                suggested_fix="Declare the message or omit event_reference.",
            ))
        if node.event_definition == "compensation" and node.event_reference is not None:
            referenced_activity = nodes.get(node.event_reference)
            if not referenced_activity or referenced_activity.node_type not in ACTIVITY_TYPES:
                findings.append(_finding(
                    "compensation_activity_reference_invalid", "error",
                    f"Compensation event {node.key!r} references a missing or non-activity element {node.event_reference!r}.",
                    ref, f"node:{node.event_reference}",
                ))
        if node.event_definition == "conditional" and not node.event_expression:
            findings.append(_finding(
                "conditional_event_expression_missing", "error",
                f"Conditional event {node.key!r} requires an event_expression.", ref,
            ))
        if node.event_definition in {"multiple", "parallel_multiple"}:
            for index, definition in enumerate(node.event_definitions):
                definition_ref = f"{ref}:event_definition:{index}"
                if definition.definition == "message" and (
                    definition.reference is not None and definition.reference not in message_keys
                ):
                    findings.append(_finding(
                        "message_event_reference_missing", "error",
                        f"Multiple event {node.key!r} references undeclared message {definition.reference!r}.",
                        definition_ref, f"message:{definition.reference}",
                    ))
                if definition.definition == "compensation" and definition.reference is not None:
                    referenced_activity = nodes.get(definition.reference)
                    if not referenced_activity or referenced_activity.node_type not in ACTIVITY_TYPES:
                        findings.append(_finding(
                            "compensation_activity_reference_invalid", "error",
                            f"Multiple event {node.key!r} references a missing or non-activity compensation target.",
                            definition_ref, f"node:{definition.reference}",
                        ))
                if definition.definition in {"timer", "conditional"} and node.event_behavior == "throw":
                    findings.append(_finding(
                        "catch_definition_on_throw_event", "error",
                        f"{definition.definition.title()} definition is only valid on a catching Multiple Event.",
                        definition_ref,
                    ))
                if definition.definition == "terminate" and node.node_type != "bpmnEndEvent":
                    findings.append(_finding(
                        "terminate_event_not_end", "error",
                        "Terminate is only valid on an end event.", definition_ref,
                    ))
                if definition.definition == "link" and node.node_type != "bpmnIntermediateEvent":
                    findings.append(_finding(
                        "link_event_not_intermediate", "error",
                        "Link definitions are intermediate-event only.", definition_ref,
                    ))
                if definition.definition == "cancel" and not (cancel_boundary_valid or cancel_end_valid):
                    findings.append(_finding(
                        "cancel_event_context_invalid", "error",
                        "Cancel definition requires a transaction boundary or transaction end event.",
                        definition_ref,
                    ))

    for participant, participant_nodes in sorted(flow_nodes_by_participant.items()):
        starts = [node.key for node in participant_nodes if node.node_type == "bpmnStartEvent"]
        if not starts:
            continue
        participant_keys = {node.key for node in participant_nodes}
        reachable: set[str] = set()
        queue: deque[str] = deque(starts)
        while queue:
            current = queue.popleft()
            if current in reachable:
                continue
            reachable.add(current)
            for flow_key in sequence_outgoing[current]:
                flow = flows.get(flow_key)
                if flow and flow.target_key in participant_keys:
                    queue.append(flow.target_key)
        for node_key in sorted(participant_keys - reachable):
            findings.append(_finding(
                "unreachable_flow_node", "warning",
                f"Node {node_key!r} is not reachable from a start event in participant {participant!r}.",
                f"node:{node_key}", f"participant:{participant}",
            ))

    for pool in document.pools:
        # A black-box participant shows an external party by design; it never holds flow nodes.
        if pool.black_box:
            continue
        if not any(_participant_for_node(document, node.key) == pool.key for node in document.nodes):
            findings.append(_finding("empty_participant", "warning", f"Participant {pool.name!r} contains no flow nodes.", f"pool:{pool.key}"))
    # A parent lane holds its work through its child lanes, so it is empty only when they all are.
    children: dict[str, list[str]] = {}
    for lane in document.lanes:
        if lane.parent_lane_key:
            children.setdefault(lane.parent_lane_key, []).append(lane.key)
    occupied = {node.lane_key for node in document.nodes if node.lane_key}

    def lane_has_work(key: str, seen: frozenset[str] = frozenset()) -> bool:
        if key in occupied:
            return True
        return any(child not in seen and lane_has_work(child, seen | {key}) for child in children.get(key, ()))

    for lane in document.lanes:
        if not lane_has_work(lane.key):
            findings.append(_finding("empty_lane", "warning", f"Lane {lane.name!r} contains no nodes.", f"lane:{lane.key}"))
    return findings


def validate_document(
    document: BpmnProcessDocument,
    *,
    phase: BpmnValidationPhase = "pre_apply",
    additional_findings: Iterable[BpmnValidationFinding] = (),
    validated_version_ref: str | None = None,
) -> BpmnValidationReport:
    from .spacing import document_geometry_rows, spacing_findings
    spacing = spacing_findings(document_geometry_rows(document, {shape.key: shape for shape in document.diagram.shapes if shape.shape_kind != "participant"})) if document.diagram else []
    return validation_report(
        phase,
        [*additional_findings, *_semantic_findings(document), *[
            _finding(item["code"], "warning", "BPMN content overlaps reserved header space. Use Auto layout or Repair header spacing.", f"node:{item['node_id']}", f"container:{item['container_id']}") for item in spacing
        ]],
        validated_version_ref=validated_version_ref,
    )


def _contains(parent: CanvasNodeSnapshot, child: CanvasNodeSnapshot, tolerance: float = 0.01) -> bool:
    return (
        child.x + tolerance >= parent.x
        and child.y + tolerance >= parent.y
        and child.x + child.width <= parent.x + parent.width + tolerance
        and child.y + child.height <= parent.y + parent.height + tolerance
    )


def _node_rectangle(node: CanvasNodeSnapshot) -> SpatialBounds:
    return node.x, node.y, node.x + node.width, node.y + node.height


def _overlap(
    first: CanvasNodeSnapshot,
    second: CanvasNodeSnapshot,
    rectangles: Mapping[str, SpatialBounds] | None = None,
) -> bool:
    first_rect = rectangles[first.id] if rectangles is not None else _node_rectangle(first)
    second_rect = rectangles[second.id] if rectangles is not None else _node_rectangle(second)
    return not (
        first_rect[2] <= second_rect[0]
        or second_rect[2] <= first_rect[0]
        or first_rect[3] <= second_rect[1]
        or second_rect[3] <= first_rect[1]
    )


def _overlapping_pairs(
    items: Iterable[CanvasNodeSnapshot],
    rectangles: Mapping[str, SpatialBounds],
) -> Iterable[tuple[CanvasNodeSnapshot, CanvasNodeSnapshot]]:
    ordered = sorted(items, key=lambda item: (item.semantic_key, item.id))
    index = StaticSpatialIndex((rectangles[item.id], item) for item in ordered)
    ordinal = {item.id: position for position, item in enumerate(ordered)}
    for first in ordered:
        for second in index.query(rectangles[first.id]):
            if ordinal[second.id] <= ordinal[first.id]:
                continue
            if _overlap(first, second, rectangles):
                yield first, second


def _boundary_attachment_geometry_valid(
    activity: CanvasNodeSnapshot,
    boundary: CanvasNodeSnapshot,
) -> tuple[bool, bool, float]:
    activity_right = activity.x + activity.width
    activity_bottom = activity.y + activity.height
    boundary_right = boundary.x + boundary.width
    boundary_bottom = boundary.y + boundary.height
    overlap_width = max(0.0, min(activity_right, boundary_right) - max(activity.x, boundary.x))
    overlap_height = max(0.0, min(activity_bottom, boundary_bottom) - max(activity.y, boundary.y))
    overlap_ratio = (overlap_width * overlap_height) / (boundary.width * boundary.height)
    centre_x = boundary.x + boundary.width / 2.0
    centre_y = boundary.y + boundary.height / 2.0
    centre_in_span = (
        activity.x - CANVAS_GEOMETRY_TOLERANCE <= centre_x <= activity_right + CANVAS_GEOMETRY_TOLERANCE
        and activity.y - CANVAS_GEOMETRY_TOLERANCE <= centre_y <= activity_bottom + CANVAS_GEOMETRY_TOLERANCE
    )
    centre_on_perimeter = centre_in_span and min(
        abs(centre_x - activity.x),
        abs(centre_x - activity_right),
        abs(centre_y - activity.y),
        abs(centre_y - activity_bottom),
    ) <= CANVAS_GEOMETRY_TOLERANCE
    overlap_valid = (
        BOUNDARY_EVENT_MIN_OVERLAP_RATIO - 1e-9
        <= overlap_ratio
        <= BOUNDARY_EVENT_MAX_OVERLAP_RATIO + 1e-9
    )
    return centre_on_perimeter, overlap_valid, overlap_ratio


def _same_point(first: tuple[float, float], second: tuple[float, float]) -> bool:
    return isclose(first[0], second[0], abs_tol=0.01) and isclose(first[1], second[1], abs_tol=0.01)


def _collinear(
    first: tuple[float, float],
    middle: tuple[float, float],
    last: tuple[float, float],
) -> bool:
    return (
        isclose(first[0], middle[0], abs_tol=0.01)
        and isclose(middle[0], last[0], abs_tol=0.01)
    ) or (
        isclose(first[1], middle[1], abs_tol=0.01)
        and isclose(middle[1], last[1], abs_tol=0.01)
    )


def _route_segment_intersects_node(
    first: tuple[float, float],
    second: tuple[float, float],
    node: CanvasNodeSnapshot,
    *,
    clearance: float = 8.0,
) -> bool:
    left = node.x - clearance
    top = node.y - clearance
    right = node.x + node.width + clearance
    bottom = node.y + node.height + clearance
    if isclose(first[1], second[1], abs_tol=0.01):
        low, high = sorted((first[0], second[0]))
        return top < first[1] < bottom and max(low, left) < min(high, right)
    if isclose(first[0], second[0], abs_tol=0.01):
        low, high = sorted((first[1], second[1]))
        return left < first[0] < right and max(low, top) < min(high, bottom)
    return False


def _route_segment_bounds(first, second):
    # The exact predicates use math.isclose's absolute and relative tolerance.
    # Candidate bounds must be at least as generous, including large coordinates.
    padding = 0.01 + max(abs(value) for point in (first, second) for value in point) * 1e-9
    return segment_spatial_bounds(first, second, padding=padding)


class _RouteObstacleIndex:
    """Conservative candidates only; the existing exact predicate decides hits."""

    def __init__(self, nodes):
        entries, self.fallback = [], []
        for node in nodes:
            # A BPMN Group is a drawing-only frame; flows may cross it.
            if node.node_type in {"bpmnContainer", "bpmnPool", "bpmnLane", "bpmnGroup"}:
                continue
            bounds = (node.x - 8.0, node.y - 8.0,
                      node.x + node.width + 8.0, node.y + node.height + 8.0)
            if all(isfinite(value) for value in bounds) and bounds[0] <= bounds[2] and bounds[1] <= bounds[3]:
                entries.append((bounds, node))
            else:
                self.fallback.append(node)
        self.index = StaticSpatialIndex(entries)
        self.all_nodes = [node for _, node in entries] + self.fallback

    def query(self, first, second):
        if not all(isfinite(value) for point in (first, second) for value in point):
            return self.all_nodes
        return [*self.index.query(_route_segment_bounds(first, second)), *self.fallback]


def _candidate_route_pairs(routes):
    """Return semantic-key-ordered pairs whose segments could meet.

    Nonfinite legacy geometry keeps exhaustive checks. The exact crossing,
    overlap, shared endpoint and terminal-stub rules are unchanged below.
    """
    entries, fallback = [], set()
    for key, points in routes.items():
        for first, second in zip(points, points[1:], strict=False):
            if all(isfinite(value) for point in (first, second) for value in point):
                entries.append((_route_segment_bounds(first, second), key))
            else:
                fallback.add(key)
    index = StaticSpatialIndex(entries)
    pairs = set()
    for bounds, key in entries:
        pairs.update((key, other) for other in index.query(bounds) if key < other)
    for key in fallback:
        pairs.update(tuple(sorted((key, other))) for other in routes if other != key)
    return sorted(pairs)


def _route_segment_relation(
    first_start: tuple[float, float],
    first_end: tuple[float, float],
    second_start: tuple[float, float],
    second_end: tuple[float, float],
) -> tuple[str, tuple[float, float] | None, float] | None:
    """Classify a rectilinear segment overlap or crossing."""

    tolerance = 0.01
    first_horizontal = isclose(first_start[1], first_end[1], abs_tol=tolerance)
    second_horizontal = isclose(second_start[1], second_end[1], abs_tol=tolerance)
    if first_horizontal and second_horizontal:
        if not isclose(first_start[1], second_start[1], abs_tol=tolerance):
            return None
        low = max(min(first_start[0], first_end[0]), min(second_start[0], second_end[0]))
        high = min(max(first_start[0], first_end[0]), max(second_start[0], second_end[0]))
        if high - low > tolerance:
            return "overlap", ((low + high) / 2, first_start[1]), high - low
        return None
    if not first_horizontal and not second_horizontal:
        if not isclose(first_start[0], second_start[0], abs_tol=tolerance):
            return None
        low = max(min(first_start[1], first_end[1]), min(second_start[1], second_end[1]))
        high = min(max(first_start[1], first_end[1]), max(second_start[1], second_end[1]))
        if high - low > tolerance:
            return "overlap", (first_start[0], (low + high) / 2), high - low
        return None
    horizontal_start, horizontal_end = (
        (first_start, first_end) if first_horizontal else (second_start, second_end)
    )
    vertical_start, vertical_end = (
        (second_start, second_end) if first_horizontal else (first_start, first_end)
    )
    point = (vertical_start[0], horizontal_start[1])
    if (
        min(horizontal_start[0], horizontal_end[0]) - tolerance
        <= point[0]
        <= max(horizontal_start[0], horizontal_end[0]) + tolerance
        and min(vertical_start[1], vertical_end[1]) - tolerance
        <= point[1]
        <= max(vertical_start[1], vertical_end[1]) + tolerance
    ):
        return "crossing", point, 0.0
    return None


def _point_on_orthogonal_segment(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> bool:
    tolerance = CANVAS_GEOMETRY_TOLERANCE
    return (
        isclose(start[0], end[0], abs_tol=tolerance)
        and isclose(point[0], start[0], abs_tol=tolerance)
        and min(start[1], end[1]) - tolerance <= point[1] <= max(start[1], end[1]) + tolerance
    ) or (
        isclose(start[1], end[1], abs_tol=tolerance)
        and isclose(point[1], start[1], abs_tol=tolerance)
        and min(start[0], end[0]) - tolerance <= point[0] <= max(start[0], end[0]) + tolerance
    )


def _point_within_shared_terminal_stub(
    points: list[tuple[float, float]],
    flow: BpmnFlowSpec,
    shared_key: str,
    point: tuple[float, float],
    *,
    maximum_length: float = 32.0,
) -> bool:
    if flow.source_key == shared_key:
        ordered = points
    elif flow.target_key == shared_key:
        ordered = list(reversed(points))
    else:
        return False
    travelled = 0.0
    for start, end in zip(ordered, ordered[1:], strict=False):
        segment_length = abs(end[0] - start[0]) + abs(end[1] - start[1])
        if _point_on_orthogonal_segment(point, start, end):
            distance = travelled + abs(point[0] - start[0]) + abs(point[1] - start[1])
            return distance <= maximum_length + CANVAS_GEOMETRY_TOLERANCE
        travelled += segment_length
        if travelled > maximum_length + CANVAS_GEOMETRY_TOLERANCE:
            return False
    return False


def _ancestor_node_ids(
    node: CanvasNodeSnapshot,
    nodes_by_id: Mapping[str, CanvasNodeSnapshot],
) -> set[str]:
    result: set[str] = set()
    parent_id = node.parent_id
    while parent_id and parent_id not in result:
        result.add(parent_id)
        parent = nodes_by_id.get(parent_id)
        parent_id = parent.parent_id if parent else None
    return result


def validate_canvas_state(
    document: BpmnProcessDocument,
    *,
    process_id: str,
    nodes: Mapping[str, CanvasNodeSnapshot],
    edges: Mapping[str, CanvasEdgeSnapshot],
    additional_findings: Iterable[BpmnValidationFinding] = (),
    validated_version_ref: str | None = None,
) -> BpmnValidationReport:
    findings = [*additional_findings, *_semantic_findings(document)]
    process = nodes.get(document.process.key)
    if not process or process.id != process_id or process.node_type != "bpmnContainer":
        findings.append(_finding("persisted_process_missing", "error", "The persisted BPMN process root is missing or has the wrong type.", f"process:{document.process.key}"))
        return validation_report("post_apply", findings, validated_version_ref=validated_version_ref)
    if (
        document.normative_document is not None
        and process.label_text != (
            document.process.process_element_name or document.process.name
        )
    ):
        findings.append(_finding(
            "process_name_persistence_mismatch",
            "error",
            "The persisted process title differs from the authoritative BPMN Process name.",
            f"process:{document.process.key}",
        ))

    pools = {pool.key: pool for pool in document.pools}
    lanes = {lane.key: lane for lane in document.lanes}
    nodes_by_id = {node.id: node for node in nodes.values()}
    instances_by_semantic_key = defaultdict(list)
    for snapshot in nodes.values():
        instances_by_semantic_key[snapshot.semantic_key].append(snapshot)
    obstacle_index = _RouteObstacleIndex(nodes.values())
    node_rectangles = {node.id: _node_rectangle(node) for node in nodes.values()}
    expected_node_keys = {
        document.process.key,
        *pools,
        *lanes,
        *[node.key for node in document.nodes],
        *[conversation.key for conversation in document.conversations],
    }
    for key in sorted(expected_node_keys - set(nodes)):
        findings.append(_finding("persisted_node_missing", "error", f"Semantic element {key!r} was not persisted.", f"element:{key}"))

    if document.normative_document is not None and document.diagram is not None:
        # For imported standard BPMN, the selected DI view is an exact graph
        # projection rather than a layout hint.  Reconstruct it independently
        # and require the mutable canvas to retain every coordinate and route.
        from .layout import layout_document

        authoritative_layout = layout_document(document)
        for key, geometry in authoritative_layout.nodes.items():
            canvas = nodes.get(key)
            if canvas is None:
                continue
            if any((
                not isclose(canvas.x, geometry.x, abs_tol=CANVAS_GEOMETRY_TOLERANCE),
                not isclose(canvas.y, geometry.y, abs_tol=CANVAS_GEOMETRY_TOLERANCE),
                not isclose(canvas.width, geometry.width, abs_tol=CANVAS_GEOMETRY_TOLERANCE),
                not isclose(canvas.height, geometry.height, abs_tol=CANVAS_GEOMETRY_TOLERANCE),
            )):
                findings.append(_finding(
                    "normative_projection_geometry_mismatch", "error",
                    f"Canvas geometry for {key!r} differs from the selected normative DI view.",
                    f"element:{key}",
                ))

        authoritative_routes = {
            **authoritative_layout.flows,
            **authoritative_layout.conversation_links,
        }
        for key, route in authoritative_routes.items():
            canvas = edges.get(key)
            if canvas is None:
                continue

            def point_matches(
                actual: tuple[float, float] | None,
                expected,
            ) -> bool:
                if actual is None or expected is None:
                    return actual is None and expected is None
                return isclose(
                    actual[0], expected.x, abs_tol=CANVAS_GEOMETRY_TOLERANCE,
                ) and isclose(
                    actual[1], expected.y, abs_tol=CANVAS_GEOMETRY_TOLERANCE,
                )

            waypoint_matches = len(canvas.waypoints) == len(route.waypoints) and all(
                isclose(actual[0], expected.x, abs_tol=CANVAS_GEOMETRY_TOLERANCE)
                and isclose(actual[1], expected.y, abs_tol=CANVAS_GEOMETRY_TOLERANCE)
                for actual, expected in zip(
                    canvas.waypoints,
                    route.waypoints,
                    strict=True,
                )
            )
            if any((
                canvas.source_port != route.source_port,
                canvas.target_port != route.target_port,
                canvas.source_offset != route.source_offset,
                canvas.target_offset != route.target_offset,
                canvas.routing != route.routing,
                not point_matches(canvas.source_point, route.source_point),
                not point_matches(canvas.target_point, route.target_point),
                not waypoint_matches,
            )):
                findings.append(_finding(
                    "normative_projection_route_mismatch", "error",
                    f"Canvas route for {key!r} differs from the selected normative DI view.",
                    f"edge:{key}",
                ))

    lane_key_by_canvas_id = {
        nodes[lane.key].id: lane.key
        for lane in document.lanes
        if lane.key in nodes
    }

    def lane_set_scope(lane_key: str) -> tuple[str | None, str | None]:
        return (
            _participant_for_lane(document, lane_key),
            _lane_owner_subprocess(document, lane_key),
        )

    for node in document.nodes:
        if node.node_type not in FLOW_NODE_TYPES:
            continue
        memberships_by_lane_set: dict[tuple[str | None, str | None], set[str]] = defaultdict(set)
        persisted_instances = instances_by_semantic_key.get(node.key, [])
        for snapshot in persisted_instances:
            lane_key = lane_key_by_canvas_id.get(snapshot.lane_id or "")
            if lane_key is None:
                lane_key = lane_key_by_canvas_id.get(snapshot.parent_id or "")
            if lane_key is not None:
                memberships_by_lane_set[lane_set_scope(lane_key)].add(lane_key)
        for lane_keys in memberships_by_lane_set.values():
            if len(lane_keys) > 1:
                findings.append(_finding(
                    "persisted_flow_node_multiple_lane_membership", "error",
                    f"Persisted FlowNode {node.key!r} appears in more than one Lane partition within one LaneSet hierarchy.",
                    f"node:{node.key}", *(f"lane:{lane_key}" for lane_key in sorted(lane_keys)),
                    data={
                        "persisted_instance_ids": sorted(snapshot.id for snapshot in persisted_instances),
                    },
                ))

    for pool in document.pools:
        canvas = nodes.get(pool.key)
        if document.normative_document is not None and canvas and canvas.node_type != "bpmnPool":
            findings.append(_finding(
                "pool_type_persistence_mismatch", "error",
                f"Participant {pool.key!r} persisted with the wrong canvas type.",
                f"pool:{pool.key}",
            ))
        if document.normative_document is not None and canvas and canvas.label_text != pool.name:
            findings.append(_finding(
                "pool_name_persistence_mismatch", "error",
                f"Participant {pool.key!r} persisted with a different label.",
                f"pool:{pool.key}",
            ))
        if canvas and canvas.parent_id != process.id:
            findings.append(_finding("pool_parent_mismatch", "error", f"Participant {pool.key!r} is not parented to the process root.", f"pool:{pool.key}"))
    for lane in document.lanes:
        canvas = nodes.get(lane.key)
        if document.normative_document is not None and canvas and canvas.node_type != "bpmnLane":
            findings.append(_finding(
                "lane_type_persistence_mismatch", "error",
                f"Lane {lane.key!r} persisted with the wrong canvas type.",
                f"lane:{lane.key}",
            ))
        if document.normative_document is not None and canvas and canvas.label_text != lane.name:
            findings.append(_finding(
                "lane_name_persistence_mismatch", "error",
                f"Lane {lane.key!r} persisted with a different label.",
                f"lane:{lane.key}",
            ))
        parent = nodes.get(
            lane.parent_lane_key
            or lane.owner_subprocess_key
            or lane.pool_key
            or document.process.key
        )
        if canvas and parent:
            if canvas.parent_id != parent.id:
                findings.append(_finding("lane_parent_mismatch", "error", f"Lane {lane.key!r} has the wrong persisted parent.", f"lane:{lane.key}"))
            if not _contains(parent, canvas):
                findings.append(_finding("lane_outside_participant", "error", f"Lane {lane.key!r} lies outside its participant geometry.", f"lane:{lane.key}"))
                continue
            if lane.parent_lane_key:
                side_inset_valid = (
                    canvas.x >= parent.x + CANONICAL_LANE_CONTAINER_INSET - CANVAS_GEOMETRY_TOLERANCE
                    and canvas.x + canvas.width
                    <= parent.x + parent.width - CANONICAL_LANE_CONTAINER_INSET + CANVAS_GEOMETRY_TOLERANCE
                )
                if not side_inset_valid:
                    findings.append(_finding(
                        "nested_lane_inset_invalid", "error",
                        f"Nested lane {lane.key!r} does not preserve the canonical parent-lane inset.",
                        f"lane:{lane.key}", f"lane:{lane.parent_lane_key}",
                    ))
            elif lane.owner_subprocess_key:
                side_inset_valid = (
                    canvas.x >= parent.x + CANONICAL_LANE_CONTAINER_INSET - CANVAS_GEOMETRY_TOLERANCE
                    and canvas.x + canvas.width
                    <= parent.x + parent.width - CANONICAL_LANE_CONTAINER_INSET + CANVAS_GEOMETRY_TOLERANCE
                )
                if (
                    canvas.y < parent.y + CANONICAL_SUBPROCESS_LANE_HEADER_HEIGHT - CANVAS_GEOMETRY_TOLERANCE
                    or not side_inset_valid
                ):
                    findings.append(_finding(
                        "subprocess_lane_clearance_invalid", "error",
                        f"SubProcess-owned lane {lane.key!r} does not preserve the canonical header and side insets.",
                        f"lane:{lane.key}", f"node:{lane.owner_subprocess_key}",
                    ))
            else:
                # The primary participant is nested below the non-semantic
                # canvas process header; external pool nodes begin directly at
                # their participant header.
                header_height = CANONICAL_PARTICIPANT_HEADER_HEIGHT
                if parent.node_type == "bpmnContainer":
                    header_height += CANONICAL_PROCESS_ROOT_HEADER_HEIGHT
                if canvas.y < parent.y + header_height - CANVAS_GEOMETRY_TOLERANCE:
                    findings.append(_finding(
                        "lane_header_clearance_invalid", "error",
                        f"Lane {lane.key!r} encroaches on its participant label/header band.",
                        f"lane:{lane.key}", f"participant:{lane.pool_key or document.process.key}",
                    ))

    lanes_by_parent: dict[str, list[CanvasNodeSnapshot]] = defaultdict(list)
    for lane in document.lanes:
        canvas = nodes.get(lane.key)
        if canvas is not None:
            expected_parent_key = (
                lane.parent_lane_key
                or lane.owner_subprocess_key
                or lane.pool_key
                or document.process.key
            )
            lanes_by_parent[expected_parent_key].append(canvas)
    for siblings in lanes_by_parent.values():
        if len(siblings) < 2:
            continue
        ordered = sorted(siblings, key=lambda item: item.semantic_key)
        for first, second in _overlapping_pairs(ordered, node_rectangles):
            findings.append(_finding(
                "sibling_lane_overlap", "error",
                "Persisted sibling lane bounds under one LaneSet parent must not overlap or be identical.",
                f"lane:{first.semantic_key}", f"lane:{second.semantic_key}",
            ))

        x_centres = [lane.x + lane.width / 2 for lane in ordered]
        y_centres = [lane.y + lane.height / 2 for lane in ordered]
        stacked_vertically = max(y_centres) - min(y_centres) >= max(x_centres) - min(x_centres)
        if stacked_vertically:
            cross_starts = [lane.x for lane in ordered]
            cross_ends = [lane.x + lane.width for lane in ordered]
            bands = sorted(
                ((lane.y, lane.y + lane.height, lane) for lane in ordered),
                key=lambda item: (item[0], item[2].semantic_key),
            )
        else:
            cross_starts = [lane.y for lane in ordered]
            cross_ends = [lane.y + lane.height for lane in ordered]
            bands = sorted(
                ((lane.x, lane.x + lane.width, lane) for lane in ordered),
                key=lambda item: (item[0], item[2].semantic_key),
            )
        if (
            max(cross_starts) - min(cross_starts) > CANVAS_GEOMETRY_TOLERANCE
            or max(cross_ends) - min(cross_ends) > CANVAS_GEOMETRY_TOLERANCE
        ):
            findings.append(_finding(
                "sibling_lane_band_misaligned", "error",
                "Persisted sibling lanes under one LaneSet parent must span the same partition cross-axis.",
                *(f"lane:{lane.semantic_key}" for lane in ordered),
            ))
        for (_, previous_end, previous), (next_start, _, following) in zip(bands, bands[1:]):
            gap = next_start - previous_end
            if gap > CANONICAL_LANE_GUTTER + CANVAS_GEOMETRY_TOLERANCE:
                findings.append(_finding(
                    "sibling_lane_partition_gap", "error",
                    "Persisted sibling lane bands contain a gap larger than the canonical lane gutter.",
                    f"lane:{previous.semantic_key}", f"lane:{following.semantic_key}",
                ))
    for node in document.nodes:
        canvas = nodes.get(node.key)
        if document.normative_document is not None and canvas and canvas.node_type != node.node_type:
            findings.append(_finding(
                "node_type_persistence_mismatch", "error",
                f"Node {node.key!r} persisted with a different BPMN type.",
                f"node:{node.key}",
            ))
        if document.normative_document is not None and canvas and canvas.label_text != node.name:
            findings.append(_finding(
                "node_name_persistence_mismatch", "error",
                f"Node {node.key!r} persisted with a different label.",
                f"node:{node.key}",
            ))
        lane_is_direct_parent = bool(
            node.lane_key
            and _lane_owner_subprocess(document, node.lane_key) == node.parent_subprocess_key
        )
        expected_parent_key = (
            node.attached_to_key
            if node.node_type == "bpmnBoundaryEvent"
            else node.lane_key if lane_is_direct_parent
            else node.parent_subprocess_key or node.lane_key or node.pool_key or document.process.key
        )
        expected_parent = nodes.get(expected_parent_key)
        if not canvas or not expected_parent:
            continue
        if canvas.parent_id != expected_parent.id:
            findings.append(_finding("node_parent_mismatch", "error", f"Node {node.key!r} has the wrong persisted parent.", f"node:{node.key}"))
        if canvas.process_id != process.id:
            findings.append(_finding("node_process_payload_mismatch", "error", f"Node {node.key!r} has the wrong process payload reference.", f"node:{node.key}"))
        expected_lane_id = nodes[node.lane_key].id if node.lane_key and node.lane_key in nodes else None
        if canvas.lane_id != expected_lane_id:
            findings.append(_finding("node_lane_payload_mismatch", "error", f"Node {node.key!r} has the wrong lane payload reference.", f"node:{node.key}"))
        if node.node_type != "bpmnBoundaryEvent" and not _contains(expected_parent, canvas):
            findings.append(_finding("node_outside_parent", "error", f"Node {node.key!r} lies outside its lane or participant.", f"node:{node.key}"))
        elif node.node_type == "bpmnBoundaryEvent":
            centre_on_perimeter, overlap_valid, overlap_ratio = _boundary_attachment_geometry_valid(
                expected_parent, canvas,
            )
            if overlap_ratio <= 0:
                findings.append(_finding(
                    "boundary_event_detached", "error",
                    f"Boundary event {node.key!r} is detached from its attached Activity.",
                    f"node:{node.key}", f"node:{node.attached_to_key}",
                ))
            if not centre_on_perimeter:
                findings.append(_finding(
                    "boundary_event_not_on_perimeter", "error",
                    f"Boundary event {node.key!r} is not centred on its attached Activity perimeter.",
                    f"node:{node.key}", f"node:{node.attached_to_key}",
                ))
            if not overlap_valid:
                findings.append(_finding(
                    "boundary_event_overlap_invalid", "error",
                    f"Boundary event {node.key!r} does not meaningfully straddle its attached Activity.",
                    f"node:{node.key}", f"node:{node.attached_to_key}",
                ))

    for conversation in document.conversations:
        canvas = nodes.get(conversation.key)
        if not canvas:
            continue
        if canvas.parent_id != process.id:
            findings.append(_finding(
                "conversation_parent_mismatch", "error",
                f"Conversation {conversation.key!r} is not parented to the collaboration canvas root.",
                f"conversation:{conversation.key}",
            ))
        expected_type = {
            "conversation": "bpmnConversation",
            "subConversation": "bpmnSubConversation",
            "callConversation": "bpmnCallConversation",
        }[conversation.conversation_type]
        if canvas.node_type != expected_type:
            findings.append(_finding(
                "conversation_type_persistence_mismatch", "error",
                f"Conversation {conversation.key!r} persisted with the wrong canvas type.",
                f"conversation:{conversation.key}",
            ))
        if document.normative_document is not None and canvas.label_text != conversation.name:
            findings.append(_finding(
                "conversation_name_persistence_mismatch", "error",
                f"Conversation {conversation.key!r} persisted with a different label.",
                f"conversation:{conversation.key}",
            ))

    by_parent: dict[str, list[CanvasNodeSnapshot]] = defaultdict(list)
    for node in document.nodes:
        canvas = nodes.get(node.key)
        # Tasks sit inside a Group by design, so a Group never "overlaps".
        if canvas and canvas.parent_id and node.node_type != "bpmnGroup":
            by_parent[canvas.parent_id].append(canvas)
    for siblings in by_parent.values():
        for first, second in _overlapping_pairs(siblings, node_rectangles):
            findings.append(_finding(
                "node_overlap", "error", "Persisted BPMN nodes overlap inside the same lane/participant.",
                f"node:{first.semantic_key}", f"node:{second.semantic_key}",
            ))

    flow_route_points: dict[str, list[tuple[float, float]]] = {}
    flow_specs = {flow.key: flow for flow in document.flows}
    for flow in document.flows:
        canvas = edges.get(flow.key)
        if not canvas:
            findings.append(_finding("persisted_flow_missing", "error", f"Flow {flow.key!r} was not persisted.", f"flow:{flow.key}"))
            continue
        if canvas.source_key != flow.source_key or canvas.target_key != flow.target_key:
            findings.append(_finding("flow_endpoint_persistence_mismatch", "error", f"Flow {flow.key!r} persisted different endpoints.", f"flow:{flow.key}"))
        if canvas.flow_kind != flow.flow_kind:
            findings.append(_finding("flow_kind_persistence_mismatch", "error", f"Flow {flow.key!r} persisted the wrong flow kind.", f"flow:{flow.key}"))
        if canvas.routing != "smoothstep":
            findings.append(_finding("flow_not_smoothstep", "error", f"Flow {flow.key!r} is not persisted with elbow routing.", f"flow:{flow.key}"))
        if canvas.source_port is None or canvas.target_port is None:
            findings.append(_finding("flow_port_missing", "error", f"Flow {flow.key!r} has no persisted endpoint ports.", f"flow:{flow.key}"))
        if canvas.source_offset not in {0.25, 0.5, 0.75} or canvas.target_offset not in {0.25, 0.5, 0.75}:
            findings.append(_finding(
                "flow_anchor_offset_invalid", "error",
                f"Flow {flow.key!r} has an invalid endpoint anchor offset.",
                f"flow:{flow.key}",
            ))
        elif (
            canvas.source_offset != flow.source_offset
            or canvas.target_offset != flow.target_offset
        ):
            findings.append(_finding(
                "flow_anchor_offset_persistence_mismatch", "error",
                f"Flow {flow.key!r} persisted different endpoint anchor offsets.",
                f"flow:{flow.key}",
            ))
        points: list[tuple[float, float]] = []
        source = nodes.get(flow.source_key)
        target = nodes.get(flow.target_key)
        if source and target and canvas.source_port and canvas.target_port:
            points.append(canvas.source_point or _port_point(source, canvas.source_port, canvas.source_offset))
            points.extend(canvas.waypoints)
            points.append(canvas.target_point or _port_point(target, canvas.target_port, canvas.target_offset))
            flow_route_points[flow.key] = points
            if canvas.routing == "smoothstep" and len(points) == 2 and not (
                isclose(points[0][0], points[1][0], abs_tol=0.01)
                or isclose(points[0][1], points[1][1], abs_tol=0.01)
            ):
                findings.append(_finding(
                    "flow_waypoints_missing", "error",
                    f"Flow {flow.key!r} needs at least one persisted waypoint to remain orthogonal.",
                    f"flow:{flow.key}",
                ))
            if canvas.routing == "smoothstep" and any(not (isclose(a[0], b[0], abs_tol=0.01) or isclose(a[1], b[1], abs_tol=0.01)) for a, b in zip(points, points[1:], strict=False)):
                findings.append(_finding("flow_waypoints_not_orthogonal", "error", f"Flow {flow.key!r} contains a diagonal route segment.", f"flow:{flow.key}"))
            if any(_same_point(first, second) for first, second in zip(points, points[1:], strict=False)):
                findings.append(_finding(
                    "flow_waypoint_duplicate", "error",
                    f"Flow {flow.key!r} contains duplicate consecutive route points.", f"flow:{flow.key}",
                ))
            if (
                not canvas.manual_route
                and any(
                    _collinear(*triple)
                    for triple in zip(points, points[1:], points[2:], strict=False)
                )
            ):
                findings.append(_finding(
                    "flow_waypoint_redundant", "error",
                    f"Flow {flow.key!r} contains an unnecessary collinear waypoint.", f"flow:{flow.key}",
                ))
            excluded_ids = {
                source.id,
                target.id,
                *_ancestor_node_ids(source, nodes_by_id),
                *_ancestor_node_ids(target, nodes_by_id),
            }
            hit_keys = sorted({
                obstacle.semantic_key
                for first, second in zip(points, points[1:], strict=False)
                for obstacle in obstacle_index.query(first, second)
                if obstacle.id not in excluded_ids and _route_segment_intersects_node(first, second, obstacle)
            })
            if hit_keys:
                findings.append(_finding(
                    "flow_route_intersects_element", "error",
                    f"Flow {flow.key!r} crosses another BPMN element or its label clearance.",
                    f"flow:{flow.key}",
                    *[f"element:{key}" for key in hit_keys],
                    data={"intersected_element_keys": hit_keys},
                ))
        elif not canvas.waypoints:
            findings.append(_finding(
                "flow_waypoints_missing", "error",
                f"Flow {flow.key!r} has no auditable persisted route.", f"flow:{flow.key}",
            ))
    for link in document.conversation_links:
        canvas = edges.get(link.key)
        if not canvas:
            findings.append(_finding(
                "persisted_conversation_link_missing", "error",
                f"Conversation link {link.key!r} was not persisted.", f"conversation_link:{link.key}",
            ))
            continue
        if canvas.source_key != link.participant_key or canvas.target_key != link.conversation_key:
            findings.append(_finding(
                "conversation_link_endpoint_persistence_mismatch", "error",
                f"Conversation link {link.key!r} persisted different endpoints.", f"conversation_link:{link.key}",
            ))
        if canvas.flow_kind != "conversation_link":
            findings.append(_finding(
                "conversation_link_kind_persistence_mismatch", "error",
                f"Conversation link {link.key!r} persisted the wrong edge kind.", f"conversation_link:{link.key}",
            ))
        if canvas.routing != "smoothstep" or not canvas.source_port or not canvas.target_port:
            findings.append(_finding(
                "conversation_link_route_invalid", "error",
                f"Conversation link {link.key!r} has no persisted smoothstep elbow route.", f"conversation_link:{link.key}",
            ))
            continue
        source = nodes.get(link.participant_key)
        target = nodes.get(link.conversation_key)
        if source and target:
            points = [
                canvas.source_point or _port_point(source, canvas.source_port, canvas.source_offset),
                *canvas.waypoints,
                canvas.target_point or _port_point(target, canvas.target_port, canvas.target_offset),
            ]
            flow_route_points[link.key] = points
            flow_specs[link.key] = BpmnFlowSpec(
                key=link.key,
                source_key=link.participant_key,
                target_key=link.conversation_key,
                flow_kind="association",
            )
            if any(
                not (isclose(first[0], second[0], abs_tol=0.01) or isclose(first[1], second[1], abs_tol=0.01))
                for first, second in zip(points, points[1:], strict=False)
            ):
                findings.append(_finding(
                    "conversation_link_route_not_orthogonal", "error",
                    f"Conversation link {link.key!r} contains a diagonal route segment.", f"conversation_link:{link.key}",
                ))
            if any(
                _same_point(first, second)
                for first, second in zip(points, points[1:], strict=False)
            ) or (
                not canvas.manual_route
                and any(
                    _collinear(*triple)
                    for triple in zip(points, points[1:], points[2:], strict=False)
                )
            ):
                findings.append(_finding(
                    "conversation_link_route_redundant", "error",
                    f"Conversation link {link.key!r} contains duplicate or unnecessary route points.",
                    f"conversation_link:{link.key}",
                ))
            excluded_ids = {
                source.id,
                target.id,
                *_ancestor_node_ids(source, nodes_by_id),
                *_ancestor_node_ids(target, nodes_by_id),
            }
            hit_keys = sorted({
                obstacle.semantic_key
                for first, second in zip(points, points[1:], strict=False)
                for obstacle in obstacle_index.query(first, second)
                if obstacle.id not in excluded_ids and _route_segment_intersects_node(first, second, obstacle)
            })
            if hit_keys:
                findings.append(_finding(
                    "conversation_link_route_intersects_element", "error",
                    f"Conversation link {link.key!r} crosses another BPMN element or its label clearance.",
                    f"conversation_link:{link.key}",
                    *[f"element:{key}" for key in hit_keys],
                    data={"intersected_element_keys": hit_keys},
                ))

    for route_key, points in sorted(flow_route_points.items()):
        outside = [
            point for point in points
            if (
                point[0] < process.x - CANVAS_GEOMETRY_TOLERANCE
                or point[0] > process.x + process.width + CANVAS_GEOMETRY_TOLERANCE
                or point[1] < process.y - CANVAS_GEOMETRY_TOLERANCE
                or point[1] > process.y + process.height + CANVAS_GEOMETRY_TOLERANCE
            )
        ]
        if outside:
            findings.append(_finding(
                "bpmn_route_outside_canvas_root", "error",
                f"BPMN edge {route_key!r} extends outside the persisted process canvas root.",
                f"edge:{route_key}", f"process:{document.process.key}",
                data={"outside_points": [[x, y] for x, y in outside]},
            ))
    for first_key, second_key in _candidate_route_pairs(flow_route_points):
        first_points = flow_route_points[first_key]
        first_flow = flow_specs[first_key]
        second_points = flow_route_points[second_key]
        second_flow = flow_specs[second_key]
        shared_keys = {
            first_flow.source_key, first_flow.target_key,
        } & {
            second_flow.source_key, second_flow.target_key,
        }
        allowed_shared_points = [
            first_points[0] if first_flow.source_key == shared_key else first_points[-1]
            for shared_key in shared_keys
        ]
        pair_relations: set[str] = set()
        for first_start, first_end in zip(first_points, first_points[1:], strict=False):
            for second_start, second_end in zip(second_points, second_points[1:], strict=False):
                relation = _route_segment_relation(
                    first_start, first_end, second_start, second_end,
                )
                if relation is None:
                    continue
                kind, point, overlap_length = relation
                at_shared_endpoint = bool(
                    point is not None
                    and any(_same_point(point, shared) for shared in allowed_shared_points)
                )
                within_shared_terminal_stub = bool(
                    point is not None
                    and any(
                        _point_within_shared_terminal_stub(
                            first_points, first_flow, shared_key, point,
                        )
                        and _point_within_shared_terminal_stub(
                            second_points, second_flow, shared_key, point,
                        )
                        for shared_key in shared_keys
                    )
                )
                if kind == "crossing" and (
                    at_shared_endpoint or within_shared_terminal_stub
                ):
                    continue
                if (
                    kind == "overlap"
                    and shared_keys
                    and overlap_length <= 32.0
                    and any(
                        _same_point(shared, first_start)
                        or _same_point(shared, first_end)
                        or _same_point(shared, second_start)
                        or _same_point(shared, second_end)
                        for shared in allowed_shared_points
                    )
                ):
                    continue
                pair_relations.add(kind)
        if "overlap" in pair_relations:
            findings.append(_finding(
                "flow_route_overlap", "error",
                "Unrelated BPMN edges share a persisted routing corridor.",
                f"edge:{first_key}", f"edge:{second_key}",
            ))
        if "crossing" in pair_relations:
            findings.append(_finding(
                "flow_route_crossing", "error",
                "BPMN edges cross without a shared semantic endpoint.",
                f"edge:{first_key}", f"edge:{second_key}",
            ))
    return validation_report("post_apply", findings, validated_version_ref=validated_version_ref)


def validate_projected_canvas_state(
    document: BpmnProcessDocument,
    *,
    additional_findings: Iterable[BpmnValidationFinding] = (),
) -> BpmnValidationReport:
    """Validate the exact canvas projection used by the create service.

    Import preview must not advertise a document as committable and then let
    the unchanged create path reject its geometry.  This pure projection uses
    the same parent, lane, endpoint, and persisted-DI conventions as
    ``create_bpmn_process_v2`` without allocating database identities.
    """

    # Local import avoids a validator/layout module cycle.
    from .layout import layout_document

    layout = layout_document(document)
    process_key = document.process.key
    process_id = f"projected:{process_key}"
    nodes: dict[str, CanvasNodeSnapshot] = {}

    def add_node(
        key: str,
        node_type: str,
        *,
        name: str,
        parent_key: str | None,
        lane_key: str | None = None,
    ) -> None:
        geometry = layout.nodes[key]
        nodes[key] = CanvasNodeSnapshot(
            id=process_id if key == process_key else f"projected:{key}",
            semantic_key=key,
            node_type=node_type,
            parent_id=(
                None
                if parent_key is None
                else process_id if parent_key == process_key
                else f"projected:{parent_key}"
            ),
            process_id=process_id,
            lane_id=f"projected:{lane_key}" if lane_key else None,
            x=geometry.x,
            y=geometry.y,
            width=geometry.width,
            height=geometry.height,
            label_text=name,
        )

    add_node(
        process_key,
        "bpmnContainer",
        name=document.process.process_element_name or document.process.name,
        parent_key=None,
    )
    for pool in document.pools:
        add_node(
            pool.key,
            "bpmnPool",
            name=pool.name,
            parent_key=process_key,
        )
    for lane in document.lanes:
        add_node(
            lane.key,
            "bpmnLane",
            name=lane.name,
            parent_key=(
                lane.parent_lane_key
                or lane.owner_subprocess_key
                or lane.pool_key
                or process_key
            ),
        )
    for node in document.nodes:
        lane_is_direct_parent = bool(
            node.lane_key
            and _lane_owner_subprocess(document, node.lane_key)
            == node.parent_subprocess_key
        )
        parent_key = (
            node.attached_to_key
            if node.node_type == "bpmnBoundaryEvent"
            else node.lane_key if lane_is_direct_parent
            else node.parent_subprocess_key or node.lane_key or node.pool_key or process_key
        )
        add_node(
            node.key,
            node.node_type,
            name=node.name,
            parent_key=parent_key,
            lane_key=node.lane_key,
        )
    conversation_types = {
        "conversation": "bpmnConversation",
        "subConversation": "bpmnSubConversation",
        "callConversation": "bpmnCallConversation",
    }
    for conversation in document.conversations:
        add_node(
            conversation.key,
            conversation_types[conversation.conversation_type],
            name=conversation.name,
            parent_key=process_key,
        )

    edges: dict[str, CanvasEdgeSnapshot] = {}
    for flow in document.flows:
        route = layout.flows[flow.key]
        edges[flow.key] = CanvasEdgeSnapshot(
            id=f"projected:{flow.key}",
            semantic_key=flow.key,
            source_key=flow.source_key,
            target_key=flow.target_key,
            source_port=route.source_port,
            target_port=route.target_port,
            source_offset=route.source_offset,
            target_offset=route.target_offset,
            source_point=(
                (route.source_point.x, route.source_point.y)
                if route.source_point is not None else None
            ),
            target_point=(
                (route.target_point.x, route.target_point.y)
                if route.target_point is not None else None
            ),
            waypoints=tuple((point.x, point.y) for point in route.waypoints),
            routing=route.routing,
            flow_kind=flow.flow_kind,
        )
    for link in document.conversation_links:
        route = layout.conversation_links[link.key]
        source_point = route.source_point
        target_point = route.target_point
        if source_point is None and link.participant_key in layout.participants:
            source_geometry = layout.participants[link.participant_key]
            source_point = _projected_port_point(
                source_geometry, route.source_port, route.source_offset,
            )
        if target_point is None:
            target_geometry = layout.nodes[link.conversation_key]
            target_point = _projected_port_point(
                target_geometry, route.target_port, route.target_offset,
            )
        edges[link.key] = CanvasEdgeSnapshot(
            id=f"projected:{link.key}",
            semantic_key=link.key,
            source_key=link.participant_key,
            target_key=link.conversation_key,
            source_port=route.source_port,
            target_port=route.target_port,
            source_offset=route.source_offset,
            target_offset=route.target_offset,
            source_point=(
                (source_point.x, source_point.y)
                if source_point is not None else None
            ),
            target_point=(
                (target_point.x, target_point.y)
                if target_point is not None else None
            ),
            waypoints=tuple((point.x, point.y) for point in route.waypoints),
            routing=route.routing,
            flow_kind="conversation_link",
        )
    return validate_canvas_state(
        document,
        process_id=process_id,
        nodes=nodes,
        edges=edges,
        additional_findings=additional_findings,
    )


def _projected_port_point(
    geometry: Any,
    port: str,
    offset: float = 0.5,
) -> Any:
    """Return a typed point for a layout geometry without importing schemas."""

    from .schemas import BpmnPoint

    if port == "left":
        return BpmnPoint(x=geometry.x, y=geometry.y + geometry.height * offset)
    if port == "right":
        return BpmnPoint(x=geometry.x + geometry.width, y=geometry.y + geometry.height * offset)
    if port == "top":
        return BpmnPoint(x=geometry.x + geometry.width * offset, y=geometry.y)
    return BpmnPoint(x=geometry.x + geometry.width * offset, y=geometry.y + geometry.height)


def _port_point(
    node: CanvasNodeSnapshot,
    port: str,
    offset: float = 0.5,
) -> tuple[float, float]:
    if port == "left":
        return node.x, node.y + node.height * offset
    if port == "right":
        return node.x + node.width, node.y + node.height * offset
    if port == "top":
        return node.x + node.width * offset, node.y
    return node.x + node.width * offset, node.y + node.height
