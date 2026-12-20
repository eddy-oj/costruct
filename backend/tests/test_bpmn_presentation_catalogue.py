"""Formatting an imported alias must not corrupt pending native authority."""
from uuid import UUID, uuid4

import pytest

from app.database import SessionLocal
from app.models import BpmnDraftBase, ModelObject, Project
from app.bpmn.draft_service import prepare_draft_base, save_draft_operations, materialize_draft_base
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.normative_authoring_contract import BpmnPublicMoveDiShapeV1
from test_bpmn_normative_authoring_api import _import_definition, BASE_XML


@pytest.mark.parametrize("formatting", ["node_font", "node_colour", "edge_colour"])
async def test_bpmn_presentation_preserves_unique_catalogue_identity_and_pending_edits(client, auth, formatting):
    project, board, first = await _import_definition(client, auth)
    response = await client.post(f"/api/v1/projects/{project['id']}/bpmn/import/commit", headers=auth, json={
        "xml": BASE_XML, "destination": {"kind": "current_board", "board_id": board["id"], "expected_board_revision": first["board_revision"]},
        "target": {"kind": "new_process"},
    })
    assert response.status_code == 201, response.text
    imported = response.json()
    async with SessionLocal() as session:
        actor = (await session.get(Project, UUID(project["id"]))).owner_id
        base = await prepare_draft_base(session, project_id=UUID(project["id"]), definition_id=UUID(imported["definition_id"]),
            board_id=UUID(board["id"]), process_id=UUID(imported["process_id"]), user_id=actor)
        state = await load_draft_projection(session, base)
        node = state.nodes_by_key["Activity"]
        row = next(iter(state.edges_by_key.values())) if formatting == "edge_colour" else node
        model_id = row.model_object_id
        model = await session.get(ModelObject, model_id) if model_id else None
        old_name, old_type = (model.name, model.object_type) if model else (None, None)
        if formatting != "edge_colour":
            assert old_name != node.label["text"]  # The second import made a unique catalogue alias.
        base_id, node_id, old_x, old_y = base.id, node.id, node.x, node.y
        old_width, old_height = node.width, node.height
        values = {"style": {**row.style, "stroke": "#aabbcc"}} if formatting == "edge_colour" else (
            {"label": {**row.label, "fontSize": 27}} if formatting == "node_font" else {"style": {**row.style, "fill": "#aabbcc"}})
        move = BpmnPublicMoveDiShapeV1(semantic_node_key="Activity", x=old_x + 40, y=old_y,
            width=old_width, height=old_height, target_lane_key=None)
        saved = await save_draft_operations(session, base=base, user_id=actor, client_request_id="move-before-formatting",
            expected_board_revision=imported["board_revision"], operations=[move])
        await session.commit()
        target_id = row.id
    styled = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "baseRevision": saved["board_revision"], "clientRequestId": str(uuid4()),
        "operations": [{"entity": "edge" if formatting == "edge_colour" else "node", "action": "update", "id": str(target_id), "data": values}],
    })
    assert styled.status_code == 200, styled.text
    async with SessionLocal() as session:
        model = await session.get(ModelObject, model_id) if model_id else None
        if model_id: assert (model.name, model.object_type) == (old_name, old_type)
        base = await session.get(BpmnDraftBase, base_id)
        # A second native move and full validation must accept the legitimate
        # formatting change without weakening the signed projection checks.
        restored = await save_draft_operations(session, base=base, user_id=actor, client_request_id="move-after-formatting",
            expected_board_revision=styled.json()["revision"], operations=[BpmnPublicMoveDiShapeV1(
                semantic_node_key="Activity", x=old_x, y=old_y, width=old_width, height=old_height, target_lane_key=None)])
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=restored["board_revision"])
        assert result["validated"]
        await session.commit()
        final = await load_draft_projection(session, await session.get(BpmnDraftBase, UUID(result["base_id"])))
        changed = final.edges_by_key if formatting == "edge_colour" else final.nodes_by_key
        item = next(value for value in changed.values() if value.id == target_id)
        if formatting == "node_font": assert item.label["fontSize"] == 27
        elif formatting == "node_colour": assert item.style["fill"] == "#aabbcc"
        else: assert item.style["stroke"] == "#aabbcc"
        assert final.nodes_by_key["Activity"].id == node_id
        assert (final.nodes_by_key["Activity"].x, final.nodes_by_key["Activity"].y) == (old_x, old_y)
