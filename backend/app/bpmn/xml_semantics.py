from __future__ import annotations

"""Body-derived semantic scope checks not enforced by the BPMN XSD."""

from xml.etree import ElementTree
from collections.abc import Callable

from .schemas import BpmnValidationFinding


MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
FLOW_CONTAINER_NAMES = {"process", "subProcess", "adHocSubProcess", "transaction"}
MESSAGE_FLOW_ACTIVITY_NAMES = {
    "task", "userTask", "serviceTask", "manualTask", "scriptTask",
    "businessRuleTask", "sendTask", "receiveTask", "subProcess",
    "adHocSubProcess", "transaction", "callActivity",
}
MESSAGE_FLOW_EVENT_NAMES = {
    "startEvent", "endEvent", "intermediateCatchEvent",
    "intermediateThrowEvent", "boundaryEvent", "implicitThrowEvent",
}


def _local_name(value: str) -> str:
    return value.rsplit("}", 1)[-1]


def _local_ref(value: str | None) -> str | None:
    return value.rsplit(":", 1)[-1] if value else None


def _finding(code: str, message: str, *refs: str) -> BpmnValidationFinding:
    return BpmnValidationFinding(
        code=code,
        severity="error",
        message=message,
        element_refs=list(refs),
        suggested_fix="Keep Sequence Flows inside one FlowElementsContainer and use Message Flows only between distinct Participants.",
    )


def validate_bpmn_flow_ownership(
    root: ElementTree.Element,
    *,
    resolve_reference: Callable[
        [ElementTree.Element, str | None], str | None
    ] | None = None,
) -> tuple[BpmnValidationFinding, ...]:
    """Validate Process/Participant ownership for Sequence and Message Flows."""

    resolve = resolve_reference or (lambda _element, value: _local_ref(value))

    elements = [item for item in root.iter() if isinstance(item.tag, str)]
    by_id = {
        identifier: item
        for item in elements
        if (identifier := item.attrib.get("id"))
    }
    parent = {child: owner for owner in elements for child in owner if isinstance(child.tag, str)}

    def container(element: ElementTree.Element | None) -> ElementTree.Element | None:
        # A SubProcess is itself a FlowNode in its parent's container.  Only
        # its children are owned by the SubProcess container, so endpoint
        # lookup must begin at the element's parent rather than at the element.
        current = parent.get(element) if element is not None else None
        while current is not None:
            if _local_name(current.tag) in FLOW_CONTAINER_NAMES:
                return current
            current = parent.get(current)
        return None

    process_participants: dict[str, str] = {}
    participant_ids: set[str] = set()
    for participant in root.iter(f"{{{MODEL_NS}}}participant"):
        participant_id = participant.attrib.get("id")
        if not participant_id:
            continue
        participant_ids.add(participant_id)
        process_ref = resolve(participant, participant.attrib.get("processRef"))
        if process_ref:
            process_participants[process_ref] = participant_id

    def participant_owner(reference: str) -> str | None:
        if reference in participant_ids:
            return reference
        target = by_id.get(reference)
        process = container(target)
        if process is None:
            return None
        while process is not None and _local_name(process.tag) != "process":
            process = parent.get(process)
        process_id = process.attrib.get("id") if process is not None else None
        return process_participants.get(process_id or "")

    def carries_message_definition(element: ElementTree.Element) -> bool:
        if element.find(f"{{{MODEL_NS}}}messageEventDefinition") is not None:
            return True
        for reference in element.findall(f"{{{MODEL_NS}}}eventDefinitionRef"):
            target = by_id.get(resolve(reference, (reference.text or "").strip()) or "")
            if target is not None and _local_name(target.tag) == "messageEventDefinition":
                return True
        return False

    def message_endpoint_findings(
        flow_id: str,
        endpoint_ref: str | None,
        *,
        direction: str,
    ) -> list[BpmnValidationFinding]:
        if endpoint_ref in participant_ids:
            return []
        element = by_id.get(endpoint_ref or "")
        if element is None:
            return []  # The reference-integrity/ownership checks report this.
        local = _local_name(element.tag)
        ref = f"xml:{endpoint_ref or 'missing'}"
        if local in MESSAGE_FLOW_ACTIVITY_NAMES:
            return []
        if local not in MESSAGE_FLOW_EVENT_NAMES:
            return [_finding(
                "xml_message_flow_endpoint_kind_invalid",
                "A MessageFlow endpoint must be a Participant, Activity, or direction-compatible Message Event; Gateways are not InteractionNodes.",
                f"xml:{flow_id}", ref,
            )]
        permitted_direction = (
            direction == "target" and local in {"startEvent", "intermediateCatchEvent", "boundaryEvent"}
        ) or (
            direction == "source" and local in {"endEvent", "intermediateThrowEvent", "implicitThrowEvent"}
        )
        if not permitted_direction:
            return [_finding(
                "xml_message_flow_event_direction_invalid",
                "Catching Message Events receive Message Flows and throwing Message Events send them.",
                f"xml:{flow_id}", ref,
            )]
        if not carries_message_definition(element):
            return [_finding(
                "xml_message_flow_event_definition_invalid",
                "An Event used as a MessageFlow endpoint must carry a Message EventDefinition.",
                f"xml:{flow_id}", ref,
            )]
        return []

    findings: list[BpmnValidationFinding] = []
    for flow in root.iter(f"{{{MODEL_NS}}}sequenceFlow"):
        flow_id = flow.attrib.get("id") or "sequenceFlow"
        source_ref = resolve(flow, flow.attrib.get("sourceRef"))
        target_ref = resolve(flow, flow.attrib.get("targetRef"))
        flow_container = container(flow)
        source_container = container(by_id.get(source_ref or ""))
        target_container = container(by_id.get(target_ref or ""))
        if (
            flow_container is None
            or source_container is not flow_container
            or target_container is not flow_container
        ):
            findings.append(_finding(
                "xml_sequence_flow_container_mismatch",
                "A SequenceFlow and both endpoint FlowNodes must share the same immediate FlowElementsContainer.",
                f"xml:{flow_id}",
                f"xml:{source_ref or 'missing'}",
                f"xml:{target_ref or 'missing'}",
            ))

    for flow in root.iter(f"{{{MODEL_NS}}}messageFlow"):
        flow_id = flow.attrib.get("id") or "messageFlow"
        source_ref = resolve(flow, flow.attrib.get("sourceRef"))
        target_ref = resolve(flow, flow.attrib.get("targetRef"))
        source_owner = participant_owner(source_ref or "")
        target_owner = participant_owner(target_ref or "")
        if source_owner is None or target_owner is None:
            findings.append(_finding(
                "xml_message_flow_participant_unresolved",
                "Every MessageFlow endpoint must resolve to a Participant or a FlowNode owned by one.",
                f"xml:{flow_id}",
                f"xml:{source_ref or 'missing'}",
                f"xml:{target_ref or 'missing'}",
            ))
        elif source_owner == target_owner:
            findings.append(_finding(
                "xml_message_flow_same_participant",
                "A MessageFlow must cross between two distinct Participants/Pools.",
                f"xml:{flow_id}",
                f"xml:{source_owner}",
            ))
        findings.extend(message_endpoint_findings(
            flow_id, source_ref, direction="source",
        ))
        findings.extend(message_endpoint_findings(
            flow_id, target_ref, direction="target",
        ))
    return tuple(findings)
