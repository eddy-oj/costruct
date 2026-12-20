"""Signed receipt transport stays exact, runs broadcasts, and encodes pre-commit."""
from uuid import UUID
import pytest
from sqlalchemy import select,func
from app.database import SessionLocal
from app.models import BpmnDraftEdit,Board,CanvasNode
from app.bpmn.draft_journal import canonical_draft_json,verify_draft_edit
from test_bpmn_draft_api import ready,title_request


@pytest.mark.parametrize('wire_encoding',['identity','gzip'])
async def test_native_receipt_avoids_framework_rewalk_and_preserves_exact_replay_and_broadcast(client,auth,monkeypatch,wire_encoding):
    import fastapi.routing
    from app.routers import bpmn_drafts
    _p,board,_imported,_actor,headers,url,status=await ready(client,auth,second_editor=True)
    headers={**headers,'Accept-Encoding':wire_encoding}
    walks=[];broadcasts=[];original=fastapi.routing.jsonable_encoder
    def encoding(value,*args,**kwargs):
        if isinstance(value,dict) and value.get('operation')=='draft_canvas_patch':walks.append(value)
        return original(value,*args,**kwargs)
    async def broadcast(project_id,event):broadcasts.append((str(project_id),event))
    monkeypatch.setattr(fastapi.routing,'jsonable_encoder',encoding)
    monkeypatch.setattr(bpmn_drafts,'_bounded_post_commit_broadcast',broadcast)
    request=title_request(status,name='Révision → task',request_id='transport-exact')
    saved=await client.post(url+'/operations',headers=headers,json=request)
    assert saved.status_code==200,saved.text
    assert saved.headers['content-type']=='application/json'
    assert saved.headers['x-content-type-options']=='nosniff'
    receipt=saved.json();assert receipt['changed_nodes'][0]['label']['text']=='Révision → task'
    replay=await client.post(url+'/operations',headers=headers,json=request)
    assert replay.status_code==200 and replay.content==saved.content
    assert not walks and len(broadcasts)==2
    assert all(event['type']=='bpmn.draft.saved' and event['boardId']==board['id'] for _project,event in broadcasts)
    async with SessionLocal() as session:
        edit=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.board_id==UUID(board['id']),BpmnDraftEdit.client_request_id=='transport-exact'))
        verify_draft_edit(edit)
        assert saved.content==canonical_draft_json(edit.receipt)
        if wire_encoding=='identity':assert int(saved.headers['content-length'])==len(saved.content)
        else:
            assert saved.headers['content-encoding']=='gzip'
            assert int(saved.headers['content-length'])<len(saved.content)


async def test_an_unencodable_internal_reply_does_not_commit_the_edit_then_fail_afterward(client,auth,monkeypatch):
    from app.routers import bpmn_drafts
    _p,board,_imported,_actor,headers,url,status=await ready(client,auth,second_editor=True)
    async with SessionLocal() as session:
        before=await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.board_id==UUID(board['id'])))
        node=await session.scalar(select(CanvasNode).where(CanvasNode.board_id==UUID(board['id']),CanvasNode.payload['bpmn_semantic_key'].as_string()=='Activity'))
        node_id=node.id;before_title=node.label['text']
    original=bpmn_drafts.save_draft_operations
    async def faulty(*args,**kwargs):
        receipt=await original(*args,**kwargs)
        receipt['internal_fault_for_test']=float('nan')
        return receipt
    monkeypatch.setattr(bpmn_drafts,'save_draft_operations',faulty)
    with pytest.raises(ValueError,match='Out of range float values'):
        await client.post(url+'/operations',headers=headers,json=title_request(status,request_id='encoding-failure'))
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==status['board_revision']
        assert (await session.get(CanvasNode,node_id)).label['text']==before_title
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.board_id==UUID(board['id'])))==before
