from __future__ import annotations

from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.validator import validate_document
from app.bpmn.xml_validation import validate_bpmn_xml


MODEL = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"


def _definitions(body: str, di_body: str) -> str:
    return f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
                  xmlns:dc="{DC}" xmlns:di="{DI}" targetNamespace="urn:scope">
  {body}
  <bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="Plane" bpmnElement="C">
    {di_body}
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _shape(identifier: str, semantic: str, x: int, y: int, width: int, height: int) -> str:
    return (
        f'<bpmndi:BPMNShape id="{identifier}" bpmnElement="{semantic}">'
        f'<dc:Bounds x="{x}" y="{y}" width="{width}" height="{height}"/>'
        '</bpmndi:BPMNShape>'
    )


def _edge(identifier: str, semantic: str, source_shape: str, target_shape: str, points: str) -> str:
    return (
        f'<bpmndi:BPMNEdge id="{identifier}" bpmnElement="{semantic}" '
        f'sourceElement="{source_shape}" targetElement="{target_shape}">{points}</bpmndi:BPMNEdge>'
    )


def test_sequence_flow_cannot_cross_process_or_subprocess_container() -> None:
    xml = _definitions(
        '''
        <bpmn:collaboration id="C">
          <bpmn:participant id="Part1" processRef="P1"/>
          <bpmn:participant id="Part2" processRef="P2"/>
        </bpmn:collaboration>
        <bpmn:process id="P1"><bpmn:task id="A"/><bpmn:sequenceFlow id="F" sourceRef="A" targetRef="B"/></bpmn:process>
        <bpmn:process id="P2"><bpmn:task id="B"/></bpmn:process>
        ''',
        _shape("SP1", "Part1", 0, 0, 400, 200)
        + _shape("SP2", "Part2", 0, 240, 400, 200)
        + _shape("SA", "A", 100, 70, 100, 80)
        + _shape("SB", "B", 100, 310, 100, 80)
        + _edge(
            "EF", "F", "SA", "SB",
            '<di:waypoint x="150" y="150"/><di:waypoint x="150" y="310"/>',
        ),
    )
    result = validate_bpmn_xml(xml)
    assert result.xsd_validation_performed is True
    assert "xml_sequence_flow_container_mismatch" in {
        item.code for item in result.report.findings
    }


def test_process_sequence_flow_may_enter_and_leave_the_subprocess_flow_node() -> None:
    xml = _definitions(
        '''
        <bpmn:collaboration id="C"><bpmn:participant id="Part" processRef="P"/></bpmn:collaboration>
        <bpmn:process id="P">
          <bpmn:startEvent id="Start"/>
          <bpmn:subProcess id="Sub">
            <bpmn:startEvent id="InnerStart"/><bpmn:task id="InnerTask"/><bpmn:endEvent id="InnerEnd"/>
            <bpmn:sequenceFlow id="IF1" sourceRef="InnerStart" targetRef="InnerTask"/>
            <bpmn:sequenceFlow id="IF2" sourceRef="InnerTask" targetRef="InnerEnd"/>
          </bpmn:subProcess>
          <bpmn:endEvent id="End"/>
          <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Sub"/>
          <bpmn:sequenceFlow id="F2" sourceRef="Sub" targetRef="End"/>
        </bpmn:process>
        ''',
        _shape("SPart", "Part", 0, 0, 800, 400)
        + _shape("SStart", "Start", 80, 180, 36, 36)
        + '<bpmndi:BPMNShape id="SSub" bpmnElement="Sub" isExpanded="true"><dc:Bounds x="180" y="80" width="400" height="240"/></bpmndi:BPMNShape>'
        + _shape("SInnerStart", "InnerStart", 220, 180, 36, 36)
        + _shape("SInnerTask", "InnerTask", 330, 158, 100, 80)
        + _shape("SInnerEnd", "InnerEnd", 500, 180, 36, 36)
        + _shape("SEnd", "End", 650, 180, 36, 36)
        + _edge("EF1", "F1", "SStart", "SSub", '<di:waypoint x="116" y="198"/><di:waypoint x="180" y="198"/>')
        + _edge("EF2", "F2", "SSub", "SEnd", '<di:waypoint x="580" y="198"/><di:waypoint x="650" y="198"/>')
        + _edge("EIF1", "IF1", "SInnerStart", "SInnerTask", '<di:waypoint x="256" y="198"/><di:waypoint x="330" y="198"/>')
        + _edge("EIF2", "IF2", "SInnerTask", "SInnerEnd", '<di:waypoint x="430" y="198"/><di:waypoint x="500" y="198"/>'),
    )
    result = validate_bpmn_xml(xml)
    assert result.xsd_validation_performed is True
    assert "xml_sequence_flow_container_mismatch" not in {
        item.code for item in result.report.findings
    }


def test_message_flow_must_cross_distinct_participants() -> None:
    xml = _definitions(
        '''
        <bpmn:collaboration id="C">
          <bpmn:participant id="Part" processRef="P"/>
          <bpmn:messageFlow id="M" sourceRef="A" targetRef="B"/>
        </bpmn:collaboration>
        <bpmn:process id="P"><bpmn:task id="A"/><bpmn:task id="B"/></bpmn:process>
        ''',
        _shape("SP", "Part", 0, 0, 500, 220)
        + _shape("SA", "A", 80, 80, 100, 80)
        + _shape("SB", "B", 300, 80, 100, 80)
        + _edge(
            "EM", "M", "SA", "SB",
            '<di:waypoint x="180" y="120"/><di:waypoint x="300" y="120"/>',
        ),
    )
    result = validate_bpmn_xml(xml)
    assert result.xsd_validation_performed is True
    assert "xml_message_flow_same_participant" in {
        item.code for item in result.report.findings
    }


def _cross_pool_message_xml(source: str, target: str, source_shape: str, target_shape: str) -> str:
    return _definitions(
        f'''
        <bpmn:message id="Message_1"/>
        <bpmn:collaboration id="C">
          <bpmn:participant id="Part1" processRef="P1"/>
          <bpmn:participant id="Part2" processRef="P2"/>
          <bpmn:messageFlow id="M" sourceRef="Source" targetRef="Target"/>
        </bpmn:collaboration>
        <bpmn:process id="P1">{source}</bpmn:process>
        <bpmn:process id="P2">{target}</bpmn:process>
        ''',
        _shape("SP1", "Part1", 0, 0, 400, 200)
        + _shape("SP2", "Part2", 0, 240, 400, 200)
        + source_shape
        + target_shape
        + _edge(
            "EM", "M", "SSource", "STarget",
            '<di:waypoint x="150" y="150"/><di:waypoint x="150" y="310"/>',
        ),
    )


def test_xml_message_flow_rejects_gateway_and_wrong_event_direction_or_marker() -> None:
    gateway = _cross_pool_message_xml(
        '<bpmn:exclusiveGateway id="Source"/>',
        '<bpmn:task id="Target"/>',
        _shape("SSource", "Source", 125, 100, 50, 50),
        _shape("STarget", "Target", 100, 310, 100, 80),
    )
    gateway_codes = {item.code for item in validate_bpmn_xml(gateway).report.findings}
    assert "xml_message_flow_endpoint_kind_invalid" in gateway_codes

    wrong_direction = _cross_pool_message_xml(
        '<bpmn:task id="Source"/>',
        '<bpmn:endEvent id="Target"><bpmn:messageEventDefinition messageRef="Message_1"/></bpmn:endEvent>',
        _shape("SSource", "Source", 100, 70, 100, 80),
        _shape("STarget", "Target", 132, 310, 36, 36),
    )
    direction_codes = {item.code for item in validate_bpmn_xml(wrong_direction).report.findings}
    assert "xml_message_flow_event_direction_invalid" in direction_codes

    wrong_marker = _cross_pool_message_xml(
        '<bpmn:task id="Source"/>',
        '<bpmn:intermediateCatchEvent id="Target"><bpmn:timerEventDefinition><bpmn:timeDuration>PT1M</bpmn:timeDuration></bpmn:timerEventDefinition></bpmn:intermediateCatchEvent>',
        _shape("SSource", "Source", 100, 70, 100, 80),
        _shape("STarget", "Target", 132, 310, 36, 36),
    )
    marker_codes = {item.code for item in validate_bpmn_xml(wrong_marker).report.findings}
    assert "xml_message_flow_event_definition_invalid" in marker_codes


def test_xml_message_flow_accepts_throwing_message_event_to_activity() -> None:
    xml = _cross_pool_message_xml(
        '<bpmn:intermediateThrowEvent id="Source"><bpmn:messageEventDefinition messageRef="Message_1"/></bpmn:intermediateThrowEvent>',
        '<bpmn:task id="Target"/>',
        _shape("SSource", "Source", 132, 114, 36, 36),
        _shape("STarget", "Target", 100, 310, 100, 80),
    )
    result = validate_bpmn_xml(xml)
    assert result.xsd_validation_performed is True
    assert not {item.code for item in result.report.findings} & {
        "xml_message_flow_endpoint_kind_invalid",
        "xml_message_flow_event_direction_invalid",
        "xml_message_flow_event_definition_invalid",
    }


def _native_message_document(source: dict, target: dict) -> BpmnProcessDocument:
    return BpmnProcessDocument.model_validate({
        "process": {"key": "p1", "name": "Sender"},
        "pools": [{"key": "p2", "name": "Receiver"}],
        "nodes": [source, {**target, "pool_key": "p2"}],
        "flows": [{"key": "m", "source_key": source["key"], "target_key": target["key"], "flow_kind": "message"}],
        "lane_inference": {"enabled": False},
    })


def test_native_message_flow_uses_the_same_endpoint_direction_and_kind_matrix() -> None:
    gateway = validate_document(_native_message_document(
        {"key": "source", "name": "Route", "node_type": "bpmnGateway"},
        {"key": "target", "name": "Receive", "node_type": "bpmnTask"},
    ))
    assert "message_flow_endpoint_kind_invalid" in {item.code for item in gateway.findings}

    direction = validate_document(_native_message_document(
        {"key": "source", "name": "Send", "node_type": "bpmnTask"},
        {"key": "target", "name": "End", "node_type": "bpmnEndEvent", "event_definition": "message"},
    ))
    assert "message_flow_event_direction_invalid" in {item.code for item in direction.findings}

    marker = validate_document(_native_message_document(
        {"key": "source", "name": "Send", "node_type": "bpmnTask"},
        {
            "key": "target", "name": "Wait", "node_type": "bpmnIntermediateEvent",
            "event_behavior": "catch", "event_definition": "timer", "event_expression": "PT1M",
        },
    ))
    assert "message_flow_event_definition_invalid" in {item.code for item in marker.findings}

    valid = validate_document(_native_message_document(
        {
            "key": "source", "name": "Send", "node_type": "bpmnIntermediateEvent",
            "event_behavior": "throw", "event_definition": "message",
        },
        {"key": "target", "name": "Receive", "node_type": "bpmnTask"},
    ))
    assert not {item.code for item in valid.findings} & {
        "message_flow_endpoint_kind_invalid",
        "message_flow_event_direction_invalid",
        "message_flow_event_definition_invalid",
    }
