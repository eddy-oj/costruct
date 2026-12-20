"""A connector label that breaks the BPMN document is a clear rejection, not a server error."""
from uuid import UUID

import pytest

from app.bpmn import element_edit
from app.bpmn.normative_authoring_contract import BpmnPublicEditFlowLabelV1
from app.bpmn.normative_authoring_service import _load_authority_state
from app.bpmn.normative_codec import BpmnNormativeDocumentError
from app.bpmn.schemas import BpmnDomainError, BpmnValidationFinding
from app.database import SessionLocal
from app.models import Project
from test_bpmn_normative_authoring_api import _import_definition


async def test_schema_failure_on_connector_label_is_reported_as_invalid_label(client, auth, monkeypatch):
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        stored = await session.get(Project, UUID(project["id"]))
        state = await _load_authority_state(session, project_id=stored.id,
            definition_id=UUID(imported["definition_id"]), board_id=UUID(board["id"]),
            process_id=UUID(imported["process_id"]), lock=False)
    edge_key = next(item.key for item in state.document.flows)
    findings = [
        BpmnValidationFinding(code=f"xsd_{index}", severity="error", message=f"Schema problem {index}")
        for index in range(5)
    ]

    def failing_parse(*_args, **_kwargs):
        raise BpmnNormativeDocumentError(
            "normative_xsd_validation_failed",
            "BPMN XML failed the pinned official OMG BPMN 2.0.2 XSD bundle",
            findings=findings,
        )

    monkeypatch.setattr(element_edit, "parse_bpmn_normative_document", failing_parse)
    with pytest.raises(BpmnDomainError) as raised:
        element_edit.edit_normative_flow_label(
            state.document,
            BpmnPublicEditFlowLabelV1(semantic_edge_key=edge_key, name="Approved"),
            canonical_xml=state.definition.canonical_xml,
        )
    assert raised.value.code == "bpmn_flow_label_invalid"
    message = str(raised.value)
    assert "Schema problem 0" in message and "Schema problem 2" in message
    assert "Schema problem 3" not in message
