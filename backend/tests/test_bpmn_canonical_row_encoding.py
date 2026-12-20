"""Direct row encoding preserves exact existing signed bytes and failures."""
from datetime import date,datetime,timezone,timedelta
from types import SimpleNamespace
from uuid import UUID
import math,random,struct
import pytest
from app.bpmn.draft_journal import canonical_draft_json,canonical_draft_row,NODE_FIELDS,EDGE_FIELDS
from app.bpmn.draft_node_creation import MODEL_FIELDS
from app.serialization import model_dict
from app.immutable_json import owned_json_snapshot


def values():
    randomizer=random.Random(107)
    result=[1,1.0,-0.0,0.0,True,False,None,2**256,-2**256,'é\n→😀',5e-324,1.7976931348623157e308]
    while len(result)<1000:
        value=struct.unpack('!d',randomizer.getrandbits(64).to_bytes(8,'big'))[0]
        if math.isfinite(value):result.append(value)
    return result


@pytest.mark.parametrize('frozen',[False,True])
def test_nested_signed_values_preserve_exact_bytes_and_remain_independent(frozen):
    numbers=values();payload={'numbers':numbers,'nested':[{'uuid':UUID(int=17),'date':date(2026,11,6),
        'naive':datetime(2026,11,6,12,34,56,123456),'aware':datetime(2026,11,6,12,34,tzinfo=timezone(timedelta(hours=5,minutes=30)))}]}
    if frozen:payload=owned_json_snapshot(payload)
    row=SimpleNamespace(id=UUID(int=9),payload=payload,name='Révision → task')
    fields=('id','payload','name');expected=canonical_draft_json(model_dict(row,*fields))
    actual=canonical_draft_row(row,fields);assert actual==expected
    assert b'1,1.0,-0.0,0.0,true,false,null' in actual
    if not frozen:payload['numbers'].append('later mutation')
    row.name='Later title';assert actual==expected


def test_direct_encoding_does_not_recursively_copy_an_already_json_payload(monkeypatch):
    from app import serialization
    row=SimpleNamespace(id=UUID(int=1),payload={'many':[{'name':'nested','values':list(range(100))} for _ in range(100)]})
    fields=('id','payload');expected=canonical_draft_json(model_dict(row,*fields))
    def copied(value):raise AssertionError('The redundant Python JSON-tree copy returned')
    monkeypatch.setattr(serialization,'json_value',copied)
    assert canonical_draft_row(row,fields)==expected


@pytest.mark.parametrize('value',[float('nan'),float('inf'),float('-inf'),object()])
def test_invalid_nested_values_keep_the_existing_failure_contract(value):
    row=SimpleNamespace(id=UUID(int=1),payload={'nested':[value]});fields=('id','payload')
    error=ValueError if isinstance(value,float) else TypeError
    with pytest.raises(error):canonical_draft_json(model_dict(row,*fields))
    with pytest.raises(error):canonical_draft_row(row,fields)


async def test_real_locked_node_connector_and_catalogue_rows_have_identical_signed_bytes(client,auth):
    from app.database import SessionLocal
    from app.models import BpmnDraftBase,CanvasNode,CanvasEdge,ModelObject
    from app.bpmn.draft_journal import load_draft_projection
    from test_bpmn_draft_journal import prepared
    _project,_board,_imported,base_id,_human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,base_id))
        rows=[]
        for value in state.nodes_by_key.values():rows.append((await session.get(CanvasNode,value.id),NODE_FIELDS))
        for value in state.edges_by_key.values():rows.append((await session.get(CanvasEdge,value.id),EDGE_FIELDS))
        for identity in state.model_objects_by_id:rows.append((await session.get(ModelObject,identity),MODEL_FIELDS))
        assert {type(row) for row,_fields in rows}=={CanvasNode,CanvasEdge,ModelObject}
        for row,fields in rows:assert canonical_draft_row(row,fields)==canonical_draft_json(model_dict(row,*fields))
