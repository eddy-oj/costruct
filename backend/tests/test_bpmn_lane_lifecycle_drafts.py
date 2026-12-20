"""Lane subtree Undo keeps exact semantics without resurrecting other edits."""
from copy import deepcopy
from uuid import UUID
from lxml import etree
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDefinition,CanvasNode,Board
from app.bpmn.draft_journal import load_draft_projection,read_draft_snapshot
from app.bpmn.draft_service import save_draft_operations
from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1,BpmnPublicRemoveElementV1,BpmnPublicCreateFlowV1,BpmnPublicMoveDiShapeV1
from app.bpmn.schemas import BpmnDomainError
from app.bpmn.draft_node_creation import node_key
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import XML,MODEL,save,title
from test_bpmn_lane_creation_drafts import create,fit,validate


def remove(key='LaneA'):return BpmnPublicRemoveElementV1(semantic_element_key=key,element_kind='node')


def undo(state,keys):
    by_id={row.id:key for key,row in state.nodes_by_key.items()}
    def depth(key):
        parent=state.nodes_by_key[key].parent_node_id;seen=set()
        while parent in by_id and parent not in seen:seen.add(parent);parent=state.nodes_by_key[by_id[parent]].parent_node_id
        return len(seen)
    nodes=[BpmnPublicRestoreNodeV1(client_node_id=state.nodes_by_key[key].id) for key in sorted(keys,key=depth)]
    flows=[BpmnPublicCreateFlowV1(client_edge_id=edge.id,flow_kind=edge.style['bpmnFlowKind'],source_node_key=by_id[edge.source_node_id],target_node_key=by_id[edge.target_node_id],source_side=edge.source['port'],source_offset=edge.source['offset'],target_side=edge.target['port'],target_offset=edge.target['offset'],waypoints=edge.waypoints if edge.style.get('manualRoute') else [],label=edge.label)
        for edge in state.edges_by_key.values() if by_id[edge.source_node_id] in keys or by_id[edge.target_node_id] in keys]
    return nodes+flows


def special_xml():
    original=etree.fromstring(XML.encode());root=etree.Element(original.tag,nsmap={**original.nsmap,'tns':'urn:partial-group','e':'urn:lane:test'},**dict(original.attrib))
    for child in original:root.append(child)
    lane=root.find(f'.//{{{MODEL}}}lane[@id="LaneA"]')
    extension=etree.Element(f'{{{MODEL}}}extensionElements');lane.insert(0,extension)
    etree.SubElement(extension,'{urn:lane:test}meaning',key='preserve').text='Unknown extension remains'
    return etree.tostring(root).decode()


@pytest.mark.parametrize('validated_delete',[False,True])
async def test_lane_delete_and_undo_replay_preserve_exact_native_ids_references_and_unknown_xml(client,auth,validated_delete):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=special_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        original={key:(row.id,row.model_object_id,row.parent_node_id) for key,row in state.nodes_by_key.items()};restores=undo(state,{'LaneA','A','B'})
        before=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        args=dict(base=base,user_id=human,client_request_id='lane-delete-lost-reply',expected_board_revision=imported['board_revision'],operations=[remove()])
        receipt=await save_draft_operations(session,**args);await session.commit();assert await save_draft_operations(session,**args)==receipt
        assert set(receipt['deleted_node_ids'])=={str(state.nodes_by_key[key].id) for key in {'LaneA','A','B'}}
        assert set(receipt['deleted_edge_ids'])=={str(edge.id) for edge in state.edges_by_key.values()}
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==before
        if validated_delete:base=await validate(session,base,human,receipt['board_revision'])
        revision=(await session.get(Board,base.board_id)).revision
        request=dict(base=base,user_id=human,client_request_id='lane-undo-lost-reply',expected_board_revision=revision,operations=restores)
        restored=await save_draft_operations(session,**request);await session.commit();assert await save_draft_operations(session,**request)==restored
        base=await validate(session,base,human,restored['board_revision']);state=await load_draft_projection(session,base)
        assert {key:(row.id,row.model_object_id,row.parent_node_id) for key,row in state.nodes_by_key.items()}==original
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        lane=root.find(f'.//{{{MODEL}}}lane[@id="LaneA"]');refs=[ref.text for ref in lane.findall(f'{{{MODEL}}}flowNodeRef')]
        assert refs==['A','B']
        assert lane.find('.//{urn:lane:test}meaning').text=='Unknown extension remains'
        assert lane.getparent().get('id')=='Lanes'
        assert lane.getparent().getparent().findall(f'{{{MODEL}}}laneSet').index(lane.getparent())==0
        ids=[item.get('id') for item in root.iter() if item.get('id')];assert len(ids)==len(set(ids))


async def test_lane_only_undo_does_not_resurrect_children_or_their_references(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=special_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);lane=state.nodes_by_key['LaneA']
        receipt=await save(session,base,human,imported['board_revision'],[remove()]);base=await validate(session,base,human,receipt['board_revision'])
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,[BpmnPublicRestoreNodeV1(client_node_id=lane.id)])
        base=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        assert 'LaneA' in state.nodes_by_key and not {'A','B'}&set(state.nodes_by_key) and not state.edges_by_key
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert not root.find(f'.//{{{MODEL}}}lane[@id="LaneA"]').findall(f'{{{MODEL}}}flowNodeRef')


@pytest.mark.parametrize('first_validation',[False,True])
async def test_new_nested_lane_tree_delete_undo_preserves_parent_order_and_scope(client,auth,first_validation):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    lane=create(parent='Participant');inner=create(parent=node_key(lane.client_node_id));task=create('bpmnTask',node_key(inner.client_node_id),'Child')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        lane,inner,task=fit(state,[lane,inner,task]);receipt=await save(session,base,human,imported['board_revision'],[lane,inner,task])
        if first_validation:base=await validate(session,base,human,receipt['board_revision'])
        state=await load_draft_projection(session,base);keys={node_key(op.client_node_id) for op in [lane,inner,task]};restores=undo(state,keys)
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,[remove(node_key(lane.client_node_id))]);base=await validate(session,base,human,receipt['board_revision'])
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,restores);base=await validate(session,base,human,receipt['board_revision'])
        state=await load_draft_projection(session,base)
        assert state.nodes_by_key[node_key(task.client_node_id)].parent_node_id==inner.client_node_id
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        refs=root.xpath('//*[local-name()="flowNodeRef" and text()=$key]',key=node_key(task.client_node_id));assert len(refs)==1


@pytest.mark.parametrize('control',['locked','hidden'])
async def test_lane_descendant_protection_rejects_the_whole_deletion(client,auth,control):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id;state=await load_draft_projection(session,base)
        row=await session.get(CanvasNode,state.nodes_by_key['B'].id);setattr(row,control,True);await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[remove()])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert {'LaneA','A','B'}<=set((await load_draft_projection(session,base)).nodes_by_key)
        assert (await session.get(Board,board_id)).revision==imported['board_revision']


async def test_restored_task_can_move_into_new_lane_in_the_same_edit(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);identity=state.nodes_by_key['A'].id
        receipt=await save(session,base,human,imported['board_revision'],[remove('A')]);base=await validate(session,base,human,receipt['board_revision'])
        state=await load_draft_projection(session,base);lane,=fit(state,[create(parent='Participant')]);key=node_key(lane.client_node_id)
        move=BpmnPublicMoveDiShapeV1(semantic_node_key='A',target_lane_key=key,x=lane.x+90,y=lane.y+25,width=120,height=80)
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,[lane,BpmnPublicRestoreNodeV1(client_node_id=identity),move])
        base=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['A'].id==identity and state.nodes_by_key['A'].parent_node_id==lane.client_node_id


async def test_older_signed_baseline_without_lane_archives_recovers_from_verified_version(client,auth,monkeypatch):
    from app.bpmn import draft_flow_creation
    original=draft_flow_creation.flow_recovery_snapshot
    def legacy(state):
        snapshot=original(state)
        snapshot['nodes']={identity:spec for identity,spec in snapshot['nodes'].items() if spec['key'] not in {'LaneA','LaneB'}}
        return snapshot
    with monkeypatch.context() as patch:
        patch.setattr(draft_flow_creation,'flow_recovery_snapshot',legacy)
        _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert str(state.nodes_by_key['LaneA'].id) not in (await read_draft_snapshot(session,base))['flow_recovery']['nodes']
        restores=undo(state,{'LaneA','A','B'});receipt=await save(session,base,human,imported['board_revision'],[remove()])
        base=await validate(session,base,human,receipt['board_revision'])
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,restores)
        base=await validate(session,base,human,receipt['board_revision']);restored=await load_draft_projection(session,base)
        assert all(restored.nodes_by_key[key].id==state.nodes_by_key[key].id for key in {'LaneA','A','B'})


async def test_lane_checkpoint_survives_removal_of_the_live_journal(client,auth):
    from sqlalchemy import delete,select
    from app.models import BpmnDraftEdit,Project,User
    from app.project_versions import create_project_version,project_version_board_snapshot
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=special_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);project_id=base.project_id;definition_id=base.definition_id
        state=await load_draft_projection(session,base);restores=undo(state,{'LaneA','A','B'});ids={key:row.id for key,row in state.nodes_by_key.items()}
        receipt=await save(session,base,human,imported['board_revision'],[remove()]);base=await validate(session,base,human,receipt['board_revision'])
        from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
        blank=BpmnPublicEditElementV1(semantic_node_key='C',node_type='bpmnTask',name='',subtype='task')
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,[*restores,blank])
        owner=(await session.get(Project,project_id)).owner_id
        version=await create_project_version(session,project_id,await session.get(User,owner),'Lane restored with unfinished neighbouring task');await session.commit();version_id=version.id
        preview=await project_version_board_snapshot(session,project_id,version_id,UUID(board['id']),human)
        assert {str(ids[key]) for key in {'LaneA','A','B'}}<={row['id'] for row in preview['nodes']}
        await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id));await session.execute(delete(BpmnDraftBase).where(BpmnDraftBase.definition_id==definition_id));await session.commit()
    response=await client.post(f'/api/v1/projects/{project_id}/versions/{version_id}/restore',headers=auth,json={'confirmation':'RESTORE'})
    assert response.status_code==200,response.text
    async with SessionLocal() as session:
        latest=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id,BpmnDraftEdit.pending.is_(True)).order_by(BpmnDraftEdit.board_revision.desc()))
        base=await session.get(BpmnDraftBase,latest.base_id)
        repaired=await save(session,base,latest.actor_id,(await session.get(Board,base.board_id)).revision,[BpmnPublicEditElementV1(semantic_node_key='C',node_type='bpmnTask',name='Other task',subtype='task')])
        base=await validate(session,base,latest.actor_id,repaired['board_revision']);state=await load_draft_projection(session,base)
        assert all(state.nodes_by_key[key].id==identity for key,identity in ids.items())
        root=etree.fromstring((await session.get(BpmnDefinition,definition_id)).canonical_xml.encode())
        lane=root.find(f'.//{{{MODEL}}}lane[@id="LaneA"]')
        assert [ref.text for ref in lane.findall(f'{{{MODEL}}}flowNodeRef')]==['A','B']
        assert lane.find('.//{urn:lane:test}meaning').text=='Unknown extension remains'


async def test_subprocess_with_internal_lane_can_be_deleted_and_fully_restored(client,auth):
    from test_bpmn_subprocess_geometry_drafts import subprocess_xml
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        lane,=fit(state,[create(parent='Deep')]);key=node_key(lane.client_node_id)
        x=state.nodes_by_key['X']
        move=BpmnPublicMoveDiShapeV1(semantic_node_key='X',target_lane_key=key,x=x.x,y=x.y,width=x.width,height=x.height)
        receipt=await save(session,base,human,imported['board_revision'],[lane,move]);base=await validate(session,base,human,receipt['board_revision'])
        state=await load_draft_projection(session,base);keys={'Sub','Deep','A','X','Y','Alert',key};restores=undo(state,keys)
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,[remove('Sub')]);base=await validate(session,base,human,receipt['board_revision'])
        receipt=await save(session,base,human,(await session.get(Board,base.board_id)).revision,restores);base=await validate(session,base,human,receipt['board_revision'])
        current=await load_draft_projection(session,base)
        assert all(current.nodes_by_key[key].id==row.id for key,row in state.nodes_by_key.items())
        assert current.nodes_by_key['X'].parent_node_id==lane.client_node_id
        assert set(current.edges_by_key)==set(state.edges_by_key)


@pytest.mark.parametrize('protected',['LaneA','B'])
async def test_lane_removal_keeps_read_only_catalogue_items_atomic(client,auth,protected):
    from app.models import Project,ContentAccessPolicy,ContentAccessGrant
    from fastapi import HTTPException
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id;state=await load_draft_projection(session,base)
        owner=(await session.get(Project,base.project_id)).owner_id
        policy=ContentAccessPolicy(project_id=base.project_id,resource_type='model_object',resource_id=state.nodes_by_key[protected].model_object_id,created_by_id=owner,updated_by_id=owner)
        session.add(policy);await session.flush();session.add(ContentAccessGrant(policy_id=policy.id,user_id=human,permission='view'));await session.commit()
        with pytest.raises(HTTPException) as caught:await save(session,base,human,imported['board_revision'],[remove()])
        assert caught.value.status_code==403;await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert {'LaneA','A','B'}<=set((await load_draft_projection(session,base)).nodes_by_key)
        assert (await session.get(Board,board_id)).revision==imported['board_revision']
