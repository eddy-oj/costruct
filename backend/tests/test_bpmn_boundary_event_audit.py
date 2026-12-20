from uuid import uuid4

from app.bpmn.boundary_event_audit import (
    classify_boundary_events,
    project_to_activity_perimeter,
)
from app.models import BpmnDefinition, CanvasNode


def node(*, board_id, node_type, x, y, width, height, parent_id=None, payload=None, model_object_id=None):
    return CanvasNode(
        id=uuid4(), board_id=board_id, node_type=node_type,
        x=x, y=y, width=width, height=height,
        style={}, label={}, layer_index=0, lift=0, parent_node_id=parent_id,
        locked=False, hidden=False, payload=payload or {}, sort_order=0,
        revision=0, model_object_id=model_object_id,
    )


def fixture(*, event_y=662, attached_key="Task_Execute_P2P_001"):
    board_id = uuid4()
    project_id = uuid4()
    model_object_id = uuid4()
    process = node(board_id=board_id, node_type="bpmnContainer", x=0, y=0, width=900, height=700, model_object_id=model_object_id)
    lane = node(board_id=board_id, node_type="bpmnLane", x=0, y=40, width=900, height=650, parent_id=process.id, payload={"bpmn_semantic_key": "Lane_Main"})
    activity = node(board_id=board_id, node_type="bpmnTask", x=500, y=600, width=250, height=80, parent_id=lane.id, payload={"bpmn_semantic_key": "Task_Execute_P2P_001"})
    event = node(
        board_id=board_id, node_type="bpmnBoundaryEvent", x=546.105555, y=event_y,
        width=36, height=36, parent_id=activity.id,
        payload={
            "bpmn_semantic_key": "Event_Provider_Deadline",
            "bpmn_attached_to_key": attached_key,
            "bpmn_event_definition": "timer",
            "bpmn_cancel_activity": True,
        },
    )
    definition = BpmnDefinition(
        id=uuid4(), project_id=project_id, process_model_object_id=model_object_id,
        standard_version="2.0.2", conformance_class="process_modeling", revision=1,
        semantic_document={"normative_document": {}}, canonical_xml="", validation_report={},
    )
    nodes = {item.id: item for item in (process, lane, activity, event)}
    return board_id, project_id, nodes, event, activity, definition


def test_production_sized_event_is_valid_when_its_centre_straddles_activity_border():
    board_id, project_id, nodes, event, _, definition = fixture()
    items = classify_boundary_events(
        events=[event], nodes=nodes, project_by_board={board_id: project_id},
        definition_by_process_model={definition.process_model_object_id: definition},
    )
    assert items[0].status == "valid"
    assert items[0].projected is None


def test_off_perimeter_event_has_one_unambiguous_governed_projection():
    board_id, project_id, nodes, event, activity, definition = fixture(event_y=620)
    projection = project_to_activity_perimeter(activity, event)
    assert projection.side == "top"
    assert projection.y == 582
    items = classify_boundary_events(
        events=[event], nodes=nodes, project_by_board={board_id: project_id},
        definition_by_process_model={definition.process_model_object_id: definition},
    )
    assert items[0].status == "invalid_geometry"
    assert items[0].projected == projection


def test_attachment_mismatch_is_reported_and_never_planned_as_geometry_repair():
    board_id, project_id, nodes, event, _, definition = fixture(attached_key="Another_Task")
    items = classify_boundary_events(
        events=[event], nodes=nodes, project_by_board={board_id: project_id},
        definition_by_process_model={definition.process_model_object_id: definition},
    )
    assert items[0].status == "attachment_mismatch"
    assert items[0].projected is None
