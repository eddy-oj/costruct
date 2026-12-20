from __future__ import annotations

from app.bpmn.service import _node_style
from app.mcp_content import _bpmn_node_style

# Keep in sync with bpmnNodeDefaults in frontend/src/canvas/bpmn.ts.
ANNOTATION_STYLE = {
    "fill": "#15130e",
    "stroke": "#2647ff",
    "textColor": "#e9e3d6",
    "headerFill": "#15130e",
}


def test_bpmn_annotation_default_text_is_readable_on_its_fill() -> None:
    style = _node_style("bpmnAnnotation")

    assert style == ANNOTATION_STYLE
    assert style["textColor"] != style["fill"]


def test_bpmn_annotation_defaults_match_across_backend_writers() -> None:
    assert _bpmn_node_style("bpmnAnnotation") == _node_style("bpmnAnnotation")


def test_bpmn_task_text_default_is_unchanged() -> None:
    assert _node_style("bpmnTask")["textColor"] == "#15130e"
    assert _bpmn_node_style("bpmnTask")["textColor"] == "#15130e"
