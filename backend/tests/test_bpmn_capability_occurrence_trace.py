from __future__ import annotations

from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.capability_occurrence_trace import trace_bpmn_capability_occurrences
from app.bpmn.xsd_registry import (
    BPMN_MODEL_NS,
    OMG_DC_NS,
    clark,
)


CORE_PROCESS_XML = '''<bpmn:definitions
 xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
 targetNamespace="urn:capability-trace">
 <bpmn:process id="P" name="Process" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/>
  <bpmn:task id="Task" name="Task"/>
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End">
   <bpmn:conditionExpression xsi:type="bpmn:tFormalExpression" language="urn:feel">yes</bpmn:conditionExpression>
  </bpmn:sequenceFlow>
 </bpmn:process>
</bpmn:definitions>'''


def _placement_id(element_local_name: str, owner_local_name: str) -> str:
    manifest = capability_manifest()
    element_qname = clark(BPMN_MODEL_NS, element_local_name)
    owner_qname = clark(BPMN_MODEL_NS, owner_local_name)
    return next(
        item.evidence.evidence_id
        for item in manifest.element_placements
        if item.element_qname == element_qname and item.owner_type_qname == owner_qname
    )


def _attribute_id(owner_local_name: str, attribute_name: str) -> str:
    manifest = capability_manifest()
    owner_qname = clark(BPMN_MODEL_NS, owner_local_name)
    return next(
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.owner_type_qname == owner_qname
        and item.attribute_qname == attribute_name
    )


def _attribute_wildcard_id(owner_local_name: str) -> str:
    manifest = capability_manifest()
    owner_qname = clark(BPMN_MODEL_NS, owner_local_name)
    return next(
        item.evidence.evidence_id
        for item in manifest.wildcards
        if item.kind == "attribute" and item.owner_type_qname == owner_qname
    )


def _point_attribute_id(attribute_name: str) -> str:
    return next(
        item.evidence.evidence_id
        for item in capability_manifest().attribute_placements
        if item.owner_type_qname == clark(OMG_DC_NS, "Point")
        and item.attribute_qname == attribute_name
    )


def test_trace_binds_tokens_to_exact_owner_rows_and_compositor_branches() -> None:
    trace = trace_bpmn_capability_occurrences(CORE_PROCESS_XML)

    assert trace.unresolved_paths == ()
    assert {
        _placement_id("startEvent", "tProcess"),
        _placement_id("task", "tProcess"),
        _placement_id("endEvent", "tProcess"),
        _placement_id("sequenceFlow", "tProcess"),
        _placement_id("conditionExpression", "tSequenceFlow"),
    } <= trace.evidence_ids
    assert {
        _placement_id("startEvent", "tSubProcess"),
        _placement_id("task", "tSubProcess"),
        _placement_id("endEvent", "tSubProcess"),
        _placement_id("sequenceFlow", "tSubProcess"),
    }.isdisjoint(trace.evidence_ids)

    compositor = next(
        item
        for item in capability_manifest().compositors
        if item.owner_type_qname == clark(BPMN_MODEL_NS, "tSequenceFlow")
        and item.compositor_path == ("sequence[1]",)
    )
    assert trace.facets(compositor.evidence.evidence_id) == frozenset({
        f"branch_exercised:{compositor.branches[0].branch_id}",
    })


def test_trace_is_content_bound_and_fails_closed_for_illegal_xsi_type() -> None:
    first = trace_bpmn_capability_occurrences(CORE_PROCESS_XML)
    repeated = trace_bpmn_capability_occurrences(CORE_PROCESS_XML)
    invalid = trace_bpmn_capability_occurrences(
        CORE_PROCESS_XML.replace("bpmn:tFormalExpression", "bpmn:tProcess")
    )

    assert repeated == first
    assert invalid.source_sha256 != first.source_sha256
    assert invalid.trace_sha256 != first.trace_sha256
    assert invalid.unresolved_paths == (
        "/{http://www.omg.org/spec/BPMN/20100524/MODEL}definitions[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/MODEL}process[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/MODEL}sequenceFlow[2]"
        "/{http://www.omg.org/spec/BPMN/20100524/MODEL}conditionExpression[1]/@xsi:type",
    )


def test_trace_token_multisets_detect_id_and_reference_rewrites() -> None:
    source = trace_bpmn_capability_occurrences(CORE_PROCESS_XML)
    rewritten_xml = (
        CORE_PROCESS_XML
        .replace('id="Start"', 'id="node-Start"')
        .replace('id="Task"', 'id="node-Task"')
        .replace('id="End"', 'id="node-End"')
        .replace('id="F1"', 'id="flow-F1"')
        .replace('id="F2"', 'id="flow-F2"')
        .replace('sourceRef="Start"', 'sourceRef="node-Start"')
        .replace('targetRef="Task"', 'targetRef="node-Task"')
        .replace('sourceRef="Task"', 'sourceRef="node-Task"')
        .replace('targetRef="End"', 'targetRef="node-End"')
    )
    rewritten = trace_bpmn_capability_occurrences(rewritten_xml)

    assert source.tokens(_attribute_id("tStartEvent", "id")) != rewritten.tokens(
        _attribute_id("tStartEvent", "id")
    )
    assert source.tokens(_attribute_id("tSequenceFlow", "sourceRef")) != rewritten.tokens(
        _attribute_id("tSequenceFlow", "sourceRef")
    )
    assert source.tokens(_attribute_id("tTask", "name")) == rewritten.tokens(
        _attribute_id("tTask", "name")
    )
    assert source.tokens(_placement_id("task", "tProcess")) == rewritten.tokens(
        _placement_id("task", "tProcess")
    )


def test_trace_binds_inherited_attribute_wildcard_to_exact_effective_owner() -> None:
    xml = CORE_PROCESS_XML.replace(
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:evidence="urn:costruct:evidence"',
    ).replace(
        '<bpmn:task id="Task" name="Task"/>',
        '<bpmn:task id="Task" name="Task" evidence:probe="task-exact"/>',
    )
    trace = trace_bpmn_capability_occurrences(xml)

    assert trace.facets(_attribute_wildcard_id("tTask")) == frozenset({
        "wildcard_attribute_present_in_exact_owner_context",
    })
    assert trace.tokens(_attribute_wildcard_id("tTask"))
    assert not trace.tokens(_attribute_wildcard_id("tUserTask"))


def test_point_coordinates_bind_to_bpmn_edge_owner_and_waypoint_ordinal() -> None:
    xml = '''<bpmn:definitions
 xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
 targetNamespace="urn:point-trace">
 <bpmn:process id="P">
  <bpmn:startEvent id="Start"/>
  <bpmn:endEvent id="End"/>
  <bpmn:sequenceFlow id="F" sourceRef="Start" targetRef="End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram">
  <bpmndi:BPMNPlane id="Plane" bpmnElement="P">
   <bpmndi:BPMNEdge id="Edge_F" bpmnElement="F">
    <di:waypoint x="10" y="20"/>
    <di:waypoint x="10" y="20"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''
    trace = trace_bpmn_capability_occurrences(xml)
    x_id = _point_attribute_id("x")
    y_id = _point_attribute_id("y")
    expected_facet = (
        "attribute_present_in_bpmn_edge_owner_and_waypoint_ordinal_context"
    )

    assert trace.facets(x_id) == frozenset({expected_facet})
    assert trace.facets(y_id) == frozenset({expected_facet})
    assert len(trace.tokens(x_id)) == 2
    assert len(set(trace.tokens(x_id))) == 2
    assert {
        item.xml_path.rsplit("/", 1)[0]
        for item in trace.occurrences
        if item.evidence_id == x_id
    } == {
        "/{http://www.omg.org/spec/BPMN/20100524/MODEL}definitions[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/DI}BPMNDiagram[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/DI}BPMNPlane[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/DI}BPMNEdge[1]"
        "/{http://www.omg.org/spec/DD/20100524/DI}waypoint[1]",
        "/{http://www.omg.org/spec/BPMN/20100524/MODEL}definitions[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/DI}BPMNDiagram[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/DI}BPMNPlane[1]"
        "/{http://www.omg.org/spec/BPMN/20100524/DI}BPMNEdge[1]"
        "/{http://www.omg.org/spec/DD/20100524/DI}waypoint[2]",
    }
    retargeted = trace_bpmn_capability_occurrences(
        xml.replace('bpmnElement="F"', 'bpmnElement="OtherFlow"')
    )
    assert trace.tokens(x_id) != retargeted.tokens(x_id)


def test_point_coordinate_global_context_cannot_claim_waypoint_addressability() -> None:
    trace = trace_bpmn_capability_occurrences(
        '<dc:Point xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" x="1" y="2"/>'
    )

    assert not trace.tokens(_point_attribute_id("x"))
    assert not trace.tokens(_point_attribute_id("y"))
    assert trace.unresolved_paths == (
        "/{http://www.omg.org/spec/DD/20100524/DC}Point[1]/@x",
        "/{http://www.omg.org/spec/DD/20100524/DC}Point[1]/@y",
    )
