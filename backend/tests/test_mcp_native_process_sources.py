"""Native editor sources use exact immutable ownership, never a working fallback."""

from copy import deepcopy

import pytest
from test_mcp_process_sources import source_state

from app.mcp_bpmn import MCP_BPMN_MARKER_KEY
from app.mcp_process_sources import version_process_source


def native_source():
    version, state, board, definition = source_state()
    sections = state["sections"]
    saved = sections["bpmn_definitions"][str(definition)]
    model_id = saved["process_model_object_id"]
    model = sections["model_objects"][model_id]
    marker = model["metadata_values"].pop(MCP_BPMN_MARKER_KEY)
    model.update({"id": model_id, "project_id": str(version.project_id), "object_type": "bpmnContainer"})
    model["metadata_values"]["bpmn_semantic_key"] = saved["semantic_document"]["process"]["key"]
    saved["validation_report"] = {
        "semantic_sha256": marker["semanticSha256"],
        "post_validation": {"valid": True}, "xml_validation": {"valid": True},
        "semantic_round_trip": {"passed": True}, "xsd_validation": {"performed": True},
        "di_validation": {"passed": True, "sha256": marker["diagramSha256"]},
    }
    return version, state, board, definition


def test_native_source_is_read_from_the_exact_version_without_fabricating_mcp_ownership():
    version, state, board, definition = native_source()
    before = deepcopy(state)
    result = version_process_source(version, state, board, definition)
    assert result["bpmn_process_key"] == "Process_MCP"
    assert result["project_version_id"] == str(version.id)
    assert result["definition_revision"] == 2
    assert result["source_revalidated"] is True
    assert state == before


@pytest.mark.parametrize("defect", ["foreign-model", "wrong-type", "semantic-owner", "incomplete-report",
    "failed-di", "semantic-digest", "diagram-digest", "partial-managed-marker"])
def test_native_source_refuses_mismatched_ownership_or_missing_saved_proof(defect):
    version, state, board, definition = native_source()
    saved = state["sections"]["bpmn_definitions"][str(definition)]
    model = state["sections"]["model_objects"][saved["process_model_object_id"]]
    if defect == "foreign-model":
        model["project_id"] = str(board)
    elif defect == "wrong-type":
        model["object_type"] = "rectangle"
    elif defect == "semantic-owner":
        model["metadata_values"]["bpmn_semantic_key"] = "Another_process"
    elif defect == "incomplete-report":
        saved["validation_report"].pop("semantic_round_trip")
    elif defect == "failed-di":
        saved["validation_report"]["di_validation"]["passed"] = False
    elif defect == "semantic-digest":
        saved["validation_report"]["semantic_sha256"] = "0" * 64
    elif defect == "diagram-digest":
        saved["validation_report"]["di_validation"]["sha256"] = "0" * 64
    else:
        model["metadata_values"][MCP_BPMN_MARKER_KEY] = {}
    with pytest.raises(ValueError):
        version_process_source(version, state, board, definition)
