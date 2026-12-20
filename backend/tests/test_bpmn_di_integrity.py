from __future__ import annotations

from app.bpmn.xml_validation import validate_bpmn_xml


def _codes(xml: str) -> set[str]:
    result = validate_bpmn_xml(xml)
    assert result.xsd_validation_performed is True
    return {finding.code for finding in result.report.findings}


def _two_process_planes(*, swap_shapes: bool) -> str:
    first_ref, second_ref = ("task_two", "task_one") if swap_shapes else ("task_one", "task_two")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    targetNamespace="https://costruct.app/test/di-scope">
  <bpmn:process id="process_one" isExecutable="false">
    <bpmn:task id="task_one"/>
  </bpmn:process>
  <bpmn:process id="process_two" isExecutable="false">
    <bpmn:task id="task_two"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram_one">
    <bpmndi:BPMNPlane id="plane_one" bpmnElement="process_one">
      <bpmndi:BPMNShape id="shape_one" bpmnElement="{first_ref}">
        <dc:Bounds x="0" y="0" width="100" height="80"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
  <bpmndi:BPMNDiagram id="diagram_two">
    <bpmndi:BPMNPlane id="plane_two" bpmnElement="process_two">
      <bpmndi:BPMNShape id="shape_two" bpmnElement="{second_ref}">
        <dc:Bounds x="200" y="0" width="100" height="80"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def _three_task_edge(*, obstacle_in_route: bool, mismatched_di_endpoints: bool) -> str:
    obstacle_y = 0 if obstacle_in_route else 180
    source_shape = "shape_c" if mismatched_di_endpoints else "shape_a"
    target_shape = "shape_a" if mismatched_di_endpoints else "shape_b"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    targetNamespace="https://costruct.app/test/di-edge">
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="task_a"/>
    <bpmn:task id="task_b"/>
    <bpmn:task id="task_c"/>
    <bpmn:sequenceFlow id="flow_ab" sourceRef="task_a" targetRef="task_b"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_a" bpmnElement="task_a">
        <dc:Bounds x="0" y="0" width="100" height="100"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_b" bpmnElement="task_b">
        <dc:Bounds x="300" y="0" width="100" height="100"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_c" bpmnElement="task_c">
        <dc:Bounds x="150" y="{obstacle_y}" width="100" height="100"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="edge_ab" bpmnElement="flow_ab"
          sourceElement="{source_shape}" targetElement="{target_shape}">
        <di:waypoint x="100" y="50"/>
        <di:waypoint x="300" y="50"/>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def _process_plane_with_unpictured_global_conversation() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    targetNamespace="https://costruct.app/test/di-unpictured-root">
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="task"/>
  </bpmn:process>
  <bpmn:globalConversation id="global_conversation">
    <bpmn:participant id="participant_one" processRef="process"/>
    <bpmn:participant id="participant_two"/>
    <bpmn:conversation id="conversation">
      <bpmn:participantRef>participant_one</bpmn:participantRef>
      <bpmn:participantRef>participant_two</bpmn:participantRef>
    </bpmn:conversation>
  </bpmn:globalConversation>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape" bpmnElement="task">
        <dc:Bounds x="0" y="0" width="100" height="80"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def test_shapes_cannot_be_swapped_between_process_planes() -> None:
    clean_codes = _codes(_two_process_planes(swap_shapes=False))
    assert "normative_xsd_validation_failed" not in clean_codes
    assert "di_shape_outside_plane_scope" not in clean_codes

    codes = _codes(_two_process_planes(swap_shapes=True))
    assert "di_shape_outside_plane_scope" in codes


def test_edge_di_endpoint_references_must_match_semantic_flow_endpoints() -> None:
    codes = _codes(_three_task_edge(obstacle_in_route=False, mismatched_di_endpoints=True))
    assert "normative_xsd_validation_failed" not in codes
    assert "di_edge_source_element_mismatch" in codes
    assert "di_edge_target_element_mismatch" in codes


def test_edge_segments_cannot_cross_non_endpoint_shapes() -> None:
    clean_codes = _codes(_three_task_edge(obstacle_in_route=False, mismatched_di_endpoints=False))
    assert "normative_xsd_validation_failed" not in clean_codes
    assert "di_edge_intersects_shape" not in clean_codes

    codes = _codes(_three_task_edge(obstacle_in_route=True, mismatched_di_endpoints=False))
    assert "di_edge_intersects_shape" in codes


def test_unpictured_global_root_does_not_inherit_process_plane_di_requirements() -> None:
    codes = _codes(_process_plane_with_unpictured_global_conversation())

    assert "normative_xsd_validation_failed" not in codes
    assert "di_shape_missing" not in codes
    assert "flow_di_missing" not in codes
