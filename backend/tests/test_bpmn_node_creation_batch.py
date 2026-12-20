"""Batch planning stays bounded while identities, access and drafts stay exact."""
from collections import Counter
from types import SimpleNamespace
from uuid import UUID,uuid4
import pytest
from sqlalchemy import event,select,func,update
from app.database import SessionLocal,engine
from app.models import BpmnDraftBase,BpmnDraftEdit,Board,CanvasNode,ModelObject,ProjectMembership
from app.bpmn.canvas_query import CanvasReadRow
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_operations import compile_draft_operations
from app.bpmn.draft_node_creation import catalogue_id,node_key,NodeCreationBatch
from test_bpmn_node_creation_drafts import creation
from test_bpmn_restore_bundle import ready
from test_bpmn_partial_geometry_drafts import save
from test_bpmn_subprocess_lifecycle_drafts import remove,rename


def node(name='Batch task',parent='Lane'):
    return creation().model_copy(update={'name':name,'parent_node_key':parent})


async def test_many_creations_share_identity_name_and_parent_lookups_and_scan_order_once(client,auth,monkeypatch):
    from app import content_access_bulk
    base_id,human,_ops,_request,_headers,_url=await ready(client,auth)
    calls=[];original=content_access_bulk.require_model_object_edit_permissions
    async def permission(session,project_id,user_id,resource_ids,**kwargs):
        calls.extend((identity,kwargs.get('include_deleted',False)) for identity in resource_ids)
        return await original(session,project_id,user_id,resource_ids,**kwargs)
    monkeypatch.setattr(content_access_bulk,'require_model_object_edit_permissions',permission)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        highest=max(row.sort_order for row in state.nodes_by_key.values());reads=Counter();statements=[]
        class Observed(CanvasReadRow):
            def __getattr__(self,key):
                if key=='sort_order':reads[str(self['id'])]+=1
                return super().__getattr__(key)
        state.nodes_by_key={key:Observed(row) for key,row in state.nodes_by_key.items()}
        operations=[node('Batch title é') for _ in range(80)]
        def record(conn,cursor,statement,parameters,context,many):statements.append(statement)
        event.listen(engine.sync_engine,'before_cursor_execute',record)
        try:_before,after=await compile_draft_operations(session,base=base,operations=operations,_verified_native_state=state,_actor_id=human)
        finally:event.remove(engine.sync_engine,'before_cursor_execute',record)
        assert sum(reads.values())==len(state.nodes_by_key)
        assert sum(s.lstrip().startswith('SELECT canvas_nodes.id \n') and 'WHERE canvas_nodes.id IN (' in s for s in statements)==1
        assert sum(s.lstrip().startswith('SELECT model_objects.id \n') and 'WHERE model_objects.id IN (' in s for s in statements)==1
        assert sum(s.lstrip().startswith('SELECT model_objects.id, model_objects.name') for s in statements)==1
        assert len(calls)==len(set(calls)) and calls
        assert [after['nodes'][str(op.client_node_id)]['sort_order'] for op in operations]==list(range(highest+1,highest+81))
        assert [after['model_objects'][str(catalogue_id(op.client_node_id))]['name'] for op in operations]==['Batch title é']+[f'Batch title é ({i})' for i in range(1,80)]
        assert all(after['nodes'][str(op.client_node_id)]['label']['text']=='Batch title é' for op in operations)


async def test_public_batch_is_durable_and_exactly_replayable_for_a_different_editor(client,auth):
    base_id,human,_ops,request,headers,url=await ready(client,auth)
    operations=[node(name) for name in ('Batch title','Batch title','')]
    request.update(client_request_id='batch-create',operations=[op.model_dump(mode='json') for op in operations])
    first=await client.post(url+'/operations',headers=headers,json=request);assert first.status_code==200,first.text
    receipt=first.json();assert receipt['requires_validation'] and len(receipt['changed_nodes'])==3
    assert (await client.post(url+'/operations',headers=headers,json=request)).content==first.content
    async with SessionLocal() as session:
        for op in operations:
            saved=await session.get(CanvasNode,op.client_node_id)
            assert saved.deleted_at is None and saved.label['text']==op.name
            assert saved.model_object_id==catalogue_id(op.client_node_id)
        assert (await session.get(Board,UUID(request['board_id']))).revision==receipt['board_revision']


@pytest.mark.parametrize('collision',['duplicate-request','saved-node','deleted-node','catalogue'])
async def test_any_existing_or_duplicate_identity_rejects_the_whole_batch(client,auth,collision):
    base_id,human,restores,request,headers,url=await ready(client,auth)
    first,second=node(),node();ids=[first.client_node_id,second.client_node_id]
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        if collision=='duplicate-request':second=second.model_copy(update={'client_node_id':first.client_node_id})
        elif collision in ('saved-node','deleted-node'):
            second=second.model_copy(update={'client_node_id':restores[0].client_node_id})
            if collision=='deleted-node':
                deletion=await save(session,base,human,request['expected_board_revision'],[remove()]);request['expected_board_revision']=deletion['board_revision']
        else:
            session.add(ModelObject(id=catalogue_id(second.client_node_id),project_id=base.project_id,object_type='bpmnTask',name='Reserved catalogue identity',metadata_values={}))
            await session.commit()
        count=await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.board_id==base.board_id))
    request.update(client_request_id='batch-collision',operations=[op.model_dump(mode='json') for op in [first,second]])
    response=await client.post(url+'/operations',headers=headers,json=request);assert response.status_code==409,response.text
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(request['board_id']))).revision==request['expected_board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.board_id==UUID(request['board_id'])))==count
        assert await session.get(CanvasNode,ids[0]) is None
        if collision in ('duplicate-request','catalogue'):assert await session.get(CanvasNode,ids[1]) is None


async def test_restore_highest_node_then_create_keeps_append_order(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    base_id,human,_ops,request,_headers,_url=await ready(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        key,highest=max(((key,row) for key,row in state.nodes_by_key.items() if row.node_type not in {'bpmnContainer','bpmnPool','bpmnLane'}),key=lambda item:item[1].sort_order)
        deletion=await save(session,base,human,request['expected_board_revision'],[remove(key)])
        first,second=node('After restored node'),node('After restored node')
        receipt=await save(session,base,human,deletion['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=highest.id),first,second])
        rows={row['id']:row for row in receipt['changed_nodes']}
        assert rows[str(first.client_node_id)]['sort_order']>highest.sort_order
        assert rows[str(second.client_node_id)]['sort_order']==rows[str(first.client_node_id)]['sort_order']+1


async def test_create_remove_and_create_reuses_a_transient_name_without_persisting_the_removed_identity(client,auth):
    base_id,_human,_ops,request,headers,url=await ready(client,auth)
    first,second=node('Transient name'),node('Transient name')
    operations=[first,remove(node_key(first.client_node_id)),second]
    request.update(client_request_id='transient-create',operations=[op.model_dump(mode='json') for op in operations])
    response=await client.post(url+'/operations',headers=headers,json=request);assert response.status_code==200,response.text
    assert {row['id'] for row in response.json()['changed_nodes']}=={str(second.client_node_id)}
    async with SessionLocal() as session:
        assert await session.get(CanvasNode,first.client_node_id) is None
        assert await session.get(ModelObject,catalogue_id(first.client_node_id)) is None
        assert (await session.get(ModelObject,catalogue_id(second.client_node_id))).name=='Transient name'


async def test_remove_then_rename_beside_a_creation_batch_does_not_treat_deleted_models_as_names(client,auth):
    _base_id,_human,_ops,request,headers,url=await ready(client,auth)
    operations=[remove(),rename('Outside','Renamed outside task'),node('First new task'),node('Second new task')]
    request.update(client_request_id='delete-rename-create',operations=[op.model_dump(mode='json') for op in operations])
    response=await client.post(url+'/operations',headers=headers,json=request);assert response.status_code==200,response.text
    assert any(row['label']['text']=='Renamed outside task' for row in response.json()['changed_nodes'])


async def test_name_snapshot_includes_catalogue_entries_added_during_actor_resolution(client,auth,monkeypatch):
    from app.bpmn import actor_catalogue
    base_id,human,_ops,_request,_headers,_url=await ready(client,auth)
    original=actor_catalogue.resolve_actor_draft_operations
    async def resolve(session,project_id,operations,**kwargs):
        result=await original(session,project_id,operations,**kwargs)
        session.add(ModelObject(id=uuid4(),project_id=project_id,object_type='bpmnTask',name='Generated actor name',metadata_values={}))
        await session.flush()
        return result
    monkeypatch.setattr(actor_catalogue,'resolve_actor_draft_operations',resolve)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        _before,after=await compile_draft_operations(session,base=base,operations=[node('Generated actor name'),node('Generated actor name')],_actor_id=human)
        assert {row['name'] for row in after['model_objects'].values()}=={'Generated actor name (1)','Generated actor name (2)'}


async def test_writer_rechecks_access_after_compiler_parent_checks(client,auth,monkeypatch):
    from app.bpmn import draft_node_creation
    base_id,human,_ops,request,headers,url=await ready(client,auth)
    operations=[node('Protected batch one'),node('Protected batch two')];original=draft_node_creation.create_node;calls=0
    async def create(session,operation,**kwargs):
        nonlocal calls
        calls+=1
        if calls==2:
            await session.execute(update(ProjectMembership).where(ProjectMembership.project_id==kwargs['base'].project_id,ProjectMembership.user_id==human).values(role='viewer'))
        return await original(session,operation,**kwargs)
    monkeypatch.setattr(draft_node_creation,'create_node',create)
    request.update(client_request_id='access-changed-during-compile',operations=[op.model_dump(mode='json') for op in operations])
    response=await client.post(url+'/operations',headers=headers,json=request);assert response.status_code==403,response.text
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(request['board_id']))).revision==request['expected_board_revision']
        assert all([await session.get(CanvasNode,op.client_node_id) is None for op in operations])


def test_negative_and_empty_order_use_the_existing_append_convention():
    batch=NodeCreationBatch({'first':SimpleNamespace(sort_order=-9)},[],[],None)
    assert batch.next_sort_order==-8
    batch.record_order(-5);assert batch.next_sort_order==-4
    empty=NodeCreationBatch({},[],[],None);assert empty.next_sort_order==0


async def test_full_title_form_with_empty_inapplicable_fields_saves_replays_and_validates(client,auth):
    from app.bpmn.draft_operations import normalize_draft_operations
    _base_id,_human,_ops,request,headers,url=await ready(client,auth)
    operation=rename('Outside','Title from complete form')
    original_fields=set(operation.model_fields_set)
    payload=operation.model_dump(mode='json')
    full=type(operation).model_validate(payload)
    normalized=normalize_draft_operations([full])[0]
    assert full.model_fields_set==set(payload)
    assert operation.model_fields_set==original_fields
    assert 'actor_binding' not in normalized.model_fields_set and 'view_binding' not in normalized.model_fields_set
    assert 'agent_binding' in normalized.model_fields_set and normalized.agent_binding is None
    request.update(client_request_id='full-title-form',operations=[payload])
    saved=await client.post(url+'/operations',headers=headers,json=request);assert saved.status_code==200,saved.text
    assert saved.json()['changed_nodes'][0]['label']['text']=='Title from complete form'
    assert (await client.post(url+'/operations',headers=headers,json=request)).content==saved.content
    validation={key:value for key,value in request.items() if key not in {'client_request_id','operations'}}
    validation['expected_board_revision']=saved.json()['board_revision']
    checked=await client.post(url+'/validate',headers=headers,json=validation);assert checked.status_code==200,checked.text
    assert checked.json()['validated']
    assert (await client.post(url+'/operations',headers=headers,json=request)).content==saved.content


def test_normalization_preserves_applicable_clears_and_nonempty_wrong_target_values():
    from app.bpmn.draft_operations import normalize_draft_operations
    from test_bpmn_lane_actor_drafts import lane,actor
    clear=lane(actor_binding=None)
    assert normalize_draft_operations([clear])[0] is clear
    invalid=lane(actor_binding=actor()).model_copy(update={'node_type':'bpmnTask'})
    assert normalize_draft_operations([invalid])[0] is invalid
    assert invalid.actor_binding is not None
