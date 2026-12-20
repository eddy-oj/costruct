"""Detach an event without discarding its definition or connector identity."""
from .schemas import BpmnDomainError
from .draft_journal import NODE_FIELDS


def detach_boundary_event(item, operation, *, state, node, geometry, touch):
    current = geometry(item)
    attachment = (current.get("payload") or {}).get("bpmn_attached_to_key")
    if current["node_type"] != "bpmnBoundaryEvent" or not attachment:
        raise BpmnDomainError("bpmn_boundary_event_not_attached", "Choose an attached boundary event to detach")
    if item.source_model_object_id:
        raise BpmnDomainError("bpmn_element_pinned", "Edit the source item before detaching this linked event")
    host = node(attachment)
    replacement = touch("nodes", item, NODE_FIELDS)
    replacement.update(node_type="bpmnIntermediateEvent", x=operation.x, y=operation.y,
        width=operation.width, height=operation.height,
        parent_node_id=str(geometry(host).get("parent_node_id") or state.process.id))
    replacement["payload"].update(bpmn_kind="intermediateCatchEvent", bpmn_event_behavior="catch")
    replacement["payload"].pop("bpmn_attached_to_key", None)
    replacement["payload"].pop("bpmn_cancel_activity", None)
    from .draft_lane_membership import move_lane_membership
    move_lane_membership(item, operation.target_lane_key, state=state, node=node, geometry=geometry, touch=touch)


def materialize_detached_events(draft, document, element):
    """Retag exact bound elements, keeping their subtree and XML identity.

    The edited document below is a temporary view for scalar-edit rules. Its
    graph is not trusted as a candidate: build() still parses/validates the
    complete final XML and canonical authoring checks its native projection.
    """
    from .normative_authoring_contract import BpmnPublicDetachBoundaryEventV1
    keys = {operation.semantic_node_key for operation in draft.operations
        if isinstance(operation, BpmnPublicDetachBoundaryEventV1)}
    if not keys:
        return document
    nodes = []
    for spec in document.nodes:
        if spec.key not in keys:
            nodes.append(spec)
            continue
        if spec.node_type != "bpmnBoundaryEvent" or not spec.attached_to_key:
            raise BpmnDomainError("bpmn_boundary_event_not_attached", "This saved event no longer has its attachment")
        xml = element("node", spec.key)
        xml.tag = "{http://www.omg.org/spec/BPMN/20100524/MODEL}intermediateCatchEvent"
        xml.attrib.pop("attachedToRef", None)
        xml.attrib.pop("cancelActivity", None)
        nodes.append(spec.model_copy(update={"node_type":"bpmnIntermediateEvent", "attached_to_key":None,
            "event_behavior":"catch"}))
    return document.model_copy(update={"nodes":nodes})
