"""Repeated checkpoint capture must not trust unchanged IDs over stored data."""
from copy import deepcopy
from uuid import UUID,uuid4
import pytest
from sqlalchemy import update,delete,select
from app.database import SessionLocal
from app.models import Board,BpmnDraftBase,BpmnDraftEdit,CanvasNode,ModelObject
from app.bpmn import draft_history,draft_capture_cache
from app.bpmn.draft_journal import canonical_draft_json,load_draft_projection
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_history_capture_integrity import pending
from test_bpmn_node_creation_drafts import creation
from test_bpmn_partial_geometry_drafts import save
from test_bpmn_node_deletion_drafts import remove
from test_bpmn_draft_service import rename


@pytest.fixture(autouse=True)
def private_cache(monkeypatch):
    cache=draft_capture_cache.CaptureCache()
    monkeypatch.setattr(draft_capture_cache,'_CACHE',cache)
    return cache


async def test_repeated_capture_reuses_verified_bytes_and_returns_independent_trees(client,auth,monkeypatch,private_cache):
    base_id=await pending(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);project_id=base.project_id
        expected=await draft_history.capture_project_drafts(session,project_id)
        assert private_cache.entries and private_cache.byte_count<=private_cache.max_bytes
        result=await draft_history.capture_project_drafts(session,project_id)
        assert canonical_draft_json(result)==canonical_draft_json(expected)
        result[str(base.definition_id)][0]['edits'][0]['operations'][0]['name']='Changed by a caller'
        result[str(base.definition_id)][1]['schema_version']=999
        await session.rollback()
    async def forbidden(*args,**kwargs):raise AssertionError('An exact unchanged journal should reuse its already verified package')
    monkeypatch.setattr(draft_history,'read_draft_chain',forbidden)
    async with SessionLocal() as session:
        assert canonical_draft_json(await draft_history.capture_project_drafts(session,project_id))==canonical_draft_json(expected)


@pytest.mark.parametrize('damage',['operation','before','after','receipt','author','resolution','gap','baseline','snapshot','native'])
async def test_warm_capture_never_hides_changed_stored_history(client,auth,damage):
    base_id=await pending(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);project_id=base.project_id
        await draft_history.capture_project_drafts(session,project_id)
        edits=list(await session.scalars(select(BpmnDraftEdit).where(BpmnDraftEdit.base_id==base_id).order_by(BpmnDraftEdit.board_revision)))
        first,last=edits[0],edits[-1]
        values={}
        if damage=='operation':values={'operations':[{**first.operations[0],'name':'Corrupt a non-head record'}]}
        elif damage in {'before','after'}:
            name=damage+'_rows';rows=deepcopy(getattr(first,name));next(iter(rows['nodes'].values()))['label']['text']='Corrupt old image';values={name:rows}
        elif damage=='receipt':values={'receipt':{**first.receipt,'board_revision':999999}}
        elif damage=='author':values={'actor_key':str(uuid4())}
        elif damage=='resolution':
            await session.execute(update(BpmnDraftEdit).where(BpmnDraftEdit.id==last.id).values(pending=False).execution_options(synchronize_session=False))
        elif damage=='gap':await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.id==first.id).execution_options(synchronize_session=False))
        elif damage=='baseline':await session.execute(update(BpmnDraftBase).where(BpmnDraftBase.id==base_id).values(definition_revision=999999).execution_options(synchronize_session=False))
        elif damage=='snapshot':
            raw=bytes(await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id==base_id)))
            await session.execute(update(BpmnDraftBase).where(BpmnDraftBase.id==base_id).values(snapshot=raw[:-1]+bytes([raw[-1]^1])).execution_options(synchronize_session=False))
        else:
            state=await load_draft_projection(session,base);node=await session.get(CanvasNode,state.nodes_by_key['Activity'].id);node.label={'text':'Outside the saved sequence'}
        if values:await session.execute(update(BpmnDraftEdit).where(BpmnDraftEdit.id==first.id).values(**values).execution_options(synchronize_session=False))
        await session.flush()
        with pytest.raises(BpmnDomainError):await draft_history.capture_project_drafts(session,project_id)
        await session.rollback()


async def test_later_structural_node_appearance_invalidates_cached_membership(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);new=creation();await save(session,base,human,imported['board_revision'],[new])
        before=await draft_history.capture_project_drafts(session,base.project_id)
        row=await session.get(CanvasNode,new.client_node_id);row.style={**row.style,'fill':'#123456'};row.label={**row.label,'fontSize':27};await session.flush()
        after=await draft_history.capture_project_drafts(session,base.project_id)
        member=after[str(base.definition_id)][0]['membership_rows']['nodes'][str(new.client_node_id)]
        assert member['style']['fill']=='#123456' and member['label']['fontSize']==27
        assert before[str(base.definition_id)][0]['membership_rows']['nodes'][str(new.client_node_id)]!=member
        draft_history.unpack_capsule(after[str(base.definition_id)][0],project_id=base.project_id)


async def test_shared_catalogue_item_outside_process_is_rechecked_on_cached_capture(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);new=creation();saved=await save(session,base,human,imported['board_revision'],[new]);node=await session.get(CanvasNode,new.client_node_id);model_id=node.model_object_id
        board=Board(project_id=base.project_id,name='Shared catalogue placement');session.add(board);await session.flush();session.add(CanvasNode(board_id=board.id,model_object_id=model_id,node_type='bpmnTask',x=0,y=0,width=120,height=80));await session.flush()
        await save(session,base,human,saved['board_revision'],[remove('Node_'+new.client_node_id.hex)])
        before=await draft_history.capture_project_drafts(session,base.project_id);assert str(model_id) in before[str(base.definition_id)][0]['membership_rows']['model_objects']
        assert canonical_draft_json(await draft_history.capture_project_drafts(session,base.project_id))==canonical_draft_json(before)
        item=await session.get(ModelObject,model_id);item.metadata_values={**item.metadata_values,'external_review':'updated'};await session.flush()
        after=await draft_history.capture_project_drafts(session,base.project_id)
        assert after[str(base.definition_id)][0]['membership_rows']['model_objects'][str(model_id)]['metadata_values']['external_review']=='updated'
        draft_history.unpack_capsule(after[str(base.definition_id)][0],project_id=base.project_id)


async def test_warm_capture_keeps_current_package_size_limit(client,auth,monkeypatch):
    base_id=await pending(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);await draft_history.capture_project_drafts(session,base.project_id)
        monkeypatch.setattr(draft_history,'MAX_DRAFT_SNAPSHOT_BYTES',1)
        with pytest.raises(BpmnDomainError):await draft_history.capture_project_drafts(session,base.project_id)


def test_capture_cache_is_bounded_and_skips_oversized_packages():
    cache=draft_capture_cache.CaptureCache(max_bytes=1000,max_entries=2,max_value_bytes=500)
    for i in range(5):cache.put(bytes([i]),{'value':'x'*100},110,{})
    assert len(cache.entries)==2 and cache.byte_count<=1000
    cache.put(b'oversized',{'value':'x'*1000},1010,{})
    assert cache.get(b'oversized') is None and len(cache.entries)==2
