"""Create/delete/undo connectors without reparsing on saves or losing identity."""
from copy import deepcopy
from uuid import UUID,uuid4
from lxml import etree
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDefinition,CanvasEdge,Board
from app.bpmn.draft_journal import load_draft_projection,read_draft_chain,read_draft_snapshot
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicCreateFlowV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import MODEL,title,save
from test_bpmn_rewire_drafts import fixture_xml
from test_bpmn_flow_deletion_drafts import remove


def creation(client_id=None):
    return BpmnPublicCreateFlowV1(client_edge_id=client_id or uuid4(),flow_kind='sequence',source_node_key='A',target_node_key='C',source_side='bottom',target_side='top',label='New connector')


def restore_operation(state):
    row=state.edges_by_key['AB'];nodes={node.id:key for key,node in state.nodes_by_key.items()}
    return BpmnPublicCreateFlowV1(client_edge_id=row.id,flow_kind=row.style['bpmnFlowKind'],source_node_key=nodes[row.source_node_id],target_node_key=nodes[row.target_node_id],source_side=row.source['port'],source_offset=row.source['offset'],target_side=row.target['port'],target_offset=row.target['offset'],waypoints=row.waypoints if row.style.get('manualRoute') else [],label=row.label)


async def validate(session,base,human,receipt):
    result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit()
    assert result['validated']
    return await session.get(BpmnDraftBase,UUID(result['base_id']))


async def test_create_native_connector_beside_unfinished_title_then_validate_same_native_identity(client,auth,monkeypatch):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);operation=creation()
        original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        receipt=await save(session,base,human,imported['board_revision'],[title(''),operation])
        state=await load_draft_projection(session,base);key='Flow_'+operation.client_edge_id.hex
        assert state.edges_by_key[key].id==operation.client_edge_id and state.nodes_by_key['A'].label['text']==''
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
        fixed=await save(session,base,human,receipt['board_revision'],[title('Finished after drawing')])
        final=await load_draft_projection(session,await validate(session,base,human,fixed))
        assert final.edges_by_key[key].id==operation.client_edge_id and final.edges_by_key[key].label=='New connector'
        assert final.edges_by_key[key].source_node_id==final.nodes_by_key['A'].id and final.edges_by_key[key].target_node_id==final.nodes_by_key['C'].id


async def test_delete_undo_redo_and_undo_again_before_validate_keep_original_connector(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(default=True))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base);restore=restore_operation(original)
        receipt=await save(session,base,human,imported['board_revision'],[title(''),remove()])
        receipt=await save(session,base,human,receipt['board_revision'],[restore])
        receipt=await save(session,base,human,receipt['board_revision'],[remove()])
        receipt=await save(session,base,human,receipt['board_revision'],[restore,title('Finished after undo')])
        final=await load_draft_projection(session,await validate(session,base,human,receipt))
        assert final.edges_by_key['AB'].id==restore.client_edge_id
        assert final.nodes_by_key['A'].label['text']=='Finished after undo'
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert root.find(f'.//{{{MODEL}}}task[@id="A"]').get('default')=='AB'


def documented_xml():
    root=etree.fromstring(fixture_xml(anonymous=True,prefixed=True).encode())
    flow=root.find(f'.//{{{MODEL}}}sequenceFlow[@id="AB"]')
    etree.SubElement(flow,f'{{{MODEL}}}documentation',textFormat='text/plain').text='Preserve the original business rule.'
    expression=etree.SubElement(flow,f'{{{MODEL}}}conditionExpression',attrib={'{http://www.w3.org/2001/XMLSchema-instance}type':'bpmn:tFormalExpression','language':'urn:example:expression'})
    expression.text='approval == accepted'
    return etree.tostring(root).decode()


@pytest.mark.parametrize('conditional',[False,True])
async def test_undo_after_validate_restores_only_the_exact_archived_flow_and_preserves_later_edits(client,auth,conditional):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml() if conditional else fixture_xml(default=True,anonymous=True,prefixed=True))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);restore=restore_operation(state)
        snapshot=await read_draft_snapshot(session,base)
        assert snapshot['flow_recovery']['flows'][str(restore.client_edge_id)]['key']=='AB'
        deleted=await save(session,base,human,imported['board_revision'],[remove(),title('First later title')])
        new_base=await validate(session,base,human,deleted)
        assert 'AB' not in (await load_draft_projection(session,new_base)).edges_by_key
        receipt=await save(session,new_base,human,(await session.get(Board,base.board_id)).revision,[title('Keep this latest title'),restore])
        reloaded=await load_draft_projection(session,new_base)
        assert reloaded.edges_by_key['AB'].id==restore.client_edge_id
        final=await load_draft_projection(session,await validate(session,new_base,human,receipt))
        assert final.nodes_by_key['A'].label['text']=='Keep this latest title' and final.edges_by_key['AB'].id==restore.client_edge_id
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode());flow=root.find(f'.//{{{MODEL}}}sequenceFlow[@id="AB"]')
        assert flow is not None and flow.get('sourceRef')=='A' and flow.get('targetRef')=='B'
        if conditional:
            assert flow.find(f'{{{MODEL}}}documentation').text=='Preserve the original business rule.'
            assert flow.find(f'{{{MODEL}}}conditionExpression').text=='approval == accepted'
            assert flow.find(f'{{{MODEL}}}conditionExpression').get('language')=='urn:example:expression'
        else:assert root.find(f'.//{{{MODEL}}}task[@id="A"]').get('default')=='AB'
        assert root.find(f'.//{{{MODEL}}}task[@id="A"]/{{{MODEL}}}outgoing').text=='AB'
        assert root.find(f'.//{{{MODEL}}}task[@id="B"]/{{{MODEL}}}incoming').text=='AB'


async def test_undo_after_moving_an_endpoint_while_deleted_rebuilds_route_without_reverting_the_move(client,auth):
    from test_bpmn_rewire_drafts import move
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(default=True))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);restore=restore_operation(state)
        receipt=await save(session,base,human,imported['board_revision'],[remove()])
        receipt=await save(session,base,human,receipt['board_revision'],[move(state.nodes_by_key['A'],'A',10)])
        receipt=await save(session,base,human,receipt['board_revision'],[restore])
        current=await load_draft_projection(session,base)
        assert current.edges_by_key['AB'].source['x']==state.nodes_by_key['A'].x+10+state.nodes_by_key['A'].width
        final=await load_draft_projection(session,await validate(session,base,human,receipt))
        assert final.nodes_by_key['A'].x==state.nodes_by_key['A'].x+10
        assert final.edges_by_key['AB'].id==restore.client_edge_id
        assert final.edges_by_key['AB'].source['x']==final.nodes_by_key['A'].x+final.nodes_by_key['A'].width


async def test_create_delete_validate_and_restore_generated_flow_keeps_its_original_identity(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);operation=creation();key='Flow_'+operation.client_edge_id.hex
        receipt=await save(session,base,human,imported['board_revision'],[operation])
        receipt=await save(session,base,human,receipt['board_revision'],[remove(key)])
        new_base=await validate(session,base,human,receipt)
        receipt=await save(session,new_base,human,(await session.get(Board,base.board_id)).revision,[operation])
        final=await load_draft_projection(session,await validate(session,new_base,human,receipt))
        assert final.edges_by_key[key].id==operation.client_edge_id


async def test_draw_then_delete_in_one_unsaved_batch_has_no_dangling_native_row(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);operation=creation();key='Flow_'+operation.client_edge_id.hex
        receipt=await save(session,base,human,imported['board_revision'],[operation,remove(key)])
        assert await session.get(CanvasEdge,operation.client_edge_id) is None
        final=await load_draft_projection(session,await validate(session,base,human,receipt))
        assert key not in final.edges_by_key


@pytest.mark.parametrize('collision',['foreign_board','unrelated_deleted','tampered_deletion','live_identity'])
async def test_new_or_restored_connector_cannot_reuse_an_unrelated_or_changed_identity(client,auth,collision):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        if collision=='tampered_deletion':
            operation=restore_operation(state);receipt=await save(session,base,human,imported['board_revision'],[remove()]);revision=receipt['board_revision']
            row=await session.get(CanvasEdge,operation.client_edge_id);row.label='Changed outside recovery history';await session.commit()
        elif collision=='live_identity':
            operation=creation(state.edges_by_key['AB'].id);revision=imported['board_revision']
        else:
            operation=creation();revision=imported['board_revision']
            board_id=base.board_id
            if collision=='foreign_board':
                board=Board(project_id=base.project_id,name='Different scope');session.add(board);await session.flush();board_id=board.id
            from app.models import utc_now
            session.add(CanvasEdge(id=operation.client_edge_id,board_id=board_id,style={},source_node_id=state.nodes_by_key['A'].id,target_node_id=state.nodes_by_key['B'].id,deleted_at=utc_now()));await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,revision,[title('Must roll back'),operation])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert (await load_draft_projection(session,base)).nodes_by_key['A'].label['text']=='First task'
        assert (await session.get(Board,base.board_id)).revision==revision


async def test_restore_from_a_legacy_baseline_without_xml_archive_uses_its_verified_version(client,auth):
    import hashlib,zlib
    from app.bpmn.draft_journal import canonical_draft_json,base_claims,_seal
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);restore=restore_operation(state)
        snapshot=await read_draft_snapshot(session,base);snapshot.pop('flow_recovery')
        encoded=canonical_draft_json(snapshot);base.snapshot=b'BDJ1'+len(encoded).to_bytes(8,'big')+zlib.compress(encoded,level=3)
        base.snapshot_sha256=hashlib.sha256(base.snapshot).hexdigest();base.signature=_seal('base',base_claims(base));await session.commit()
        receipt=await save(session,base,human,imported['board_revision'],[remove()]);new_base=await validate(session,base,human,receipt)
        receipt=await save(session,new_base,human,(await session.get(Board,base.board_id)).revision,[restore])
        final=await load_draft_projection(session,await validate(session,new_base,human,receipt))
        assert final.edges_by_key['AB'].id==restore.client_edge_id
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert root.find(f'.//{{{MODEL}}}sequenceFlow[@id="AB"]/{{{MODEL}}}conditionExpression').text=='approval == accepted'
