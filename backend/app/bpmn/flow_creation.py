"""Canonical creation of a BPMN semantic flow and its DI edge."""
from __future__ import annotations

from lxml import etree

from .normative_authoring_contract import BpmnPublicCreateFlowV1
from .normative_codec import normative_import_catalog, parse_bpmn_normative_document, safe_bpmn_xml_root, serialize_bpmn_normative_document
from .schemas import BpmnDomainError, BpmnProcessDocument
from .xsd_registry import BPMN_MODEL_NS, clark

DI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DD = "http://www.omg.org/spec/DD/20100524/DI"


def _ref(value: str | None) -> str:
    return (value or "").split(":")[-1]


def _anchor(bounds, side: str, offset: float) -> tuple[float, float]:
    x, y = float(bounds.get("x")), float(bounds.get("y"))
    width, height = float(bounds.get("width")), float(bounds.get("height"))
    if side == "left": return x, y + height * offset
    if side == "right": return x + width, y + height * offset
    if side == "top": return x + width * offset, y
    return x + width * offset, y + height


def create_normative_flow(document: BpmnProcessDocument, operation: BpmnPublicCreateFlowV1):
    authority = document.normative_document
    if authority is None:
        raise BpmnDomainError("bpmn_normative_authority_missing", "This process has no canonical BPMN authority")
    if operation.source_node_key == operation.target_node_key:
        raise BpmnDomainError("bpmn_flow_creation_invalid", "A BPMN connector must join two different elements")
    catalog = normative_import_catalog(authority)
    root = safe_bpmn_xml_root(serialize_bpmn_normative_document(authority, import_catalog=catalog))
    occurrences = {item.key: item for item in authority.occurrences}
    bindings = {
        (item.native_kind, item.native_key): occurrences[item.occurrence_key].xml_id
        for item in document.normative_projection_bindings if item.occurrence_key in occurrences
    }
    def xml_id(key: str) -> str:
        value = bindings.get(("node", key)) or bindings.get(("participant", key))
        if not value:
            raise BpmnDomainError("bpmn_flow_creation_endpoint_missing", f"BPMN endpoint {key!r} has no canonical identity")
        return value
    source_id, target_id = xml_id(operation.source_node_key), xml_id(operation.target_node_key)
    by_id = {item.get("id"): item for item in root.iter() if item.get("id")}
    source, target = by_id.get(source_id), by_id.get(target_id)
    if source is None or target is None:
        raise BpmnDomainError("bpmn_flow_creation_endpoint_missing", "Both connector endpoints must still exist")
    def ancestor(element, name: str):
        while element is not None and element.tag != clark(BPMN_MODEL_NS, name): element = element.getparent()
        return element
    source_process, target_process = ancestor(source, "process"), ancestor(target, "process")
    flow_id = f"Flow_{operation.client_edge_id.hex}"
    tag_name = {"sequence": "sequenceFlow", "message": "messageFlow", "association": "association"}[operation.flow_kind]
    existing = by_id.get(flow_id)
    if existing is not None:
        if existing.tag != clark(BPMN_MODEL_NS, tag_name) or _ref(existing.get("sourceRef")) != source_id or _ref(existing.get("targetRef")) != target_id:
            raise BpmnDomainError("bpmn_flow_client_identity_conflict", "This connector identity is already used by a different BPMN flow")
        return authority, flow_id
    plane = by_id.get(bindings.get(("plane", document.process.key)))
    collaboration = by_id.get(_ref(plane.get("bpmnElement"))) if plane is not None else None
    if operation.flow_kind == "sequence":
        if source_process is None or source_process is not target_process:
            raise BpmnDomainError("bpmn_sequence_flow_scope_invalid", "A sequence flow must stay inside one BPMN process")
        owner = source_process
    elif operation.flow_kind == "message":
        if collaboration is None or collaboration.tag != clark(BPMN_MODEL_NS, "collaboration") or (source_process is not None and source_process is target_process):
            raise BpmnDomainError("bpmn_message_flow_scope_invalid", "A message flow must cross participant boundaries")
        owner = collaboration
    else:
        owner = source_process if source_process is not None and source_process is target_process else collaboration
        if owner is None:
            raise BpmnDomainError("bpmn_association_scope_invalid", "The association endpoints have no common BPMN scope")
    flow = etree.Element(clark(BPMN_MODEL_NS, tag_name), id=flow_id, sourceRef=source_id, targetRef=target_id)
    if operation.label: flow.set("name", operation.label)
    if operation.flow_kind == "association": flow.set("associationDirection", "None")
    owner.append(flow)
    if plane is None:
        raise BpmnDomainError("bpmn_diagram_missing", "The active BPMN diagram is missing")
    shapes = {_ref(item.get("bpmnElement")): item for item in plane.findall(clark(DI, "BPMNShape"))}
    source_shape, target_shape = shapes.get(source_id), shapes.get(target_id)
    source_bounds = source_shape.find(clark(DC, "Bounds")) if source_shape is not None else None
    target_bounds = target_shape.find(clark(DC, "Bounds")) if target_shape is not None else None
    if source_bounds is None or target_bounds is None:
        raise BpmnDomainError("bpmn_flow_creation_shape_missing", "Both BPMN connector endpoints require diagram shapes")
    points = [_anchor(source_bounds, operation.source_side, float(operation.source_offset)), *((point.x, point.y) for point in operation.waypoints), _anchor(target_bounds, operation.target_side, float(operation.target_offset))]
    # Authored anchors can be diagonal; materialize their orthogonal elbows.
    orthogonal = [points[0]]
    for point in points[1:]:
        previous = orthogonal[-1]
        if previous[0] != point[0] and previous[1] != point[1]:
            orthogonal.append((point[0], previous[1]))
        if orthogonal[-1] != point:
            orthogonal.append(point)
    points = orthogonal
    di_edge = etree.SubElement(plane, clark(DI, "BPMNEdge"), id=f"Edge_{operation.client_edge_id.hex}", bpmnElement=flow_id)
    for x, y in points: etree.SubElement(di_edge, clark(DD, "waypoint"), x=str(x), y=str(y))
    return parse_bpmn_normative_document(etree.tostring(root, encoding="UTF-8"), import_catalog=catalog), flow_id
