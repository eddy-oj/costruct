from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domain_specialists.generic_canvas import (
    GenericCanvasEdge,
    GenericCanvasFolder,
    GenericCanvasNode,
    GenericCanvasPatch,
    GenericCanvasState,
    apply_generic_canvas_patch,
    build_generic_canvas_graph,
    serialize_generic_canvas,
)
from app.domain_specialists.registry import assert_generic_model_object_type


def generic_state(*, reverse: bool = False) -> GenericCanvasState:
    nodes = [
        GenericCanvasNode(key="a", node_type="rect", label="A", order=0),
        GenericCanvasNode(key="b", node_type="circle", label="B", order=1),
    ]
    if reverse:
        nodes.reverse()
    return GenericCanvasState(
        nodes=nodes,
        edges=[GenericCanvasEdge(key="link", source_key="a", target_key="b", directed=True)],
    )


def test_generic_canvas_layout_and_serialization_are_deterministic() -> None:
    first = generic_state()
    second = generic_state(reverse=True)
    assert first.edges[0].routing == "smoothstep"
    assert build_generic_canvas_graph(first).model_dump(mode="json") == build_generic_canvas_graph(second).model_dump(mode="json")
    assert serialize_generic_canvas(first) == serialize_generic_canvas(second)
    positions = [(node.x, node.y) for node in build_generic_canvas_graph(first).nodes]
    assert len(set(positions)) == 2


@pytest.mark.parametrize("object_type", [
    "timeline", "activity", "dbmlTable", "bpmnTask", "organisation_chart", "document",
])
def test_generic_canvas_reserves_specialist_semantic_types(object_type: str) -> None:
    with pytest.raises((ValidationError, ValueError), match="specialised"):
        GenericCanvasNode(key="managed", object_type=object_type, object_name="Managed")
    with pytest.raises(ValueError, match="specialised"):
        assert_generic_model_object_type(object_type)


def test_generic_canvas_rejects_managed_payloads_and_dangling_edges() -> None:
    with pytest.raises(ValidationError, match="visual_group_creation_disabled"):
        GenericCanvasNode(key="legacy-group", payload={"visualGroup": True})
    with pytest.raises(ValidationError, match="reserved"):
        GenericCanvasNode(key="managed", payload={"dbmlDatabaseId": "anything"})
    with pytest.raises(ValidationError, match="specialised semantic type"):
        GenericCanvasNode(key="managed", payload={"semanticType": "timeline"})
    with pytest.raises(ValidationError, match="missing node"):
        GenericCanvasState(
            nodes=[GenericCanvasNode(key="a")],
            edges=[GenericCanvasEdge(key="bad", source_key="a", target_key="missing")],
        )


def test_generic_patch_revalidates_full_state() -> None:
    current = generic_state()
    patch = GenericCanvasPatch(board_id=uuid4(), expected_revision=0, edges=[])
    updated = apply_generic_canvas_patch(current, patch)
    assert updated.nodes == current.nodes
    assert updated.edges == []


def test_generic_canvas_preserves_parent_relationships_separately_from_project_folders() -> None:
    state = GenericCanvasState(
        folders=[GenericCanvasFolder(key="apps", name="Applications", sort_order=2)],
        nodes=[
            GenericCanvasNode(key="visual", node_type="container", label="Visual group"),
            GenericCanvasNode(
                key="portal",
                label="Portal",
                parent_key="visual",
                object_type="application",
                object_name="Portal",
                folder_key="apps",
            ),
        ],
    )

    graph = build_generic_canvas_graph(state)
    portal = next(node for node in graph.nodes if node.key == "portal")
    assert portal.parent_key == "visual"
    assert portal.payload["modelObjectFolderKey"] == "apps"
    assert '"folders"' in serialize_generic_canvas(state)


def test_generic_folder_patch_is_authoritative_and_can_unfile_a_node() -> None:
    object_id = uuid4()
    current = GenericCanvasState(
        folders=[GenericCanvasFolder(key="apps", name="Applications")],
        nodes=[GenericCanvasNode(
            key="portal",
            model_object_id=object_id,
            folder_key="apps",
        )],
    )
    updated = apply_generic_canvas_patch(current, GenericCanvasPatch(
        board_id=uuid4(),
        expected_revision=1,
        folders=[],
        nodes=[GenericCanvasNode(key="portal", model_object_id=object_id, folder_key=None)],
    ))

    assert updated.folders == []
    assert updated.nodes[0].folder_key is None


def test_generic_folder_contract_rejects_missing_and_duplicate_folder_keys() -> None:
    with pytest.raises(ValidationError, match="missing project folder"):
        GenericCanvasState(
            nodes=[GenericCanvasNode(
                key="portal",
                object_type="application",
                object_name="Portal",
                folder_key="missing",
            )],
        )
    with pytest.raises(ValidationError, match="folder keys must be unique"):
        GenericCanvasState(
            folders=[
                GenericCanvasFolder(key="apps", name="Applications"),
                GenericCanvasFolder(key="apps", name="Other"),
            ],
            nodes=[GenericCanvasNode(key="plain")],
        )
