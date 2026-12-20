"""Subprocess lifecycle stays recoverable while unrelated BPMN is unfinished."""
from copy import deepcopy
from uuid import UUID,uuid4
from lxml import etree
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDefinition,CanvasNode
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicCreateNodeV1,BpmnPublicCreateFlowV1,BpmnPublicRestoreNodeV1,BpmnPublicRemoveElementV1,BpmnPublicEditElementV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import save,labels,MODEL
from test_bpmn_subprocess_geometry_drafts import subprocess_xml

TREE={'Sub','A','Deep','X','Y','Alert'}
def remove(key='Sub'):return BpmnPublicRemoveElementV1(semantic_element_key=key,element_kind='node')
def rename(key,name):return BpmnPublicEditElementV1(semantic_node_key=key,node_type='bpmnTask',subtype='task',name=name)
def new_node(kind='bpmnSubProcess',parent='Lane',name='New subprocess',x=120,y=490,width=500,height=90):
    return BpmnPublicCreateNodeV1(client_node_id=uuid4(),node_type=kind,parent_node_key=parent,name=name,x=x,y=y,width=width,height=height)
def restore_operations(state,keys=TREE):
    by_id={row.id:key for key,row in state.nodes_by_key.items()}
    # Parent ordering is explicit; boundary events attach after their owner.
    node_keys=[key for key in ('Sub','Deep','A','X','Y','Alert') if key in keys]
    result=[BpmnPublicRestoreNodeV1(client_node_id=state.nodes_by_key[key].id) for key in node_keys]
    for edge in state.edges_by_key.values():
        if not (by_id[edge.source_node_id] in keys or by_id[edge.target_node_id] in keys):continue
        result.append(BpmnPublicCreateFlowV1(client_edge_id=edge.id,flow_kind=edge.style['bpmnFlowKind'],source_node_key=by_id[edge.source_node_id],target_node_key=by_id[edge.target_node_id],source_side=edge.source['port'],source_offset=edge.source['offset'],target_side=edge.target['port'],target_offset=edge.target['offset'],waypoints=edge.waypoints if edge.style.get('manualRoute') else [],label=edge.label))
    return result
async def validate(session,base,human,revision):
    result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=revision);assert result['validated'];await session.commit()
    return await session.get(BpmnDraftBase,UUID(result['base_id'])),result

async def test_blank_subprocess_creation_is_durable_replayable_and_warns_only_at_validate(client,auth):
    project,_board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    operation=new_node(name='')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        request=dict(base=base,user_id=human,client_request_id='blank-subprocess',expected_board_revision=imported['board_revision'],operations=[operation,rename('Outside','')])
        receipt=await save_draft_operations(session,**request);await session.commit();assert await save_draft_operations(session,**request)==receipt
        node=await session.get(CanvasNode,operation.client_node_id);assert node.node_type=='bpmnSubProcess' and node.label['text']==''
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
        scope=dict(base_id=str(base.id),board_id=str(base.board_id),process_id=str(base.process_id),expected_board_revision=receipt['board_revision']);definition_id=base.definition_id
    from app.security import create_access_token
    response=await client.post(f"/api/v1/projects/{project['id']}/bpmn/definitions/{definition_id}/drafts/validate",headers={'Authorization':'Bearer '+create_access_token(human)},json=scope)
    assert response.status_code==200,response.text
    result=response.json();assert result['validated'] is False
    assert str(operation.client_node_id) in {value for finding in result['validation']['findings'] for value in finding.get('data',{}).get('node_ids',[])}
    async with SessionLocal() as session:
        node=await session.get(CanvasNode,operation.client_node_id);assert node.deleted_at is None and node.label['text']==''

async def test_new_nested_subprocess_and_child_validate_with_stable_native_ids(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    parent=new_node().model_copy(update={'client_node_id':UUID('ffffffff-ffff-4fff-8fff-ffffffffffff')});key='Node_'+parent.client_node_id.hex
    child=new_node(kind='bpmnTask',parent=key,name='Nested task',x=180,y=520,width=120,height=40).model_copy(update={'client_node_id':UUID('00000000-0000-4000-8000-000000000001')})
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[parent,child])
        ids={identity:(await session.get(CanvasNode,identity)).model_object_id for identity in [parent.client_node_id,child.client_node_id]}
        base,_result=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['Node_'+child.client_node_id.hex].parent_node_id==parent.client_node_id
        assert all(state.nodes_by_key['Node_'+identity.hex].model_object_id==model for identity,model in ids.items())

async def test_subprocess_delete_replays_beside_an_unfinished_outside_title(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        unfinished=await save(session,base,human,imported['board_revision'],[rename('Outside','')])
        request=dict(base=base,user_id=human,client_request_id='subprocess-delete',expected_board_revision=unfinished['board_revision'],operations=[remove()])
        receipt=await save_draft_operations(session,**request);await session.commit();assert await save_draft_operations(session,**request)==receipt
        assert set(receipt['deleted_node_ids'])=={str(state.nodes_by_key[key].id) for key in TREE}
        assert set(receipt['deleted_edge_ids'])=={str(edge.id) for edge in state.edges_by_key.values()}
        current=await load_draft_projection(session,base);assert not TREE&set(current.nodes_by_key);assert current.nodes_by_key['Outside'].label['text']==''
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
        fixed=await save(session,base,human,receipt['board_revision'],[rename('Outside','Unchanged task')]);base,_=await validate(session,base,human,fixed['board_revision'])
        assert not TREE&set((await load_draft_projection(session,base)).nodes_by_key)

@pytest.mark.parametrize('validated_delete',[False,True])
async def test_subprocess_undo_restores_exact_tree_once_without_xml_duplicates(client,auth,validated_delete):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);undo=restore_operations(state)
        original=deepcopy({key:(str(row.id),str(row.model_object_id),row.parent_node_id) for key,row in state.nodes_by_key.items()});original_labels=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        deleted=await save(session,base,human,imported['board_revision'],[remove()]);revision=deleted['board_revision']
        if validated_delete:base,result=await validate(session,base,human,revision);revision=result['board_revision']
        restored=await save(session,base,human,revision,undo);base,_=await validate(session,base,human,restored['board_revision']);current=await load_draft_projection(session,base)
        assert {key:(str(row.id),str(row.model_object_id),row.parent_node_id) for key,row in current.nodes_by_key.items()}==original
        xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml;root=etree.fromstring(xml.encode())
        ids=[item.get('id') for item in root.iter() if item.get('id')];assert len(ids)==len(set(ids))
        assert all(len(root.xpath('//*[@id=$key]',key=key))==1 for key in TREE|{'XY','AD','Exit'})
        assert labels(xml)==original_labels

async def test_restore_subprocess_only_does_not_silently_restore_its_children_or_flows(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);identity=state.nodes_by_key['Sub'].id
        deleted=await save(session,base,human,imported['board_revision'],[remove()]);base,result=await validate(session,base,human,deleted['board_revision'])
        restored=await save(session,base,human,result['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=identity)]);base,_=await validate(session,base,human,restored['board_revision'])
        current=await load_draft_projection(session,base);assert TREE&set(current.nodes_by_key)=={'Sub'} and not current.edges_by_key
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert not root.xpath('//*[@id="A" or @id="Deep" or @id="XY" or @id="Exit"]')

@pytest.mark.parametrize('protected',['X','Alert'])
async def test_protected_descendant_stops_subtree_deletion_atomically(client,auth,protected):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);node=await session.get(CanvasNode,state.nodes_by_key[protected].id);node.locked=True;await session.commit()
        with pytest.raises(BpmnDomainError):await save_draft_operations(session,base=base,user_id=human,client_request_id='protected-subtree',expected_board_revision=imported['board_revision'],operations=[remove()])
        await session.rollback();await session.refresh(base);assert TREE<=set((await load_draft_projection(session,base)).nodes_by_key)

async def test_new_subprocess_tree_can_be_deleted_and_undone_before_its_first_validation(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    parent=new_node().model_copy(update={'client_node_id':UUID('ffffffff-ffff-4fff-8fff-ffffffffffff')});key='Node_'+parent.client_node_id.hex
    child=new_node(kind='bpmnTask',parent=key,name='Nested task',x=180,y=520,width=120,height=40).model_copy(update={'client_node_id':UUID('00000000-0000-4000-8000-000000000001')})
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);created=await save(session,base,human,imported['board_revision'],[parent,child])
        removed=await save(session,base,human,created['board_revision'],[remove(key)])
        restored=await save(session,base,human,removed['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=parent.client_node_id),BpmnPublicRestoreNodeV1(client_node_id=child.client_node_id)])
        base,_=await validate(session,base,human,restored['board_revision']);state=await load_draft_projection(session,base)
        assert state.nodes_by_key[key].id==parent.client_node_id
        assert state.nodes_by_key['Node_'+child.client_node_id.hex].parent_node_id==parent.client_node_id

async def test_subprocess_deletion_keeps_current_descendant_permissions(client,auth):
    from app.models import Project,ContentAccessPolicy,ContentAccessGrant
    from fastapi import HTTPException
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);owner=(await session.get(Project,base.project_id)).owner_id
        policy=ContentAccessPolicy(project_id=base.project_id,resource_type='model_object',resource_id=state.nodes_by_key['X'].model_object_id,created_by_id=owner,updated_by_id=owner);session.add(policy);await session.flush();session.add(ContentAccessGrant(policy_id=policy.id,user_id=human,permission='view'));await session.commit()
        with pytest.raises(HTTPException) as caught:await save_draft_operations(session,base=base,user_id=human,client_request_id='read-only-subtree-child',expected_board_revision=imported['board_revision'],operations=[remove()])
        assert caught.value.status_code==403
        await session.rollback();await session.refresh(base);assert TREE<=set((await load_draft_projection(session,base)).nodes_by_key)

async def test_restored_subprocess_checkpoint_survives_live_journal_cleanup(client,auth):
    from sqlalchemy import delete
    from app.models import BpmnDraftEdit,Project,ProjectVersion,User,Board
    from app.project_versions import create_project_version,project_version_board_snapshot
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);definition_id=base.definition_id;project_id=base.project_id
        state=await load_draft_projection(session,base);undo=restore_operations(state);ids={key:row.id for key,row in state.nodes_by_key.items()}
        removed=await save(session,base,human,imported['board_revision'],[remove()]);base,result=await validate(session,base,human,removed['board_revision'])
        restored=await save(session,base,human,result['board_revision'],[*undo,rename('Outside','')])
        owner=(await session.get(Project,project_id)).owner_id
        version=await create_project_version(session,project_id,await session.get(User,owner),'Restored subprocess awaiting validation');await session.commit();version_id=version.id
        preview=await project_version_board_snapshot(session,project_id,version_id,UUID(board['id']),human)
        assert {str(ids[key]) for key in TREE}<={row['id'] for row in preview['nodes']}
        await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id));await session.execute(delete(BpmnDraftBase).where(BpmnDraftBase.definition_id==definition_id));await session.commit()
    response=await client.post(f'/api/v1/projects/{project_id}/versions/{version_id}/restore',headers=auth,json={'confirmation':'RESTORE'});assert response.status_code==200,response.text
    async with SessionLocal() as session:
        latest=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id,BpmnDraftEdit.pending.is_(True)).order_by(BpmnDraftEdit.board_revision.desc()));base=await session.get(BpmnDraftBase,latest.base_id)
        repaired=await save(session,base,latest.actor_id,(await session.get(Board,base.board_id)).revision,[rename('Outside','Unchanged task')]);base,_=await validate(session,base,latest.actor_id,repaired['board_revision'])
        state=await load_draft_projection(session,base);assert all(state.nodes_by_key[key].id==identity for key,identity in ids.items())
        root=etree.fromstring((await session.get(BpmnDefinition,definition_id)).canonical_xml.encode());xml_ids=[item.get('id') for item in root.iter() if item.get('id')];assert len(xml_ids)==len(set(xml_ids))
