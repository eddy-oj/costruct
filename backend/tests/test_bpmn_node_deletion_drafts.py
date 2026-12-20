"""Node retirement does not require finishing unrelated draft fields."""
from uuid import UUID,uuid4
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Board,BpmnDefinition,BpmnDraftBase,CanvasNode,ModelObject
from app.bpmn.normative_authoring_contract import BpmnPublicRemoveElementV1,BpmnPublicEditElementV1
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.draft_journal import load_draft_projection
from test_bpmn_draft_journal import prepared
from test_bpmn_flow_creation_drafts import documented_xml
from test_bpmn_partial_geometry_drafts import save,title
from test_bpmn_node_creation_drafts import creation


def remove(key='A'):return BpmnPublicRemoveElementV1(semantic_element_key=key,element_kind='node')


async def test_delete_unnamed_node_and_incident_flow_then_validate(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);node_id=state.nodes_by_key['A'].id;model_id=state.nodes_by_key['A'].model_object_id
        first=await save(session,base,human,imported['board_revision'],[title('')])
        result=await save(session,base,human,first['board_revision'],[remove()])
        current=await load_draft_projection(session,base);assert 'A' not in current.nodes_by_key and 'AB' not in current.edges_by_key
        assert (await session.get(CanvasNode,node_id)).deleted_at is not None
        assert (await session.get(ModelObject,model_id)).deleted_at is not None
        validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=result['board_revision']);assert validated['validated'];await session.commit()
        assert 'First task' not in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


@pytest.mark.parametrize('same_batch',[False,True])
async def test_new_node_create_delete_validates_as_net_zero(client,auth,same_batch):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());new=creation();key='Node_'+new.client_node_id.hex
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base);ids={node.id for node in original.nodes_by_key.values()}
        if same_batch:result=await save(session,base,human,imported['board_revision'],[new,remove(key)])
        else:
            first=await save(session,base,human,imported['board_revision'],[new]);result=await save(session,base,human,first['board_revision'],[remove(key)])
        current=await load_draft_projection(session,base);assert {node.id for node in current.nodes_by_key.values()}==ids
        validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=result['board_revision']);assert validated['validated'];await session.commit()
        current=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(validated['base_id'])));assert {node.id for node in current.nodes_by_key.values()}==ids


async def test_delete_keeps_catalogue_item_placed_on_another_board(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);model_id=state.nodes_by_key['A'].model_object_id
        board=Board(project_id=base.project_id,name='Alias board');session.add(board);await session.flush()
        alias=CanvasNode(board_id=board.id,node_type='bpmnTask',model_object_id=model_id,x=0,y=0,width=120,height=80,payload={'modelObjectReference':True});session.add(alias);await session.commit();alias_id=alias.id
        result=await save(session,base,human,imported['board_revision'],[remove()])
        assert (await session.get(ModelObject,model_id)).deleted_at is None
        validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=result['board_revision']);assert validated['validated'];await session.commit()
        assert (await session.get(ModelObject,model_id)).deleted_at is None
        assert (await session.get(CanvasNode,alias_id)).deleted_at is None


@pytest.mark.parametrize('validated_delete',[False,True])
async def test_node_delete_undo_redo_keeps_native_and_catalogue_ids(client,auth,validated_delete):
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    from test_bpmn_flow_creation_drafts import restore_operation
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);node_id=state.nodes_by_key['A'].id;model_id=state.nodes_by_key['A'].model_object_id;flow=restore_operation(state)
        deleted=await save(session,base,human,imported['board_revision'],[remove()]);revision=deleted['board_revision']
        if validated_delete:
            validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=revision);assert validated['validated'];await session.commit();base=await session.get(BpmnDraftBase,UUID(validated['base_id']));revision=validated['board_revision']
        undo=[BpmnPublicRestoreNodeV1(client_node_id=node_id),flow]
        restored=await save(session,base,human,revision,undo)
        redone=await save(session,base,human,restored['board_revision'],[remove()])
        restored=await save(session,base,human,redone['board_revision'],undo)
        node=await session.get(CanvasNode,node_id);node.style={**node.style,'fill':'#345678'};node.label={**node.label,'fontSize':23};await session.commit()
        validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=restored['board_revision']);assert validated['validated'];await session.commit()
        current=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(validated['base_id'])))
        assert current.nodes_by_key['A'].id==node_id and current.nodes_by_key['A'].model_object_id==model_id
        assert current.nodes_by_key['A'].style['fill']=='#345678' and current.nodes_by_key['A'].label['fontSize']==23
        assert current.edges_by_key['AB'].id==flow.client_edge_id
        assert 'approval == accepted' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


async def test_restored_node_checkpoint_survives_live_journal_cleanup(client,auth):
    from sqlalchemy import delete
    from app.models import BpmnDraftEdit,Project,ProjectVersion,User
    from app.project_versions import create_project_version,project_version_board_snapshot
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    from test_bpmn_flow_creation_drafts import restore_operation
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);definition_id=base.definition_id;project_id=base.project_id;state=await load_draft_projection(session,base);identity=state.nodes_by_key['A'].id;flow=restore_operation(state)
        removed=await save(session,base,human,imported['board_revision'],[remove()]);validated=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=removed['board_revision']);await session.commit();assert validated['validated'];base=await session.get(BpmnDraftBase,UUID(validated['base_id']))
        restored=await save(session,base,human,validated['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=identity),flow,BpmnPublicEditElementV1(semantic_node_key='B',node_type='bpmnTask',name='',subtype='task')])
        owner=(await session.get(Project,project_id)).owner_id;version=await create_project_version(session,project_id,await session.get(User,owner),'Restored node pending validation');await session.commit();version_id=version.id
        preview=await project_version_board_snapshot(session,project_id,version.id,UUID(board['id']),human);assert str(identity) in {row['id'] for row in preview['nodes']}
        await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id));await session.execute(delete(BpmnDraftBase).where(BpmnDraftBase.definition_id==definition_id));await session.commit()
    response=await client.post(f'/api/v1/projects/{project_id}/versions/{version_id}/restore',headers=auth,json={'confirmation':'RESTORE'});assert response.status_code==200,response.text
    async with SessionLocal() as session:
        latest=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id,BpmnDraftEdit.pending.is_(True)).order_by(BpmnDraftEdit.board_revision.desc()));base=await session.get(BpmnDraftBase,latest.base_id)
        repaired=await save(session,base,latest.actor_id,(await session.get(Board,base.board_id)).revision,[BpmnPublicEditElementV1(semantic_node_key='B',node_type='bpmnTask',name='Recovered second task',subtype='task')])
        result=await materialize_draft_base(session,base=base,user_id=latest.actor_id,expected_board_revision=repaired['board_revision']);assert result['validated'];await session.commit()
        assert (await session.get(CanvasNode,identity)).deleted_at is None


@pytest.mark.parametrize('kind,subtype',[('bpmnTask','userTask'),('bpmnGateway','parallel'),('bpmnStartEvent',''),('bpmnIntermediateEvent','message'),('bpmnEndEvent',''),('bpmnDataObject',''),('bpmnAnnotation','')])
async def test_leaf_node_kind_restores_after_validation(client,auth,kind,subtype):
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml());new=creation().model_copy(update={'node_type':kind,'subtype':subtype});key='Node_'+new.client_node_id.hex
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);saved=await save(session,base,human,imported['board_revision'],[new])
        valid=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);assert valid['validated'];await session.commit();base=await session.get(BpmnDraftBase,UUID(valid['base_id']))
        model_id=(await session.get(CanvasNode,new.client_node_id)).model_object_id
        deleted=await save(session,base,human,valid['board_revision'],[remove(key)])
        valid=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=deleted['board_revision']);assert valid['validated'];await session.commit();base=await session.get(BpmnDraftBase,UUID(valid['base_id']))
        restored=await save(session,base,human,valid['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=new.client_node_id)])
        valid=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=restored['board_revision']);assert valid['validated'];await session.commit()
        node=await session.get(CanvasNode,new.client_node_id);assert node.deleted_at is None and node.node_type==kind and node.model_object_id==model_id


@pytest.mark.parametrize('permission',['view','none'])
async def test_restoring_deleted_node_keeps_current_catalogue_permissions(client,auth,permission):
    from app.models import Project,ContentAccessPolicy,ContentAccessGrant
    from fastapi import HTTPException
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);identity=state.nodes_by_key['A'].id;model_id=state.nodes_by_key['A'].model_object_id;board_id=base.board_id
        removed=await save(session,base,human,imported['board_revision'],[remove()])
        owner=(await session.get(Project,base.project_id)).owner_id;policy=ContentAccessPolicy(project_id=base.project_id,resource_type='model_object',resource_id=model_id,created_by_id=owner,updated_by_id=owner);session.add(policy);await session.flush()
        if permission!='none':session.add(ContentAccessGrant(policy_id=policy.id,user_id=human,permission=permission))
        await session.commit()
        with pytest.raises(HTTPException) as caught:await save(session,base,human,removed['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=identity)])
        assert caught.value.status_code==(403 if permission=='view' else 404)
        await session.rollback();assert (await session.get(CanvasNode,identity)).deleted_at is not None
        assert (await session.get(Board,board_id)).revision==removed['board_revision']


@pytest.mark.parametrize('validated_delete',[False,True])
@pytest.mark.parametrize('detach_after_restore',[False,True])
async def test_task_and_attached_event_restore_with_original_definition(client,auth,validated_delete,detach_after_restore):
    from lxml import etree
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1,BpmnPublicCreateFlowV1,BpmnPublicDetachBoundaryEventV1
    from test_bpmn_detached_event_drafts import fixture_xml
    from test_bpmn_partial_geometry_drafts import MODEL
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(timer=True,anonymous=True))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        task=state.nodes_by_key['Verify'];event=state.nodes_by_key['ReceiptError'];edge=state.edges_by_key['EventFlow']
        restore=[BpmnPublicRestoreNodeV1(client_node_id=row.id) for row in (task,event)]
        restore.append(BpmnPublicCreateFlowV1(client_edge_id=edge.id,flow_kind='sequence',source_node_key='ReceiptError',target_node_key='Receiver',source_side=edge.source['port'],source_offset=edge.source['offset'],target_side=edge.target['port'],target_offset=edge.target['offset'],waypoints=edge.waypoints if edge.style.get('manualRoute') else [],label=edge.label))
        deleted=await save(session,base,human,imported['board_revision'],[remove('Verify')]);revision=deleted['board_revision']
        state=await load_draft_projection(session,base);assert 'Verify' not in state.nodes_by_key and 'ReceiptError' not in state.nodes_by_key and 'EventFlow' not in state.edges_by_key
        if validated_delete:
            valid=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=revision);assert valid['validated'];await session.commit();base=await session.get(BpmnDraftBase,UUID(valid['base_id']));revision=valid['board_revision']
        if detach_after_restore:restore.append(BpmnPublicDetachBoundaryEventV1(semantic_node_key='ReceiptError',target_lane_key='Operations',x=350,y=230,width=36,height=36))
        saved=await save(session,base,human,revision,restore)
        valid=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);assert valid['validated'];await session.commit()
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(valid['base_id'])))
        assert state.nodes_by_key['Verify'].id==task.id and state.nodes_by_key['ReceiptError'].id==event.id
        assert state.edges_by_key['EventFlow'].id==edge.id
        xml=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        kind='intermediateCatchEvent' if detach_after_restore else 'boundaryEvent';native=xml.find(f'.//{{{MODEL}}}{kind}[@id="ReceiptError"]')
        assert native is not None and native.find(f'{{{MODEL}}}timerEventDefinition/{{{MODEL}}}timeDuration').text=='PT5M'
        assert native.get('attachedToRef')==(None if detach_after_restore else 'Verify')


@pytest.mark.parametrize('damage',['linked','locked','changed_tombstone','foreign_tombstone'])
async def test_node_lifecycle_keeps_link_lock_and_recovery_scope_checks(client,auth,damage):
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    from app.bpmn.schemas import BpmnDomainError
    from datetime import datetime,timezone
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);identity=state.nodes_by_key['A'].id;board_id=base.board_id;revision=imported['board_revision']
        if damage in {'linked','locked'}:
            row=await session.get(CanvasNode,identity)
            if damage=='linked':row.source_model_object_id=state.nodes_by_key['B'].model_object_id
            else:row.locked=True
            await session.commit();operation=remove()
        else:
            if damage=='changed_tombstone':
                receipt=await save(session,base,human,revision,[remove()]);revision=receipt['board_revision'];row=await session.get(CanvasNode,identity);row.label={**row.label,'text':'Changed outside signed history'}
            else:
                board=Board(project_id=base.project_id,name='Another board');session.add(board);await session.flush();row=CanvasNode(board_id=board.id,node_type='bpmnTask',x=0,y=0,width=120,height=80,deleted_at=datetime.now(timezone.utc));session.add(row);await session.flush();identity=row.id
            await session.commit();operation=BpmnPublicRestoreNodeV1(client_node_id=identity)
        with pytest.raises(BpmnDomainError):await save(session,base,human,revision,[operation])
        await session.rollback();assert (await session.get(Board,board_id)).revision==revision
