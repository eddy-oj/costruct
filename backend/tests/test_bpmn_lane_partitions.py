from __future__ import annotations

from dataclasses import replace
from xml.etree import ElementTree

from app.bpmn.layout import layout_document
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.validator import CanvasNodeSnapshot, validate_canvas_state, validate_document
from app.bpmn.xml_codec import serialize_bpmn_document
from app.bpmn.xml_validation import validate_bpmn_xml


BPMN_DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
OMG_DC_NS = "http://www.omg.org/spec/DD/20100524/DC"


def _partition_document() -> BpmnProcessDocument:
    return BpmnProcessDocument.model_validate({
        "process": {"key": "partition", "name": "Lane partitions"},
        "lanes": [
            {"key": "outer-a", "name": "Outer A", "order": 0},
            {"key": "child-a", "name": "Child A", "parent_lane_key": "outer-a", "order": 0},
            {"key": "child-b", "name": "Child B", "parent_lane_key": "outer-a", "order": 1},
            {"key": "outer-b", "name": "Outer B", "order": 1},
        ],
        "nodes": [
            {"key": "work", "node_type": "bpmnTask", "name": "Work", "lane_key": "child-a"},
        ],
        "lane_inference": {"enabled": False},
    })


def _shape_bounds(root: ElementTree.Element, shape_id: str) -> ElementTree.Element:
    shape = next(
        item
        for item in root.findall(f".//{{{BPMN_DI_NS}}}BPMNShape")
        if item.attrib.get("id") == shape_id
    )
    bounds = shape.find(f"{{{OMG_DC_NS}}}Bounds")
    assert bounds is not None
    return bounds


def _codes(result) -> set[str]:
    return {finding.code for finding in result.report.findings}


def _assert_official_xsd_valid(result) -> None:
    assert result.xsd_validation_performed is True
    assert "normative_xsd_validation_failed" not in _codes(result)


def _canonical_xml():
    document = _partition_document()
    canonical = serialize_bpmn_document(document, layout_document(document))
    return document, canonical, ElementTree.fromstring(canonical.xml)


def test_xml_di_rejects_identical_sibling_lane_bounds_while_remaining_xsd_valid():
    _, canonical, root = _canonical_xml()
    first = _shape_bounds(root, canonical.element_ids["shape:outer-a"])
    second = _shape_bounds(root, canonical.element_ids["shape:outer-b"])
    second.attrib.update(first.attrib)

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))

    _assert_official_xsd_valid(result)
    assert result.report.valid is False
    assert "di_sibling_lane_overlap" in _codes(result)


def test_xml_di_warns_about_meaningful_gap_in_nested_child_lane_set():
    _, canonical, root = _canonical_xml()
    first = _shape_bounds(root, canonical.element_ids["shape:child-a"])
    second = _shape_bounds(root, canonical.element_ids["shape:child-b"])
    first.set("y", str(float(first.attrib["y"]) - 8.0))
    second.set("y", str(float(second.attrib["y"]) + 8.0))

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))

    _assert_official_xsd_valid(result)
    assert result.report.valid is True
    assert any(f.code == "di_sibling_lane_partition_gap" and f.severity == "warning" for f in result.report.findings)


def test_xml_di_allows_sibling_lane_boundary_contact():
    _, canonical, root = _canonical_xml()
    first = _shape_bounds(root, canonical.element_ids["shape:outer-a"])
    second = _shape_bounds(root, canonical.element_ids["shape:outer-b"])
    second.set("y", str(float(first.attrib["y"]) + float(first.attrib["height"])))

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))

    _assert_official_xsd_valid(result)
    assert "di_sibling_lane_overlap" not in _codes(result)
    assert "di_sibling_lane_partition_gap" not in _codes(result)


def _standard_lane_xml(
    lane_sets: str,
    *,
    root_elements: str = "",
    namespace_attributes: str = "",
    imports: str = "",
    lane_one_bounds: tuple[float, float, float, float] = (0, 0, 400, 150),
    lane_two_bounds: tuple[float, float, float, float] = (0, 166, 400, 150),
    task_bounds: tuple[float, float, float, float] = (100, 40, 100, 60),
) -> str:
    def bounds(values: tuple[float, float, float, float]) -> str:
        x, y, width, height = values
        return f'x="{x}" y="{y}" width="{width}" height="{height}"'

    return f'''<bpmn:definitions
      xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
      xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
      xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
      xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
      {namespace_attributes} id="Definitions" targetNamespace="urn:lane-partitions">
      {imports}{root_elements}
      <bpmn:process id="Process">
        {lane_sets}
        <bpmn:task id="Task" name="Task" />
      </bpmn:process>
      <bpmndi:BPMNDiagram id="Diagram">
        <bpmndi:BPMNPlane id="Plane" bpmnElement="Process">
          <bpmndi:BPMNShape id="Shape_Lane_1" bpmnElement="Lane_1">
            <dc:Bounds {bounds(lane_one_bounds)} />
          </bpmndi:BPMNShape>
          <bpmndi:BPMNShape id="Shape_Lane_2" bpmnElement="Lane_2">
            <dc:Bounds {bounds(lane_two_bounds)} />
          </bpmndi:BPMNShape>
          <bpmndi:BPMNShape id="Shape_Task" bpmnElement="Task">
            <dc:Bounds {bounds(task_bounds)} />
          </bpmndi:BPMNShape>
        </bpmndi:BPMNPlane>
      </bpmndi:BPMNDiagram>
    </bpmn:definitions>'''


def test_xml_allows_same_flow_node_in_distinct_independent_top_level_lane_sets():
    xml = _standard_lane_xml(
        '''<bpmn:laneSet id="LaneSet_1">
             <bpmn:lane id="Lane_1"><bpmn:flowNodeRef>Task</bpmn:flowNodeRef></bpmn:lane>
           </bpmn:laneSet>
           <bpmn:laneSet id="LaneSet_2">
             <bpmn:lane id="Lane_2"><bpmn:flowNodeRef>Task</bpmn:flowNodeRef></bpmn:lane>
           </bpmn:laneSet>''',
        lane_two_bounds=(0, 0, 400, 150),
    )

    result = validate_bpmn_xml(xml)

    _assert_official_xsd_valid(result)
    assert result.report.valid is True
    assert "lane_flow_node_multiple_partition_membership" not in _codes(result)


def test_xml_rejects_flow_node_membership_in_parent_and_nested_lane_partition():
    xml = _standard_lane_xml(
        '''<bpmn:laneSet id="LaneSet">
             <bpmn:lane id="Lane_1">
               <bpmn:flowNodeRef>Task</bpmn:flowNodeRef>
               <bpmn:childLaneSet id="ChildLaneSet">
                 <bpmn:lane id="Lane_2"><bpmn:flowNodeRef>Task</bpmn:flowNodeRef></bpmn:lane>
               </bpmn:childLaneSet>
             </bpmn:lane>
           </bpmn:laneSet>''',
        lane_one_bounds=(0, 0, 400, 332),
        lane_two_bounds=(16, 166, 368, 150),
        task_bounds=(100, 200, 100, 60),
    )

    result = validate_bpmn_xml(xml)

    _assert_official_xsd_valid(result)
    errors = {finding.code for finding in result.report.findings if finding.severity == "error"}
    assert errors == {"lane_flow_node_multiple_partition_membership"}


def _partition_reference_lane_set(first_reference: str, second_reference: str) -> str:
    return f'''<bpmn:laneSet id="LaneSet">
      <bpmn:lane id="Lane_1" partitionElementRef="{first_reference}">
        <bpmn:flowNodeRef>Task</bpmn:flowNodeRef>
      </bpmn:lane>
      <bpmn:lane id="Lane_2" partitionElementRef="{second_reference}" />
    </bpmn:laneSet>'''


def test_xml_lane_set_requires_distinct_partition_element_instances():
    xml = _standard_lane_xml(
        _partition_reference_lane_set("Resource_1", "Resource_1"),
        root_elements='<bpmn:resource id="Resource_1" name="Resource 1" />',
    )

    result = validate_bpmn_xml(xml)

    _assert_official_xsd_valid(result)
    assert "lane_partition_element_duplicate" in _codes(result)


def test_xml_lane_set_detects_inline_and_reference_to_same_partition_instance():
    xml = _standard_lane_xml(
        '''<bpmn:laneSet id="LaneSet">
          <bpmn:lane id="Lane_1">
            <bpmn:partitionElement id="Partition_1" xsi:type="bpmn:tResource" name="Resource 1" />
            <bpmn:flowNodeRef>Task</bpmn:flowNodeRef>
          </bpmn:lane>
          <bpmn:lane id="Lane_2" partitionElementRef="Partition_1" />
        </bpmn:laneSet>''',
        namespace_attributes='xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
    )

    result = validate_bpmn_xml(xml)

    _assert_official_xsd_valid(result)
    assert "lane_partition_element_duplicate" in _codes(result)


def test_xml_lane_set_requires_one_partition_element_metamodel_type():
    xml = _standard_lane_xml(
        _partition_reference_lane_set("Resource_1", "Message_1"),
        root_elements='''<bpmn:resource id="Resource_1" name="Resource 1" />
          <bpmn:message id="Message_1" name="Message 1" />''',
    )

    result = validate_bpmn_xml(xml)

    _assert_official_xsd_valid(result)
    assert "lane_partition_element_type_mismatch" in _codes(result)


def test_xml_lane_partition_targets_fail_closed_when_imported_or_unknown():
    imported = _standard_lane_xml(
        _partition_reference_lane_set("external:Resource_1", "external:Resource_2"),
        namespace_attributes='xmlns:external="urn:external-partitions"',
        imports='''<bpmn:import namespace="urn:external-partitions" location="external.bpmn"
          importType="http://www.omg.org/spec/BPMN/20100524/MODEL" />''',
    )
    unknown = _standard_lane_xml(
        _partition_reference_lane_set("Missing_1", "Missing_2"),
    )

    imported_result = validate_bpmn_xml(imported)
    unknown_result = validate_bpmn_xml(unknown)

    _assert_official_xsd_valid(imported_result)
    _assert_official_xsd_valid(unknown_result)
    assert "lane_partition_element_target_unverifiable" in _codes(imported_result)
    assert "lane_partition_element_target_unverifiable" in _codes(unknown_result)


def _canvas_state(document: BpmnProcessDocument) -> dict[str, CanvasNodeSnapshot]:
    layout = layout_document(document)
    node_types = {node.key: node.node_type for node in document.nodes}
    return {
        key: CanvasNodeSnapshot(
            id=key,
            semantic_key=key,
            node_type=(
                "bpmnContainer"
                if key == document.process.key
                else node_types.get(key, "bpmnLane")
            ),
            parent_id=geometry.parent_key,
            process_id=document.process.key,
            lane_id=geometry.lane_key,
            x=geometry.x,
            y=geometry.y,
            width=geometry.width,
            height=geometry.height,
        )
        for key, geometry in layout.nodes.items()
    }


def test_canvas_warns_about_overlapping_and_nested_gapped_sibling_lane_partitions():
    document = _partition_document()
    baseline = _canvas_state(document)
    assert validate_canvas_state(
        document, process_id=document.process.key, nodes=baseline, edges={},
    ).valid is True

    overlapping = dict(baseline)
    first = overlapping["outer-a"]
    overlapping["outer-b"] = replace(
        overlapping["outer-b"],
        x=first.x,
        y=first.y,
        width=first.width,
        height=first.height,
    )
    overlap_report = validate_canvas_state(
        document, process_id=document.process.key, nodes=overlapping, edges={},
    )
    assert overlap_report.valid is True
    assert any(f.code == "sibling_lane_overlap" and f.severity == "warning" for f in overlap_report.findings)

    gapped = dict(baseline)
    gapped["child-a"] = replace(gapped["child-a"], y=gapped["child-a"].y - 8.0)
    gapped["child-b"] = replace(gapped["child-b"], y=gapped["child-b"].y + 8.0)
    gap_report = validate_canvas_state(
        document, process_id=document.process.key, nodes=gapped, edges={},
    )
    assert gap_report.valid is True
    assert any(f.code == "sibling_lane_partition_gap" and f.severity == "warning" for f in gap_report.findings)


def test_canvas_allows_sibling_lane_boundary_contact():
    document = _partition_document()
    nodes = _canvas_state(document)
    first = nodes["outer-a"]
    nodes["outer-b"] = replace(nodes["outer-b"], y=first.y + first.height)

    report = validate_canvas_state(
        document, process_id=document.process.key, nodes=nodes, edges={},
    )

    codes = {finding.code for finding in report.findings}
    assert "sibling_lane_overlap" not in codes
    assert "sibling_lane_partition_gap" not in codes


def test_document_and_canvas_allow_one_flow_node_lane_membership():
    document = _partition_document()
    document_report = validate_document(document)
    canvas_report = validate_canvas_state(
        document,
        process_id=document.process.key,
        nodes=_canvas_state(document),
        edges={},
    )

    assert document_report.valid is True
    assert canvas_report.valid is True
    assert "persisted_flow_node_multiple_lane_membership" not in {
        finding.code for finding in canvas_report.findings
    }


def test_canvas_rejects_same_flow_node_in_parent_and_nested_lane_partition():
    document = _partition_document()
    nodes = _canvas_state(document)
    parent_lane = nodes["outer-a"]
    original = nodes["work"]
    nodes["work-parent-membership"] = replace(
        original,
        id="work-parent-membership",
        parent_id=parent_lane.id,
        lane_id=parent_lane.id,
        x=parent_lane.x + 100,
        y=parent_lane.y + 40,
    )

    report = validate_canvas_state(
        document,
        process_id=document.process.key,
        nodes=nodes,
        edges={},
    )

    errors = {finding.code for finding in report.findings if finding.severity == "error"}
    assert errors == {"persisted_flow_node_multiple_lane_membership"}


def test_parent_lane_with_occupied_child_and_black_box_pool_are_not_reported_empty():
    findings = validate_document(_partition_document()).findings
    empty = {item.element_refs[0] for item in findings if item.code == "empty_lane"}
    assert "lane:outer-a" not in empty
    assert {"lane:child-b", "lane:outer-b"} <= empty

    document = BpmnProcessDocument.model_validate({
        "process": {"key": "cell", "name": "Register a supplier", "primary_participant_name": "Client Cell"},
        "pools": [{"key": "supplier", "name": "Supplier", "black_box": True, "order": 1}],
        "nodes": [{"key": "work", "node_type": "bpmnTask", "name": "Check details"}],
        "lane_inference": {"enabled": False},
    })
    assert "empty_participant" not in {item.code for item in validate_document(document).findings}
