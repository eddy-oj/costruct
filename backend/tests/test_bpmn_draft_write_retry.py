"""Real stale WAL snapshots retry safely, without erasing newer edits."""
import sqlite3
from uuid import UUID
from sqlalchemy import func,select,update,text
from sqlalchemy.exc import OperationalError
from app.database import SessionLocal,get_session
from app.main import app
from app.models import Board,BpmnDefinition,BpmnDraftBase,BpmnDraftEdit,Project,ProjectMembership,User,ProjectVersion,CanvasNode
from app.routers import bpmn_drafts as route
from test_bpmn_draft_api import ready,title_request
import pytest


def busy():
    original=sqlite3.OperationalError('database is locked');original.sqlite_errorcode=sqlite3.SQLITE_BUSY_SNAPSHOT
    return OperationalError('scoped BPMN write',{},original)


async def stale_reader(project_id,board_id,change):
    reader=SessionLocal();await reader.execute(text('BEGIN'))
    await reader.scalar(select(Board.revision).where(Board.id==board_id))
    async with SessionLocal() as writer:
        await change(writer);await writer.commit()
    return reader


def bind_reader(reader):
    async def existing_session():yield reader
    app.dependency_overrides[get_session]=existing_session


@pytest.mark.parametrize('action',['save','validate','prepare'])
async def test_actual_stale_snapshot_retries_the_entire_draft_write(client,auth,monkeypatch,action):
    project,board,imported,actor,headers,url,status=await ready(client,auth,second_editor=True)
    revision=status['board_revision']
    if action=='validate':
        response=await client.post(url+'/operations',headers=headers,json=title_request(status));assert response.status_code==200
        revision=response.json()['board_revision']
    if action=='prepare':
        from sqlalchemy import delete
        async with SessionLocal() as session:
            await session.execute(delete(BpmnDraftBase).where(BpmnDraftBase.id==UUID(status['base_id'])));await session.commit()
    from app.bpmn import draft_write_retry
    observed=[];classify=draft_write_retry.sqlite_write_busy
    def checked(session,error):observed.append(getattr(error.orig,'sqlite_errorcode',None));return classify(session,error)
    monkeypatch.setattr(draft_write_retry,'sqlite_write_busy',checked)
    async def unrelated(writer):await writer.execute(update(Project).where(Project.id==UUID(project['id'])).values(name='Another committed project edit'))
    reader=await stale_reader(UUID(project['id']),UUID(board['id']),unrelated);bind_reader(reader)
    try:
        payload=title_request(status) if action=='save' else {'board_id':board['id'],'process_id':imported['process_id']}
        if action=='validate':payload.update(base_id=status['base_id'],expected_board_revision=revision)
        response=await client.post(url+('/operations' if action=='save' else '/'+action),headers=headers,json=payload)
        assert response.status_code==200,response.text
        if action == 'validate':
            # Read preparation explicitly ends its snapshot before the writer
            # starts, so this upgrade conflict is avoided rather than retried.
            assert sqlite3.SQLITE_BUSY_SNAPSHOT not in observed
        else:
            assert sqlite3.SQLITE_BUSY_SNAPSHOT in observed
        if action=='save':
            replay=await client.post(url+'/operations',headers=headers,json=payload)
            assert replay.status_code==200 and replay.json()==response.json()
        if action=='validate':assert response.json()['validated']
    finally:
        app.dependency_overrides.pop(get_session,None);await reader.close()
    async with SessionLocal() as session:
        expected=status['board_revision']+(1 if action=='save' else 3 if action=='validate' else 0)
        assert (await session.get(Board,UUID(board['id']))).revision==expected
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit))==(0 if action=='prepare' else 1)


@pytest.mark.parametrize('revocation',['membership','account'])
async def test_retry_rechecks_current_access_before_any_write(client,auth,revocation):
    project,board,_imported,actor,headers,url,status=await ready(client,auth,second_editor=True)
    async def revoke(writer):
        if revocation=='membership':await writer.execute(update(ProjectMembership).where(ProjectMembership.project_id==UUID(project['id']),ProjectMembership.user_id==actor).values(role='viewer'))
        else:await writer.execute(update(User).where(User.id==actor).values(is_active=False))
    reader=await stale_reader(UUID(project['id']),UUID(board['id']),revoke);bind_reader(reader)
    try:
        response=await client.post(url+'/operations',headers=headers,json=title_request(status))
        assert response.status_code==(403 if revocation=='membership' else 401),response.text
    finally:
        app.dependency_overrides.pop(get_session,None);await reader.close()
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==status['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit))==0


async def test_retry_does_not_overwrite_a_collaborators_newer_board_revision(client,auth):
    project,board,_imported,actor,headers,url,status=await ready(client,auth,second_editor=True)
    from app.bpmn.draft_service import save_draft_operations
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    async def collaborator(writer):
        base=await writer.get(BpmnDraftBase,UUID(status['base_id']))
        await save_draft_operations(writer,base=base,user_id=actor,client_request_id='collaborator-first',expected_board_revision=status['board_revision'],operations=[BpmnPublicEditElementV1(semantic_node_key='Activity',node_type='bpmnTask',name='Collaborator title',subtype='task')])
    reader=await stale_reader(UUID(project['id']),UUID(board['id']),collaborator);bind_reader(reader)
    try:
        response=await client.post(url+'/operations',headers=headers,json=title_request(status,name='Old local title'))
        assert response.status_code==409,response.text
        assert response.json()['detail']['code']=='stale_board_revision'
    finally:
        app.dependency_overrides.pop(get_session,None);await reader.close()
    async with SessionLocal() as session:
        edit=await session.scalar(select(BpmnDraftEdit));assert edit.client_request_id=='collaborator-first'
        node=await session.get(CanvasNode,UUID(edit.receipt['changed_node_ids'][0]));assert node.label['text']=='Collaborator title'
        assert (await session.get(Board,UUID(board['id']))).revision==status['board_revision']+1


async def test_late_validation_failure_rolls_back_released_savepoints_before_retry(client,auth,monkeypatch):
    _project,board,imported,_actor,headers,url,status=await ready(client,auth)
    response=await client.post(url+'/operations',headers=headers,json=title_request(status));assert response.status_code==200
    revision=response.json()['board_revision']
    async with SessionLocal() as session:versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
    original=route.materialize_draft_base;attempts=0
    async def late_busy(*args,**kwargs):
        nonlocal attempts
        attempts+=1;result=await original(*args,**kwargs)
        if attempts==1:raise busy()
        return result
    monkeypatch.setattr(route,'materialize_draft_base',late_busy)
    response=await client.post(url+'/validate',headers=headers,json={'base_id':status['base_id'],'board_id':board['id'],'process_id':imported['process_id'],'expected_board_revision':revision})
    assert response.status_code==200,response.text
    assert response.json()['validated'] and attempts==2
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==revision+2
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions+1
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.pending.is_(True)))==0


async def test_exhausted_retries_keep_the_previous_draft_and_have_no_partial_commit(client,auth,monkeypatch):
    _project,board,_imported,_actor,headers,url,status=await ready(client,auth)
    first=await client.post(url+'/operations',headers=headers,json=title_request(status,name='Already saved',request_id='saved-before-contention'));assert first.status_code==200
    request=title_request({**status,'board_revision':first.json()['board_revision']},name='Waiting to save',request_id='retry-after-contention')
    original=route.save_draft_operations;attempts=0
    async def late_busy(*args,**kwargs):
        nonlocal attempts
        attempts+=1;await original(*args,**kwargs);raise busy()
    monkeypatch.setattr(route,'save_draft_operations',late_busy)
    response=await client.post(url+'/operations',headers=headers,json=request)
    assert response.status_code==503,response.text
    assert response.json()['detail']['code']=='bpmn_draft_write_busy' and attempts==3
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==first.json()['board_revision']
        edits=list(await session.scalars(select(BpmnDraftEdit)));assert len(edits)==1 and edits[0].client_request_id=='saved-before-contention'
        node=await session.get(CanvasNode,UUID(first.json()['changed_node_ids'][0]));assert node.label['text']=='Already saved'
    monkeypatch.setattr(route,'save_draft_operations',original)
    retried=await client.post(url+'/operations',headers=headers,json=request);assert retried.status_code==200,retried.text
    assert retried.json()['board_revision']==first.json()['board_revision']+1


async def test_commit_reply_failure_is_not_replayed_inside_the_request(client,auth,monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession
    _project,_board,_imported,_actor,headers,url,status=await ready(client,auth)
    request=title_request(status);commit=AsyncSession.commit;calls=0
    async def ambiguous(self):
        nonlocal calls
        calls+=1;await commit(self);raise busy()
    monkeypatch.setattr(AsyncSession,'commit',ambiguous)
    with pytest.raises(OperationalError):await client.post(url+'/operations',headers=headers,json=request)
    assert calls==1
    monkeypatch.setattr(AsyncSession,'commit',commit)
    retry=await client.post(url+'/operations',headers=headers,json=request)
    assert retry.status_code==200,retry.text
    async with SessionLocal() as session:assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit))==1


@pytest.mark.parametrize('dialect,code,expected',[('sqlite',sqlite3.SQLITE_BUSY,True),('sqlite',sqlite3.SQLITE_BUSY_SNAPSHOT,True),('sqlite',sqlite3.SQLITE_LOCKED,True),('sqlite',sqlite3.SQLITE_CORRUPT,False),('sqlite',None,False),('postgresql',sqlite3.SQLITE_BUSY,False)])
def test_busy_detection_is_typed_and_database_specific(dialect,code,expected):
    from types import SimpleNamespace
    from app.bpmn.draft_write_retry import sqlite_write_busy
    original=sqlite3.OperationalError('database is locked')
    if code is not None:original.sqlite_errorcode=code
    session=SimpleNamespace(get_bind=lambda:SimpleNamespace(dialect=SimpleNamespace(name=dialect)))
    assert sqlite_write_busy(session,OperationalError('write',{},original)) is expected


async def test_active_writer_returns_promptly_without_changing_connection_timeout(client,auth):
    from time import perf_counter
    from app.bpmn.draft_write_retry import _begin_sqlite_write,sqlite_write_busy
    _project,board,_imported,_actor,headers,url,status=await ready(client,auth)
    async with SessionLocal() as blocker:
        await blocker.execute(update(Board).where(Board.id==UUID(board['id'])).values(name='Concurrent writer, uncommitted'))
        async with SessionLocal() as probe:
            before=(await probe.execute(text('PRAGMA busy_timeout'))).scalar_one()
            with pytest.raises(OperationalError) as caught:await _begin_sqlite_write(probe)
            assert sqlite_write_busy(probe,caught.value)
            assert (await probe.execute(text('PRAGMA busy_timeout'))).scalar_one()==before
            await probe.rollback()
        started=perf_counter()
        response=await client.post(url+'/operations',headers=headers,json=title_request(status))
        assert response.status_code==503,response.text
        assert perf_counter()-started<.5
        await blocker.rollback()
    retry=await client.post(url+'/operations',headers=headers,json=title_request(status))
    assert retry.status_code==200,retry.text
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==status['board_revision']+1
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit))==1


async def test_exact_committed_reply_does_not_need_the_busy_writer(client, auth):
    from sqlalchemy import event
    from app.database import engine
    from app.models import ProjectAuditEvent
    project, board, _imported, _actor, headers, url, status = await ready(client, auth)
    request = title_request(status)
    saved = await client.post(url + '/operations', headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    statements = []
    def observe(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.strip().upper())
    async with SessionLocal() as blocker:
        await blocker.execute(text('BEGIN IMMEDIATE'))
        event.listen(engine.sync_engine, 'before_cursor_execute', observe)
        try:
            replay = await client.post(url + '/operations', headers=headers, json=request)
            changed = await client.post(url + '/operations', headers=headers,
                json=title_request(status, name='Different request body'))
        finally:
            event.remove(engine.sync_engine, 'before_cursor_execute', observe)
        assert replay.status_code == 200 and replay.content == saved.content
        assert changed.status_code == 409, changed.text
        assert changed.json()['detail']['code'] == 'bpmn_idempotency_key_reused'
        assert not any(statement.startswith(('INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'BEGIN IMMEDIATE'))
                       for statement in statements), statements
        fresh = await client.post(url + '/operations', headers=headers,
            json=title_request({**status, 'board_revision': saved.json()['board_revision']},
                               request_id='new-edit-needs-writer'))
        assert fresh.status_code == 503, fresh.text
        await blocker.rollback()
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(board['id']))).revision == saved.json()['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 1
        assert await session.scalar(select(func.count()).select_from(ProjectAuditEvent).where(
            ProjectAuditEvent.project_id == UUID(project['id']),
            ProjectAuditEvent.event_type == 'bpmn.draft.saved')) == 1


@pytest.mark.parametrize('revocation', ['membership', 'account', 'model', 'folder', 'signature'])
async def test_readonly_reply_uses_current_permissions_and_signed_evidence(client, auth, revocation):
    from app.models import ModelObject, ModelObjectFolder, ContentAccessGrant, ContentAccessPolicy
    project, board, _imported, actor, headers, url, status = await ready(client, auth, second_editor=True)
    request = title_request(status)
    saved = await client.post(url + '/operations', headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    async def revoke(writer):
        if revocation == 'membership':
            await writer.execute(update(ProjectMembership).where(ProjectMembership.project_id == UUID(project['id']),
                ProjectMembership.user_id == actor).values(role='viewer'))
        elif revocation == 'account':
            await writer.execute(update(User).where(User.id == actor).values(is_active=False))
        elif revocation == 'signature':
            await writer.execute(update(BpmnDraftEdit).values(signature='0' * 64))
        else:
            owner = (await writer.get(Project, UUID(project['id']))).owner_id
            node = await writer.get(CanvasNode, UUID(saved.json()['changed_node_ids'][0]))
            model = await writer.get(ModelObject, node.model_object_id)
            resource_id = model.id
            resource_type = 'model_object'
            if revocation == 'folder':
                folder = ModelObjectFolder(project_id=UUID(project['id']), name='Protected folder')
                writer.add(folder)
                await writer.flush()
                model.folder_id = folder.id
                resource_id, resource_type = folder.id, 'model_object_folder'
            policy = ContentAccessPolicy(project_id=UUID(project['id']), resource_type=resource_type,
                resource_id=resource_id, created_by_id=owner, updated_by_id=owner)
            writer.add(policy)
            await writer.flush()
            writer.add(ContentAccessGrant(policy_id=policy.id, user_id=actor, permission='view'))
    # A stale reader must be ended before access is checked, even when the
    # request only asks for the acknowledgement of an already committed edit.
    reader = await stale_reader(UUID(project['id']), UUID(board['id']), revoke)
    bind_reader(reader)
    try:
        reply = await client.post(url + '/operations', headers=headers, json=request)
        expected = 401 if revocation == 'account' else 409 if revocation == 'signature' else 403
        assert reply.status_code == expected, reply.text
    finally:
        app.dependency_overrides.pop(get_session, None)
        await reader.close()
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(board['id']))).revision == saved.json()['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 1


async def test_client_cannot_choose_the_internal_readonly_reply_mode(client, auth):
    _project, _board, _imported, _actor, headers, url, status = await ready(client, auth)
    request = {**title_request(status), '_replay_only': True}
    reply = await client.post(url + '/operations', headers=headers, json=request)
    assert reply.status_code == 422
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 0
