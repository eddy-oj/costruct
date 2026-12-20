"""Before-image reuse preserves exact bytes and independent edits."""
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from uuid import UUID, uuid4

import pytest

from app.bpmn.draft_journal import canonical_draft_json
from app.bpmn.draft_row_image import _DraftRowImage


def test_owned_image_preserves_canonical_bytes_and_normalization_for_nested_values():
    value={'id':uuid4(),'day':date(2026,11,5),'at':datetime(2026,11,5,tzinfo=timezone.utc),
           'payload':{'label':'日本語 "review"','large':2**100,'nested':[1,1.0,-0.0,True,None]}}
    encoded=canonical_draft_json(value);snapshot=_DraftRowImage(value)
    assert canonical_draft_json(snapshot)==encoded
    assert json.loads(canonical_draft_json({'row':snapshot}))=={'row':json.loads(encoded)}
    assert canonical_draft_json(json.loads(encoded))==encoded
    value['payload']['nested'].append('later')
    assert list(snapshot['payload']['nested'])==[1,1.0,-0.0,True,None]
    for edit in (lambda:snapshot['payload'].update({'label':'changed'}),
                 lambda:snapshot['payload']['nested'].append('changed'),
                 lambda:setattr(snapshot,'_encoded',b'{}')):
        with pytest.raises(TypeError):edit()
    editable=deepcopy(snapshot);editable['payload']['nested'].append('new edit')
    assert canonical_draft_json(snapshot)==encoded
    from app.bpmn.draft_journal import _scalar
    serialized=_scalar(snapshot);serialized['payload']['nested'].append('serializer edit')
    assert canonical_draft_json({'row':snapshot})==canonical_draft_json({'row':json.loads(encoded)})


@pytest.mark.parametrize('value',[float('nan'),float('inf'),-float('inf')])
def test_nonfinite_before_images_remain_rejected(value):
    with pytest.raises(ValueError):_DraftRowImage({'x':value})


def test_numeric_lexical_differences_remain_distinct_for_snapshot_comparisons():
    assert canonical_draft_json(_DraftRowImage({'x':1}))!=canonical_draft_json(_DraftRowImage({'x':1.0}))
    assert canonical_draft_json(_DraftRowImage({'x':-0.0}))!=canonical_draft_json(_DraftRowImage({'x':0.0}))


async def test_mixed_move_route_and_title_keep_exact_before_images_and_replay(client,auth):
    from app.database import SessionLocal
    from app.models import BpmnDraftBase,BpmnDraftEdit
    from app.bpmn.draft_journal import load_draft_projection,native_snapshot
    from app.bpmn.draft_operations import compile_draft_operations
    from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
    from app.bpmn.normative_authoring_contract import BpmnPublicTranslateDiAggregateV1,BpmnPublicEditElementV1,BpmnPublicSetDiEdgeRouteV1
    from test_bpmn_draft_journal import prepared
    _project,_board,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        snapshot=json.loads(canonical_draft_json(native_snapshot(state)));task=state.nodes_by_key['Activity'];edge=state.edges_by_key['Flow_1']
        operations=[BpmnPublicTranslateDiAggregateV1(semantic_root_key=state.process.payload['bpmn_semantic_key'],dx=80,dy=40),
            BpmnPublicSetDiEdgeRouteV1(semantic_edge_key='Flow_1',source_side=edge.source['port'],source_offset=edge.source['offset'],target_side=edge.target['port'],target_offset=edge.target['offset'],
                waypoints=[{'x':(edge.source['x']+edge.target['x'])/2+80,'y':edge.source['y']+50}]),
            BpmnPublicEditElementV1(semantic_node_key='Activity',node_type='bpmnTask',subtype='task',name='Human title after mixed move')]
        before,after=await compile_draft_operations(session,base=base,operations=operations,_actor_id=human)
        for section,images in before.items():
            for key,image in images.items():assert canonical_draft_json(image)==canonical_draft_json(snapshot[section][key])
        encoded_before=canonical_draft_json(before)
        after['edges'][str(edge.id)]['style']['testPreviewColor']='blue'
        assert canonical_draft_json(before)==encoded_before
        args=dict(base=base,user_id=human,client_request_id='mixed-row-images',expected_board_revision=imported['board_revision'],operations=operations)
        receipt=await save_draft_operations(session,**args);await session.commit()
        assert (await save_draft_operations(session,**args))==receipt
        edit=await session.get(BpmnDraftEdit,UUID(receipt['draft_id']))
        assert edit.before_rows['nodes'][str(task.id)]['label']['text']==snapshot['nodes'][str(task.id)]['label']['text']
        assert edit.after_rows['nodes'][str(task.id)]['label']['text']=='Human title after mixed move'
        assert edit.after_rows['edges'][str(edge.id)]['style']['manualRoute']
        assert 'testPreviewColor' not in edit.after_rows['edges'][str(edge.id)]['style']
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit()
        assert result['validated']


@pytest.mark.parametrize('protected',[False,True])
async def test_wrong_compiler_before_image_is_still_rejected_and_rolled_back(client,auth,monkeypatch,protected):
    from app.database import SessionLocal
    from app.models import BpmnDraftBase,Board
    from app.bpmn import draft_operations
    from app.bpmn.draft_service import save_draft_operations
    from app.bpmn.draft_journal import read_draft_chain
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    from app.bpmn.schemas import BpmnDomainError
    from test_bpmn_draft_journal import prepared
    _project,_board,imported,base_id,human=await prepared(client,auth)
    real=draft_operations.compile_draft_operations
    async def corrupt(*args,**kwargs):
        before,after=await real(*args,**kwargs);before=json.loads(canonical_draft_json(before))
        key=next(iter(before['nodes']));before['nodes'][key]['x']+=1
        if protected:before['nodes'][key]=_DraftRowImage(before['nodes'][key])
        return before,after
    monkeypatch.setattr(draft_operations,'compile_draft_operations',corrupt)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        with pytest.raises(BpmnDomainError) as error:
            await save_draft_operations(session,base=base,user_id=human,client_request_id='bad-before',expected_board_revision=imported['board_revision'],
                operations=[BpmnPublicEditElementV1(semantic_node_key='Activity',node_type='bpmnTask',subtype='task',name='Changed')])
        assert error.value.code=='bpmn_normative_authority_snapshot_conflict'
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']
        assert not await read_draft_chain(session,base=base)
