"""Versions must preserve unvalidated drafts, including across restoration."""
from copy import deepcopy
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Board, BpmnDefinition, BpmnDraftBase, BpmnDraftEdit, CanvasNode, ModelObject, ProjectVersion, User
from app.project_versions import create_project_version, reconstruct_version_state, restore_project_state
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_history import SECTION, capture_project_drafts, canonical_history_sections, context_from_state, draft_view_state, unpack_capsule
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_draft_service import save, rename


async def versioned(client, auth, *, title="Unfinished human title", second_editor=False):
    project, board, imported, base_id, actor = await prepared(client, auth, second_editor=second_editor)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node_id = state.nodes_by_key["Activity"].id
        old_label = state.nodes_by_key["Activity"].label["text"]
        saved = await save(session, base, actor, imported["board_revision"], rename(title))
        version = await create_project_version(session, base.project_id, await session.get(User, actor), "Draft recovery checkpoint")
        await session.commit()
        version_id = version.id
    return project, board, imported, base_id, actor, node_id, old_label, saved, version_id


async def test_version_stores_validated_rows_and_independent_draft_recovery(client, auth):
    project, board, imported, base_id, actor, node_id, old_label, saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        version = await session.get(ProjectVersion, version_id)
        state = await reconstruct_version_state(session, version)
        assert state["sections"]["canvas_nodes"][str(node_id)]["label"]["text"] == old_label
        context = context_from_state(state, project_id=UUID(project["id"]))
        assert len(context) == 1
        assert draft_view_state(state, project_id=UUID(project["id"]))["sections"]["canvas_nodes"][str(node_id)]["label"]["text"] == "Unfinished human title"
        assert (await session.get(CanvasNode, node_id)).label["text"] == "Unfinished human title"
    snapshot = await client.get(f"/api/v1/projects/{project['id']}/versions/{version_id}/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.status_code == 200, snapshot.text
    assert next(node for node in snapshot.json()["nodes"] if node["id"] == str(node_id))["label"]["text"] == "Unfinished human title"


async def test_restore_recovers_an_unvalidated_blank_title_and_can_keep_editing(client, auth):
    project, board, imported, base_id, actor, node_id, old_label, saved, version_id = await versioned(client, auth, title="")
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        await save(session, base, actor, saved["board_revision"], rename("A later edit"), request="later-edit")
        previous_revision = (await session.get(Board, base.board_id)).revision
    response = await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore", headers=auth, json={"confirmation": "RESTORE"})
    assert response.status_code == 200, response.text
    safety_id = response.json()["safety_version_id"]
    safety = await client.get(f"/api/v1/projects/{project['id']}/versions/{safety_id}/boards/{board['id']}/snapshot", headers=auth)
    assert safety.status_code == 200, safety.text
    assert next(node for node in safety.json()["nodes"] if node["id"] == str(node_id))["label"]["text"] == "A later edit"
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, node_id)
        assert node.label["text"] == ""
        board_row = await session.get(Board, UUID(board["id"]))
        assert board_row.revision > previous_revision
        latest = await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id == UUID(imported["definition_id"]))
            .order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
        assert latest.pending and latest.base_id != base_id
        base = await session.get(BpmnDraftBase, latest.base_id)
        receipt = await save(session, base, actor, board_row.revision, rename("Recovered and completed"), request="after-restore")
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=receipt["board_revision"])
        await session.commit()
        assert result["validated"]


async def test_a_draft_version_survives_even_after_its_live_journal_is_validated(client, auth):
    project, board, imported, base_id, actor, node_id, old_label, saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
    response = await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore", headers=auth, json={"confirmation": "RESTORE"})
    assert response.status_code == 200, response.text
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, node_id)
        assert node.label["text"] == "Unfinished human title"
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.pending.is_(True))) == 1


async def test_validation_removes_recovery_from_later_sparse_versions(client, auth):
    project, _board, _imported, base_id, actor, _node_id, _old_label, saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
        version = await session.get(ProjectVersion, UUID(result["current_version_id"]))
        state = await reconstruct_version_state(session, version)
        assert not state["sections"].get(SECTION)
        original = await reconstruct_version_state(session, await session.get(ProjectVersion, version_id))
        assert context_from_state(original, project_id=UUID(project["id"]))


@pytest.mark.parametrize("damage", ["signature", "truncate", "scope", "snapshot"])
async def test_tampered_history_cannot_be_replayed(client, auth, damage):
    project, _board, _imported, _base_id, _actor, _node_id, _old_label, _saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        state = await reconstruct_version_state(session, await session.get(ProjectVersion, version_id))
        context = context_from_state(state, project_id=UUID(project["id"]))
        capsule = deepcopy(next(iter(context.values()))[0])
        if damage == "signature":
            capsule["signature"] = "0"*64
        elif damage == "truncate":
            capsule["edits"] = []
        elif damage == "scope":
            capsule["base"]["project_id"] = "wrong-project"
        else:
            capsule["snapshot"] = "broken"
        with pytest.raises(BpmnDomainError):
            unpack_capsule(capsule, project_id=UUID(project["id"]))


async def test_catalogue_names_can_be_reused_while_a_draft_remains_recoverable(client, auth):
    project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        from app.model_objects import create_model_object
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        original_name = state.model_objects_by_id[state.nodes_by_key["Activity"].model_object_id]["name"]
        saved = await save(session, base, actor, imported["board_revision"], rename("Temporary name"))
        unrelated = await create_model_object(session, project_id=base.project_id, object_type="bpmnTask", name=original_name)
        await session.commit()
        assert unrelated.name == original_name
        version = await create_project_version(session, base.project_id, await session.get(User, actor), "Draft and reused name")
        await session.commit()
        version_id = version.id
        await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
    restored = await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore", headers=auth, json={"confirmation": "RESTORE"})
    assert restored.status_code == 200, restored.text
    async with SessionLocal() as session:
        latest = await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id == UUID(imported["definition_id"]))
            .order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
        assert latest.pending
        base = await session.get(BpmnDraftBase, latest.base_id)
        assert (await load_draft_projection(session, base)).nodes_by_key["Activity"].label["text"] == "Temporary name"


async def test_restore_cannot_commit_before_its_drafts_are_replayed(client, auth):
    project, _board, _imported, _base_id, actor, _node_id, _old_label, _saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        state = await reconstruct_version_state(session, await session.get(ProjectVersion, version_id))
        await restore_project_state(session, UUID(project["id"]), state, user_id=actor)
        with pytest.raises(BpmnDomainError, match="Finish restoring"):
            await session.commit()
        await session.rollback()
        assert not session.info.get("bpmn_draft_restores")


async def test_history_is_self_contained_after_live_journal_cleanup(client, auth):
    project, board, _imported, base_id, actor, node_id, _old_label, saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        from sqlalchemy import delete
        base = await session.get(BpmnDraftBase, base_id)
        await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.base_id == base_id))
        await session.delete(base)
        await session.commit()
    response = await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore", headers=auth, json={"confirmation": "RESTORE"})
    assert response.status_code == 200, response.text
    async with SessionLocal() as session:
        assert (await session.get(CanvasNode, node_id)).label["text"] == "Unfinished human title"
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.pending.is_(True))) == 1


async def test_draft_geometry_and_unrelated_colour_survive_history_restore(client, auth):
    project, board, _imported, base_id, actor, node_id, _old_label, saved, first_version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        from app.bpmn.normative_authoring_contract import BpmnPublicMoveDiShapeV1
        base = await session.get(BpmnDraftBase, base_id)
        node = await session.get(CanvasNode, node_id)
        operation = BpmnPublicMoveDiShapeV1(semantic_node_key="Activity", x=node.x+45, y=node.y+35,
            width=node.width, height=node.height)
        await save(session, base, actor, saved["board_revision"], operation, request="history-move")
        node = await session.get(CanvasNode, node_id)
        node.style = {**node.style, "fill": "#345678"}
        second = await create_project_version(session, base.project_id, await session.get(User, actor), "Moved draft")
        await session.commit()
        second_id = second.id
    for version_id in (first_version_id, second_id):
        restored = await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore", headers=auth, json={"confirmation": "RESTORE"})
        assert restored.status_code == 200, restored.text
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, node_id)
        assert node.x == operation.x and node.y == operation.y
        assert node.style["fill"] == "#345678"
        assert node.label["text"] == "Unfinished human title"


async def test_viewers_get_visible_draft_preview_without_raw_recovery_images(client, auth):
    import json
    from app.models import ProjectMembership
    from app.project_versions import filter_version_state_for_user
    from app.security import create_access_token
    project, board, _imported, _base_id, actor, node_id, _old_label, _saved, version_id = await versioned(client, auth, second_editor=True)
    async with SessionLocal() as session:
        member = await session.scalar(select(ProjectMembership).where(ProjectMembership.project_id == UUID(project["id"]), ProjectMembership.user_id == actor))
        member.role = "viewer"
        await session.commit()
        state = await reconstruct_version_state(session, await session.get(ProjectVersion, version_id))
        filtered, _protected = await filter_version_state_for_user(session, UUID(project["id"]), actor, state)
        assert SECTION not in filtered["sections"]
    viewer_auth = {"Authorization": "Bearer "+create_access_token(actor)}
    preview = await client.get(f"/api/v1/projects/{project['id']}/versions/{version_id}/boards/{board['id']}/snapshot", headers=viewer_auth)
    assert preview.status_code == 200, preview.text
    assert next(node for node in preview.json()["nodes"] if node["id"] == str(node_id))["label"]["text"] == "Unfinished human title"
    assert "before_rows" not in json.dumps(preview.json()) and "resolution_signature" not in json.dumps(preview.json())


async def test_version_details_describe_the_visible_draft_change(client, auth):
    from app.project_versions import project_version_detail
    project, _board, _imported, _base_id, _actor, node_id, _old_label, _saved, version_id = await versioned(client, auth)
    async with SessionLocal() as session:
        detail = await project_version_detail(session, UUID(project["id"]), version_id)
        assert all(section["section"] != SECTION for section in detail["sections"])
        nodes = next(section for section in detail["sections"] if section["section"] == "canvas_nodes")
        assert any(node["id"] == str(node_id) and "label" in node["fields"] for node in nodes["updated"])


async def test_an_open_version_batch_cannot_rewrite_a_pending_drafts_validated_baseline(client, auth):
    import inspect
    if "batch_key" not in inspect.signature(create_project_version).parameters:
        pytest.skip("This project stores immutable versions without batch coalescing")
    from app.bpmn.normative_authoring_service import _load_authority_state, commit_normative_operations
    from app.bpmn.normative_authoring_contract import BpmnNormativeMutationRequestV1
    from app.bpmn.draft_service import prepare_draft_base
    project, board, imported, _base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        scope = dict(project_id=UUID(project["id"]), definition_id=UUID(imported["definition_id"]),
            board_id=UUID(board["id"]), process_id=UUID(imported["process_id"]))
        state = await _load_authority_state(session, **scope, lock=True)
        committed = await commit_normative_operations(session, project_id=scope["project_id"], definition_id=scope["definition_id"], user_id=actor,
            request=BpmnNormativeMutationRequestV1(board_id=scope["board_id"], process_id=scope["process_id"],
                client_request_id="open-batch", expected_board_revision=state.board.revision,
                expected_definition_revision=state.definition.revision, expected_graph_sha256=state.graph_sha256,
                version_batch_key="same-editor-batch", operations=[rename("Canonical baseline")]))
        await session.commit()
        baseline_version = committed.result.current_version_id
        base = await prepare_draft_base(session, **scope, user_id=actor)
        first = await save(session, base, actor, committed.result.board_revision, rename("Pending title"), request="pinned-first")
        other = await create_project_version(session, scope["project_id"], await session.get(User, actor), "Other change", batch_key="same-editor-batch")
        await session.commit()
        assert other.id != baseline_version
        final = await save(session, base, actor, first["board_revision"], rename("Still editable"), request="pinned-next")
        assert final["requires_validation"]


async def test_a_converted_node_is_recovered_from_version_history_as_an_unvalidated_draft(client, auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        original = (await load_draft_projection(session, base)).nodes_by_key['Activity']
        node_id, model_id = original.id, original.model_object_id
        first = await save(session, base, actor, imported['board_revision'], BpmnPublicEditElementV1(
            semantic_node_key='Activity', node_type='bpmnGateway', name='Unfinished decision', subtype='parallel'), request='history-conversion')
        version = await create_project_version(session, base.project_id, await session.get(User, actor), 'Saved type draft')
        await session.commit()
        version_id = version.id
        second = await save(session, base, actor, first['board_revision'], rename('Later task'), request='later-task')
        await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=second['board_revision'])
        await session.commit()
    response = await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore", headers=auth, json={'confirmation': 'RESTORE'})
    assert response.status_code == 200, response.text
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, node_id)
        assert node.node_type == 'bpmnGateway' and node.label['text'] == 'Unfinished decision'
        assert node.payload['bpmn_gateway_type'] == 'parallel'
        assert node.model_object_id == model_id
        assert (await session.get(ModelObject, model_id)).object_type == 'bpmnGateway'
        pending = await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id == base.definition_id,
            BpmnDraftEdit.pending.is_(True)).order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
        assert pending is not None
        restored_base = await session.get(BpmnDraftBase, pending.base_id)
        result = await materialize_draft_base(session, base=restored_base, user_id=actor, expected_board_revision=pending.board_revision)
        await session.commit()
        assert result['validated']
        assert 'parallelGateway' in (await session.get(BpmnDefinition, restored_base.definition_id)).canonical_xml
