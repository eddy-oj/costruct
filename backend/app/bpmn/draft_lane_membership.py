"""Lane changes preserve semantic ownership and exact final draft membership."""
from lxml import etree
from .draft_journal import NODE_FIELDS
from .schemas import BpmnDomainError


def move_lane_membership(item, target_key, *, state, node, geometry, touch, nodes_by_id=None):
    # Frames/lanes have no flow-node membership of their own.
    if item.node_type in {"bpmnContainer", "bpmnPool", "bpmnLane"}:
        return
    current = geometry(item)
    lane = node(target_key) if target_key is not None else None
    if lane is not None and lane.node_type != "bpmnLane":
        raise BpmnDomainError("bpmn_target_lane_not_found", "Choose a lane for this element")
    target_id = str(lane.id) if lane is not None else None
    payload = current.get("payload") or {}
    by_id = nodes_by_id if nodes_by_id is not None else {str(row.id): row for row in state.nodes_by_key.values()}
    current_lane_id = payload.get("bpmn_lane_id")
    cursor, seen = item, set()
    while current_lane_id is None and cursor is not None and cursor.id not in seen:
        seen.add(cursor.id)
        if cursor.node_type == "bpmnLane":
            current_lane_id = str(cursor.id)
            break
        cursor = by_id.get(str(geometry(cursor).get("parent_node_id")))
    if current_lane_id == target_id:
        return
    def owner(row):
        payload = geometry(row).get("payload") or {}
        field = "bpmn_owner_subprocess_key" if row.node_type == "bpmnLane" else "bpmn_parent_subprocess_key"
        if payload.get(field):
            return payload[field]
        parent = by_id.get(str(geometry(row).get("parent_node_id")))
        seen = set()
        while parent is not None and parent.id not in seen:
            seen.add(parent.id)
            if parent.node_type == "bpmnSubProcess":
                return (parent.payload or {}).get("bpmn_semantic_key")
            parent = by_id.get(str(geometry(parent).get("parent_node_id")))
        return None
    semantic_owner = owner(item)
    if lane is not None and owner(lane) != semantic_owner:
        raise BpmnDomainError("bpmn_draft_operation_unsupported", "Keep this element in its process or subprocess when changing lanes")
    # A target is not modified, but its protection still applies to incoming edits.
    cursor, seen = lane, set()
    while cursor is not None and cursor.id not in seen:
        seen.add(cursor.id)
        if cursor.locked or cursor.hidden:
            raise BpmnDomainError("bpmn_element_locked", "Show and unlock the destination lane before moving into it")
        cursor = by_id.get(str(geometry(cursor).get("parent_node_id")))
    replacement = touch("nodes", item, NODE_FIELDS)
    if target_id is None:
        replacement["payload"].pop("bpmn_lane_id", None)
    else:
        replacement["payload"]["bpmn_lane_id"] = target_id
    if current["node_type"] != "bpmnBoundaryEvent":
        parent = lane or (state.nodes_by_key.get(semantic_owner) if semantic_owner else state.process)
        if parent is None:
            raise BpmnDomainError("bpmn_element_binding_invalid", "This element has lost its containing process")
        replacement["parent_node_id"] = str(parent.id)


def materialize_lane_membership(draft, state, element, occurrences, xml_by_occurrence, bindings):
    ns = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    lanes = {identity: key for key, identity in draft.final_rows['node_keys'].items() if draft.final_rows['nodes'][identity]['node_type'] == 'bpmnLane'}
    lane_xml = {key: element("lane", key) for key in lanes.values()}
    references = {}
    for occurrence in occurrences.values():
        if (occurrence.name.namespace == ns and occurrence.name.local_name == "flowNodeRef"
            and occurrence.text is not None):
            for key in occurrence.text.resolved_occurrence_keys:
                references.setdefault(key, []).append(xml_by_occurrence[occurrence.key])
    for spec in state.document.nodes:
        row_id = draft.final_rows["node_keys"].get(spec.key)
        if row_id not in draft.touched["nodes"]:
            continue
        row = draft.final_rows["nodes"][row_id]
        old = state.nodes_by_key[spec.key]
        old_lane_id = (old.payload or {}).get("bpmn_lane_id")
        new_lane_id = (row.get("payload") or {}).get("bpmn_lane_id")
        if old_lane_id == new_lane_id:
            continue
        node_element = element("node", spec.key)
        node_id = node_element.get("id")
        node_bindings = bindings.get(("node", spec.key), [])
        if len(node_bindings) != 1:
            raise BpmnDomainError("bpmn_element_binding_invalid", "This element has lost its canonical identity")
        occurrence_key = node_bindings[0].occurrence_key
        # Resolve references by their verified identity, including QName-valued
        # references. A similarly named external reference must never be removed.
        for reference in references.get(occurrence_key, ()):
            parent = reference.getparent()
            if parent is not None:
                parent.remove(reference)
        if new_lane_id is not None:
            key = lanes.get(str(new_lane_id))
            if key is None:
                raise BpmnDomainError("bpmn_element_binding_invalid", "The destination lane is no longer available")
            target = lane_xml[key]
            reference = etree.Element(f"{{{ns}}}flowNodeRef")
            reference.text = node_id
            # BPMN's lane content puts flowNodeRef before childLaneSet.
            child = target.find(f"{{{ns}}}childLaneSet")
            target.insert(target.index(child) if child is not None else len(target), reference)
