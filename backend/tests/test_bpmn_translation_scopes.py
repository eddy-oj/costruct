"""Validate follows signed move-time membership, including temporary groups."""
from copy import deepcopy
from uuid import UUID,uuid4
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDraftEdit,BpmnDefinition,CanvasNode
from app.bpmn.draft_journal import load_draft_projection,sign_draft_edit,verify_draft_edit
from app.bpmn.draft_node_creation import node_key
from app.bpmn.draft_service import save_draft_operations
from app.bpmn.normative_authoring_contract import BpmnPublicCreateNodeV1,BpmnPublicTranslateDiAggregateV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import save,labels
from test_bpmn_subprocess_geometry_drafts import subprocess_xml
from test_bpmn_subprocess_lifecycle_drafts import remove,validate,restore_operations


def group():
    root=BpmnPublicCreateNodeV1(client_node_id=uuid4(),node_type='bpmnSubProcess',parent_node_key='Lane',name='Temporary group',x=120,y=490,width=500,height=150)
    key=node_key(root.client_node_id)
    children=[BpmnPublicCreateNodeV1(client_node_id=uuid4(),node_type='bpmnTask',parent_node_key=key,name='Child '+str(i),x=180+160*i,y=520,width=120,height=60) for i in range(2)]
    return [root,*children],key


def move(key,dx=12.25,dy=5.5):return BpmnPublicTranslateDiAggregateV1(semantic_root_key=key,dx=dx,dy=dy)


@pytest.mark.parametrize('deleted',[False,True])
@pytest.mark.parametrize('legacy',[False,True])
@pytest.mark.parametrize('multiple',[False,True])
async def test_new_group_move_then_optional_delete_validates_with_current_and_legacy_receipts(client,auth,deleted,legacy,multiple):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    operations,key=group()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base)
        old={key:(row.id,row.model_object_id,row.x,row.y,dict(row.label)) for key,row in original.nodes_by_key.items()}
        created=await save(session,base,human,imported['board_revision'],operations)
        request=dict(base=base,user_id=human,client_request_id='move-new-group',expected_board_revision=created['board_revision'],operations=[move(key),move(key,7,3)] if multiple else [move(key)])
        moved=await save_draft_operations(session,**request);await session.commit()
        assert moved['translation_scopes']['operations']['0']=={'root_key':key,'edge_keys':[]}
        if legacy:
            # Test-only historical fixture: emulate a server that predates the
            # optional field, before appending the next signed journal link.
            edit=await session.get(BpmnDraftEdit,UUID(moved['draft_id']));receipt=deepcopy(edit.receipt);receipt.pop('translation_scopes');edit.receipt=receipt;sign_draft_edit(edit);await session.commit()
        else:assert await save_draft_operations(session,**request)==moved
        revision=moved['board_revision']
        if deleted:revision=(await save(session,base,human,revision,[remove(key)]))['board_revision']
        base,result=await validate(session,base,human,revision);assert result['validated']
        final=await load_draft_projection(session,base)
        for key,(identity,model,x,y,label) in old.items():
            row=final.nodes_by_key[key];assert (row.id,row.model_object_id,row.x,row.y,dict(row.label))==(identity,model,x,y,label)
        if deleted:
            assert set(final.nodes_by_key)==set(old)
            assert all([(await session.get(CanvasNode,op.client_node_id)).deleted_at is not None for op in operations])
        else:
            for op in operations[1:]:
                row=final.nodes_by_key[node_key(op.client_node_id)]
                assert row.id==op.client_node_id and (row.x,row.y)==(op.x+12.25+(7 if multiple else 0),op.y+5.5+(3 if multiple else 0))


@pytest.mark.parametrize('deleted',[False,True])
async def test_create_move_and_optional_remove_in_one_request_uses_the_current_plan(client,auth,deleted):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    operations,key=group();sequence=[*operations,move(key)]
    if deleted:sequence.append(remove(key))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);initial=await load_draft_projection(session,base)
        receipt=await save(session,base,human,imported['board_revision'],sequence)
        assert receipt['translation_scopes']['operations']['3']['root_key']==key
        base,_=await validate(session,base,human,receipt['board_revision']);final=await load_draft_projection(session,base)
        if deleted:
            assert set(final.nodes_by_key)==set(initial.nodes_by_key)
            assert all([await session.get(CanvasNode,op.client_node_id) is None for op in operations])
        else:
            assert all((final.nodes_by_key[node_key(op.client_node_id)].x,final.nodes_by_key[node_key(op.client_node_id)].y)==(op.x+12.25,op.y+5.5) for op in operations[1:])


@pytest.mark.parametrize('legacy',[False,True])
async def test_nested_moves_in_one_batch_keep_exact_internal_connector_label_offsets(client,auth,legacy):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);before=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        receipt=await save(session,base,human,imported['board_revision'],[move('Sub',20,10),move('Deep',7,3)])
        scopes=receipt['translation_scopes']['operations']
        assert set(scopes['0']['edge_keys'])=={'XY','AD'} and scopes['1']['edge_keys']==['XY']
        if legacy:
            edit=await session.get(BpmnDraftEdit,UUID(receipt['draft_id']));value=deepcopy(edit.receipt);value.pop('translation_scopes');edit.receipt=value;sign_draft_edit(edit);await session.commit()
        base,_=await validate(session,base,human,receipt['board_revision']);after=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        for key,delta in [('XY',(27,13)),('AD',(20,10)),('Exit',(0,0))]:
            assert after[key][0][:2]==(before[key][0][0]+delta[0],before[key][0][1]+delta[1])


async def test_removing_a_child_before_moving_its_group_does_not_resurrect_or_touch_it(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=await load_draft_projection(session,base);removed=old.nodes_by_key['X'].id
        receipt=await save(session,base,human,imported['board_revision'],[remove('X'),move('Deep',7,3)])
        assert receipt['translation_scopes']['operations']['1']['edge_keys']==[]
        assert str(removed) in receipt['deleted_node_ids']
        base,_=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        assert 'X' not in state.nodes_by_key and 'XY' not in state.edges_by_key
        assert state.nodes_by_key['Y'].x==old.nodes_by_key['Y'].x+7


async def test_restored_group_and_authored_connector_labels_follow_a_later_move(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base);undo=restore_operations(original)
        before=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        deleted=await save(session,base,human,imported['board_revision'],[remove()]);base,_=await validate(session,base,human,deleted['board_revision'])
        from app.models import Board
        revision=(await session.get(Board,base.board_id)).revision
        restored=await save(session,base,human,revision,undo)
        moved=await save(session,base,human,restored['board_revision'],[move('Sub',20,10)])
        base,_=await validate(session,base,human,moved['board_revision']);final=await load_draft_projection(session,base)
        after=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        for key in ('XY','AD'):assert after[key][0][:2]==(before[key][0][0]+20,before[key][0][1]+10)
        assert after['Exit']==before['Exit']
        assert final.nodes_by_key['A'].id==original.nodes_by_key['A'].id


@pytest.mark.parametrize('failure',['signature','version','missing-operation','wrong-root','wrong-kind-index','duplicate-edge','non-string-edge'])
async def test_scope_metadata_is_signed_and_schema_checked(client,auth,failure):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[move('Sub'),move('Deep')])
        edit=await session.get(BpmnDraftEdit,UUID(receipt['draft_id']));value=deepcopy(edit.receipt);scope=value['translation_scopes']
        if failure=='version':scope['format']='unknown'
        elif failure=='missing-operation':scope['operations'].pop('1')
        elif failure=='wrong-kind-index':scope['operations']['20']=scope['operations'].pop('1')
        elif failure in ('wrong-root','signature'):scope['operations']['0']['root_key']='Other process'
        elif failure=='duplicate-edge':scope['operations']['0']['edge_keys']=['XY','XY']
        else:scope['operations']['0']['edge_keys']=[1]
        edit.receipt=value
        if failure!='signature':sign_draft_edit(edit)
        with pytest.raises(BpmnDomainError):verify_draft_edit(edit)


async def test_reparent_then_group_move_uses_current_members_and_keeps_boundary_labels(client,auth):
    from test_bpmn_partial_geometry_drafts import XML
    from app.bpmn.normative_authoring_contract import BpmnPublicMoveDiShapeV1
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=await load_draft_projection(session,base)
        before=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        b=old.nodes_by_key['B']
        change=BpmnPublicMoveDiShapeV1(semantic_node_key='B',target_lane_key='LaneB',x=b.x,y=275,width=b.width,height=b.height)
        lane=old.nodes_by_key['LaneA']
        # Restore the lane partition after the exploratory move, keeping A moved.
        align=BpmnPublicMoveDiShapeV1(semantic_node_key='LaneA',x=lane.x,y=lane.y,width=lane.width,height=lane.height)
        receipt=await save(session,base,human,imported['board_revision'],[change,move('LaneA',0,-10),align])
        assert receipt['translation_scopes']['operations']['1']['edge_keys']==[]
        rows={row['payload']['bpmn_semantic_key']:row for row in receipt['changed_nodes']}
        assert rows['B']['x']==b.x and rows['B']['y']==275
        assert rows['A']['x']==old.nodes_by_key['A'].x and rows['A']['y']==old.nodes_by_key['A'].y-10
        base,_=await validate(session,base,human,receipt['board_revision']);final=await load_draft_projection(session,base)
        assert final.nodes_by_key['B'].parent_node_id==final.nodes_by_key['LaneB'].id
        assert final.nodes_by_key['B'].x==b.x and final.nodes_by_key['B'].y==275
        after=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        assert after['AB']==before['AB'] and after['BC']==before['BC']


async def test_convert_task_to_subprocess_then_move_in_one_request_validates(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=await load_draft_projection(session,base);task=old.nodes_by_key['A']
        convert=BpmnPublicEditElementV1(semantic_node_key='A',node_type='bpmnSubProcess',name='Converted group')
        receipt=await save(session,base,human,imported['board_revision'],[convert,move('A',20,10)])
        assert receipt['translation_scopes']['operations']['1']['edge_keys']==[]
        base,_=await validate(session,base,human,receipt['board_revision']);final=await load_draft_projection(session,base)
        assert final.nodes_by_key['A'].id==task.id and final.nodes_by_key['A'].node_type=='bpmnSubProcess'
        assert final.nodes_by_key['A'].x==task.x+20 and final.nodes_by_key['A'].y==task.y+10


@pytest.mark.parametrize('validated_delete',[False,True])
@pytest.mark.parametrize('legacy',[False,True])
async def test_move_and_remove_in_same_atomic_save_does_not_shift_restored_labels(client,auth,validated_delete,legacy):
    from app.models import Board
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=await load_draft_projection(session,base);undo=restore_operations(old)
        original_labels=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        deleted=await save(session,base,human,imported['board_revision'],[move('Sub',20,10),remove()])
        assert deleted['translation_scopes']['operations']['0']['edge_keys']==[]
        if legacy:
            edit=await session.get(BpmnDraftEdit,UUID(deleted['draft_id']));value=deepcopy(edit.receipt);value.pop('translation_scopes');edit.receipt=value;sign_draft_edit(edit);await session.commit()
        if validated_delete:base,_=await validate(session,base,human,deleted['board_revision'])
        revision=(await session.get(Board,base.board_id)).revision
        restored=await save(session,base,human,revision,undo)
        base,_=await validate(session,base,human,restored['board_revision']);final=await load_draft_projection(session,base)
        assert labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)==original_labels
        assert (final.nodes_by_key['A'].x,final.nodes_by_key['A'].y)==(old.nodes_by_key['A'].x,old.nodes_by_key['A'].y)


async def test_legacy_mixed_titles_and_repeated_moves_resolve_a_new_group_with_connectors(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicCreateFlowV1
    from test_bpmn_subprocess_lifecycle_drafts import rename
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    nodes,key=group();source,target=nodes[1:]
    flow=BpmnPublicCreateFlowV1(client_edge_id=uuid4(),flow_kind='sequence',source_node_key=node_key(source.client_node_id),target_node_key=node_key(target.client_node_id),source_side='right',target_side='left',label='New internal connector')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        created=await save(session,base,human,imported['board_revision'],[*nodes,flow])
        moved=await save(session,base,human,created['board_revision'],[rename(node_key(source.client_node_id),'Edited child'),rename('Outside','Edited outside'),move(key),move(key,7,3)])
        edit=await session.get(BpmnDraftEdit,UUID(moved['draft_id']));value=deepcopy(edit.receipt);value.pop('translation_scopes');edit.receipt=value;sign_draft_edit(edit);await session.commit()
        base,_=await validate(session,base,human,moved['board_revision']);final=await load_draft_projection(session,base)
        assert final.nodes_by_key[node_key(source.client_node_id)].x==source.x+19.25
        assert final.nodes_by_key[node_key(source.client_node_id)].label['text']=='Edited child'
        assert final.nodes_by_key['Outside'].label['text']=='Edited outside'
        assert any(row.id==flow.client_edge_id for row in final.edges_by_key.values())
