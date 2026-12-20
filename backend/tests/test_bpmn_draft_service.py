"""Exercise draft compilation through durable save and explicit validation."""
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Board, BpmnDefinition, BpmnDraftBase, BpmnDraftEdit, CanvasNode, ProjectVersion
from app.bpmn.schemas import BpmnDomainError
from app.bpmn.draft_journal import load_draft_projection, read_draft_chain
from app.bpmn.draft_service import prepare_draft_base, save_draft_operations, materialize_draft_base
from app.bpmn.normative_authoring_contract import (
    BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1, BpmnPublicMoveDiShapeV1,
)
from test_bpmn_draft_journal import prepared


def rename(name):
    return BpmnPublicEditElementV1(semantic_node_key="Activity", node_type="bpmnTask", name=name, subtype="task")


async def save(session, base, actor, revision, operation, *, request="typed-human-edit"):
    receipt = await save_draft_operations(session, base=base, user_id=actor,
        client_request_id=request, expected_board_revision=revision, operations=[operation])
    await session.commit()
    return receipt


async def test_typed_title_save_and_validation_survive_separate_sessions(client, auth):
    project, board, imported, base_id, actor = await prepared(client, auth, second_editor=True)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        versions = await session.scalar(select(func.count()).select_from(ProjectVersion))
        saved = await save(session, base, actor, imported["board_revision"], rename("Human saved title"))
        assert saved["requires_validation"]
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions
    async with SessionLocal() as session:
        base = await prepare_draft_base(session, project_id=UUID(project["id"]), definition_id=UUID(imported["definition_id"]),
            board_id=UUID(board["id"]), process_id=UUID(imported["process_id"]), user_id=actor)
        assert base.id == base_id
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
        assert result["validated"] and not result["requires_validation"]
        assert result["base_id"] != str(base_id)
        assert "Human saved title" in (await session.get(BpmnDefinition, base.definition_id)).canonical_xml
        edits = await read_draft_chain(session, base=base)
        assert len(edits) == 1 and not edits[0].pending
        assert str(edits[0].materialized_version_id) == result["current_version_id"]
        # A delayed duplicate request still returns the original save receipt.
        replay = await save_draft_operations(session, base=base, user_id=actor,
            client_request_id="typed-human-edit", expected_board_revision=imported["board_revision"], operations=[rename("Human saved title")])
        assert replay == saved


async def test_blank_interim_label_is_kept_and_final_label_validates(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        first = await save(session, base, actor, imported["board_revision"], rename(""), request="blank-label")
        second = await save(session, base, actor, first["board_revision"], rename("Finished title"), request="finished-label")
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=second["board_revision"])
        await session.commit()
        assert result["validated"]
        assert "Finished title" in (await session.get(BpmnDefinition, base.definition_id)).canonical_xml


async def test_invalid_final_label_retains_native_edit_and_recovery_chain(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        saved = await save(session, base, actor, imported["board_revision"], rename(""))
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        with pytest.raises(BpmnDomainError, match="Enter a name"):
            await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key["Activity"].label["text"] == ""
        assert (await session.get(Board, base.board_id)).revision == saved["board_revision"]
        assert all(edit.pending for edit in await read_draft_chain(session, base=base))


async def test_a_moved_task_and_connected_routes_validate_together(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node = state.nodes_by_key["Activity"]
        operation = BpmnPublicMoveDiShapeV1(semantic_node_key="Activity", x=node.x+60, y=node.y+30,
                                           width=node.width, height=node.height)
        saved = await save(session, base, actor, imported["board_revision"], operation)
        assert saved["changed_edges"]
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
        assert result["validated"]
        final = await session.get(CanvasNode, node.id)
        assert final.x == operation.x and final.y == operation.y
        assert final.revision > saved["changed_nodes"][0]["revision"]


async def test_connector_label_validates_without_losing_the_draft(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        key = next(iter(state.edges_by_key))
        saved = await save(session, base, actor, imported["board_revision"], BpmnPublicEditFlowLabelV1(semantic_edge_key=key, name="Approved"))
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
        assert result["validated"] and result["changed_edges"][0]["label"] == "Approved"




async def test_repeated_request_with_different_intent_is_rejected(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        await save(session, base, actor, imported["board_revision"], rename("First"))
        with pytest.raises(BpmnDomainError) as error:
            await save_draft_operations(session, base=base, user_id=actor,
                client_request_id="typed-human-edit", expected_board_revision=imported["board_revision"], operations=[rename("Other")])
        assert error.value.code == "bpmn_idempotency_key_reused"


async def test_failure_after_an_earlier_canonical_write_restores_all_drafts(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        edge_key = next(iter(state.edges_by_key))
        first = await save(session, base, actor, imported["board_revision"],
            BpmnPublicEditFlowLabelV1(semantic_edge_key=edge_key, name="Saved before validation"), request="first-flow")
        second = await save(session, base, actor, first["board_revision"], rename(""), request="invalid-last-label")
        version_count = await session.scalar(select(func.count()).select_from(ProjectVersion))
        definition = await session.get(BpmnDefinition, base.definition_id)
        original_xml = definition.canonical_xml
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        with pytest.raises(BpmnDomainError):
            await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=second["board_revision"])
        await session.commit()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        assert (await session.get(BpmnDefinition, base.definition_id)).canonical_xml == original_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == version_count
        assert (await session.get(Board, base.board_id)).revision == second["board_revision"]
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key["Activity"].label["text"] == ""
        assert state.edges_by_key[edge_key].label == "Saved before validation"
        assert len(await read_draft_chain(session, base=base)) == 2
        assert all(edit.pending for edit in await read_draft_chain(session, base=base))


async def test_validation_preserves_an_unrelated_colour_change(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node_id = state.nodes_by_key["Activity"].id
        saved = await save(session, base, actor, imported["board_revision"], rename("Final title"))
        node = await session.get(CanvasNode, node_id)
        node.style = {**node.style, "fill": "#123456"}
        await session.commit()
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
        assert result["validated"]
        assert (await session.get(CanvasNode, node_id)).style["fill"] == "#123456"


async def test_two_draft_writes_advance_a_verifiable_chain(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        first = await save(session, base, actor, imported["board_revision"], rename("First"), request="chain-first")
        await save(session, base, actor, first["board_revision"], rename("Second"), request="chain-second")
        chain = await read_draft_chain(session, base=base)
        assert chain[1].previous_signature == chain[0].signature
        assert chain[1].before_rows == chain[0].after_rows


async def test_deleting_a_predecessor_is_detected(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        first = await save(session, base, actor, imported["board_revision"], rename("First"), request="chain-first")
        await save(session, base, actor, first["board_revision"], rename("Second"), request="chain-second")
        chain = await read_draft_chain(session, base=base)
        await session.delete(chain[0])
        await session.commit()
        with pytest.raises(BpmnDomainError, match="sequence is incomplete"):
            await read_draft_chain(session, base=base)


async def test_repeated_drags_do_not_accumulate_generated_route_anchors(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node = state.nodes_by_key["Activity"]
        revision = imported["board_revision"]
        for index in range(15):
            receipt = await save(session, base, actor, revision, BpmnPublicMoveDiShapeV1(
                semantic_node_key="Activity", x=node.x+10*(index+1), y=node.y+10*(index+1),
                width=node.width, height=node.height), request=f"repeated-drag-{index}")
            revision = receipt["board_revision"]
            assert all(len(edge["waypoints"]) <= 4 for edge in receipt["changed_edges"])


async def test_same_batch_labels_can_repeat_without_catalogue_name_collisions(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        saved = await save_draft_operations(session, base=base, user_id=actor,
            client_request_id="repeated-labels", expected_board_revision=imported["board_revision"], operations=[
                rename("Shared title"), BpmnPublicEditElementV1(semantic_node_key="Start", node_type="bpmnStartEvent", name="Shared title")])
        await session.commit()
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key["Activity"].label["text"] == state.nodes_by_key["Start"].label["text"] == "Shared title"
        names = [state.model_objects_by_id[state.nodes_by_key[key].model_object_id]["name"] for key in ("Activity", "Start")]
        assert len(set(names)) == 2
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved["board_revision"])
        await session.commit()
        assert result["validated"]


async def test_a_storage_side_effect_cannot_be_acknowledged_as_the_requested_edit(client, auth):
    from sqlalchemy import text
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node_id = state.nodes_by_key["Activity"].id
        original_label = state.nodes_by_key["Activity"].label["text"]
        await session.execute(text(f"""CREATE TRIGGER alter_stored_draft_label AFTER UPDATE OF label ON canvas_nodes
            WHEN NEW.id = '{node_id.hex}' BEGIN
            UPDATE canvas_nodes SET label = json_set(NEW.label, '$.text', 'Unexpected stored value') WHERE id = NEW.id;
            END"""))
        await session.commit()
        with pytest.raises(BpmnDomainError, match="stored canvas change"):
            await save_draft_operations(session, base=base, user_id=actor,
                client_request_id="storage-side-effect", expected_board_revision=imported["board_revision"], operations=[rename("Requested title")])
        await session.rollback()
    async with SessionLocal() as session:
        assert (await session.get(CanvasNode, node_id)).label["text"] == original_label
        assert (await session.get(Board, UUID(imported["board_id"]))).revision == imported["board_revision"]
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 0


async def test_two_editors_keep_independent_fields_after_a_revision_retry(client, auth):
    from app.models import Project
    _project, _board, imported, base_id, human = await prepared(client, auth, second_editor=True)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        owner = (await session.get(Project, base.project_id)).owner_id
        node = (await load_draft_projection(session, base)).nodes_by_key["Activity"]
        move = BpmnPublicMoveDiShapeV1(semantic_node_key="Activity", x=node.x+45, y=node.y+30, width=node.width, height=node.height)
        first = await save(session, base, human, imported["board_revision"], rename("Other editor title"), request="human-title")
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        with pytest.raises(BpmnDomainError) as error:
            await save_draft_operations(session, base=base, user_id=owner, client_request_id="owner-move",
                expected_board_revision=imported["board_revision"], operations=[move])
        assert error.value.code == "stale_board_revision"
        await session.rollback()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        result = await save(session, base, owner, first["board_revision"], move, request="owner-move")
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key["Activity"].x == move.x
        assert state.nodes_by_key["Activity"].label["text"] == "Other editor title"
        assert result["board_revision"] == first["board_revision"]+1
        chain = await read_draft_chain(session, base=base)
        assert [edit.actor_key for edit in chain] == [str(human), str(owner)]


async def test_routes_derived_from_a_shape_drag_keep_their_automatic_mode(client, auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicSetDiEdgeRouteV1
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node = state.nodes_by_key["Activity"]
        key, edge = next(iter(state.edges_by_key.items()))
        route = BpmnPublicSetDiEdgeRouteV1(semantic_edge_key=key, source_side=edge.source["port"], target_side=edge.target["port"],
            source_offset=edge.source.get("offset", .5), target_offset=edge.target.get("offset", .5), waypoints=[{"x": node.x-20, "y": node.y+20}])
        saved = await save(session, base, actor, imported["board_revision"], BpmnPublicMoveDiShapeV1(
            semantic_node_key="Activity", x=node.x+15, y=node.y+15, width=node.width, height=node.height, edge_routes=[route]))
        assert all(not edge["style"].get("manualRoute") for edge in saved["changed_edges"])


async def test_preparing_an_unchanged_board_reuses_verified_baseline_without_reparsing(client, auth, monkeypatch):
    project, board, imported, base_id, actor = await prepared(client, auth)
    async def unexpected_parse(*args, **kwargs):
        raise AssertionError("Unchanged signed baselines should not reparse the canonical document")
    monkeypatch.setattr("app.bpmn.normative_authoring_service._load_authority_state", unexpected_parse)
    async with SessionLocal() as session:
        base = await prepare_draft_base(session, project_id=UUID(project["id"]), definition_id=UUID(imported["definition_id"]),
            board_id=UUID(board["id"]), process_id=UUID(imported["process_id"]), user_id=actor)
        assert base.id == base_id
        await session.commit()


async def test_preparation_does_not_trust_native_label_drift_outside_the_journal(client, auth):
    project, board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        node = await session.get(CanvasNode, state.nodes_by_key["Activity"].id)
        node.label = {**node.label, "text": "Unjournalled title"}
        await session.commit()
    async with SessionLocal() as session:
        with pytest.raises(BpmnDomainError):
            await prepare_draft_base(session, project_id=UUID(project["id"]), definition_id=UUID(imported["definition_id"]),
                board_id=UUID(board["id"]), process_id=UUID(imported["process_id"]), user_id=actor)


@pytest.mark.parametrize('node_type,subtype,tag', [
    ('bpmnStartEvent', '', 'startEvent'),
    ('bpmnEndEvent', '', 'endEvent'),
    ('bpmnGateway', 'exclusive', 'exclusiveGateway'),
    ('bpmnGateway', 'event_based', 'eventBasedGateway'),
])
async def test_type_conversion_is_saved_as_a_draft_without_losing_node_or_connectors(client, auth, node_type, subtype, tag):
    _project, _board, imported, base_id, actor = await prepared(client, auth, second_editor=True)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        original = state.nodes_by_key['Activity']
        node_id, model_id = original.id, original.model_object_id
        bounds = (original.x, original.y, original.width, original.height)
        edge_ids = {edge.id for edge in state.edges_by_key.values()}
        xml = (await session.get(BpmnDefinition, base.definition_id)).canonical_xml
        saved = await save(session, base, actor, imported['board_revision'], BpmnPublicEditElementV1(
            semantic_node_key='Activity', node_type=node_type, subtype=subtype, name='Free draft conversion'))
        assert saved['requires_validation']
        assert (await session.get(BpmnDefinition, base.definition_id)).canonical_xml == xml
    async with SessionLocal() as session:
        from app.models import ModelObject
        base = await session.get(BpmnDraftBase, base_id)
        native = await load_draft_projection(session, base)
        converted = native.nodes_by_key['Activity']
        assert converted.id == node_id and converted.model_object_id == model_id
        assert converted.node_type == node_type
        assert (converted.x, converted.y, converted.width, converted.height) == bounds
        assert {edge.id for edge in native.edges_by_key.values()} == edge_ids
        assert (await session.get(ModelObject, model_id)).object_type == node_type
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=saved['board_revision'])
        await session.commit()
        assert result['validated']
        assert tag in (await session.get(BpmnDefinition, base.definition_id)).canonical_xml
        final = await session.get(CanvasNode, node_id)
        assert final.node_type == node_type and final.model_object_id == model_id
        assert (final.x, final.y, final.width, final.height) == bounds
        final_state = await load_draft_projection(session, await session.get(BpmnDraftBase, UUID(result['base_id'])))
        assert {edge.id for edge in final_state.edges_by_key.values()} == edge_ids


async def test_a_task_subtype_can_change_after_a_blank_interim_draft(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        first = await save(session, base, actor, imported['board_revision'], rename(''), request='empty-before-subtype')
        second = await save(session, base, actor, first['board_revision'], BpmnPublicEditElementV1(
            semantic_node_key='Activity', node_type='bpmnTask', name='Service work', subtype='serviceTask'), request='service-draft')
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key['Activity'].payload['bpmn_task_type'] == 'serviceTask'
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=second['board_revision'])
        await session.commit()
        assert result['validated']
        assert 'serviceTask' in (await session.get(BpmnDefinition, base.definition_id)).canonical_xml


async def test_a_type_conversion_can_be_changed_back_without_a_validation_roundtrip(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        original = (await load_draft_projection(session, base)).nodes_by_key['Activity']
        first = await save(session, base, actor, imported['board_revision'], BpmnPublicEditElementV1(
            semantic_node_key='Activity', node_type='bpmnGateway', name='Decision', subtype='parallel'), request='gateway-draft')
        second = await save(session, base, actor, first['board_revision'], rename('Back to task'), request='undo-gateway-type')
        state = await load_draft_projection(session, base)
        node = state.nodes_by_key['Activity']
        assert node.id == original.id and node.node_type == 'bpmnTask'
        assert node.payload['bpmn_task_type'] == 'task' and 'bpmn_gateway_type' not in node.payload
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=second['board_revision'])
        await session.commit()
        assert result['validated']


async def test_many_interleaved_draft_edits_create_one_final_version(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth, second_editor=True)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        native = await load_draft_projection(session, base)
        node = native.nodes_by_key['Activity']
        original_id, original_model = node.id, node.model_object_id
        revision = imported['board_revision']
        for index in range(8):
            receipt = await save(session, base, actor, revision, rename(f'Title {index}'), request=f'long-title-{index}')
            receipt = await save(session, base, actor, receipt['board_revision'], BpmnPublicMoveDiShapeV1(
                semantic_node_key='Activity', x=node.x+10*(index+1), y=node.y+5*(index+1), width=node.width, height=node.height), request=f'long-move-{index}')
            revision = receipt['board_revision']
        pending = await load_draft_projection(session, base)
        wanted = (pending.nodes_by_key['Activity'].x, pending.nodes_by_key['Activity'].y)
        versions = await session.scalar(select(func.count()).select_from(ProjectVersion))
        definition_revision = (await session.get(BpmnDefinition, base.definition_id)).revision
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=revision)
        await session.commit()
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions+1
        assert result['definition_revision'] == definition_revision+1
        node = await session.get(CanvasNode, original_id)
        assert node.model_object_id == original_model and node.label['text'] == 'Title 7'
        assert (node.x,node.y) == wanted
        edits = await read_draft_chain(session, base=base)
        assert len(edits) == 16 and not any(edit.pending for edit in edits)
        assert {str(edit.materialized_version_id) for edit in edits} == {result['current_version_id']}


async def test_final_type_and_geometry_validate_in_one_version(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        native = await load_draft_projection(session, base)
        node = native.nodes_by_key['Activity']
        first = await save(session, base, actor, imported['board_revision'], BpmnPublicEditElementV1(
            semantic_node_key='Activity', node_type='bpmnGateway', name='', subtype='exclusive'), request='temporary-invalid-type')
        second = await save(session, base, actor, first['board_revision'], BpmnPublicMoveDiShapeV1(
            semantic_node_key='Activity', x=node.x+40, y=node.y+15, width=node.width, height=node.height), request='move-temporary-type')
        third = await save(session, base, actor, second['board_revision'], rename('Finished final task'), request='correct-final-type')
        wanted = (node.x+40,node.y+15)
        versions = await session.scalar(select(func.count()).select_from(ProjectVersion))
        result = await materialize_draft_base(session, base=base, user_id=actor, expected_board_revision=third['board_revision'])
        await session.commit()
        assert result['validated']
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions+1
        final = await session.get(CanvasNode, node.id)
        assert final.node_type == 'bpmnTask' and final.label['text'] == 'Finished final task'
        assert (final.x,final.y) == wanted


async def test_final_routes_names_and_positions_validate_together_without_intermediate_versions(client, auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicSetDiEdgeRouteV1
    from app.models import CanvasEdge
    from app.bpmn.draft_journal import native_snapshot, canonical_draft_json
    import json
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        revision = imported['board_revision']
        for key,kind,name in [('Start','bpmnStartEvent','Begin review'),('Activity','bpmnTask','Review result'),('End','bpmnEndEvent','Finished')]:
            saved = await save(session,base,actor,revision,BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name=name,subtype='task' if kind=='bpmnTask' else ''),request='multi-name-'+key)
            revision = saved['board_revision']
        edge_key = next(iter(state.edges_by_key))
        saved = await save(session,base,actor,revision,BpmnPublicSetDiEdgeRouteV1(semantic_edge_key=edge_key,source_side='bottom',target_side='top',waypoints=[{'x':180,'y':210},{'x':250,'y':210}]),request='manual-route-before-move')
        task = state.nodes_by_key['Activity']
        saved = await save(session,base,actor,saved['board_revision'],BpmnPublicMoveDiShapeV1(semantic_node_key='Activity',x=task.x+40,y=task.y+25,width=task.width,height=task.height),request='move-after-manual-route')
        saved = await save(session,base,actor,saved['board_revision'],BpmnPublicEditFlowLabelV1(semantic_edge_key=edge_key,name='Continue review'),request='flow-label-after-move')
        expected = json.loads(canonical_draft_json(native_snapshot(await load_draft_projection(session,base))))
        versions = await session.scalar(select(func.count()).select_from(ProjectVersion))
        result = await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        await session.commit()
        assert result['validated']
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions+1
        for native_id,row in expected['nodes'].items():
            if native_id not in [str(state.nodes_by_key[k].id) for k in ('Start','Activity','End')]:
                continue
            final = await session.get(CanvasNode,UUID(native_id))
            assert final.label['text'] == row['label']['text']
            assert (final.x,final.y,final.width,final.height) == (row['x'],row['y'],row['width'],row['height'])
        for native_id,row in expected['edges'].items():
            final = await session.get(CanvasEdge,UUID(native_id))
            assert final.label == row['label']
            assert final.style.get('manualRoute',False) == row['style'].get('manualRoute',False)
            assert final.waypoints == row['waypoints']
            for endpoint in ('source','target'):
                assert getattr(final,endpoint)['port'] == row[endpoint]['port']
                assert getattr(final,endpoint)['offset'] == pytest.approx(row[endpoint].get('offset',0.5))


async def test_failure_after_final_version_write_keeps_all_pending_drafts(client, auth, monkeypatch):
    from app.bpmn import normative_authoring_service, service
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase,base_id)
        saved = await save(session,base,actor,imported['board_revision'],rename('Keep after failed validation'))
        versions = await session.scalar(select(func.count()).select_from(ProjectVersion))
        definition = await session.get(BpmnDefinition,base.definition_id)
        canonical = definition.canonical_xml
        original_name = next(node.name for node in service._cached_persisted_document(definition).nodes if node.key == 'Activity')
    create_version = normative_authoring_service.create_project_version
    async def fail_after_write(*args,**kwargs):
        await create_version(*args,**kwargs)
        raise RuntimeError('Interrupted after final version write')
    monkeypatch.setattr(normative_authoring_service,'create_project_version',fail_after_write)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase,base_id)
        with pytest.raises(RuntimeError,match='Interrupted after final version write'):
            await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        await session.commit()
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase,base_id)
        state = await load_draft_projection(session,base)
        assert state.nodes_by_key['Activity'].label['text'] == 'Keep after failed validation'
        assert (await session.get(Board,base.board_id)).revision == saved['board_revision']
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml == canonical
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions
        assert all(edit.pending and edit.materialized_version_id is None for edit in await read_draft_chain(session,base=base))

        definition = await session.get(BpmnDefinition,base.definition_id)
        original = service._cached_persisted_document(definition)
        assert next(node.name for node in original.nodes if node.key == 'Activity') == original_name
    # The failed candidate may have been decoded/cached before its transaction
    # rolled back. A retry must use the actual restored authority, then preserve
    # and validate the user's already saved pending title.
    monkeypatch.setattr(normative_authoring_service,'create_project_version',create_version)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase,base_id)
        retried = await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        assert retried['validated']
        await session.commit()
        state = await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(retried['base_id'])))
        assert state.nodes_by_key['Activity'].label['text'] == 'Keep after failed validation'


async def test_validation_updates_only_changed_canvas_rows_but_checks_the_complete_document(client, auth, monkeypatch):
    from app.bpmn import service, normative_authoring_service
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    upsert = service._upsert_node
    validate = normative_authoring_service.validate_document
    written, checked = [], []
    async def record_upsert(*args,**kwargs):
        written.append(kwargs['semantic_key'])
        return await upsert(*args,**kwargs)
    def record_validation(document,*args,**kwargs):
        checked.append({node.key for node in document.nodes})
        return validate(document,*args,**kwargs)
    monkeypatch.setattr(service,'_upsert_node',record_upsert)
    monkeypatch.setattr(normative_authoring_service,'validate_document',record_validation)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase,base_id)
        state = await load_draft_projection(session,base)
        start_id,end_id = state.nodes_by_key['Start'].id,state.nodes_by_key['End'].id
        untouched = {key:(await session.get(CanvasNode,key)).revision for key in (start_id,end_id)}
        first = await save(session,base,actor,imported['board_revision'],rename('Only this task changed'),request='partial-title')
        task = state.nodes_by_key['Activity']
        second = await save(session,base,actor,first['board_revision'],BpmnPublicMoveDiShapeV1(
            semantic_node_key='Activity',x=task.x+20,y=task.y+5,width=task.width,height=task.height),request='partial-move')
        await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=second['board_revision'])
        await session.commit()
        assert written == ['Activity']
        assert checked and all(keys == {'Start','Activity','End'} for keys in checked)
        assert {key:(await session.get(CanvasNode,key)).revision for key in (start_id,end_id)} == untouched


async def test_validation_includes_container_geometry_after_a_far_move(client, auth):
    from app.bpmn.normative_authoring_service import _load_authority_state
    from app.bpmn.layout import layout_document
    project,board,imported,base_id,actor = await prepared(client,auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase,base_id)
        state = await load_draft_projection(session,base)
        task = state.nodes_by_key['Activity']
        saved = await save(session,base,actor,imported['board_revision'],BpmnPublicMoveDiShapeV1(
            semantic_node_key='Activity',x=task.x+2000,y=task.y+600,width=task.width,height=task.height),request='far-move')
        receipt = await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        await session.commit()
        assert receipt['validated']
        final = await _load_authority_state(session,project_id=UUID(project['id']),definition_id=base.definition_id,
            board_id=UUID(board['id']),process_id=base.process_id,lock=False)
        geometry = layout_document(final.document).nodes[final.document.process.key]
        assert (final.process.x,final.process.y,final.process.width,final.process.height) == (geometry.x,geometry.y,geometry.width,geometry.height)
        assert final.nodes_by_key['Activity'].x == task.x+2000


async def test_bulk_renaming_reads_catalogue_names_once_per_phase(client, auth):
    from sqlalchemy import event
    from app.database import engine
    _project,_board,imported,base_id,actor = await prepared(client,auth)
    reads=[]
    def record_names(connection,cursor,statement,parameters,context,executemany):
        normalized=' '.join(statement.split()).lower()
        if normalized.startswith(('select model_objects.name from ', 'select model_objects.id, model_objects.name from ')):
            reads.append(normalized)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        operations=[BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name='Shared bulk title',subtype=subtype)
            for key,kind,subtype in [('Start','bpmnStartEvent',''),('Activity','bpmnTask','task'),('End','bpmnEndEvent','')]]
        event.listen(engine.sync_engine,'before_cursor_execute',record_names)
        try:
            receipt=await save_draft_operations(session,base=base,user_id=actor,client_request_id='batch-names-one-read',
                expected_board_revision=imported['board_revision'],operations=operations)
            await session.commit()
            assert len(reads)==1
            state=await load_draft_projection(session,base)
            assert {state.nodes_by_key[key].label['text'] for key in ('Start','Activity','End')} == {'Shared bulk title'}
            names=[state.model_objects_by_id[state.nodes_by_key[key].model_object_id]['name'] for key in ('Start','Activity','End')]
            assert len({name.casefold() for name in names})==3
            reads.clear()
            result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=receipt['board_revision'])
            await session.commit()
            assert result['validated'] and len(reads)==1
        finally:
            event.remove(engine.sync_engine,'before_cursor_execute',record_names)


async def test_multi_edit_save_batches_target_access_and_row_updates(client, auth):
    from sqlalchemy import event
    from app.database import engine
    _project,_board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    policy_reads=[]; node_updates=[]; model_updates=[]
    def count_sql(connection,cursor,statement,parameters,context,executemany):
        sql=' '.join(statement.split()).lower()
        if sql.startswith('select ') and 'from content_access_policies' in sql:policy_reads.append(sql)
        if sql.startswith('update canvas_nodes set '):node_updates.append(sql)
        if sql.startswith('update model_objects set '):model_updates.append(sql)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        operations=[BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name=f'Changed {key}',subtype=subtype)
            for key,kind,subtype in [('Start','bpmnStartEvent',''),('Activity','bpmnTask','task'),('End','bpmnEndEvent','')]]
        event.listen(engine.sync_engine,'before_cursor_execute',count_sql)
        try:
            receipt=await save_draft_operations(session,base=base,user_id=actor,client_request_id='batch-access-rows',
                expected_board_revision=imported['board_revision'],operations=operations)
            await session.commit()
        finally:event.remove(engine.sync_engine,'before_cursor_execute',count_sql)
        assert len(policy_reads)<=5
        assert len(node_updates)<=1 and len(model_updates)<=1
        assert len(receipt['changed_nodes'])==3
        state=await load_draft_projection(session,base)
        assert all(state.nodes_by_key[key].label['text']==f'Changed {key}' for key in ('Start','Activity','End'))


async def test_final_validation_does_not_parse_the_same_candidate_xml_twice(client,auth,monkeypatch):
    from app.bpmn import service
    _project,_board,imported,base_id,actor=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        saved=await save(session,base,actor,imported['board_revision'],rename('Final checked parse'))
        def duplicate_parse(*args,**kwargs):
            raise AssertionError('The already parsed final XML must use its exact parse proof')
        monkeypatch.setattr(service,'parse_bpmn_normative_document',duplicate_parse)
        result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        await session.commit()
        assert result['validated']
        assert 'Final checked parse' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


async def test_changed_parse_proof_cannot_commit_or_discard_a_saved_draft(client,auth,monkeypatch):
    from app.bpmn import normative_authoring_service
    _project,_board,imported,base_id,actor=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        saved=await save(session,base,actor,imported['board_revision'],rename('Keep after changed parse proof'))
        definition_id,board_id=base.definition_id,base.board_id
        old_xml=(await session.get(BpmnDefinition,definition_id)).canonical_xml
        old_versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
        original=normative_authoring_service._canonical_validation_evidence
        def corrupt(*args,**kwargs):
            proof=kwargs['_parsed_xml']
            assert proof is not None
            proof.document.source_sha256='0'*64
            return original(*args,**kwargs)
        monkeypatch.setattr(normative_authoring_service,'_canonical_validation_evidence',corrupt)
        with pytest.raises(BpmnDomainError) as failed:
            await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        assert failed.value.code=='bpmn_semantic_round_trip_failed'
        await session.commit()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        state=await load_draft_projection(session,base)
        assert state.nodes_by_key['Activity'].label['text']=='Keep after changed parse proof'
        assert (await session.get(Board,board_id)).revision==saved['board_revision']
        assert (await session.get(BpmnDefinition,definition_id)).canonical_xml==old_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==old_versions
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))


async def test_validation_loads_starting_authority_once_and_checks_final_state(client,auth,monkeypatch):
    from app.bpmn import normative_authoring_service as authority
    _project,_board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        saved=await save(session,base,actor,imported['board_revision'],rename('One starting authority load'))
        expected_revision=base.definition_revision;loads=[];original=authority._load_authority_state
        async def counted(*args,**kwargs):
            state=await original(*args,**kwargs);loads.append(state.definition.revision);return state
        monkeypatch.setattr(authority,'_load_authority_state',counted)
        result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        await session.commit()
        assert result['validated'] and loads==[expected_revision,expected_revision+1]
        assert 'One starting authority load' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


@pytest.mark.parametrize('change',['xml','actor'])
async def test_final_commit_rechecks_changes_after_draft_recovery_and_restores_every_saved_edit(client,auth,monkeypatch,change):
    from app.bpmn import normative_authoring_service as authority
    from app.models import User
    _project,_board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        saved=await save(session,base,actor,imported['board_revision'],rename('Keep despite a late change'))
        old_xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
        definition_id,board_id=base.definition_id,base.board_id;original=authority.commit_normative_operations
        async def changed(session,**kwargs):
            if change=='xml':
                definition=await session.get(BpmnDefinition,definition_id)
                definition.canonical_xml=definition.canonical_xml.replace('name="Do work"','name="Injected late change"')
                assert definition.canonical_xml!=old_xml
            else:
                account=await session.get(User,actor);account.is_active=False
            await session.flush()
            return await original(session,**kwargs)
        monkeypatch.setattr(authority,'commit_normative_operations',changed)
        with pytest.raises(BpmnDomainError):
            await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision'])
        await session.commit()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['Activity'].label['text']=='Keep despite a late change'
        assert (await session.get(Board,board_id)).revision==saved['board_revision']
        assert (await session.get(BpmnDefinition,definition_id)).canonical_xml==old_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions
        assert (await session.get(User,actor)).is_active
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))


@pytest.mark.parametrize('permission,status',[('none',404),('view',403)])
async def test_bulk_validation_rechecks_new_item_restrictions_without_reverting_native_drafts(client,auth,permission,status):
    from fastapi import HTTPException
    from app.models import Project,ContentAccessGrant
    from test_bpmn_draft_access_bulk import policy
    project,_board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        receipt=await save_draft_operations(session,base=base,user_id=actor,client_request_id='before-new-restriction',
            expected_board_revision=imported['board_revision'],operations=[rename('Keep restricted draft'),
                BpmnPublicEditElementV1(semantic_node_key='End',node_type='bpmnEndEvent',name='Keep restricted end',subtype='')])
        await session.commit();state=await load_draft_projection(session,base)
        owner=(await session.get(Project,UUID(project['id']))).owner_id
        restricted=await policy(session,base.project_id,'model_object',state.nodes_by_key['End'].model_object_id,owner)
        if permission!='none':session.add(ContentAccessGrant(policy_id=restricted.id,user_id=actor,permission=permission))
        await session.commit();definition_id,board_id=base.definition_id,base.board_id
        xml=(await session.get(BpmnDefinition,definition_id)).canonical_xml
        versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
        with pytest.raises(HTTPException) as failure:
            await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=receipt['board_revision'])
        assert failure.value.status_code==status
        await session.commit()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['Activity'].label['text']=='Keep restricted draft'
        assert state.nodes_by_key['End'].label['text']=='Keep restricted end'
        assert (await session.get(Board,board_id)).revision==receipt['board_revision']
        assert (await session.get(BpmnDefinition,definition_id)).canonical_xml==xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))
