from app.bpmn.normative_authoring_contract import (
    BpmnPublicCreatePoolFromLanesV1,
    BpmnPublicDeletePoolV1,
)
from app.bpmn.normative_codec import serialize_bpmn_normative_document
from app.bpmn.pool_deletion import delete_normative_pool
from app.bpmn.pool_from_lanes import create_pool_from_lanes
from app.bpmn.standard_import import parse_standard_bpmn_document, project_bpmn_normative_document
from app.bpmn.xml_validation import validate_bpmn_xml

from test_bpmn_pool_from_lanes import XML, operation


def pooled_document():
    pool_operation = operation()
    pool_operation = pool_operation.model_copy(update={
        "shapes": [shape.model_copy(update={"y": y}) for shape, y in zip(pool_operation.shapes, (600, 620, 670), strict=True)],
    })
    created = create_pool_from_lanes(parse_standard_bpmn_document(XML), pool_operation)
    return project_bpmn_normative_document(created).document


def test_delete_pool_can_keep_lanes_and_content_in_primary_process():
    candidate = delete_normative_pool(
        pooled_document(),
        BpmnPublicDeletePoolV1(semantic_pool_key="NewPool", keep_contents=True),
    )
    projected = project_bpmn_normative_document(candidate).document
    assert all(pool.key != "NewPool" for pool in projected.pools)
    assert next(lane for lane in projected.lanes if lane.key == "LaneA").pool_key is None
    assert any(node.key == "A" and node.lane_key == "LaneA" for node in projected.nodes)
    assert next(flow for flow in projected.flows if flow.key == "Flow").flow_kind == "sequence"
    report = validate_bpmn_xml(serialize_bpmn_normative_document(candidate), normative_authority=True)
    assert not [finding for finding in report.report.findings if finding.severity == "error"], report.report


def test_delete_pool_can_remove_its_complete_subtree():
    candidate = delete_normative_pool(
        pooled_document(),
        BpmnPublicDeletePoolV1(semantic_pool_key="NewPool", keep_contents=False),
    )
    projected = project_bpmn_normative_document(candidate).document
    assert all(pool.key != "NewPool" for pool in projected.pools)
    assert all(lane.key != "LaneA" for lane in projected.lanes)
    assert all(node.key != "A" for node in projected.nodes)
    assert all(flow.key != "Flow" for flow in projected.flows)
    report = validate_bpmn_xml(serialize_bpmn_normative_document(candidate), normative_authority=True)
    assert not [finding for finding in report.report.findings if finding.severity == "error"], report.report
