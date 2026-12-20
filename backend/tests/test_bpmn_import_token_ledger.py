from __future__ import annotations

from xml.etree import ElementTree

import pytest

from app.bpmn.io_service import preview_bpmn_xml_import
from app.bpmn.normative_codec import (
    BpmnNormativeDocumentError,
    normative_graph_equivalent,
    parse_bpmn_normative_document,
)
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.bpmn.xml_codec import BpmnXmlCodecError


MODEL = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"


def standard_bpmn(
    *,
    definitions_id: str = "",
    process_attributes: str = 'isExecutable="false"',
    middle_element: str = '<bpmn:task id="Task" name="Do work"/>',
    middle_shape_attributes: str = "",
    process_prefix: str = "",
    process_suffix: str = "",
    extra_shapes: str = "",
) -> str:
    return f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" {definitions_id} targetNamespace="urn:ledger">
 <bpmn:process id="Process" name="Ledger process" {process_attributes}>
  {process_prefix}
  <bpmn:startEvent id="Start" name="Start"/>
  {middle_element}
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="Flow1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="Flow2" sourceRef="Task" targetRef="End"/>
  {process_suffix}
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="Process">
  <bpmndi:BPMNShape id="ShapeStart" bpmnElement="Start"><dc:Bounds x="100" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="ShapeTask" bpmnElement="Task" {middle_shape_attributes}><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="ShapeEnd" bpmnElement="End"><dc:Bounds x="400" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  {extra_shapes}
  <bpmndi:BPMNEdge id="Edge1" bpmnElement="Flow1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="Edge2" bpmnElement="Flow2"><di:waypoint x="320" y="138"/><di:waypoint x="400" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _preview_blocked(xml: str, message: str) -> None:
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is False
    assert "bpmn_import_not_lossless" in preview["blocker_codes"]
    assert message in (preview["validation_report"]["parse_error"] or "")


def _preview_preserved(xml: str) -> dict[str, object]:
    source_graph = parse_bpmn_normative_document(xml)
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert normative_graph_equivalent(
        source_graph,
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )
    return preview


def test_bidirectional_ledger_preserves_ids_refs_and_ordered_waypoints() -> None:
    xml = standard_bpmn(definitions_id='id="Definitions"')
    preview = preview_bpmn_xml_import(xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]

    source = ElementTree.fromstring(xml)
    canonical = ElementTree.fromstring(preview["canonical_xml"])
    source_ids = {
        element.attrib["id"]
        for element in source.iter()
        if element.attrib.get("id")
    }
    canonical_ids = {
        element.attrib["id"]
        for element in canonical.iter()
        if element.attrib.get("id")
    }
    assert canonical_ids == source_ids

    edge = next(
        item for item in canonical.iter(f"{{{BPMNDI}}}BPMNEdge")
        if item.attrib["id"] == "Edge1"
    )
    assert edge.attrib["bpmnElement"] == "Flow1"
    assert [
        (float(point.attrib["x"]), float(point.attrib["y"]))
        for point in edge.findall(f"{{{DI}}}waypoint")
    ] == [(136.0, 138.0), (220.0, 138.0)]


def test_omitted_optional_definitions_identity_remains_omitted() -> None:
    preview = preview_bpmn_xml_import(standard_bpmn())
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    canonical = ElementTree.fromstring(preview["canonical_xml"])
    assert "id" not in canonical.attrib


def test_annotation_text_is_typed_without_mutating_source_tokens() -> None:
    xml = standard_bpmn(
        process_suffix=(
            '<bpmn:textAnnotation id="Annotation"><bpmn:text>Review note</bpmn:text>'
            '</bpmn:textAnnotation>'
        ),
        extra_shapes=(
            '<bpmndi:BPMNShape id="ShapeAnnotation" bpmnElement="Annotation">'
            '<dc:Bounds x="500" y="220" width="120" height="60"/>'
            '</bpmndi:BPMNShape>'
        ),
    )
    preview = preview_bpmn_xml_import(xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert '<bpmn:text>Review note</bpmn:text>' in preview["canonical_xml"]
    assert '<bpmn:textAnnotation id="Annotation" name=' not in preview["canonical_xml"]


@pytest.mark.parametrize(
    ("trigger_attribute", "expected"),
    [
        ("", None),
        ('triggeredByEvent="false"', False),
        ('triggeredByEvent="true"', True),
    ],
)
def test_optional_boolean_presence_is_typed_and_canonicalized_bidirectionally(
    trigger_attribute: str,
    expected: bool | None,
) -> None:
    xml = standard_bpmn(
        middle_element=(
            f'<bpmn:subProcess id="Task" name="Do work" {trigger_attribute}/>'
        ),
        middle_shape_attributes='isExpanded="true"',
    )
    preview = preview_bpmn_xml_import(xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    node = next(item for item in preview["semantic_document"]["nodes"] if item["key"] == "Task")
    assert node["triggered_by_event"] is expected
    canonical = ElementTree.fromstring(preview["canonical_xml"])
    subprocess = next(
        item for item in canonical.iter(f"{{{MODEL}}}subProcess")
        if item.attrib["id"] == "Task"
    )
    if expected is None:
        assert "triggeredByEvent" not in subprocess.attrib
    else:
        assert subprocess.attrib["triggeredByEvent"] == str(expected).lower()


@pytest.mark.parametrize(
    "xml",
    [
        standard_bpmn(
            middle_element=(
                '<bpmn:task id="Task" name="Do work" '
                'isForCompensation="false"/>'
            )
        ),
        standard_bpmn().replace(
            '<bpmn:sequenceFlow id="Flow2" sourceRef="Task" targetRef="End"/>',
            '<bpmn:sequenceFlow id="Flow2" sourceRef="Task" targetRef="End">'
            '<bpmn:conditionExpression>approved</bpmn:conditionExpression>'
            '</bpmn:sequenceFlow>',
        ),
        standard_bpmn().replace(
            '<bpmn:process id="Process" name="Ledger process" isExecutable="false">',
            '<bpmn:process id="Process" name="Ledger process" isExecutable="false">'
            '<bpmn:extensionElements/>',
        ),
    ],
)
def test_normative_occurrence_authority_preserves_previously_unbound_tokens(
    xml: str,
) -> None:
    _preview_preserved(xml)


def test_empty_conditional_expression_remains_fail_closed_in_native_projection() -> None:
    xml = standard_bpmn(
        middle_element=(
            '<bpmn:intermediateCatchEvent id="Task" name="Wait">'
            '<bpmn:conditionalEventDefinition id="Conditional">'
            '<bpmn:condition/></bpmn:conditionalEventDefinition>'
            '</bpmn:intermediateCatchEvent>'
        )
    )
    _preview_blocked(
        xml,
        "conditional event definitions require expression",
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda xml: xml.replace(
                '  <bpmndi:BPMNShape id="ShapeTask" bpmnElement="Task" ><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>\n',
                "",
            ),
            "BPMNShape coverage must be exactly one",
        ),
        (
            lambda xml: xml.replace(
                '  <bpmndi:BPMNEdge id="Edge2" bpmnElement="Flow2"><di:waypoint x="320" y="138"/><di:waypoint x="400" y="138"/></bpmndi:BPMNEdge>\n',
                "",
            ),
            "BPMNEdge coverage must be exactly one",
        ),
    ],
)
def test_di_coverage_rejects_missing_shape_or_edge(mutate, message: str) -> None:
    with pytest.raises(BpmnXmlCodecError, match=message):
        parse_standard_bpmn_document(mutate(standard_bpmn()))


@pytest.mark.parametrize(
    ("mutate", "local_name"),
    [
        (
            lambda xml: xml.replace(
                '<bpmndi:BPMNShape id="ShapeTask"',
                '<bpmndi:BPMNShape',
            ),
            "BPMNShape",
        ),
        (
            lambda xml: xml.replace(
                '<bpmndi:BPMNEdge id="Edge1"',
                '<bpmndi:BPMNEdge',
            ),
            "BPMNEdge",
        ),
    ],
)
def test_di_optional_id_omissions_are_preserved(mutate, local_name: str) -> None:
    xml = mutate(standard_bpmn())
    preview = _preview_preserved(xml)
    root = ElementTree.fromstring(preview["canonical_xml"])
    anonymous = [
        item for item in root.iter(f"{{{BPMNDI}}}{local_name}")
        if "id" not in item.attrib
    ]
    assert len(anonymous) == 1


def _lane_document(lane_refs: str) -> str:
    lane_set = (
        '<bpmn:laneSet id="LaneSet"><bpmn:lane id="Lane" name="Owner">'
        f"{lane_refs}</bpmn:lane></bpmn:laneSet>"
    )
    return standard_bpmn(
        process_prefix=lane_set,
        extra_shapes=(
            '<bpmndi:BPMNShape id="ShapeLane" bpmnElement="Lane" isHorizontal="true">'
            '<dc:Bounds x="76" y="74" width="384" height="128"/>'
            '</bpmndi:BPMNShape>'
        ),
    )


def test_duplicate_lane_reference_occurrence_is_not_overwritten() -> None:
    xml = _lane_document(
        "<bpmn:flowNodeRef>Start</bpmn:flowNodeRef>"
        "<bpmn:flowNodeRef>Task</bpmn:flowNodeRef>"
        "<bpmn:flowNodeRef>Task</bpmn:flowNodeRef>"
        "<bpmn:flowNodeRef>End</bpmn:flowNodeRef>"
    )
    with pytest.raises(BpmnXmlCodecError, match="occurs more than once"):
        parse_standard_bpmn_document(xml)


@pytest.mark.parametrize(
    ("lane_refs", "error_code", "finding_code"),
    [
        (
            "<bpmn:flowNodeRef>Start</bpmn:flowNodeRef>"
            "<bpmn:flowNodeRef>Missing</bpmn:flowNodeRef>"
            "<bpmn:flowNodeRef>End</bpmn:flowNodeRef>",
            "normative_reference_integrity_failed",
            "bpmn_reference_unresolved",
        ),
        (
            "<bpmn:flowNodeRef/>",
            "normative_xsd_validation_failed",
            "normative_xsd_validation_failed",
        ),
    ],
)
def test_invalid_lane_references_fail_at_normative_boundary(
    lane_refs: str,
    error_code: str,
    finding_code: str,
) -> None:
    with pytest.raises(BpmnNormativeDocumentError) as raised:
        parse_standard_bpmn_document(_lane_document(lane_refs))
    assert raised.value.code == error_code
    assert finding_code in {finding.code for finding in raised.value.findings}


def test_optional_event_definition_identity_presence_is_preserved() -> None:
    missing_id = standard_bpmn(
        middle_element=(
            '<bpmn:intermediateCatchEvent id="Task" name="Wait">'
            '<bpmn:timerEventDefinition><bpmn:timeDuration>PT1M</bpmn:timeDuration>'
            '</bpmn:timerEventDefinition></bpmn:intermediateCatchEvent>'
        )
    )
    anonymous_preview = _preview_preserved(missing_id)
    anonymous_root = ElementTree.fromstring(anonymous_preview["canonical_xml"])
    anonymous_definition = next(
        anonymous_root.iter(f"{{{MODEL}}}timerEventDefinition")
    )
    assert "id" not in anonymous_definition.attrib

    with_id = missing_id.replace(
        "<bpmn:timerEventDefinition>",
        '<bpmn:timerEventDefinition id="TimerDefinition">',
    )
    preview = _preview_preserved(with_id)
    assert 'id="TimerDefinition"' in preview["canonical_xml"]
