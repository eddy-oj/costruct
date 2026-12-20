"""Native node creation must preserve identities without validating siblings."""
from uuid import UUID,uuid4
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Board,BpmnDefinition,BpmnDraftBase,CanvasNode,ModelObject
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.normative_authoring_contract import BpmnPublicCreateNodeV1
from test_bpmn_draft_journal import prepared
from test_bpmn_flow_creation_drafts import documented_xml
from test_bpmn_partial_geometry_drafts import title,save


def creation(**kwargs):
    return BpmnPublicCreateNodeV1(client_node_id=uuid4(),node_type='bpmnTask',name='New task',x=200,y=200,width=120,height=80,**kwargs)


async def test_new_node_beside_an_unfinished_title_saves_and_replays_without_xml_work(client,auth,monkeypatch):
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    operation=creation()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);before=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        unfinished=await save(session,base,human,imported['board_revision'],[title('')])
        request=dict(base=base,user_id=human,client_request_id='new-node-replay',expected_board_revision=unfinished['board_revision'],operations=[operation])
        receipt=await save_draft_operations(session,**request);await session.commit()
        assert str(operation.client_node_id) in receipt['changed_node_ids']
        node=await session.get(CanvasNode,operation.client_node_id)
        assert node is not None and node.deleted_at is None and node.board_id==UUID(board['id'])
        assert node.label['text']=='New task'
        assert (await session.get(ModelObject,node.model_object_id)).project_id==UUID(project['id'])
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==before
        replay=await save_draft_operations(session,**request);await session.commit();assert replay==receipt
        projection=await load_draft_projection(session,base);assert any(row.id==node.id for row in projection.nodes_by_key.values())


async def test_new_node_validates_with_same_native_and_catalogue_identity(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    operation=creation()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        receipt=await save(session,base,human,imported['board_revision'],[operation])
        node=await session.get(CanvasNode,operation.client_node_id);model_id=node.model_object_id;key=node.payload['bpmn_semantic_key']
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);assert result['validated'];await session.commit()
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key[key].id==operation.client_node_id
        assert state.nodes_by_key[key].model_object_id==model_id
        assert state.nodes_by_key[key].label['text']=='New task'


@pytest.mark.parametrize('alias',[False,True])
async def test_new_node_history_restores_after_live_journal_cleanup(client,auth,alias):
    from sqlalchemy import delete
    from app.models import BpmnDraftEdit,Project,ProjectVersion,User
    from app.project_versions import create_project_version,reconstruct_version_state,project_version_board_snapshot
    _p,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    operation=creation()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);project_id=base.project_id;definition_id=base.definition_id
        receipt=await save(session,base,human,imported['board_revision'],[title(''),operation])
        node=await session.get(CanvasNode,operation.client_node_id);model_id=node.model_object_id;node.style={**node.style,'fill':'#345678'};await session.commit()
        alias_id=None
        if alias:
            other=Board(project_id=project_id,name='Linked view of unfinished node');session.add(other);await session.flush()
            linked=CanvasNode(id=uuid4(),board_id=other.id,node_type='bpmnTask',model_object_id=model_id,x=0,y=0,width=120,height=80,payload={'modelObjectReference':True})
            session.add(linked);await session.flush();alias_id=linked.id
        owner=(await session.get(Project,project_id)).owner_id
        version=await create_project_version(session,project_id,await session.get(User,owner),'Unfinished new node');await session.commit();version_id=version.id
        if alias:
            canonical=await reconstruct_version_state(session,version)
            assert str(model_id) in canonical['sections']['model_objects']
            assert canonical['sections']['canvas_nodes'][str(alias_id)]['model_object_id']==str(model_id)
        preview=await project_version_board_snapshot(session,project_id,version.id,base.board_id,human)
        saved=next(row for row in preview['nodes'] if row['id']==str(operation.client_node_id));assert saved['style']['fill']=='#345678'
        fixed=await save(session,base,human,receipt['board_revision'],[title('Later fixed title')])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fixed['board_revision']);assert result['validated'];await session.commit()
        await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id));await session.execute(delete(BpmnDraftBase).where(BpmnDraftBase.definition_id==definition_id));await session.commit()
    response=await client.post(f'/api/v1/projects/{project_id}/versions/{version_id}/restore',headers=auth,json={'confirmation':'RESTORE'})
    assert response.status_code==200,response.text
    async with SessionLocal() as session:
        latest=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id,BpmnDraftEdit.pending.is_(True)).order_by(BpmnDraftEdit.board_revision.desc()))
        base=await session.get(BpmnDraftBase,latest.base_id);node=await session.get(CanvasNode,operation.client_node_id)
        assert node.deleted_at is None and node.model_object_id==model_id and node.style['fill']=='#345678'
        if alias:
            linked=await session.get(CanvasNode,alias_id);assert linked.deleted_at is None and linked.model_object_id==model_id
            assert (await session.get(ModelObject,model_id)).deleted_at is None
        fixed=await save(session,base,latest.actor_id,(await session.get(Board,base.board_id)).revision,[title('Recovered title')])
        result=await materialize_draft_base(session,base=base,user_id=latest.actor_id,expected_board_revision=fixed['board_revision']);assert result['validated'];await session.commit()
        assert (await session.get(CanvasNode,operation.client_node_id)).model_object_id==model_id


@pytest.mark.parametrize('kind,subtype',[('bpmnTask','userTask'),('bpmnGateway','parallel'),('bpmnStartEvent',''),('bpmnIntermediateEvent','message'),('bpmnEndEvent',''),('bpmnDataObject',''),('bpmnAnnotation','')])
async def test_new_node_kinds_validate_without_changing_identity(client,auth,kind,subtype):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    operation=creation().model_copy(update={'node_type':kind,'subtype':subtype,'style':{'fill':'#123456'},'label_style':{'fontSize':22}})
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[operation])
        node=await session.get(CanvasNode,operation.client_node_id);model_id=node.model_object_id
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);assert result['validated'];await session.commit()
        node=await session.get(CanvasNode,operation.client_node_id)
        assert node.deleted_at is None and node.model_object_id==model_id and node.node_type==kind
        assert node.style['fill']=='#123456' and node.label['fontSize']==22


async def test_new_nodes_connect_rename_and_move_in_one_native_batch(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicCreateFlowV1,BpmnPublicEditElementV1,BpmnPublicMoveDiShapeV1
    from app.bpmn.draft_node_creation import node_key
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    first,second=creation(),creation();first_key,second_key=node_key(first.client_node_id),node_key(second.client_node_id)
    edge=BpmnPublicCreateFlowV1(client_edge_id=uuid4(),flow_kind='sequence',source_node_key=first_key,target_node_key=second_key,source_side='right',target_side='left')
    rename=BpmnPublicEditElementV1(semantic_node_key=first_key,node_type='bpmnTask',name='Edited new task',subtype='serviceTask')
    move=BpmnPublicMoveDiShapeV1(semantic_node_key=second_key,x=450,y=250,width=160,height=90)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[first,second,edge,rename,move])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);assert result['validated'];await session.commit()
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key[first_key].label['text']=='Edited new task'
        assert state.nodes_by_key[first_key].payload['bpmn_task_type']=='serviceTask'
        assert state.nodes_by_key[second_key].x==450 and state.nodes_by_key[second_key].width==160
        assert any(row.id==edge.client_edge_id for row in state.edges_by_key.values())


async def test_blank_new_node_warns_at_validate_and_remains_saved(client,auth):
    from app.security import create_access_token
    project,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    operation=creation().model_copy(update={'name':''})
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[operation]);scope={'base_id':str(base.id),'board_id':str(base.board_id),'process_id':str(base.process_id),'expected_board_revision':receipt['board_revision']};definition_id=base.definition_id
    response=await client.post(f"/api/v1/projects/{project['id']}/bpmn/definitions/{definition_id}/drafts/validate",headers={'Authorization':'Bearer '+create_access_token(human)},json=scope)
    assert response.status_code==200,response.text
    result=response.json();assert result['validated'] is False
    warned={item for finding in result['validation']['findings'] for item in finding.get('data',{}).get('node_ids',[])}
    assert str(operation.client_node_id) in warned
    async with SessionLocal() as session:
        node=await session.get(CanvasNode,operation.client_node_id);assert node.deleted_at is None and node.label['text']==''
        assert (await session.get(Board,base.board_id)).revision==receipt['board_revision']


@pytest.mark.parametrize('control',['locked','hidden'])
async def test_creation_keeps_parent_controls_atomic(client,auth,control):
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());operation=creation()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id;root=await session.get(CanvasNode,base.process_id);setattr(root,control,True);await session.commit()
        with pytest.raises(BpmnDomainError):await save_draft_operations(session,base=base,user_id=human,client_request_id='protected-new-node',expected_board_revision=imported['board_revision'],operations=[operation])
        await session.rollback();assert await session.get(CanvasNode,operation.client_node_id) is None
        assert (await session.get(Board,board_id)).revision==imported['board_revision']


async def test_creation_cannot_reuse_an_existing_node_identity(client,auth):
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);existing=state.nodes_by_key['A'];existing_id=existing.id
        operation=creation().model_copy(update={'client_node_id':existing.id})
        with pytest.raises(BpmnDomainError):await save_draft_operations(session,base=base,user_id=human,client_request_id='occupied-node-id',expected_board_revision=imported['board_revision'],operations=[operation])
        await session.rollback();assert (await session.get(CanvasNode,existing_id)).label['text']=='First task'


async def test_new_node_cannot_enter_a_read_only_lane(client,auth):
    from app.models import Project,ContentAccessPolicy,ContentAccessGrant
    from fastapi import HTTPException
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());operation=creation(parent_node_key='LaneA')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id;state=await load_draft_projection(session,base);lane=state.nodes_by_key['LaneA'];owner=(await session.get(Project,base.project_id)).owner_id
        policy=ContentAccessPolicy(project_id=base.project_id,resource_type='model_object',resource_id=lane.model_object_id,created_by_id=owner,updated_by_id=owner);session.add(policy);await session.flush();session.add(ContentAccessGrant(policy_id=policy.id,user_id=human,permission='view'));await session.commit()
        with pytest.raises(HTTPException) as caught:await save_draft_operations(session,base=base,user_id=human,client_request_id='read-only-parent',expected_board_revision=imported['board_revision'],operations=[operation])
        assert caught.value.status_code==403
        await session.rollback();assert await session.get(CanvasNode,operation.client_node_id) is None
        assert (await session.get(Board,board_id)).revision==imported['board_revision']


async def test_raw_row_images_cannot_create_nodes_or_catalogue_items(client,auth):
    from app.bpmn.draft_operations import compile_draft_operations
    from app.bpmn.draft_journal import append_verified_draft_rows
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());operation=creation()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id
        before,after=await compile_draft_operations(session,base=base,operations=[operation],_actor_id=human)
        with pytest.raises(BpmnDomainError):await append_verified_draft_rows(session,base=base,user_id=human,client_request_id='raw-node-creation-denied',expected_board_revision=imported['board_revision'],operations=[operation.model_dump(mode='json')],before_rows=before,after_rows=after)
        await session.rollback();assert await session.get(CanvasNode,operation.client_node_id) is None
        assert (await session.get(Board,board_id)).revision==imported['board_revision']


async def test_new_task_retains_ai_classification_after_validation(client,auth):
    from test_bpmn_binding_drafts import AI
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    from app.bpmn.draft_node_creation import node_key
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());operation=creation();key=node_key(operation.client_node_id)
    edited=BpmnPublicEditElementV1(semantic_node_key=key,node_type='bpmnTask',name='Classified new task',subtype='task',agent_binding=AI)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[operation,edited])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);assert result['validated'];await session.commit()
        node=await session.get(CanvasNode,operation.client_node_id);assert node.payload['bpmn_agent_activity_binding']==AI
        assert 'agentActivityBinding' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


@pytest.mark.parametrize('permission',['view','none'])
async def test_deleted_creation_replay_checks_current_permissions_without_resurrecting_node(client,auth,permission):
    from fastapi import HTTPException
    from app.models import Project,ContentAccessPolicy,ContentAccessGrant
    from app.bpmn.normative_authoring_contract import BpmnNormativeMutationRequestV1,BpmnPublicRemoveElementV1
    from app.bpmn.normative_authoring_service import commit_normative_operations
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());operation=creation()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id;project_id=base.project_id;definition_id=base.definition_id
        request=dict(base=base,user_id=human,client_request_id='deleted-node-exact-replay',expected_board_revision=imported['board_revision'],operations=[operation])
        receipt=await save_draft_operations(session,**request);await session.commit()
        node=await session.get(CanvasNode,operation.client_node_id);model_id=node.model_object_id;key=node.payload['bpmn_semantic_key']
        validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);assert validated['validated'];await session.commit()
        payload=BpmnNormativeMutationRequestV1(board_id=board_id,process_id=base.process_id,client_request_id='delete-newly-validated-node',expected_board_revision=validated['board_revision'],expected_definition_revision=validated['definition_revision'],expected_graph_sha256=validated['result_graph_sha256'],operations=[BpmnPublicRemoveElementV1(semantic_element_key=key,element_kind='node')])
        await commit_normative_operations(session,project_id=project_id,definition_id=definition_id,user_id=human,request=payload);await session.commit()
        revision=(await session.get(Board,board_id)).revision
        assert (await session.get(CanvasNode,operation.client_node_id)).deleted_at is not None
        assert await save_draft_operations(session,**request)==receipt
        await session.commit();assert (await session.get(Board,board_id)).revision==revision
        assert (await session.get(CanvasNode,operation.client_node_id)).deleted_at is not None
        owner=(await session.get(Project,project_id)).owner_id
        policy=ContentAccessPolicy(project_id=project_id,resource_type='model_object',resource_id=model_id,created_by_id=owner,updated_by_id=owner);session.add(policy);await session.flush()
        if permission!='none':session.add(ContentAccessGrant(policy_id=policy.id,user_id=human,permission=permission))
        await session.commit()
        with pytest.raises(HTTPException) as caught:await save_draft_operations(session,**request)
        assert caught.value.status_code==(403 if permission=='view' else 404)
        await session.rollback();assert (await session.get(Board,board_id)).revision==revision
        assert (await session.get(CanvasNode,operation.client_node_id)).deleted_at is not None
