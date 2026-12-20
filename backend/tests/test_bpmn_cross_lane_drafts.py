"""Different editors can explore lane membership without losing their drafts."""
from uuid import UUID
from lxml import etree
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase, BpmnDefinition, CanvasNode, Board
from app.bpmn.draft_journal import load_draft_projection, read_draft_chain
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicMoveDiShapeV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import XML, MODEL, save, title


def move(row, lane, y):
    return BpmnPublicMoveDiShapeV1(semantic_node_key='A',x=row.x,y=y,width=row.width,height=row.height,target_lane_key=lane)


@pytest.mark.parametrize('final_lane', ['LaneB','LaneA',None])
async def test_cross_lane_draft_reopens_replays_and_materializes_final_membership(client,auth,final_lane):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        task=state.nodes_by_key['A'];before_xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        saved=await save(session,base,human,imported['board_revision'],[title(''),move(task,'LaneB',275)])
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==before_xml
        # A fresh session below proves that a reload sees the committed draft.
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        task=state.nodes_by_key['A'];lane=state.nodes_by_key['LaneB']
        assert task.parent_node_id==lane.id and task.payload['bpmn_lane_id']==str(lane.id)
        assert task.y==275 and task.label['text']==''
        corrected=await save(session,base,human,saved['board_revision'],[move(task,final_lane,95 if final_lane=='LaneA' else 275),title('Human moved task')])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=corrected['board_revision']);await session.commit()
        assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        final=state.nodes_by_key['A'];expected=state.nodes_by_key[final_lane] if final_lane else state.process
        assert final.parent_node_id==expected.id
        assert final.payload.get('bpmn_lane_id')==(str(expected.id) if final_lane else None)
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        memberships={lane.get('id') for lane in root.iter(f'{{{MODEL}}}lane') if any(ref.text=='A' for ref in lane.findall(f'{{{MODEL}}}flowNodeRef'))}
        assert memberships==({final_lane} if final_lane else set())
        assert all(not edit.pending for edit in await read_draft_chain(session,base=base))


@pytest.mark.parametrize('protection',['locked','hidden'])
async def test_cross_lane_destination_protection_is_atomic(client,auth,protection):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        lane=await session.get(CanvasNode,state.nodes_by_key['LaneB'].id);setattr(lane,protection,True);await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[move(state.nodes_by_key['A'],'LaneB',275)])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        state=await load_draft_projection(session,base)
        assert state.nodes_by_key['A'].parent_node_id==state.nodes_by_key['LaneA'].id
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']
        assert not await read_draft_chain(session,base=base)


async def test_multiple_lane_targets_in_one_batch_use_final_membership_and_exact_replay(client,auth):
    from app.bpmn.draft_service import save_draft_operations
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);task=state.nodes_by_key['A']
        args=dict(base=base,user_id=human,client_request_id='cross-lane-multi-replay',expected_board_revision=imported['board_revision'],
            operations=[move(task,'LaneB',275),move(task,'LaneA',95),move(task,None,275),move(task,'LaneB',275)])
        receipt=await save_draft_operations(session,**args);await session.commit()
        assert await save_draft_operations(session,**args)==receipt
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit()
        assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['A'].parent_node_id==state.nodes_by_key['LaneB'].id
        xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        root=etree.fromstring(xml.encode());refs=root.findall(f'.//{{{MODEL}}}lane[@id="LaneB"]/{{{MODEL}}}flowNodeRef')
        assert sum(ref.text=='A' for ref in refs)==1


async def test_unlaned_element_can_join_lane_and_omitted_target_preserves_membership(client,auth):
    root=etree.fromstring(XML.encode())
    lane=root.find(f'.//{{{MODEL}}}lane[@id="LaneA"]')
    lane.remove(lane.find(f'{{{MODEL}}}flowNodeRef'))
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);task=state.nodes_by_key['A']
        saved=await save(session,base,human,imported['board_revision'],[move(task,'LaneB',275)])
        operation=BpmnPublicMoveDiShapeV1(semantic_node_key='A',x=task.x+10,y=275,width=task.width,height=task.height)
        saved=await save(session,base,human,saved['board_revision'],[operation])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit()
        assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['A'].parent_node_id==state.nodes_by_key['LaneB'].id
