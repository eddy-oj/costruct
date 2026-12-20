"""Conservative, identity-preserving edits of projected BPMN elements."""

from __future__ import annotations

import hashlib
import json

from lxml import etree

from .normative_authoring_contract import BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1
from .normative_codec import (
    BpmnNormativeDocumentError,
    normative_import_catalog,
    parse_bpmn_normative_document,
    safe_bpmn_xml_root,
    serialize_bpmn_normative_document,
)
from .normative_document import BpmnNormativeDocumentV1
from .schemas import BpmnDomainError, BpmnLaneSpec, BpmnProcessDocument
from .xml_codec import COSTRUCT_NS
from .xsd_registry import BPMN_MODEL_NS, BPMN_DI_NS, clark


_TASK_TAGS = {
    "task", "userTask", "serviceTask", "manualTask", "scriptTask",
    "businessRuleTask", "sendTask", "receiveTask",
}
_GATEWAY_TAGS = {
    "exclusive": "exclusiveGateway", "parallel": "parallelGateway",
    "inclusive": "inclusiveGateway", "event_based": "eventBasedGateway",
}
_EVENT_DEFINITIONS = {
    "message": "messageEventDefinition", "timer": "timerEventDefinition",
    "signal": "signalEventDefinition", "error": "errorEventDefinition",
    "conditional": "conditionalEventDefinition",
    "escalation": "escalationEventDefinition",
    "compensation": "compensateEventDefinition",
    "terminate": "terminateEventDefinition",
}
_ELEMENT_TAGS = {
    "bpmnSubProcess": "subProcess",
    "bpmnCallActivity": "callActivity",
    "bpmnStartEvent": "startEvent",
    "bpmnIntermediateEvent": "intermediateCatchEvent",
    "bpmnEndEvent": "endEvent",
    "bpmnDataObject": "dataObjectReference",
    "bpmnAnnotation": "textAnnotation",
    "bpmnBoundaryEvent": "boundaryEvent",
    "bpmnGroup": "group",
}
_STRUCTURAL = {"bpmnContainer": "process", "bpmnPool": "pool", "bpmnLane": "lane"}
_LANE_ACTOR_NAMESPACES = {COSTRUCT_NS}


def _actor_documentation(binding) -> str:
    if binding.actor_kind in {"human", "agent"}:
        primary = binding.primary_business_role
        assert primary is not None
        prefix = "AI business role" if binding.actor_kind == "agent" else "Business role"
        return f"{prefix}: {primary.name}. Application roles: {len(binding.application_roles)}."
    actor = binding.non_human_actor
    assert actor is not None
    return f"{binding.actor_kind.title()} actor: {actor.name}."


def validate_lane_actor_patch(current: BpmnLaneSpec | None, incoming: BpmnLaneSpec) -> None:
    binding = incoming.actor_binding
    if binding is not None and binding.mapping_state == "verified" and (
        current is None or current.actor_binding != binding
    ):
        raise BpmnDomainError(
            "bpmn_lane_actor_verification_required",
            "A changed actor binding must remain draft or needs review until a validated import verifies its exact source",
        )


def write_lane_actor_binding_xml(root,lane_xml_id,binding,current_binding=None):
    matches = root.xpath("//*[local-name()='lane' and @id=$xml_id]", xml_id=lane_xml_id)
    if len(matches) != 1:
        raise BpmnDomainError("bpmn_element_binding_invalid", "The canonical BPMN lane identity is ambiguous")
    lane = matches[0]
    fallback_id = f"{lane_xml_id}_actor_binding_documentation"
    legacy_fallback = _actor_documentation(current_binding) if current_binding is not None else None
    for child in list(lane):
        if etree.QName(child).localname == "documentation" and (
            child.get("id") == fallback_id
            or (child.get("id") is None and legacy_fallback is not None and child.text == legacy_fallback)
        ):
            lane.remove(child)
    extension = next(
        (child for child in lane if etree.QName(child).localname == "extensionElements"),
        None,
    )
    if extension is not None:
        for child in list(extension):
            qualified = etree.QName(child)
            if qualified.localname == "laneActorBinding" and qualified.namespace in _LANE_ACTOR_NAMESPACES:
                extension.remove(child)
    if binding is not None:
        documentation = etree.Element(clark(BPMN_MODEL_NS, "documentation"), id=fallback_id)
        documentation.text = _actor_documentation(binding)
        insert_at = next(
            (index for index, child in enumerate(lane) if etree.QName(child).localname != "documentation"),
            len(lane),
        )
        lane.insert(insert_at, documentation)
        if extension is None:
            extension = etree.Element(clark(BPMN_MODEL_NS, "extensionElements"))
            lane.insert(insert_at + 1, extension)
        payload = json.dumps(binding.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        actor_element = etree.SubElement(
            extension,
            f"{{{COSTRUCT_NS}}}laneActorBinding",
            encoding="canonical-json",
            schemaVersion="1",
            sha256=hashlib.sha256(payload.encode()).hexdigest(),
        )
        actor_element.text = payload
    elif extension is not None and not len(extension) and not extension.attrib and not (extension.text or "").strip():
        lane.remove(extension)


def update_normative_lane_actor_bindings(
    document: BpmnProcessDocument,
    lane_specs: list[BpmnLaneSpec],
) -> BpmnNormativeDocumentV1:
    """Update typed lane extensions without diverging from graph authority."""

    authority = document.normative_document
    if authority is None:
        raise BpmnDomainError("bpmn_normative_authority_missing", "This process has no canonical BPMN authority")
    lanes_by_key = {lane.key: lane for lane in document.lanes}
    occurrence_by_key = {item.key: item for item in authority.occurrences}
    xml_id_by_lane_key = {
        binding.native_key: occurrence.xml_id
        for binding in document.normative_projection_bindings
        if binding.native_kind == "lane"
        and (occurrence := occurrence_by_key.get(binding.occurrence_key)) is not None
        and occurrence.xml_id
    }
    for incoming in lane_specs:
        current = lanes_by_key.get(incoming.key)
        if current is None or incoming.model_dump(exclude={"actor_binding"}) != current.model_dump(exclude={"actor_binding"}):
            raise BpmnDomainError(
                "normative_lane_actor_patch_mixed",
                "A normative lane actor patch may change actor_binding only",
            )
        if incoming.key not in xml_id_by_lane_key:
            raise BpmnDomainError(
                "bpmn_element_binding_invalid",
                "The lane has no unique canonical BPMN identity",
            )
        validate_lane_actor_patch(current, incoming)

    catalog = normative_import_catalog(authority)
    root = safe_bpmn_xml_root(
        serialize_bpmn_normative_document(authority, import_catalog=catalog)
    )
    for incoming in lane_specs:
        write_lane_actor_binding_xml(root,xml_id_by_lane_key[incoming.key],incoming.actor_binding,
            lanes_by_key[incoming.key].actor_binding)
    return parse_bpmn_normative_document(
        etree.tostring(root),
        import_catalog=catalog,
    )




def delete_normative_lanes(
    document: BpmnProcessDocument,
    semantic_lane_keys: list[str],
) -> BpmnNormativeDocumentV1:
    """Delete selected lanes, their contents, and incident BPMN flows."""

    authority = document.normative_document
    if authority is None:
        raise BpmnDomainError("bpmn_normative_authority_missing", "This process has no canonical BPMN authority")
    requested = set(semantic_lane_keys)
    lanes_by_key = {item.key: item for item in document.lanes}
    missing = sorted(requested - set(lanes_by_key))
    if missing:
        raise BpmnDomainError("bpmn_lane_not_found", f"The BPMN lane no longer exists: {missing[0]}")

    removed_lanes = set(requested)
    changed = True
    while changed:
        before = len(removed_lanes)
        removed_lanes.update(
            lane.key
            for lane in document.lanes
            if lane.parent_lane_key in removed_lanes
        )
        changed = len(removed_lanes) != before

    removed_nodes = {
        node.key
        for node in document.nodes
        if node.lane_key in removed_lanes
    }
    changed = True
    while changed:
        before = len(removed_nodes)
        removed_nodes.update(
            node.key
            for node in document.nodes
            if node.parent_subprocess_key in removed_nodes
            or node.attached_to_key in removed_nodes
        )
        changed = len(removed_nodes) != before
    removed_flows = {
        flow.key
        for flow in document.flows
        if flow.source_key in removed_nodes or flow.target_key in removed_nodes
    }
    removed_keys = {*removed_lanes, *removed_nodes, *removed_flows}

    occurrence_by_key = {item.key: item for item in authority.occurrences}
    removed_xml_ids = {
        occurrence.xml_id
        for binding in document.normative_projection_bindings
        if binding.native_kind in {"lane", "node", "flow"}
        and binding.native_key in removed_keys
        and (occurrence := occurrence_by_key.get(binding.occurrence_key)) is not None
        and occurrence.xml_id
    }
    if len(removed_xml_ids) < len(removed_keys):
        raise BpmnDomainError(
            "bpmn_element_binding_invalid",
            "The lane or one of its contents has no unique canonical BPMN identity",
        )

    catalog = normative_import_catalog(authority)
    root = safe_bpmn_xml_root(
        serialize_bpmn_normative_document(authority, import_catalog=catalog)
    )

    # Close the visual gap left by deleted sibling lanes. Move every remaining
    # lane band after the deletion together with the BPMN elements inside it.
    lane_xml_id_by_key = {
        binding.native_key: occurrence.xml_id
        for binding in document.normative_projection_bindings
        if binding.native_kind == "lane"
        and (occurrence := occurrence_by_key.get(binding.occurrence_key)) is not None
        and occurrence.xml_id
    }
    lane_key_by_xml_id = {
        xml_id: key for key, xml_id in lane_xml_id_by_key.items()
    }
    shape_by_xml_id: dict[str, etree._Element] = {}
    bounds_by_xml_id: dict[str, etree._Element] = {}
    for shape in root.xpath("//*[local-name()='BPMNShape']"):
        semantic_xml_id = (shape.get("bpmnElement") or "").split(":")[-1]
        bounds = next(
            (child for child in shape if etree.QName(child).localname == "Bounds"),
            None,
        )
        if semantic_xml_id and bounds is not None:
            shape_by_xml_id[semantic_xml_id] = shape
            bounds_by_xml_id[semantic_xml_id] = bounds

    child_lanes_by_parent: dict[str, set[str]] = {}
    for lane in document.lanes:
        if lane.parent_lane_key:
            child_lanes_by_parent.setdefault(lane.parent_lane_key, set()).add(lane.key)

    def lane_subtree(lane_key: str) -> set[str]:
        result = {lane_key}
        pending = [lane_key]
        while pending:
            parent_key = pending.pop()
            for child_key in child_lanes_by_parent.get(parent_key, set()):
                if child_key not in result:
                    result.add(child_key)
                    pending.append(child_key)
        return result

    def contents_of_lane(lane_key: str) -> set[str]:
        lane_keys = lane_subtree(lane_key)
        node_keys = {
            node.key for node in document.nodes if node.lane_key in lane_keys
        }
        changed_nodes = True
        while changed_nodes:
            before = len(node_keys)
            node_keys.update(
                node.key
                for node in document.nodes
                if node.parent_subprocess_key in node_keys
                or node.attached_to_key in node_keys
            )
            changed_nodes = len(node_keys) != before
        return lane_keys | node_keys

    shape_shift_by_key: dict[str, tuple[float, float]] = {}
    # Lane bands partition their parent shape without gaps. Introducing a
    # gutter here makes the post-delete DI fail the same partition validation
    # that protects ordinary canvas edits, and can turn previously orthogonal
    # connector routes diagonal when later lanes are shifted. Pack the kept
    # lane bands contiguously instead.
    lane_gutter = 0.0
    for lane_set in root.xpath(
        "//*[local-name()='laneSet' or local-name()='childLaneSet']"
    ):
        direct_lane_elements = [
            child for child in lane_set if etree.QName(child).localname == "lane"
        ]
        rows: list[tuple[str, str, etree._Element, float, float, float, float]] = []
        for lane_element in direct_lane_elements:
            xml_id = lane_element.get("id")
            lane_key = lane_key_by_xml_id.get(xml_id or "")
            bounds = bounds_by_xml_id.get(xml_id or "")
            if lane_key is None or bounds is None:
                continue
            try:
                x = float(bounds.get("x", ""))
                y = float(bounds.get("y", ""))
                width = float(bounds.get("width", ""))
                height = float(bounds.get("height", ""))
            except ValueError as error:
                raise BpmnDomainError(
                    "bpmn_lane_geometry_invalid",
                    "A lane has invalid canonical diagram bounds",
                ) from error
            rows.append((lane_key, xml_id or "", bounds, x, y, width, height))
        if not rows or not any(key in removed_lanes for key, *_ in rows):
            continue
        kept = [row for row in rows if row[0] not in removed_lanes]
        if not kept:
            continue
        x_centres = [row[3] + row[5] / 2 for row in rows]
        y_centres = [row[4] + row[6] / 2 for row in rows]
        vertical = max(y_centres) - min(y_centres) >= max(x_centres) - min(x_centres)
        axis_start = 4 if vertical else 3
        axis_size = 6 if vertical else 5
        ordered = sorted(rows, key=lambda row: (row[axis_start], row[0]))
        cursor = min(row[axis_start] for row in ordered)
        for row in ordered:
            lane_key = row[0]
            if lane_key in removed_lanes:
                continue
            delta = cursor - row[axis_start]
            dx, dy = (0.0, delta) if vertical else (delta, 0.0)
            for content_key in contents_of_lane(lane_key):
                current_dx, current_dy = shape_shift_by_key.get(content_key, (0.0, 0.0))
                shape_shift_by_key[content_key] = (current_dx + dx, current_dy + dy)
            cursor += row[axis_size] + lane_gutter

    semantic_xml_id_by_key = {
        binding.native_key: occurrence.xml_id
        for binding in document.normative_projection_bindings
        if binding.native_kind in {"lane", "node"}
        and (occurrence := occurrence_by_key.get(binding.occurrence_key)) is not None
        and occurrence.xml_id
    }
    for semantic_key, (dx, dy) in shape_shift_by_key.items():
        bounds = bounds_by_xml_id.get(semantic_xml_id_by_key.get(semantic_key, ""))
        if bounds is None:
            continue
        if dx:
            bounds.set("x", f"{float(bounds.get('x', '0')) + dx:g}")
        if dy:
            bounds.set("y", f"{float(bounds.get('y', '0')) + dy:g}")

    flow_by_key = {flow.key: flow for flow in document.flows}
    flow_xml_id_by_key = {
        binding.native_key: occurrence.xml_id
        for binding in document.normative_projection_bindings
        if binding.native_kind == "flow"
        and (occurrence := occurrence_by_key.get(binding.occurrence_key)) is not None
        and occurrence.xml_id
    }
    edge_by_xml_id = {
        (edge.get("bpmnElement") or "").split(":")[-1]: edge
        for edge in root.xpath("//*[local-name()='BPMNEdge']")
    }
    for flow_key, flow in flow_by_key.items():
        if flow_key in removed_flows:
            continue
        source_shift = shape_shift_by_key.get(flow.source_key, (0.0, 0.0))
        target_shift = shape_shift_by_key.get(flow.target_key, (0.0, 0.0))
        if source_shift == (0.0, 0.0) and target_shift == (0.0, 0.0):
            continue
        edge = edge_by_xml_id.get(flow_xml_id_by_key.get(flow_key, ""))
        if edge is None:
            continue
        waypoints = [
            child for child in edge if etree.QName(child).localname == "waypoint"
        ]
        denominator = max(len(waypoints) - 1, 1)
        for index, waypoint in enumerate(waypoints):
            ratio = index / denominator
            dx = source_shift[0] + (target_shift[0] - source_shift[0]) * ratio
            dy = source_shift[1] + (target_shift[1] - source_shift[1]) * ratio
            waypoint.set("x", f"{float(waypoint.get('x', '0')) + dx:g}")
            waypoint.set("y", f"{float(waypoint.get('y', '0')) + dy:g}")

    for xml_id in removed_xml_ids:
        matches = root.xpath("//*[@id=$xml_id]", xml_id=xml_id)
        if len(matches) != 1:
            raise BpmnDomainError(
                "bpmn_element_binding_invalid",
                "A lane element could not be identified in canonical BPMN",
            )
        element = matches[0]
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)

    # Remaining tasks may still contain incoming/outgoing references to a
    # deleted flow. Lane memberships are represented by flowNodeRef children.
    for element in list(root.iter()):
        if etree.QName(element).localname not in {"incoming", "outgoing", "flowNodeRef"}:
            continue
        if (element.text or "").strip() not in removed_xml_ids:
            continue
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)

    # Diagram shapes and edges refer to semantic IDs through bpmnElement.
    for element in list(root.iter()):
        if etree.QName(element).localname not in {"BPMNShape", "BPMNEdge"}:
            continue
        reference = (element.get("bpmnElement") or "").split(":")[-1]
        if reference not in removed_xml_ids:
            continue
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)

    # BPMN laneSet requires at least one lane. Remove the wrapper when its last
    # lane is deleted so a process is allowed to continue without swimlanes.
    for lane_set in list(root.xpath(
        "//*[local-name()='laneSet' or local-name()='childLaneSet']"
    )):
        if any(etree.QName(child).localname == "lane" for child in lane_set):
            continue
        parent = lane_set.getparent()
        if parent is not None:
            parent.remove(lane_set)

    try:
        candidate = parse_bpmn_normative_document(
            etree.tostring(root, encoding="utf-8"),
            import_catalog=catalog,
        )
    except BpmnNormativeDocumentError as error:
        raise BpmnDomainError(
            "bpmn_lane_delete_invalid",
            f"This lane is still referenced by other BPMN content: {error}",
        ) from error
    if any(item.xml_id in removed_xml_ids for item in candidate.occurrences):
        raise BpmnDomainError(
            "bpmn_lane_delete_invalid",
            "The lane could not be removed completely",
        )
    return candidate



def edit_normative_element(
    document: BpmnProcessDocument,
    operation: BpmnPublicEditElementV1,
    *,
    canonical_xml: str | None = None,
    _root: etree._Element | None = None,
) -> BpmnNormativeDocumentV1 | None:
    authority = document.normative_document
    if authority is None:
        raise BpmnDomainError("bpmn_normative_authority_missing", "This process has no canonical BPMN authority")
    key = operation.semantic_node_key
    current_node = None
    if key == document.process.key:
        current_kind = "bpmnContainer"
    elif any(item.key == key for item in document.pools):
        current_kind = "bpmnPool"
    elif any(item.key == key for item in document.lanes):
        current_kind = "bpmnLane"
    else:
        current_node = next((item for item in document.nodes if item.key == key), None)
        if current_node is None:
            raise BpmnDomainError("bpmn_element_not_found", "The BPMN element no longer exists")
        current_kind = current_node.node_type
    if current_kind in _STRUCTURAL and current_kind != operation.node_type:
        raise BpmnDomainError("bpmn_structural_conversion_denied", "Processes, pools and lanes cannot change type")
    if current_kind not in _STRUCTURAL and operation.node_type in _STRUCTURAL:
        raise BpmnDomainError("bpmn_structural_conversion_denied", "A process element cannot become a container")
    if (current_kind == "bpmnBoundaryEvent") != (operation.node_type == "bpmnBoundaryEvent"):
        raise BpmnDomainError("bpmn_boundary_conversion_denied", "Detach an attached boundary event before changing its element type")
    if (current_kind == "bpmnGroup") != (operation.node_type == "bpmnGroup"):
        raise BpmnDomainError("bpmn_group_conversion_denied", "A group cannot change into another element type")
    name = operation.name.strip()
    if not name and operation.node_type != "bpmnAnnotation":
        raise BpmnDomainError("bpmn_element_name_required", "Enter a name for this BPMN element")
    if len(name) > 200:
        raise BpmnDomainError("bpmn_element_name_too_long", "BPMN names can contain at most 200 characters")
    if operation.node_type == "bpmnTask":
        target_tag = operation.subtype or "task"
        if target_tag not in _TASK_TAGS:
            raise BpmnDomainError("bpmn_task_type_invalid", "Choose a supported BPMN task type")
    elif operation.node_type == "bpmnGateway":
        target_tag = _GATEWAY_TAGS.get(operation.subtype or "exclusive")
        if target_tag is None:
            raise BpmnDomainError("bpmn_gateway_type_invalid", "Choose a supported BPMN gateway type")
    else:
        target_tag = _ELEMENT_TAGS.get(operation.node_type)
        if operation.node_type in _STRUCTURAL:
            target_tag = None
        elif target_tag is None:
            raise BpmnDomainError("bpmn_element_type_invalid", "Choose a supported BPMN element type")
    if operation.node_type in {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnEndEvent", "bpmnBoundaryEvent"}:
        if operation.subtype and operation.subtype not in _EVENT_DEFINITIONS:
            raise BpmnDomainError("bpmn_event_type_invalid", "Choose a supported BPMN event definition")
    elif operation.node_type not in {"bpmnTask", "bpmnGateway"} and operation.subtype:
        raise BpmnDomainError("bpmn_element_subtype_invalid", "This element type has no subtype")

    binding_kind = _STRUCTURAL.get(current_kind, "node")
    bindings = [item for item in document.normative_projection_bindings
                if item.native_kind == binding_kind and item.native_key == key]
    if len(bindings) != 1:
        raise BpmnDomainError("bpmn_element_binding_invalid", "This BPMN element has no unique canonical binding")
    occurrence = next((item for item in authority.occurrences if item.key == bindings[0].occurrence_key), None)
    if occurrence is None or not occurrence.xml_id:
        raise BpmnDomainError("bpmn_element_binding_invalid", "This BPMN element has no canonical XML identity")
    # A label on an existing element is an XSD string, not a graph edit.
    # Retain all validated particles, IDs and references instead of reparsing
    # the entire process. The serializer independently checks this exact delta.
    scalar_fields = {"kind", "semantic_node_key", "node_type", "name", "subtype"}
    scalar_subtype = (
        current_node.task_type or "task" if current_node and current_kind == "bpmnTask"
        else ""
    )
    name_attributes = [a for a in occurrence.attributes if a.name.namespace == "" and a.name.local_name == "name"]
    if (_root is None and operation.node_type == current_kind and current_kind in {"bpmnTask", "bpmnContainer", "bpmnPool", "bpmnLane"}
        and operation.model_fields_set <= scalar_fields
        and (operation.subtype or ("task" if current_kind == "bpmnTask" else "")) == scalar_subtype
        and len(name_attributes) == 1 and name_attributes[0].value.kind == "string"
        and name_attributes[0].schema_fixed is None):
        from .normative_document import BpmnNormativeValueV1
        original = name_attributes[0]
        renamed = original.model_copy(update={"value": BpmnNormativeValueV1(lexical=name, kind="string")})
        updated = occurrence.model_copy(update={"attributes": [renamed if a is original else a for a in occurrence.attributes]})
        return authority.model_copy(update={"occurrences": [updated if item is occurrence else item for item in authority.occurrences]})
    catalog = normative_import_catalog(authority) if _root is None else None
    root = _root if _root is not None else safe_bpmn_xml_root(
        canonical_xml
        if canonical_xml is not None
        else serialize_bpmn_normative_document(authority, import_catalog=catalog)
    )
    matches = root.xpath("//*[@id=$xml_id]", xml_id=occurrence.xml_id)
    if len(matches) != 1:
        raise BpmnDomainError("bpmn_element_binding_invalid", "The canonical XML element could not be identified")
    element = matches[0]
    if operation.node_type == "bpmnAnnotation":
        element.attrib.pop("name", None)
        text_children = element.findall(clark(BPMN_MODEL_NS, "text"))
        if len(text_children) > 1:
            raise BpmnDomainError("bpmn_annotation_content_invalid", "This annotation has ambiguous text content")
        if text_children:
            text_children[0].text = name
        else:
            etree.SubElement(element, clark(BPMN_MODEL_NS, "text")).text = name
    elif operation.node_type == "bpmnGroup":
        # Editing a group's label edits its stage name (categoryValue value).
        from .group_categories import set_group_stage_name
        set_group_stage_name(element, name)
    else:
        element.set("name", name)
        if current_kind == "bpmnAnnotation":
            if element.get("textFormat"):
                raise BpmnDomainError("bpmn_annotation_format_incompatible", "Remove this annotation's custom text format before changing its type")
            for text_child in element.findall(clark(BPMN_MODEL_NS, "text")):
                element.remove(text_child)
    if "primary_participant_name" in operation.model_fields_set:
        if operation.node_type != "bpmnContainer":
            raise BpmnDomainError(
                "bpmn_primary_participant_name_invalid",
                "A primary participant name can only be edited on the BPMN process container",
            )
        participant_id = document.process.primary_participant_id
        participant_name = (operation.primary_participant_name or "").strip()
        if not participant_name:
            raise BpmnDomainError("bpmn_primary_participant_name_required", "Enter who this pool represents before validating")
        if not participant_id:
            raise BpmnDomainError(
                "bpmn_primary_participant_missing",
                "This BPMN process has no primary participant to rename",
            )
        participant_matches = root.xpath("//*[@id=$xml_id]", xml_id=participant_id)
        if len(participant_matches) != 1 or etree.QName(participant_matches[0]).localname != "participant":
            raise BpmnDomainError(
                "bpmn_primary_participant_binding_invalid",
                "The primary participant could not be identified in canonical BPMN",
            )
        participant_matches[0].set("name", participant_name)
    if "actor_binding" in operation.model_fields_set:
        if current_kind!="bpmnLane" or operation.node_type!="bpmnLane":
            raise BpmnDomainError("bpmn_lane_actor_binding_invalid","Actor assignments belong to BPMN lanes")
        lane=next(item for item in document.lanes if item.key==key)
        validate_lane_actor_patch(lane,lane.model_copy(update={"actor_binding":operation.actor_binding}))
        write_lane_actor_binding_xml(root,occurrence.xml_id,operation.actor_binding,lane.actor_binding)
    if target_tag is not None:
        element.tag = clark(BPMN_MODEL_NS, target_tag)
    if current_kind!='bpmnSubProcess' and operation.node_type=='bpmnSubProcess':
        # Semantic conversion applies to every DI view of this element. This
        # profile renders subprocesses expanded, just like newly created ones.
        for shape in root.iter(clark(BPMN_DI_NS,'BPMNShape')):
            reference=(shape.get('bpmnElement') or '').strip()
            if ':' in reference:
                prefix,local=reference.split(':',1)
                if shape.nsmap.get(prefix)!=root.get('targetNamespace'):continue
                reference=local
            if reference==occurrence.xml_id:shape.set('isExpanded','true')
    if operation.node_type in {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnEndEvent", "bpmnBoundaryEvent"}:
        current_definition = [child for child in element if etree.QName(child).localname.endswith("EventDefinition")]
        desired = _EVENT_DEFINITIONS.get(operation.subtype)
        if len(current_definition) > 1:
            raise BpmnDomainError("bpmn_event_definition_conversion_blocked", "This event has multiple definitions; edit its canonical BPMN first")
        if current_definition and etree.QName(current_definition[0]).localname != desired:
            definition = current_definition[0]
            if any(attribute != "id" for attribute in definition.attrib) or len(definition) or (definition.text or "").strip():
                raise BpmnDomainError(
                    "bpmn_event_definition_conversion_blocked",
                    "This event definition contains referenced or structured content; edit the definition in canonical BPMN first",
                )
        if desired and len(current_definition) == 1:
            current_definition[0].tag = clark(BPMN_MODEL_NS, desired)
        elif desired:
            used_ids = {item.get("id") for item in root.xpath("//*[@id]")}
            base_id = f"{occurrence.xml_id}_{desired}"
            definition_id = base_id
            suffix = 2
            while definition_id in used_ids:
                definition_id = f"{base_id}_{suffix}"
                suffix += 1
            etree.SubElement(element, clark(BPMN_MODEL_NS, desired), id=definition_id)
        elif current_definition:
            element.remove(current_definition[0])
    if "agent_binding" in operation.model_fields_set:
        if operation.agent_binding is not None and operation.node_type not in {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}:
            raise BpmnDomainError(
                "bpmn_agent_activity_binding_invalid",
                "AI classification can only be attached to a BPMN task or subprocess",
            )
        binding = operation.agent_binding
        if (
            binding is not None
            and getattr(binding, "mapping_state", None) == "verified"
            and (current_node is None or current_node.agent_binding != binding)
        ):
            raise BpmnDomainError(
                "bpmn_agent_activity_verification_required",
                "Changed AI participation must remain draft or needs review until validated linked data or import verifies it",
            )
        fallback_id = f"{occurrence.xml_id}_agent_activity_binding_documentation"
        for child in list(element):
            if etree.QName(child).localname == "documentation" and child.get("id") == fallback_id:
                element.remove(child)
        extension = next(
            (child for child in element if etree.QName(child).localname == "extensionElements"),
            None,
        )
        if extension is not None:
            for child in list(extension):
                qualified = etree.QName(child)
                if qualified.localname == "agentActivityBinding" and qualified.namespace in _LANE_ACTOR_NAMESPACES:
                    extension.remove(child)
        if binding is not None:
            documentation = etree.Element(
                clark(BPMN_MODEL_NS, "documentation"), id=fallback_id
            )
            if binding.schema_version == 3:
                documentation.text = f"AI classification: {binding.agent_classification}."
            else:
                capability = binding.agent_definition if binding.schema_version == 1 else binding.agent_capability
                badge = "AI assists" if binding.schema_version == 2 and binding.participation_mode == "inline_assistant" else "AI executes"
                documentation.text = (
                    f"{badge}: {capability.name}. Accountable role: "
                    f"{binding.accountable_business_role.name}. Classification: "
                    f"{binding.agent_classification}. Human review: "
                    f"{binding.human_review_activity_id}. Manual takeover: "
                    f"{binding.manual_takeover_activity_id}. Failure path: "
                    f"{binding.failure_boundary_event_id}. Mapping: {binding.mapping_state}."
                )
            insert_at = next(
                (index for index, child in enumerate(element) if etree.QName(child).localname != "documentation"),
                len(element),
            )
            element.insert(insert_at, documentation)
            if extension is None:
                extension = etree.Element(clark(BPMN_MODEL_NS, "extensionElements"))
                element.insert(insert_at + 1, extension)
            occurrence_by_key = {item.key: item for item in authority.occurrences}
            xml_id_by_node_key = {
                projection.native_key: target.xml_id
                for projection in document.normative_projection_bindings
                if projection.native_kind == "node"
                and (target := occurrence_by_key.get(projection.occurrence_key)) is not None
                and target.xml_id
            }
            binding_for_xml = binding if binding.schema_version == 3 else binding.model_copy(update={
                "human_review_activity_id": xml_id_by_node_key.get(binding.human_review_activity_id, binding.human_review_activity_id),
                "manual_takeover_activity_id": xml_id_by_node_key.get(binding.manual_takeover_activity_id, binding.manual_takeover_activity_id),
                "failure_boundary_event_id": xml_id_by_node_key.get(binding.failure_boundary_event_id, binding.failure_boundary_event_id),
            })
            payload = json.dumps(
                binding_for_xml.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            typed = etree.SubElement(
                extension,
                f"{{{COSTRUCT_NS}}}agentActivityBinding",
                encoding="canonical-json",
                schemaVersion=str(binding.schema_version),
                sha256=hashlib.sha256(payload.encode()).hexdigest(),
            )
            typed.text = payload
        elif extension is not None and not len(extension) and not extension.attrib and not (extension.text or "").strip():
            element.remove(extension)
    if "catalogue_binding" in operation.model_fields_set:
        if operation.node_type != "bpmnContainer":
            raise BpmnDomainError(
                "bpmn_process_catalogue_binding_invalid",
                "A catalogue binding can only be attached to the BPMN process",
            )
        extension = next(
            (child for child in element if etree.QName(child).localname == "extensionElements"),
            None,
        )
        if extension is not None:
            for child in list(extension):
                qualified = etree.QName(child)
                if qualified.localname in {"processCatalogueBinding", "catalogueProcessBinding"} and qualified.namespace in _LANE_ACTOR_NAMESPACES:
                    extension.remove(child)
        binding = operation.catalogue_binding
        if binding is not None:
            if extension is None:
                extension = etree.Element(clark(BPMN_MODEL_NS, "extensionElements"))
                element.insert(0, extension)
            payload = json.dumps(
                binding.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
            typed = etree.SubElement(
                extension,
                f"{{{COSTRUCT_NS}}}processCatalogueBinding",
                encoding="canonical-json",
                schemaVersion="1",
                sha256=hashlib.sha256(payload.encode()).hexdigest(),
            )
            typed.text = payload
        elif extension is not None and not len(extension) and not extension.attrib and not (extension.text or "").strip():
            element.remove(extension)
    if "view_binding" in operation.model_fields_set:
        if operation.node_type != "bpmnContainer":
            raise BpmnDomainError(
                "bpmn_process_view_binding_invalid",
                "A process view binding can only be attached to the BPMN process",
            )
        view_element = element
        if etree.QName(view_element).localname != "process":
            process_element_id = document.process.process_element_id
            process_matches = (
                root.xpath("//*[@id=$xml_id]", xml_id=process_element_id)
                if process_element_id else []
            )
            if (
                len(process_matches) != 1
                or etree.QName(process_matches[0]).localname != "process"
            ):
                raise BpmnDomainError(
                    "bpmn_process_view_binding_invalid",
                    "The canonical BPMN process could not be identified",
                )
            view_element = process_matches[0]
        extension = next(
            (child for child in view_element if etree.QName(child).localname == "extensionElements"),
            None,
        )
        if extension is not None:
            for child in list(extension):
                qualified = etree.QName(child)
                if qualified.localname == "processViewBinding" and qualified.namespace in _LANE_ACTOR_NAMESPACES:
                    extension.remove(child)
        binding = operation.view_binding
        if binding is not None:
            if extension is None:
                extension = etree.Element(clark(BPMN_MODEL_NS, "extensionElements"))
                insert_at = next(
                    (
                        index
                        for index, child in enumerate(view_element)
                        if etree.QName(child).localname != "documentation"
                    ),
                    len(view_element),
                )
                view_element.insert(insert_at, extension)
            payload = json.dumps(
                binding.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
            typed = etree.SubElement(
                extension,
                f"{{{COSTRUCT_NS}}}processViewBinding",
                encoding="canonical-json",
                schemaVersion="1",
                sha256=hashlib.sha256(payload.encode()).hexdigest(),
            )
            typed.text = payload
        elif extension is not None and not len(extension) and not extension.attrib and not (extension.text or "").strip():
            view_element.remove(extension)
    if _root is not None:
        return None
    try:
        candidate = parse_bpmn_normative_document(
            etree.tostring(root, encoding="utf-8"), import_catalog=catalog,
        )
    except BpmnNormativeDocumentError as error:
        raise BpmnDomainError(
            "bpmn_element_conversion_invalid",
            f"This conversion conflicts with existing BPMN attributes, child content or references: {error}",
        ) from error
    if sum(item.xml_id == occurrence.xml_id for item in candidate.occurrences) != 1:
        raise BpmnDomainError(
            "bpmn_element_conversion_invalid",
            "This conversion would change the element's canonical identity and is blocked",
        )
    return candidate


def edit_normative_flow_label(document: BpmnProcessDocument, operation: BpmnPublicEditFlowLabelV1, *, canonical_xml: str) -> BpmnNormativeDocumentV1:
    authority = document.normative_document
    flow = next((item for item in document.flows if item.key == operation.semantic_edge_key), None)
    bindings = [item for item in document.normative_projection_bindings if item.native_kind == "flow" and item.native_key == operation.semantic_edge_key]
    if authority is None or flow is None or len(bindings) != 1:
        raise BpmnDomainError("bpmn_flow_not_found", "This BPMN connector no longer exists")
    occurrence = next((item for item in authority.occurrences if item.key == bindings[0].occurrence_key), None)
    if occurrence is None or not occurrence.xml_id:
        raise BpmnDomainError("bpmn_flow_binding_invalid", "This connector has no unique canonical identity")
    root = safe_bpmn_xml_root(canonical_xml)
    matches = root.xpath("//*[@id=$xml_id]", xml_id=occurrence.xml_id)
    if len(matches) != 1:
        raise BpmnDomainError("bpmn_flow_binding_invalid", "This connector has no unique canonical identity")
    matches[0].set("name", operation.name)
    try:
        return parse_bpmn_normative_document(etree.tostring(root, encoding="utf-8"), import_catalog=normative_import_catalog(authority))
    except BpmnNormativeDocumentError as error:
        details = "; ".join(str(getattr(item, "message", item)) for item in error.findings[:3]) or str(error)
        raise BpmnDomainError(
            "bpmn_flow_label_invalid",
            f"This connector label could not be saved because the process would no longer be valid BPMN: {details}",
        ) from error
