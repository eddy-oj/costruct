from __future__ import annotations

from collections import Counter
from time import perf_counter

from app.bpmn.schemas import BpmnValidationFinding
from app.bpmn.xml_validation import (
    MAX_DI_COLLISION_FINDINGS_PER_CODE,
    MAX_DI_COMPLETENESS_CANDIDATE_WORK,
    MAX_DI_COMPLETENESS_FINDINGS_PER_CODE,
    MAX_DI_ROUTE_RELATION_CANDIDATE_WORK,
    validate_bpmn_xml,
)


class _NoopXsdAdapter:
    """Keep this regression focused on structural DI collision validation."""

    identity = "test:no-op-xsd"

    def validate(self, _xml: bytes) -> tuple[BpmnValidationFinding, ...]:
        return ()


def _definitions_open(target_namespace: str) -> str:
    return f"""<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    targetNamespace="{target_namespace}">
"""


def _dense_shape_xml(shape_count: int) -> bytes:
    semantics = "".join(f'<bpmn:task id="task_{index}"/>' for index in range(shape_count))
    shapes = "".join(
        f"""<bpmndi:BPMNShape id="shape_{index}" bpmnElement="task_{index}">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>"""
        for index in range(shape_count)
    )
    return (
        _definitions_open("https://costruct.app/test/spatial-index/dense")
        + f'<bpmn:process id="process" isExecutable="false">{semantics}</bpmn:process>'
        + '<bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="process">'
        + shapes
        + "</bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>"
    ).encode()


def _dense_incomplete_multiplane_shape_xml(item_count: int) -> bytes:
    semantics = "".join(
        f'<bpmn:task id="task_{index:04d}"/>'
        for index in range(item_count)
    )
    diagrams = "".join(
        f"""<bpmndi:BPMNDiagram id="diagram_{index}">
    <bpmndi:BPMNPlane id="plane_{index}" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_{index}" bpmnElement="task_{index:04d}">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>"""
        for index in range(item_count)
    )
    return (
        _definitions_open("https://costruct.app/test/spatial-index/multiplane-shapes")
        + f'<bpmn:process id="process" isExecutable="false">{semantics}</bpmn:process>'
        + diagrams
        + "</bpmn:definitions>"
    ).encode()


def _dense_incomplete_multiplane_lane_xml(item_count: int) -> bytes:
    lanes = "".join(
        f'<bpmn:lane id="lane_{index:04d}"/>'
        for index in range(item_count)
    )
    diagrams = "".join(
        f"""<bpmndi:BPMNDiagram id="diagram_{index}">
    <bpmndi:BPMNPlane id="plane_{index}" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_{index}" bpmnElement="lane_{index:04d}">
        <dc:Bounds x="0" y="0" width="400" height="100"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>"""
        for index in range(item_count)
    )
    return (
        _definitions_open("https://costruct.app/test/spatial-index/multiplane-lanes")
        + '<bpmn:process id="process" isExecutable="false"><bpmn:laneSet id="lanes">'
        + lanes
        + "</bpmn:laneSet></bpmn:process>"
        + diagrams
        + "</bpmn:definitions>"
    ).encode()


def _dense_incomplete_multiplane_flow_xml(item_count: int) -> bytes:
    flows = "".join(
        f'<bpmn:sequenceFlow id="flow_{index:04d}" sourceRef="source" targetRef="target"/>'
        for index in range(item_count)
    )
    diagrams = "".join(
        f"""<bpmndi:BPMNDiagram id="diagram_{index}">
    <bpmndi:BPMNPlane id="plane_{index}" bpmnElement="process">
      <bpmndi:BPMNShape id="source_shape_{index}" bpmnElement="source">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="target_shape_{index}" bpmnElement="target">
        <dc:Bounds x="320" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>"""
        for index in range(item_count)
    )
    return (
        _definitions_open("https://costruct.app/test/spatial-index/multiplane-flows")
        + '<bpmn:process id="process" isExecutable="false">'
        + '<bpmn:task id="source"/><bpmn:task id="target"/>'
        + flows
        + "</bpmn:process>"
        + diagrams
        + "</bpmn:definitions>"
    ).encode()


def _repeated_process_view_xml(
    *,
    task_count: int,
    plane_count: int,
    omit_late_shape_per_plane: bool,
) -> bytes:
    semantics = "".join(
        f'<bpmn:task id="t{index:04d}"/>'
        for index in range(task_count)
    )
    diagrams: list[str] = []
    for plane_index in range(plane_count):
        omitted_index = (
            task_count - plane_count + plane_index
            if omit_late_shape_per_plane
            else -1
        )
        shapes = "".join(
            f'<bpmndi:BPMNShape id="s{plane_index}_{index}" bpmnElement="t{index:04d}">'
            f'<dc:Bounds x="{index * 3}" y="0" width="1" height="1"/>'
            "</bpmndi:BPMNShape>"
            for index in range(task_count)
            if index != omitted_index
        )
        diagrams.append(
            f'<bpmndi:BPMNDiagram id="d{plane_index}">'
            f'<bpmndi:BPMNPlane id="p{plane_index}" bpmnElement="process">'
            f"{shapes}</bpmndi:BPMNPlane></bpmndi:BPMNDiagram>"
        )
    result = (
        _definitions_open("https://costruct.app/test/spatial-index/repeated-process-view")
        + f'<bpmn:process id="process" isExecutable="false">{semantics}</bpmn:process>'
        + "".join(diagrams)
        + "</bpmn:definitions>"
    ).encode()
    assert len(result) < 1_950_000
    return result


def _large_sparse_routing_xml(*, route_count: int, target_bytes: int) -> bytes:
    semantics: list[str] = []
    diagram: list[str] = []
    for index in range(route_count):
        source_id = f"source_{index}"
        target_id = f"target_{index}"
        flow_id = f"flow_{index}"
        y = index * 100
        semantics.extend((
            f'<bpmn:task id="{source_id}"/>',
            f'<bpmn:task id="{target_id}"/>',
            f'<bpmn:sequenceFlow id="{flow_id}" sourceRef="{source_id}" targetRef="{target_id}"/>',
        ))
        diagram.extend((
            f"""<bpmndi:BPMNShape id="shape_{source_id}" bpmnElement="{source_id}">
        <dc:Bounds x="0" y="{y}" width="80" height="60"/>
      </bpmndi:BPMNShape>""",
            f"""<bpmndi:BPMNShape id="shape_{target_id}" bpmnElement="{target_id}">
        <dc:Bounds x="320" y="{y}" width="80" height="60"/>
      </bpmndi:BPMNShape>""",
            f"""<bpmndi:BPMNEdge id="edge_{index}" bpmnElement="{flow_id}">
        <di:waypoint x="80" y="{y + 30}"/>
        <di:waypoint x="320" y="{y + 30}"/>
      </bpmndi:BPMNEdge>""",
        ))
    xml = (
        _definitions_open("https://costruct.app/test/spatial-index/performance")
        + '<bpmn:process id="process" isExecutable="false">'
        + "<bpmn:documentation></bpmn:documentation>"
        + "".join(semantics)
        + "</bpmn:process>"
        + '<bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="process">'
        + "".join(diagram)
        + "</bpmndi:BPMNPlane></bpmndi:BPMNDiagram>"
    )
    closing = "</bpmn:definitions>"
    minimum_size = len((xml + closing).encode())
    assert minimum_size < target_bytes
    # Deterministic documentation padding exercises the real near-limit
    # hardened parse without adding fake geometry or spatial candidates.
    padding = "x" * (target_bytes - minimum_size)
    result = (
        xml.replace(
            "<bpmn:documentation></bpmn:documentation>",
            f"<bpmn:documentation>{padding}</bpmn:documentation>",
            1,
        )
        + closing
    ).encode()
    assert len(result) == target_bytes
    return result


def _dense_route_xml(route_count: int) -> bytes:
    flows = "".join(
        f'<bpmn:sequenceFlow id="flow_{index}" sourceRef="source" targetRef="target"/>'
        for index in range(route_count)
    )
    edges = "".join(
        f"""<bpmndi:BPMNEdge id="edge_{index}" bpmnElement="flow_{index}">
        <di:waypoint x="80" y="30"/>
        <di:waypoint x="320" y="30"/>
      </bpmndi:BPMNEdge>"""
        for index in range(route_count)
    )
    return (
        _definitions_open("https://costruct.app/test/spatial-index/dense-routes")
        + '<bpmn:process id="process" isExecutable="false">'
        + '<bpmn:task id="source"/><bpmn:task id="target"/>'
        + flows
        + "</bpmn:process>"
        + '<bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="process">'
        + """<bpmndi:BPMNShape id="shape_source" bpmnElement="source">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_target" bpmnElement="target">
        <dc:Bounds x="320" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>"""
        + edges
        + "</bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>"
    ).encode()


def _subprocess_boolean_xml(is_expanded: str) -> bytes:
    return (
        _definitions_open("https://costruct.app/test/spatial-index/xsd-boolean")
        + f"""<bpmn:process id="process" isExecutable="false">
    <bpmn:subProcess id="container"><bpmn:task id="child"/></bpmn:subProcess>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="process">
    <bpmndi:BPMNShape id="shape_container" bpmnElement="container" isExpanded="{is_expanded}">
      <dc:Bounds x="0" y="0" width="300" height="220"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="shape_child" bpmnElement="child">
      <dc:Bounds x="80" y="90" width="100" height="80"/>
    </bpmndi:BPMNShape>
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>"""
    ).encode()


def _prefixed_di_qname_xml() -> bytes:
    target_namespace = "https://costruct.app/test/spatial-index/qname-alias"
    return f"""<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    xmlns:model="{target_namespace}"
    targetNamespace="{target_namespace}">
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="source"/><bpmn:task id="target"/>
    <bpmn:sequenceFlow id="flow" sourceRef="source" targetRef="target"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="model:process">
    <bpmndi:BPMNShape id="shape_source" bpmnElement="model:source">
      <dc:Bounds x="0" y="0" width="80" height="60"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="shape_target" bpmnElement="model:target">
      <dc:Bounds x="320" y="0" width="80" height="60"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNEdge id="edge" bpmnElement="model:flow"
        sourceElement="model:shape_source" targetElement="model:shape_target">
      <di:waypoint x="80" y="30"/><di:waypoint x="320" y="30"/>
    </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>""".encode()


def _dense_diagonal_route_xml(*, route_count: int, target_bytes: int) -> bytes:
    flows = "".join(
        f'<bpmn:sequenceFlow id="f{index}" sourceRef="s" targetRef="t"/>'
        for index in range(route_count)
    )
    edges = "".join(
        f'<bpmndi:BPMNEdge id="e{index}" bpmnElement="f{index}">'
        '<di:waypoint x="80" y="30"/><di:waypoint x="320" y="31"/>'
        "</bpmndi:BPMNEdge>"
        for index in range(route_count)
    )
    xml = (
        _definitions_open("https://costruct.app/test/spatial-index/diagonal-budget")
        + '<bpmn:process id="process" isExecutable="false">'
        + "<bpmn:documentation></bpmn:documentation>"
        + '<bpmn:task id="s"/><bpmn:task id="t"/>'
        + flows
        + "</bpmn:process>"
        + '<bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="process">'
        + '<bpmndi:BPMNShape id="ss" bpmnElement="s"><dc:Bounds x="0" y="0" width="80" height="60"/></bpmndi:BPMNShape>'
        + '<bpmndi:BPMNShape id="st" bpmnElement="t"><dc:Bounds x="320" y="0" width="80" height="60"/></bpmndi:BPMNShape>'
        + edges
        + "</bpmndi:BPMNPlane></bpmndi:BPMNDiagram>"
    )
    closing = "</bpmn:definitions>"
    minimum_size = len((xml + closing).encode())
    assert minimum_size < target_bytes
    padding = "x" * (target_bytes - minimum_size)
    return (
        xml.replace(
            "<bpmn:documentation></bpmn:documentation>",
            f"<bpmn:documentation>{padding}</bpmn:documentation>",
            1,
        )
        + closing
    ).encode()


def _two_plane_reused_semantic_di_xml(
    *,
    include_second_source_shape: bool = True,
    include_second_edge: bool = True,
) -> bytes:
    target_namespace = "https://costruct.app/test/spatial-index/two-planes"
    second_source_shape = """<bpmndi:BPMNShape id="p2_source" bpmnElement="model:source">
        <dc:Bounds x="1000" y="500" width="80" height="60"/>
      </bpmndi:BPMNShape>""" if include_second_source_shape else ""
    second_edge = """<bpmndi:BPMNEdge id="p2_edge" bpmnElement="model:flow"
          sourceElement="model:p2_source" targetElement="model:p2_target">
        <di:waypoint x="1080" y="530"/><di:waypoint x="1400" y="530"/>
      </bpmndi:BPMNEdge>""" if include_second_edge else ""
    return f"""<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    xmlns:model="{target_namespace}"
    targetNamespace="{target_namespace}">
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="source"/><bpmn:task id="target"/>
    <bpmn:sequenceFlow id="flow" sourceRef="source" targetRef="target"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram_one">
    <bpmndi:BPMNPlane id="plane_one" bpmnElement="model:process">
      <bpmndi:BPMNShape id="p1_source" bpmnElement="model:source">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="p1_target" bpmnElement="model:target">
        <dc:Bounds x="320" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="p1_edge" bpmnElement="model:flow"
          sourceElement="model:p1_source" targetElement="model:p1_target">
        <di:waypoint x="80" y="30"/><di:waypoint x="320" y="30"/>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
  <bpmndi:BPMNDiagram id="diagram_two">
    <bpmndi:BPMNPlane id="plane_two" bpmnElement="model:process">
      {second_source_shape}
      <bpmndi:BPMNShape id="p2_target" bpmnElement="model:target">
        <dc:Bounds x="1400" y="500" width="80" height="60"/>
      </bpmndi:BPMNShape>
      {second_edge}
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>""".encode()


def _prefixed_local_reference_xml() -> bytes:
    target_namespace = "https://costruct.app/test/spatial-index/local-references"
    return f"""<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    xmlns:model="{target_namespace}"
    targetNamespace="{target_namespace}">
  <bpmn:resource id="resource" name="Reviewer"/>
  <bpmn:process id="process" isExecutable="false">
    <bpmn:laneSet id="lanes">
      <bpmn:lane id="lane" partitionElementRef="model:resource">
        <bpmn:flowNodeRef>task</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>target</bpmn:flowNodeRef>
      </bpmn:lane>
    </bpmn:laneSet>
    <bpmn:task id="task" default="flow">
      <bpmn:performer id="performer">
        <bpmn:resourceRef>model:resource</bpmn:resourceRef>
      </bpmn:performer>
    </bpmn:task>
    <bpmn:task id="target"/>
    <bpmn:boundaryEvent id="boundary" attachedToRef="model:task"/>
    <bpmn:sequenceFlow id="flow" sourceRef="task" targetRef="target"/>
  </bpmn:process>
  <bpmn:process id="other_process" isExecutable="false"/>
  <bpmn:collaboration id="collaboration">
    <bpmn:participant id="participant" processRef="model:process"/>
    <bpmn:participant id="other_participant" processRef="model:other_process"/>
    <bpmn:conversation id="conversation">
      <bpmn:participantRef>model:participant</bpmn:participantRef>
      <bpmn:participantRef>model:other_participant</bpmn:participantRef>
    </bpmn:conversation>
    <bpmn:conversationLink id="conversation_link"
        sourceRef="model:participant" targetRef="model:conversation"/>
  </bpmn:collaboration>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="model:collaboration">
      <bpmndi:BPMNShape id="shape_participant" bpmnElement="model:participant">
        <dc:Bounds x="0" y="0" width="600" height="350"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_lane" bpmnElement="model:lane">
        <dc:Bounds x="16" y="48" width="568" height="286"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_task" bpmnElement="model:task">
        <dc:Bounds x="100" y="100" width="100" height="80"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_target" bpmnElement="model:target">
        <dc:Bounds x="350" y="100" width="100" height="80"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_boundary" bpmnElement="model:boundary">
        <dc:Bounds x="132" y="82" width="36" height="36"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_other_participant" bpmnElement="model:other_participant">
        <dc:Bounds x="0" y="450" width="600" height="200"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_conversation" bpmnElement="model:conversation">
        <dc:Bounds x="700" y="110" width="100" height="80"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="edge_flow" bpmnElement="model:flow"
          sourceElement="model:shape_task" targetElement="model:shape_target">
        <di:waypoint x="200" y="140"/><di:waypoint x="350" y="140"/>
      </bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="edge_conversation_link" bpmnElement="model:conversation_link"
          sourceElement="model:shape_participant" targetElement="model:shape_conversation">
        <di:waypoint x="600" y="150"/><di:waypoint x="700" y="150"/>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>""".encode()


def _event_owned_data_association_xml() -> bytes:
    return b"""<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    xmlns:costruct="https://costruct.app/schema/bpmn/1.0"
    targetNamespace="https://costruct.app/test/spatial-index/event-owned-io">
  <bpmn:process id="process" isExecutable="false">
    <bpmn:dataObjectReference id="payload"/>
    <bpmn:intermediateThrowEvent id="throw_event">
      <bpmn:dataInput id="throw_input" costruct:visual="false"/>
      <bpmn:dataInputAssociation id="throw_association">
        <bpmn:sourceRef>payload</bpmn:sourceRef>
        <bpmn:targetRef>throw_input</bpmn:targetRef>
      </bpmn:dataInputAssociation>
    </bpmn:intermediateThrowEvent>
    <bpmn:intermediateCatchEvent id="catch_event">
      <bpmn:dataOutput id="catch_output" costruct:visual="false"/>
      <bpmn:dataOutputAssociation id="catch_association">
        <bpmn:sourceRef>catch_output</bpmn:sourceRef>
        <bpmn:targetRef>payload</bpmn:targetRef>
      </bpmn:dataOutputAssociation>
    </bpmn:intermediateCatchEvent>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="process">
    <bpmndi:BPMNShape id="shape_throw" bpmnElement="throw_event">
      <dc:Bounds x="80" y="107" width="36" height="36"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="shape_payload" bpmnElement="payload">
      <dc:Bounds x="300" y="100" width="50" height="50"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="shape_catch" bpmnElement="catch_event">
      <dc:Bounds x="500" y="107" width="36" height="36"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNEdge id="edge_throw" bpmnElement="throw_association"
        sourceElement="shape_payload" targetElement="shape_throw">
      <di:waypoint x="300" y="125"/><di:waypoint x="116" y="125"/>
    </bpmndi:BPMNEdge>
    <bpmndi:BPMNEdge id="edge_catch" bpmnElement="catch_association"
        sourceElement="shape_catch" targetElement="shape_payload">
      <di:waypoint x="500" y="125"/><di:waypoint x="350" y="125"/>
    </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def _explicit_flow_node_association_xml(
    *,
    inconsistent_outgoing: bool = False,
    inconsistent_incoming: bool = False,
) -> bytes:
    target_namespace = "https://costruct.app/test/spatial-index/explicit-flow-associations"
    start_outgoing = "F2" if inconsistent_outgoing else "F1"
    end_incoming = "F1" if inconsistent_incoming else "F2"
    return f"""<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    xmlns:model="{target_namespace}"
    targetNamespace="{target_namespace}">
  <bpmn:process id="P" isExecutable="false">
    <bpmn:startEvent id="Start"><bpmn:outgoing>model:{start_outgoing}</bpmn:outgoing></bpmn:startEvent>
    <bpmn:task id="Task">
      <bpmn:incoming>model:F1</bpmn:incoming>
      <bpmn:outgoing>model:F2</bpmn:outgoing>
    </bpmn:task>
    <bpmn:endEvent id="End"><bpmn:incoming>model:{end_incoming}</bpmn:incoming></bpmn:endEvent>
    <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Task"/>
    <bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="Plane" bpmnElement="model:P">
    <bpmndi:BPMNShape id="ShapeStart" bpmnElement="model:Start">
      <dc:Bounds x="0" y="0" width="36" height="36"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="ShapeTask" bpmnElement="model:Task">
      <dc:Bounds x="180" y="0" width="80" height="60"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="ShapeEnd" bpmnElement="model:End">
      <dc:Bounds x="400" y="12" width="36" height="36"/>
    </bpmndi:BPMNShape>
    <bpmndi:BPMNEdge id="EdgeF1" bpmnElement="model:F1"
        sourceElement="ShapeStart" targetElement="ShapeTask">
      <di:waypoint x="36" y="18"/><di:waypoint x="180" y="18"/>
    </bpmndi:BPMNEdge>
    <bpmndi:BPMNEdge id="EdgeF2" bpmnElement="model:F2"
        sourceElement="ShapeTask" targetElement="ShapeEnd">
      <di:waypoint x="260" y="30"/><di:waypoint x="400" y="30"/>
    </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>""".encode()


def test_collision_findings_are_pair_deduplicated_and_bounded() -> None:
    # 47 coincident shapes have 1,081 genuine peer pairs, exceeding the report
    # budget while remaining small enough to keep this correctness check fast.
    result = validate_bpmn_xml(_dense_shape_xml(47), xsd_adapter=_NoopXsdAdapter())
    overlaps = [
        finding
        for finding in result.report.findings
        if finding.code == "di_shape_overlap"
    ]

    assert len(overlaps) == MAX_DI_COLLISION_FINDINGS_PER_CODE
    assert len({tuple(finding.element_refs) for finding in overlaps}) == len(overlaps)
    summaries = [
        finding
        for finding in result.report.findings
        if finding.code == "di_collision_findings_truncated"
    ]
    assert len(summaries) == 1
    assert summaries[0].element_refs == ["finding-code:di_shape_overlap"]


def test_multiplane_completeness_findings_are_deterministic_and_bounded() -> None:
    cases = (
        (_dense_incomplete_multiplane_shape_xml(200), "di_shape_missing"),
        (_dense_incomplete_multiplane_lane_xml(200), "di_shape_missing"),
        (_dense_incomplete_multiplane_flow_xml(200), "flow_di_missing"),
    )
    for xml, code in cases:
        started = perf_counter()
        result = validate_bpmn_xml(xml, xsd_adapter=_NoopXsdAdapter())
        elapsed = perf_counter() - started
        sampled = [
            finding
            for finding in result.report.findings
            if finding.code == code
        ]
        summaries = [
            finding
            for finding in result.report.findings
            if finding.code == "di_completeness_findings_truncated"
        ]

        assert len(sampled) == MAX_DI_COMPLETENESS_FINDINGS_PER_CODE
        assert len({tuple(finding.element_refs) for finding in sampled}) == len(sampled)
        assert len(summaries) == 1
        assert f"finding-code:{code}" in summaries[0].element_refs
        assert not any(
            finding.code == "di_completeness_analysis_budget_exceeded"
            for finding in result.report.findings
        )
        assert elapsed < 4.0, f"multi-Plane {code} validation took {elapsed:.2f}s"


def test_completeness_budget_fails_closed_without_rejecting_dense_valid_views() -> None:
    valid_xml = _repeated_process_view_xml(
        task_count=800,
        plane_count=6,
        omit_late_shape_per_plane=False,
    )
    valid_started = perf_counter()
    valid_result = validate_bpmn_xml(valid_xml, xsd_adapter=_NoopXsdAdapter())
    valid_elapsed = perf_counter() - valid_started

    assert valid_result.report.valid is True
    assert not {
        "di_shape_missing",
        "di_completeness_analysis_budget_exceeded",
        "di_completeness_findings_truncated",
    } & {finding.code for finding in valid_result.report.findings}
    assert valid_elapsed < 5.0, f"valid repeated-view validation took {valid_elapsed:.2f}s"

    invalid_xml = _repeated_process_view_xml(
        task_count=1700,
        plane_count=6,
        omit_late_shape_per_plane=True,
    )
    invalid_started = perf_counter()
    invalid_result = validate_bpmn_xml(
        invalid_xml,
        xsd_adapter=_NoopXsdAdapter(),
    )
    invalid_elapsed = perf_counter() - invalid_started
    budget_errors = [
        finding
        for finding in invalid_result.report.findings
        if finding.code == "di_completeness_analysis_budget_exceeded"
    ]
    summaries = [
        finding
        for finding in invalid_result.report.findings
        if finding.code == "di_completeness_findings_truncated"
    ]

    assert len(budget_errors) == 1
    assert budget_errors[0].severity == "error"
    assert budget_errors[0].element_refs == [
        f"completeness-candidate-budget:{MAX_DI_COMPLETENESS_CANDIDATE_WORK}",
    ]
    assert len(summaries) == 1
    assert summaries[0].element_refs == [
        f"completeness-candidate-budget:{MAX_DI_COMPLETENESS_CANDIDATE_WORK}",
    ]
    assert invalid_elapsed < 5.0, (
        f"adversarial repeated-view validation took {invalid_elapsed:.2f}s"
    )


def test_di_xsd_boolean_lexical_forms_have_value_parity() -> None:
    accepted_codes = {
        lexical: {
            finding.code
            for finding in validate_bpmn_xml(
                _subprocess_boolean_xml(lexical),
                xsd_adapter=_NoopXsdAdapter(),
            ).report.findings
        }
        for lexical in ("true", "1")
    }
    rejected_codes = {
        lexical: {
            finding.code
            for finding in validate_bpmn_xml(
                _subprocess_boolean_xml(lexical),
                xsd_adapter=_NoopXsdAdapter(),
            ).report.findings
        }
        for lexical in ("false", "0")
    }

    assert all("di_subprocess_not_expanded" not in codes for codes in accepted_codes.values())
    assert all("di_subprocess_not_expanded" in codes for codes in rejected_codes.values())


def test_di_qname_prefix_aliases_resolve_to_local_document_targets() -> None:
    result = validate_bpmn_xml(
        _prefixed_di_qname_xml(),
        xsd_adapter=_NoopXsdAdapter(),
    )
    codes = {finding.code for finding in result.report.findings}

    assert not codes & {
        "di_plane_semantic_kind_invalid",
        "di_shape_reference_missing",
        "di_shape_missing",
        "di_edge_reference_missing",
        "di_edge_endpoint_shape_missing",
        "di_edge_source_element_mismatch",
        "di_edge_target_element_mismatch",
        "flow_di_missing",
    }


def test_same_semantic_shapes_and_edge_are_independent_in_two_planes() -> None:
    result = validate_bpmn_xml(
        _two_plane_reused_semantic_di_xml(),
        xsd_adapter=_NoopXsdAdapter(),
    )
    codes = {finding.code for finding in result.report.findings}

    assert not codes & {
        "di_shape_duplicate",
        "di_edge_duplicate",
        "di_shape_missing",
        "flow_di_missing",
        "di_edge_endpoint_shape_missing",
        "di_edge_source_element_mismatch",
        "di_edge_target_element_mismatch",
        "di_edge_source_not_anchored",
        "di_edge_target_not_anchored",
        "di_edge_intersects_shape",
        "di_edge_route_overlap",
        "di_edge_route_crossing",
        "di_shape_overlap",
    }


def test_each_process_plane_reports_its_own_missing_shape_and_edge() -> None:
    result = validate_bpmn_xml(
        _two_plane_reused_semantic_di_xml(
            include_second_source_shape=False,
            include_second_edge=False,
        ),
        xsd_adapter=_NoopXsdAdapter(),
    )
    missing_shapes = [
        finding.element_refs
        for finding in result.report.findings
        if finding.code == "di_shape_missing"
    ]
    missing_edges = [
        finding.element_refs
        for finding in result.report.findings
        if finding.code == "flow_di_missing"
    ]

    assert missing_shapes == [["xml:source", "xml:plane_two"]]
    assert missing_edges == [["xml:flow", "xml:plane_two"]]


def test_target_namespace_qnames_resolve_across_legacy_local_reference_checks() -> None:
    result = validate_bpmn_xml(_prefixed_local_reference_xml())
    codes = {finding.code for finding in result.report.findings}

    # flowNodeRef, SequenceFlow endpoints, and Activity@default are xsd:IDREF
    # and therefore remain unprefixed in this normative-XSD-valid witness.
    assert "normative_xsd_validation_failed" not in codes
    assert not codes & {
        "xml_typed_reference_unresolved",
        "xml_default_flow_source_mismatch",
        "participant_process_ref_missing",
        "xml_flow_endpoint_missing",
        "lane_flow_node_ref_missing",
        "lane_partition_element_target_unverifiable",
        "boundary_attachment_ref_missing",
        "performer_resource_ref_missing",
        "conversation_participant_refs_invalid",
        "conversation_link_endpoint_kinds_invalid",
        "di_shape_outside_plane_scope",
        "di_lane_outside_container",
        "di_element_outside_container",
        "di_boundary_event_detached",
        "di_boundary_event_not_on_perimeter",
        "di_boundary_event_overlap_invalid",
        "di_shape_overlap",
        "di_edge_endpoint_shape_missing",
        "di_edge_source_element_mismatch",
        "di_edge_target_element_mismatch",
    }
    assert result.report.valid is True


def test_event_owned_data_io_associations_follow_catch_throw_direction_rules() -> None:
    result = validate_bpmn_xml(_event_owned_data_association_xml())
    codes = {finding.code for finding in result.report.findings}

    assert "normative_xsd_validation_failed" not in codes
    assert not codes & {
        "xml_data_association_endpoint_missing",
        "xml_data_association_itemaware_invalid",
    }
    assert result.report.valid is True


def test_explicit_flow_node_associations_accept_prefixed_qname_aliases() -> None:
    result = validate_bpmn_xml(_explicit_flow_node_association_xml())
    codes = {finding.code for finding in result.report.findings}

    assert "normative_xsd_validation_failed" not in codes
    assert "xml_flow_node_outgoing_source_mismatch" not in codes
    assert "xml_flow_node_incoming_target_mismatch" not in codes
    assert result.report.valid is True


def test_explicit_flow_node_association_direction_mismatches_are_errors() -> None:
    outgoing_result = validate_bpmn_xml(
        _explicit_flow_node_association_xml(inconsistent_outgoing=True),
    )
    incoming_result = validate_bpmn_xml(
        _explicit_flow_node_association_xml(inconsistent_incoming=True),
    )

    outgoing = [
        finding
        for finding in outgoing_result.report.findings
        if finding.code == "xml_flow_node_outgoing_source_mismatch"
    ]
    incoming = [
        finding
        for finding in incoming_result.report.findings
        if finding.code == "xml_flow_node_incoming_target_mismatch"
    ]
    assert len(outgoing) == 1
    assert outgoing[0].severity == "error"
    assert outgoing[0].element_refs == ["xml:Start", "xml:F2", "xml:Task"]
    assert len(incoming) == 1
    assert incoming[0].severity == "error"
    assert incoming[0].element_refs == ["xml:End", "xml:F1", "xml:Task"]


def test_dense_invalid_routes_have_a_global_candidate_work_budget() -> None:
    started = perf_counter()
    result = validate_bpmn_xml(
        _dense_route_xml(650),
        xsd_adapter=_NoopXsdAdapter(),
    )
    elapsed = perf_counter() - started

    overlaps = [
        finding
        for finding in result.report.findings
        if finding.code == "di_edge_route_overlap"
    ]
    summaries = [
        finding
        for finding in result.report.findings
        if finding.code == "di_collision_findings_truncated"
    ]
    assert len(overlaps) == MAX_DI_COLLISION_FINDINGS_PER_CODE
    assert len({tuple(finding.element_refs) for finding in overlaps}) == len(overlaps)
    assert len(summaries) == 1
    assert "finding-code:di_edge_route_overlap" in summaries[0].element_refs
    assert (
        f"route-candidate-budget:{MAX_DI_ROUTE_RELATION_CANDIDATE_WORK}"
        in summaries[0].element_refs
    )
    assert elapsed < 4.0, f"dense invalid route validation took {elapsed:.2f}s"


def test_near_limit_dense_diagonal_routes_fail_closed_with_bounded_diagnostics() -> None:
    xml = _dense_diagonal_route_xml(route_count=8000, target_bytes=1_900_000)

    started = perf_counter()
    result = validate_bpmn_xml(xml, xsd_adapter=_NoopXsdAdapter())
    elapsed = perf_counter() - started

    non_orthogonal = [
        finding
        for finding in result.report.findings
        if finding.code == "di_route_not_orthogonal"
    ]
    budget_errors = [
        finding
        for finding in result.report.findings
        if finding.code == "di_collision_analysis_budget_exceeded"
    ]
    summaries = [
        finding
        for finding in result.report.findings
        if finding.code == "di_collision_findings_truncated"
    ]
    assert len(non_orthogonal) == MAX_DI_COLLISION_FINDINGS_PER_CODE
    assert len({tuple(finding.element_refs) for finding in non_orthogonal}) == len(
        non_orthogonal,
    )
    assert len(budget_errors) == 1
    assert budget_errors[0].severity == "error"
    assert len(summaries) == 1
    assert "finding-code:di_route_not_orthogonal" in summaries[0].element_refs
    assert (
        f"route-candidate-budget:{MAX_DI_ROUTE_RELATION_CANDIDATE_WORK}"
        in summaries[0].element_refs
    )
    assert len(result.report.findings) <= MAX_DI_COLLISION_FINDINGS_PER_CODE + 4
    assert elapsed < 5.0, f"dense diagonal route validation took {elapsed:.2f}s"


def test_near_source_limit_sparse_di_collision_validation_stays_linearithmic() -> None:
    xml = _large_sparse_routing_xml(route_count=2800, target_bytes=1_950_000)

    started = perf_counter()
    result = validate_bpmn_xml(xml, xsd_adapter=_NoopXsdAdapter())
    elapsed = perf_counter() - started

    collision_codes = {
        "di_shape_overlap",
        "di_shape_intersects_label",
        "di_label_overlap",
        "di_edge_intersects_label",
        "di_edge_intersects_shape",
        "di_edge_route_overlap",
        "di_edge_route_crossing",
    }
    counts = Counter(
        finding.code
        for finding in result.report.findings
        if finding.code in collision_codes
    )
    assert counts == Counter()
    assert result.report.valid is True
    assert result.parsed_element_count >= 25_000
    # This is deliberately generous for shared CI runners while still catching
    # reintroduction of the former tens-of-millions plane-local nested loops.
    assert elapsed < 5.0, f"near-limit DI validation took {elapsed:.2f}s"
