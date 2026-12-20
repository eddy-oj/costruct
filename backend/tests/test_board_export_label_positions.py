from app.mcp_exports import build_scene, normalize_settings
from app.bpmn.export_drawing import build_drawing


def _drawing_for(label):
    snapshot = {
        "board": {"id": "board", "name": "Label positions", "revision": 1, "layers": []},
        "nodes": [{
            "id": "shape", "node_type": "rect", "x": 100, "y": 200,
            "width": 400, "height": 200, "style": {}, "label": label,
            "payload": {}, "layer_index": 0, "sort_order": 0,
        }],
        "edges": [],
    }
    settings = normalize_settings(format="pdf")
    return build_drawing(build_scene(snapshot, settings), settings)


def test_pdf_drawing_preserves_dragged_rectangle_label_position_and_rotation():
    drawing = _drawing_for({
        "text": "Hello world", "anchor": "left", "rotation": -1.5707963267948966,
    })
    label = next(item for item in drawing.items if item.get("kind") == "text")

    assert label["x"] < 130
    assert label["y"] == 305.6
    assert label["rotation"] == -90


def test_pdf_drawing_preserves_toolbar_text_alignment():
    drawing = _drawing_for({
        "text": "Bottom right", "anchor": "inside",
        "textAlign": "right", "verticalAlign": "bottom",
    })
    label = next(item for item in drawing.items if item.get("kind") == "text")

    assert label["x"] == 492
    assert label["y"] == 392
    assert label["anchor"] == "end"
    assert label["rotation"] == 0
