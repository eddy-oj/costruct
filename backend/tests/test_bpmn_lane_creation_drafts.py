"""Native lane additions preserve unfinished work, ownership and connections."""
from uuid import UUID,uuid4
from lxml import etree
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDefinition,CanvasNode,Board
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicCreateNodeV1,BpmnPublicEditElementV1,BpmnPublicMoveDiShapeV1
from app.bpmn.draft_node_creation import node_key
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import XML,MODEL,save,title
from test_bpmn_subprocess_geometry_drafts import subprocess_xml


def create(kind='bpmnLane',parent=None,name='New lane'):
    return BpmnPublicCreateNodeV1(client_node_id=uuid4(),node_type=kind,parent_node_key=parent,name=name,
        x=120,y=480,width=600 if kind=='bpmnLane' else 120,height=160 if kind=='bpmnLane' else 80)


def fit(state,operations):
    parents=dict(state.nodes_by_key);result=[]
    for op in operations:
        parent=parents[op.parent_node_key] if op.parent_node_key else state.process
        lane=op.node_type=='bpmnLane'
        y=parent.y+(60 if parent.node_type!='bpmnLane' else 25)
        height=parent.height-(76 if parent.node_type!='bpmnLane' else 41) if lane else 40
        if lane and parent.node_type in {'bpmnContainer','bpmnPool'}:
            siblings=[row for row in state.nodes_by_key.values() if row.node_type=='bpmnLane' and not row.payload.get('bpmn_parent_lane_key') and not row.payload.get('bpmn_owner_subprocess_key')]
            y=max([y,*[row.y+row.height+16 for row in siblings]]);height=200
        op=op.model_copy(update=dict(x=parent.x+16 if lane else parent.x+90,
            y=y,width=parent.width-32 if lane else 80,height=height))
        parents[node_key(op.client_node_id)]=op;result.append(op)
    return result


async def validate(session,base,human,revision):
    result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=revision)
    assert result['validated'];await session.commit()
    return await session.get(BpmnDraftBase,UUID(result['base_id']))


async def test_blank_new_lane_saves_replays_reopens_and_warns_without_reverting(client,auth):
    project,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    lane=create(name='')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);definition_id=base.definition_id
        original=(await session.get(BpmnDefinition,definition_id)).canonical_xml
        args=dict(base=base,user_id=human,client_request_id='new-lane-lost-reply',expected_board_revision=imported['board_revision'],operations=[title(''),lane])
        receipt=await save_draft_operations(session,**args);await session.commit()
        assert await save_draft_operations(session,**args)==receipt
        assert (await session.get(BpmnDefinition,definition_id)).canonical_xml==original
        scope=dict(base_id=str(base.id),board_id=str(base.board_id),process_id=str(base.process_id),expected_board_revision=receipt['board_revision'])
    from app.security import create_access_token
    response=await client.post(f"/api/v1/projects/{project['id']}/bpmn/definitions/{definition_id}/drafts/validate",headers={'Authorization':'Bearer '+create_access_token(human)},json=scope)
    assert response.status_code==200,response.text
    result=response.json();assert not result['validated']
    warned={identity for finding in result['validation']['findings'] for identity in finding.get('data',{}).get('node_ids',[])}
    assert str(lane.client_node_id) in warned
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.nodes_by_key[node_key(lane.client_node_id)].label['text']==''
        assert state.nodes_by_key['A'].label['text']==''
        assert (await session.get(Board,base.board_id)).revision==receipt['board_revision']
        fixed=await save(session,base,human,receipt['board_revision'],[title('Finished task'),BpmnPublicEditElementV1(semantic_node_key=node_key(lane.client_node_id),node_type='bpmnLane',name='Finished lane')])
        base=await validate(session,base,human,fixed['board_revision'])
        assert (await load_draft_projection(session,base)).nodes_by_key[node_key(lane.client_node_id)].id==lane.client_node_id


@pytest.mark.parametrize('parent,fixture',[('Participant',XML),('LaneA',XML),(None,XML),('Sub',subprocess_xml()),('Deep',subprocess_xml())],ids=['pool','lane','process','subprocess','nested-subprocess'])
async def test_new_nested_lanes_and_task_keep_native_catalogue_and_semantic_scope(client,auth,parent,fixture):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture)
    outer=create(parent=parent);inner=create(parent=node_key(outer.client_node_id),name='Nested lane')
    task=create('bpmnTask',node_key(inner.client_node_id),'New task')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        outer,inner,task=fit(await load_draft_projection(session,base),[outer,inner,task])
        receipt=await save(session,base,human,imported['board_revision'],[outer,inner,task])
        state=await load_draft_projection(session,base)
        models={op.client_node_id:state.nodes_by_key[node_key(op.client_node_id)].model_object_id for op in [outer,inner,task]}
        for operation in (outer,inner):
            row=state.nodes_by_key[node_key(operation.client_node_id)];assert not row.payload.get('bpmn_lane_id')
        assert state.nodes_by_key[node_key(task.client_node_id)].payload.get('bpmn_parent_subprocess_key')==(parent if parent in {'Sub','Deep'} else None)
        base=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        for operation in (outer,inner,task):
            row=state.nodes_by_key[node_key(operation.client_node_id)]
            assert row.id==operation.client_node_id and row.model_object_id==models[operation.client_node_id]
        assert state.nodes_by_key[node_key(inner.client_node_id)].parent_node_id==outer.client_node_id
        assert state.nodes_by_key[node_key(task.client_node_id)].parent_node_id==inner.client_node_id
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        inner_xml=root.xpath('//*[@id=$key]',key=node_key(inner.client_node_id))[0]
        assert inner_xml.getparent().tag==f'{{{MODEL}}}childLaneSet'
        refs=[ref.text for ref in inner_xml.findall(f'{{{MODEL}}}flowNodeRef')]
        assert refs==[node_key(task.client_node_id)]
        assert not root.xpath('//*[local-name()="flowNodeRef" and text()=$key]',key=node_key(inner.client_node_id))
        ids=[item.get('id') for item in root.iter() if item.get('id')];assert len(ids)==len(set(ids))


async def test_existing_task_moves_into_a_new_nested_lane_without_losing_connections(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    outer=create(parent='Participant');inner=create(parent=node_key(outer.client_node_id),name='New destination')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);task=state.nodes_by_key['A']
        edges={key:row.id for key,row in state.edges_by_key.items()}
        outer,inner=fit(state,[outer,inner])
        move=BpmnPublicMoveDiShapeV1(semantic_node_key='A',target_lane_key=node_key(inner.client_node_id),x=inner.x+90,y=inner.y+25,width=task.width,height=task.height)
        receipt=await save(session,base,human,imported['board_revision'],[outer,inner,move])
        base=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['A'].parent_node_id==inner.client_node_id
        assert {key:row.id for key,row in state.edges_by_key.items()}==edges
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        memberships=[lane.get('id') for lane in root.iter(f'{{{MODEL}}}lane') if any(ref.text=='A' for ref in lane.findall(f'{{{MODEL}}}flowNodeRef'))]
        assert memberships==[node_key(inner.client_node_id)]


async def test_new_subprocess_lane_and_nested_task_materialize_in_parent_order(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    sub=create('bpmnSubProcess','LaneA','New group').model_copy(update={'width':600,'height':300});lane=create(parent=node_key(sub.client_node_id))
    inner=create(parent=node_key(lane.client_node_id),name='Nested');task=create('bpmnTask',node_key(inner.client_node_id),'Child task')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        from types import SimpleNamespace
        lane,inner,task=fit(SimpleNamespace(nodes_by_key={**state.nodes_by_key,node_key(sub.client_node_id):sub},process=state.process),[lane,inner,task])
        receipt=await save(session,base,human,imported['board_revision'],[sub,lane,inner,task])
        base=await validate(session,base,human,receipt['board_revision']);state=await load_draft_projection(session,base)
        assert state.nodes_by_key[node_key(task.client_node_id)].payload['bpmn_parent_subprocess_key']==node_key(sub.client_node_id)
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert root.xpath('//*[@id=$key]/*[local-name()="laneSet"]/*[local-name()="lane"]',key=node_key(sub.client_node_id))


@pytest.mark.parametrize('control',['locked','hidden'])
async def test_new_lane_and_members_preserve_parent_controls_atomically(client,auth,control):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    lane=create(parent='LaneA')
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);board_id=base.board_id;state=await load_draft_projection(session,base)
        parent=await session.get(CanvasNode,state.nodes_by_key['LaneA'].id);setattr(parent,control,True);await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[lane])
        await session.rollback();assert await session.get(CanvasNode,lane.client_node_id) is None
        assert (await session.get(Board,board_id)).revision==imported['board_revision']


async def test_new_lane_actor_assignment_survives_first_validation(client,auth):
    from test_bpmn_lane_actor_drafts import actor
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    lane=create(parent='Participant');key=node_key(lane.client_node_id)
    assign=BpmnPublicEditElementV1(semantic_node_key=key,node_type='bpmnLane',name='Assigned new lane',actor_binding=actor())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);receipt=await save(session,base,human,imported['board_revision'],[lane,assign])
        base=await validate(session,base,human,receipt['board_revision']);row=(await load_draft_projection(session,base)).nodes_by_key[key]
        assert row.label['text']=='Assigned new lane'
        assert row.payload['bpmn_actor_binding']['primary_business_role']['name']=='Invoice Reviewer'
        assert 'laneActorBinding' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml
