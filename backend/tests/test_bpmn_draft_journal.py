"""Draft row writes are durable, scoped and atomic before materialization."""
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Board, BpmnDefinition, BpmnDraftBase, BpmnDraftEdit, CanvasNode, ModelObject, Project, ProjectMembership, ProjectVersion, User
from app.bpmn.schemas import BpmnDomainError
from app.bpmn.normative_authoring_service import _load_authority_state
from app.bpmn.draft_journal import (
    append_verified_draft_rows, canonical_draft_json, load_draft_projection, native_snapshot,
    read_draft_chain, record_verified_draft_base, verify_draft_base, verify_draft_edit,
)
from test_bpmn_normative_authoring_api import _import_definition


async def prepared(client, auth, *, second_editor=False, xml=None):
    project, board, imported = await _import_definition(client, auth, **({"xml":xml} if xml is not None else {}))
    async with SessionLocal() as session:
        stored = await session.get(Project, UUID(project["id"]))
        actor_id = stored.owner_id
        state = await _load_authority_state(session, project_id=stored.id,
            definition_id=UUID(imported["definition_id"]), board_id=UUID(board["id"]),
            process_id=UUID(imported["process_id"]), lock=True)
        base = await record_verified_draft_base(session, state)
        await session.commit()
        base_id = base.id
    if second_editor:
        async with SessionLocal() as session:
            from app.entitlements import ensure_personal_organization
            credentials = {"password_hash": "fixture-with-no-password-login"} if hasattr(User, "password_hash") else {}
            editor = User(email="draft-human@example.com", display_name="Human editor", **credentials)
            session.add(editor)
            await session.flush()
            await ensure_personal_organization(session, editor)
            actor_id = editor.id
            stored = await session.get(Project, UUID(project["id"]))
            if hasattr(stored, "organization_id"):
                from app.models import Organization
                organization = await session.get(Organization, stored.organization_id)
                if hasattr(organization, "plan_key"):
                    organization.plan_key = "enterprise"
                if hasattr(organization, "entitlement_override_plan_key"):
                    organization.entitlement_override_plan_key = "enterprise"
            session.add(ProjectMembership(project_id=stored.id, user_id=actor_id, role="editor"))
            await session.commit()
    return project, board, imported, base_id, actor_id


async def change(session, base, *, name="Human title"):
    import json
    state = await load_draft_projection(session, base)
    snapshot = json.loads(canonical_draft_json(native_snapshot(state)))
    node = state.nodes_by_key["Activity"]
    before = {"nodes": {str(node.id): snapshot["nodes"][str(node.id)]},
              "model_objects": {str(node.model_object_id): snapshot["model_objects"][str(node.model_object_id)]}}
    after = deepcopy(before)
    after["nodes"][str(node.id)]["label"]["text"] = name
    after["nodes"][str(node.id)]["revision"] += 1
    after["model_objects"][str(node.model_object_id)]["name"] = name
    operations = [{"kind": "edit_element", "semantic_node_key": "Activity",
                   "node_type": "bpmnTask", "name": name, "subtype": "task"}]
    return before, after, operations, node.id


async def test_separate_editor_saves_a_durable_draft_and_replays_without_a_second_write(client, auth, monkeypatch):
    project, board, imported, base_id, human = await prepared(client, auth, second_editor=True)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, node_id = await change(session, base)
        definition = await session.get(BpmnDefinition, base.definition_id)
        original_xml = definition.canonical_xml
        count = await session.scalar(select(func.count()).select_from(ProjectVersion))
        from app.bpmn import normative_authoring_service
        def full_graph_forbidden(*args, **kwargs):
            raise AssertionError("A prepared draft must not reload the normative graph")
        monkeypatch.setattr(normative_authoring_service, "_load_authority_state", full_graph_forbidden)
        receipt = await append_verified_draft_rows(session, base=base, user_id=human,
            client_request_id="human-edit", expected_board_revision=imported["board_revision"],
            operations=operations, before_rows=before, after_rows=after)
        await session.commit()
        assert receipt["requires_validation"] is True
        assert receipt["board_revision"] == imported["board_revision"] + 1
        assert definition.canonical_xml == original_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == count
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        restored = await read_draft_chain(session, base=base)
        assert len(restored) == 1 and restored[0].actor_key == str(human)
        assert restored[0].after_rows == after
        node = await session.get(CanvasNode, node_id)
        assert node.label["text"] == "Human title"
        assert (await session.get(ModelObject, node.model_object_id)).name == "Human title"
        replay = await append_verified_draft_rows(session, base=base, user_id=human,
            client_request_id="human-edit", expected_board_revision=imported["board_revision"],
            operations=operations, before_rows=before, after_rows=after)
        assert replay == receipt
        assert (await session.get(Board, base.board_id)).revision == receipt["board_revision"]
        await session.rollback()


@pytest.mark.parametrize("damage", ["before_image", "foreign_board", "cycle", "stale_board"])
async def test_rejected_draft_rolls_back_board_rows_and_journal(client, auth, damage):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, node_id = await change(session, base)
        revision = imported["board_revision"]
        if damage == "before_image":
            before["nodes"][str(node_id)]["label"]["text"] = "Wrong baseline"
        elif damage == "foreign_board":
            after["nodes"][str(node_id)]["board_id"] = str(uuid4())
        elif damage == "cycle":
            after["nodes"][str(node_id)]["parent_node_id"] = str(node_id)
        else:
            revision -= 1
        with pytest.raises(BpmnDomainError):
            await append_verified_draft_rows(session, base=base, user_id=actor,
                client_request_id="invalid-edit", expected_board_revision=revision,
                operations=operations, before_rows=before, after_rows=after)
        await session.rollback()
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(imported["board_id"]))).revision == imported["board_revision"]
        assert (await session.get(CanvasNode, node_id)).label["text"] != "Human title"
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 0


async def test_viewer_cannot_use_the_draft_writer(client, auth):
    project, _board, imported, base_id, actor = await prepared(client, auth, second_editor=True)
    async with SessionLocal() as session:
        membership = await session.scalar(select(ProjectMembership).where(
            ProjectMembership.project_id == UUID(project["id"]), ProjectMembership.user_id == actor))
        membership.role = "viewer"
        await session.commit()
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, _ = await change(session, base)
        with pytest.raises(HTTPException) as denied:
            await append_verified_draft_rows(session, base=base, user_id=actor,
                client_request_id="viewer-edit", expected_board_revision=imported["board_revision"],
                operations=operations, before_rows=before, after_rows=after)
        assert denied.value.status_code == 403
        await session.rollback()


@pytest.mark.parametrize("damage", ["base_signature", "snapshot", "definition", "artifact"])
async def test_corrupt_baseline_is_not_accepted_as_a_draft_authority(client, auth, damage):
    project, board, imported, base_id, _actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        if damage == "base_signature":
            base.graph_sha256 = "0"*64
        elif damage == "snapshot":
            base.snapshot = b'{"changed":true}'
        elif damage == "definition":
            definition = await session.get(BpmnDefinition, base.definition_id)
            definition.canonical_xml += " "
        else:
            from app.models import ProjectVersionArtifact
            artifact = await session.scalar(select(ProjectVersionArtifact).where(
                ProjectVersionArtifact.version_id == base.validated_version_id))
            artifact.payload = bytes(artifact.payload) + b"damage"
        await session.commit()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        with pytest.raises(BpmnDomainError):
            await verify_draft_base(session, base, project_id=UUID(project["id"]),
                definition_id=UUID(imported["definition_id"]), board_id=UUID(board["id"]),
                process_id=UUID(imported["process_id"]))


async def saved_once(client, auth):
    project, board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, node_id = await change(session, base)
        receipt = await append_verified_draft_rows(session, base=base, user_id=actor,
            client_request_id="saved-once", expected_board_revision=imported["board_revision"],
            operations=operations, before_rows=before, after_rows=after)
        await session.commit()
    return project, board, imported, base_id, actor, before, after, operations, node_id, receipt


async def test_pending_draft_blocks_canonical_reads_and_current_xml_export(client, auth):
    project, board, imported, *_rest = await saved_once(client, auth)
    prefix = f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}"
    authority = await client.get(prefix+"/normative/authority", headers=auth,
        params={"board_id": board["id"], "process_id": imported["process_id"], "limit": 1})
    exported = await client.get(prefix+"/export", headers=auth)
    for response in (authority, exported):
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "bpmn_draft_changes_pending"


async def test_an_ordinary_shape_can_still_be_saved_next_to_pending_bpmn_drafts(client, auth):
    _project, board, _imported, _base, _actor, *_data, receipt = await saved_once(client, auth)
    response = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": receipt["board_revision"],
        "operations": [{"entity": "node", "action": "create", "id": str(uuid4()),
            "data": {"node_type": "rectangle", "x": 1200, "y": 800,
                     "label": {"text": "Ordinary editable note"}, "payload": {}, "style": {}}}]})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("damage", ["operation", "before_image", "completion", "signature"])
async def test_a_tampered_draft_chain_is_rejected(client, auth, damage):
    _project, _board, _imported, base_id, *_rest = await saved_once(client, auth)
    async with SessionLocal() as session:
        edit = await session.scalar(select(BpmnDraftEdit))
        if damage == "operation":
            edit.operations = [{"kind": "edit_element", "name": "Forged"}]
        elif damage == "before_image":
            edit.before_rows = {}
        elif damage == "completion":
            edit.pending = False
        else:
            edit.signature = "0"*64
        await session.commit()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        with pytest.raises(BpmnDomainError):
            await read_draft_chain(session, base=base)


async def test_journal_failure_cannot_leave_a_saved_canvas_without_its_recovery_record(client, auth, monkeypatch):
    _project, board, imported, base_id, actor = await prepared(client, auth)
    from app.bpmn import draft_journal
    def storage_failure(_edit):
        raise RuntimeError("Simulated journal failure after native row flush")
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, node_id = await change(session, base)
        monkeypatch.setattr(draft_journal, "sign_draft_edit", storage_failure)
        with pytest.raises(RuntimeError):
            await append_verified_draft_rows(session, base=base, user_id=actor,
                client_request_id="failed-journal", expected_board_revision=imported["board_revision"],
                operations=operations, before_rows=before, after_rows=after)
        await session.rollback()
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(board["id"]))).revision == imported["board_revision"]
        assert (await session.get(CanvasNode, node_id)).label["text"] == before["nodes"][str(node_id)]["label"]["text"]
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 0


async def test_account_link_cleanup_does_not_break_request_idempotency(client, auth):
    _project, _board, imported, base_id, actor, before, after, operations, _node, receipt = await saved_once(client, auth)
    async with SessionLocal() as session:
        edit = await session.scalar(select(BpmnDraftEdit))
        edit.actor_id = None
        await session.commit()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        replay = await append_verified_draft_rows(session, base=base, user_id=actor,
            client_request_id="saved-once", expected_board_revision=imported["board_revision"],
            operations=operations, before_rows=before, after_rows=after)
        assert replay == receipt
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 1


async def test_access_revoked_at_the_writer_boundary_is_rechecked(client, auth, monkeypatch):
    from sqlalchemy import update
    from app import board_revisions
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    original = board_revisions.claim_board_revision
    async def revoke_then_claim(session, **kwargs):
        await session.execute(update(User).where(User.id == actor).values(is_active=False)
                              .execution_options(synchronize_session=False))
        return await original(session, **kwargs)
    monkeypatch.setattr(board_revisions, "claim_board_revision", revoke_then_claim)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, _ = await change(session, base)
        with pytest.raises(HTTPException) as denied:
            await append_verified_draft_rows(session, base=base, user_id=actor,
                client_request_id="revoked-at-claim", expected_board_revision=imported["board_revision"],
                operations=operations, before_rows=before, after_rows=after)
        assert denied.value.status_code == 403
        await session.rollback()
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(imported["board_id"]))).revision == imported["board_revision"]
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 0


async def test_signed_baseline_is_compressed_and_reusable_after_reopening_the_session(client, auth):
    import json
    from app.bpmn.draft_journal import read_draft_snapshot
    _project, _board, _imported, base_id, _ = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        snapshot = await read_draft_snapshot(session, base)
        assert snapshot["nodes"] and snapshot["edges"] and snapshot["model_objects"]
        assert set(snapshot["node_keys"].values()) == set(snapshot["nodes"])
        raw = await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id == base_id))
        assert bytes(raw).startswith(b"BDJ1")
        assert len(raw) < len(canonical_draft_json(snapshot))




async def test_saved_recovery_record_owns_its_images_after_caller_changes_inputs(client, auth):
    _project, _board, imported, base_id, human = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        before, after, operations, node_id = await change(session, base)
        expected_before, expected_after, expected_operations = deepcopy(before), deepcopy(after), deepcopy(operations)
        await append_verified_draft_rows(session, base=base, user_id=human,
            client_request_id="owned-recovery-images", expected_board_revision=imported["board_revision"],
            operations=operations, before_rows=before, after_rows=after)
        before["nodes"][str(node_id)]["label"]["text"] = "Changed caller baseline"
        after["nodes"][str(node_id)]["label"]["text"] = "Changed caller result"
        operations[0]["name"] = "Changed caller intent"
        await session.commit()
    async with SessionLocal() as session:
        chain = await read_draft_chain(session, base=await session.get(BpmnDraftBase, base_id))
        assert chain[0].before_rows == expected_before
        assert chain[0].after_rows == expected_after
        assert chain[0].operations == expected_operations
        assert (await session.get(CanvasNode, node_id)).label["text"] == "Human title"
