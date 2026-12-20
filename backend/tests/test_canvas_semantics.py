from copy import deepcopy

import pytest

from app.canvas_semantics import canvas_node_semantics
from app.mcp_architecture import validate_architecture_payload
from app.mcp_exports import inspect_layout, normalize_settings


def node(*, model_object_id=None, payload=None):
    return {"model_object_id": model_object_id, "payload": payload or {}}


def architecture_payload(node_spec):
    return {
        "architecture_key": "architecture",
        "board_name": "Architecture",
        "document_title": "Architecture",
        "document_markdown": "",
        "nodes": [{
            "external_key": "provider",
            "node_type": "icon",
            "label": "Provider Hypervisor",
            "x": 0,
            "y": 0,
            **node_spec,
        }],
        "edges": [],
    }


def test_canvas_node_semantics_fail_closed_for_hybrids():
    assert canvas_node_semantics(node(
        model_object_id="a09a5b2d-1def-4a8e-9e88-7b565f7bec33",
        payload={"canvasStockItem": True},
    )) == "invalid_hybrid"
    assert canvas_node_semantics(node(payload={"canvasStockItem": True})) == "canvas_annotation"
    assert canvas_node_semantics(node(
        model_object_id="a09a5b2d-1def-4a8e-9e88-7b565f7bec33",
        payload={"modelObjectReference": True},
    )) == "model_object_placement"
    assert canvas_node_semantics(node(payload={"modelObjectReference": True})) == "invalid_hybrid"


def test_managed_architecture_requires_explicit_semantic_intent_and_identity():
    with pytest.raises(ValueError, match="semantic_intent is required"):
        validate_architecture_payload(architecture_payload({}))
    with pytest.raises(ValueError, match="requires exactly one"):
        validate_architecture_payload(architecture_payload({
            "semantic_intent": "model_object_placement",
        }))
    with pytest.raises(ValueError, match="forbids model-object identity"):
        validate_architecture_payload(architecture_payload({
            "semantic_intent": "canvas_annotation",
            "model_object_id": "a09a5b2d-1def-4a8e-9e88-7b565f7bec33",
        }))


def test_inspection_reports_hybrid_and_semantic_canvas_endpoint():
    snapshot = {
        "board": {"id": "board", "name": "Architecture", "revision": 1, "camera": {}, "layers": []},
        "nodes": [
            {
                "id": "hybrid", "node_type": "icon", "x": 0, "y": 0, "width": 160, "height": 80,
                "style": {"fill": "#ffffff", "textColor": "#111111"}, "label": {"text": "Provider Hypervisor"},
                "payload": {"canvasStockItem": True}, "model_object_id": "object-a", "parent_node_id": None,
                "layer_index": 0, "lift": 0, "sort_order": 0,
            },
            {
                "id": "annotation", "node_type": "rect", "x": 300, "y": 0, "width": 160, "height": 80,
                "style": {"fill": "#ffffff", "textColor": "#111111"}, "label": {"text": "Note"},
                "payload": {}, "model_object_id": None, "parent_node_id": None,
                "layer_index": 0, "lift": 0, "sort_order": 1,
            },
        ],
        "edges": [{
            "id": "edge", "source_node_id": "hybrid", "target_node_id": "annotation",
            "source": {}, "target": {}, "waypoints": [], "routing": "straight",
            "style": {"semanticRelationship": True}, "label": "depends on", "directed": True,
            "sort_order": 0,
        }],
    }
    report = inspect_layout(deepcopy(snapshot), normalize_settings(), "error")
    codes = {item["findingCode"] for item in report["findings"]}
    assert {
        "canvas_node_masquerading_as_item",
        "model_object_id_on_canvas_annotation",
        "semantic_relationship_uses_canvas_endpoint",
        "context_menu_semantics_mismatch",
    } <= codes
    assert report["counts"]["modelObjectPlacements"] == 0
