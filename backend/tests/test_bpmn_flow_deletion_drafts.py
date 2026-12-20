"""Delete connectors beside unfinished edits without losing signed recovery."""
from uuid import UUID
from lxml import etree
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Board, BpmnDefinition, BpmnDraftBase, CanvasEdge, CanvasNode
from app.bpmn.draft_journal import load_draft_projection, read_draft_chain, verify_draft_edit
from app.bpmn.draft_service import materialize_draft_base, save_draft_operations
from app.bpmn.normative_authoring_contract import BpmnPublicRemoveElementV1, BpmnPublicEditFlowLabelV1, BpmnPublicTranslateDiAggregateV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import MODEL, title, save
from test_bpmn_rewire_drafts import fixture_xml, move, rewire


def remove(key='AB', kind='edge'):
    return BpmnPublicRemoveElementV1(semantic_element_key=key, element_kind=kind)


@pytest.mark.parametrize('kind,prefixed,anonymous,default',[('sequence',False,False,True),('sequence',True,True,True),('association',False,True,False)])
async def test_deleted_connector_reloads_beside_blank_title_and_validates_exact_reference_cleanup(client,auth,kind,prefixed,anonymous,default):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(kind,prefixed,anonymous,default))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        edge_id=state.edges_by_key['AB'].id; node_ids={key:row.id for key,row in state.nodes_by_key.items()}
        original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        receipt=await save(session,base,human,imported['board_revision'],[title(''),remove()])
        assert receipt['deleted_edge_ids']==[str(edge_id)] and receipt['requires_validation']
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert not state.edges_by_key and state.nodes_by_key['A'].label['text']==''
        assert {key:row.id for key,row in state.nodes_by_key.items()}==node_ids
        deleted=await session.get(CanvasEdge,edge_id);assert deleted.deleted_at is not None
        edits=await read_draft_chain(session,base=base)
        assert len(edits)==1 and edits[0].after_rows['edges'][str(edge_id)] is None
        verify_draft_edit(edits[0])
        fixed=await save(session,base,human,receipt['board_revision'],[title('Finished after deleting')])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fixed['board_revision']);await session.commit()
        assert result['validated'] and deleted.deleted_at is not None
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert not root.xpath('//*[@id="AB" or @bpmnElement="AB" or @default="AB"]')
        assert not root.findall(f'.//{{{MODEL}}}incoming') and not root.findall(f'.//{{{MODEL}}}outgoing')
        final=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert not final.edges_by_key and {key:row.id for key,row in final.nodes_by_key.items()}==node_ids
        assert all(not edit.pending for edit in await read_draft_chain(session,base=base))


async def test_delete_after_rewire_label_and_move_retains_final_surviving_geometry(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(default=True))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        receipt=await save(session,base,human,imported['board_revision'],[rewire(),BpmnPublicEditFlowLabelV1(semantic_edge_key='AB',name='Temporary label'),remove(),move(state.nodes_by_key['C'],'C',5),BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=5,dy=0)])
        edits=await read_draft_chain(session,base=base)
        assert 'recovery_row_format' not in edits[0].receipt # Deletions retain the complete signed image.
        desired=await load_draft_projection(session,base);expected={key:(row.id,row.x,row.y) for key,row in desired.nodes_by_key.items()}
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit();assert result['validated']
        final=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert not final.edges_by_key and {key:(row.id,row.x,row.y) for key,row in final.nodes_by_key.items()}==expected


async def test_exact_deletion_request_replay_keeps_a_later_title_edit(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        args=dict(base=base,user_id=human,client_request_id='delete-replay',expected_board_revision=imported['board_revision'],operations=[remove()])
        first=await save_draft_operations(session,**args);await session.commit()
        later=await save(session,base,human,first['board_revision'],[title('Later human title')])
        assert await save_draft_operations(session,**args)==first
        state=await load_draft_projection(session,base)
        assert not state.edges_by_key and state.nodes_by_key['A'].label['text']=='Later human title'
        assert (await session.get(Board,base.board_id)).revision==later['board_revision']


@pytest.mark.parametrize('protected',['source','target','ancestor','process','edge','hidden'])
async def test_connector_deletion_retains_controls_and_rolls_back_the_whole_batch(client,auth,protected):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        if protected=='edge':
            row=await session.get(CanvasEdge,state.edges_by_key['AB'].id);row.style={**row.style,'locked':True}
        else:
            node_id=base.process_id if protected=='process' else state.nodes_by_key[{'source':'A','target':'B','ancestor':'LaneA','hidden':'B'}[protected]].id
            row=await session.get(CanvasNode,node_id)
            if protected=='hidden':row.hidden=True
            else:row.locked=True
        await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[title('Should not stick'),remove()])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert 'AB' in state.edges_by_key and state.nodes_by_key['A'].label['text']=='First task'
        assert not await read_draft_chain(session,base=base)
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']


@pytest.mark.parametrize('damage',['label','restore','scope'])
async def test_validation_does_not_resurrect_a_deleted_row_changed_outside_signed_history(client,auth,damage):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);edge_id=state.edges_by_key['AB'].id
        receipt=await save(session,base,human,imported['board_revision'],[remove()])
        row=await session.get(CanvasEdge,edge_id)
        if damage=='label':row.label='External tombstone edit'
        elif damage=='restore':row.deleted_at=None
        else:row.source_node_id=state.nodes_by_key['C'].id
        await session.commit()
        with pytest.raises(BpmnDomainError):await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision'])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))
        assert (await session.get(Board,base.board_id)).revision==receipt['board_revision']


async def test_invalid_title_validate_keeps_saved_deletion_and_returns_an_actionable_warning(client,auth):
    from app.security import create_access_token
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);edge_id=state.edges_by_key['AB'].id
        receipt=await save(session,base,human,imported['board_revision'],[title(''),remove()])
        url=f'/api/v1/projects/{base.project_id}/bpmn/definitions/{base.definition_id}/drafts/validate'
        response=await client.post(url,headers={'Authorization':'Bearer '+create_access_token(human)},json={'board_id':str(base.board_id),'process_id':str(base.process_id),'base_id':str(base.id),'expected_board_revision':receipt['board_revision']})
        assert response.status_code==200 and not response.json()['validated']
        assert 'bpmn_element_name_required' in __import__('json').dumps(response.json()['validation'])
        await session.refresh(await session.get(CanvasEdge,edge_id))
        assert (await session.get(CanvasEdge,edge_id)).deleted_at is not None
        assert (await load_draft_projection(session,base)).nodes_by_key['A'].label['text']==''
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))


async def test_new_endpoint_lock_blocks_validation_without_resurrecting_saved_deletion(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        edge_id=state.edges_by_key['AB'].id;node_id=state.nodes_by_key['B'].id
        receipt=await save(session,base,human,imported['board_revision'],[remove()])
        node=await session.get(CanvasNode,node_id);node.locked=True;await session.commit()
        with pytest.raises(BpmnDomainError):await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision'])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert (await session.get(CanvasEdge,edge_id)).deleted_at is not None
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))


async def test_separate_human_saves_deletion_through_public_draft_endpoint_without_loading_full_authority(client,auth,monkeypatch):
    from app.security import create_access_token
    from app.bpmn import normative_authoring_service
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        project_id,definition_id,board_id,process_id=base.project_id,base.definition_id,base.board_id,base.process_id
    def full_authority_forbidden(*args,**kwargs):raise AssertionError('Draft deletion must not parse the full authority')
    monkeypatch.setattr(normative_authoring_service,'_load_authority_state',full_authority_forbidden)
    response=await client.post(f'/api/v1/projects/{project_id}/bpmn/definitions/{definition_id}/drafts/operations',headers={'Authorization':'Bearer '+create_access_token(human)},json={'board_id':str(board_id),'process_id':str(process_id),'base_id':str(base_id),'client_request_id':'human-delete-through-api','expected_board_revision':imported['board_revision'],'operations':[{'kind':'edit_element',**title('').model_dump(mode='json',exclude_unset=True)},remove().model_dump(mode='json')]})
    assert response.status_code==200,response.json()
    assert response.json()['requires_validation'] and len(response.json()['deleted_edge_ids'])==1
