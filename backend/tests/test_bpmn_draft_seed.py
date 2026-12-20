"""Creation prepares the next human edit without adding import validity gates."""
import asyncio
from uuid import UUID

import pytest
import pytest_asyncio
from mcp import ClientSession
from sqlalchemy import func, select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.models import BpmnDefinition, BpmnDraftBase, Project, User
from app.bpmn.schemas import BpmnDomainError
from app.bpmn.draft_journal import (
    canonical_draft_json, load_draft_projection, native_snapshot,
    read_draft_snapshot, verify_draft_base,
)
from app.project_versions import create_project_version
from app.change_sets import bind_bpmn_validation_to_version
from app.security import create_access_token
from test_bpmn_normative_authoring_api import _import_definition
from test_bpmn_draft_journal import prepared
from test_bpmn_draft_api import title_request
from test_mcp_bpmn import create_project, create_token, import_args, mcp_session, preview


@pytest_asyncio.fixture
async def finish_seed_mcp_session():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(.55)
    AppStatus.should_exit = False


async def test_import_persists_a_verified_baseline_before_the_first_editor_request(client, auth):
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        base = await session.scalar(select(BpmnDraftBase).where(BpmnDraftBase.definition_id == UUID(imported['definition_id'])))
        assert base is not None
        await verify_draft_base(session, base, project_id=UUID(project['id']), definition_id=UUID(imported['definition_id']),
            board_id=UUID(board['id']), process_id=UUID(imported['process_id']))
        assert str(base.validated_version_id) == imported['current_version_id']
        snapshot = await read_draft_snapshot(session, base)
        recovery = snapshot.pop("flow_recovery")
        assert recovery["canonical_xml"] == (await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        assert canonical_draft_json(snapshot) == canonical_draft_json(native_snapshot(await load_draft_projection(session, base)))


async def test_first_separate_human_edit_uses_the_prepared_baseline_without_a_document_parse(client, auth, monkeypatch):
    project, board, imported, base_id, actor = await prepared(client, auth, second_editor=True)
    async def no_human_parse(*args, **kwargs):
        raise AssertionError('The agent has already prepared this board for the first human edit')
    monkeypatch.setattr('app.bpmn.normative_authoring_service._load_authority_state', no_human_parse)
    headers = {'Authorization': 'Bearer '+create_access_token(actor)}
    prefix = f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}/drafts"
    response = await client.post(prefix+'/prepare', headers=headers, json={'board_id': board['id'], 'process_id': imported['process_id']})
    assert response.status_code == 200, response.text
    assert response.json()['base_id'] == str(base_id)
    saved = await client.post(prefix+'/operations', headers=headers, json=title_request(response.json(), name='First human edit'))
    assert saved.status_code == 200, saved.text
    assert saved.json()['requires_validation']


async def test_unavailable_preparation_does_not_reject_an_otherwise_accepted_import(client, auth, monkeypatch):
    async def not_seedable(*args, **kwargs):
        raise BpmnDomainError('seed_not_available', 'This accepted source cannot be prepared yet')
    monkeypatch.setattr('app.bpmn.normative_authoring_service._load_authority_state', not_seedable)
    _project, _board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        assert await session.get(BpmnDefinition, UUID(imported['definition_id'])) is not None
        assert await session.scalar(select(func.count()).select_from(BpmnDraftBase)) == 0


async def test_partial_preparation_rolls_back_without_rolling_back_the_import(client, auth, monkeypatch):
    from app.bpmn import draft_service
    original = draft_service.record_verified_draft_base
    async def failed_seed(*args, **kwargs):
        await original(*args, **kwargs)
        raise BpmnDomainError('seed_not_available', 'Preparation stopped after its temporary record')
    monkeypatch.setattr(draft_service, 'record_verified_draft_base', failed_seed)
    _project, _board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        assert await session.get(BpmnDefinition, UUID(imported['definition_id'])) is not None
        assert await session.scalar(select(func.count()).select_from(BpmnDraftBase)) == 0


async def test_import_remains_compatible_before_draft_storage_is_available(client, auth, monkeypatch):
    async def unavailable(*args, **kwargs): return False
    monkeypatch.setattr('app.bpmn.draft_service.draft_storage_available', unavailable)
    _project, _board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        assert await session.get(BpmnDefinition, UUID(imported['definition_id'])) is not None
        assert await session.scalar(select(func.count()).select_from(BpmnDraftBase)) == 0


async def test_final_atomic_version_binding_prepares_its_actual_latest_baseline(client, auth):
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        owner = await session.get(User, (await session.get(Project, UUID(project['id']))).owner_id)
        version = await create_project_version(session, UUID(project['id']), owner, 'Final agent version', commit=False)
        await bind_bpmn_validation_to_version(session, {'operations': [{'domain': 'bpmn', 'result': {'definition_id': imported['definition_id']}}]},
            project_id=UUID(project['id']), version_id=version.id)
        await session.commit()
        base = await session.scalar(select(BpmnDraftBase).where(BpmnDraftBase.definition_id == UUID(imported['definition_id']),
            BpmnDraftBase.validated_version_id == version.id))
        assert base is not None
        await verify_draft_base(session, base, project_id=UUID(project['id']), definition_id=UUID(imported['definition_id']),
            board_id=UUID(board['id']), process_id=UUID(imported['process_id']))


@pytest.mark.usefixtures('finish_seed_mcp_session')
async def test_actual_mcp_import_prepares_the_final_managed_version_and_metadata(client, auth, monkeypatch):
    project = await create_project(client, auth)
    token = await create_token(client, auth, project['id'], access_level='write', capabilities=['bpmn.read', 'bpmn.write'])
    http_client, transport = await mcp_session(project['id'], token['raw_token'])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as mcp:
                await mcp.initialize()
                args = import_args(await preview(mcp), idempotency_key='seeded-agent-board')
                result = await mcp.call_tool('import_canonical_bpmn', args)
                assert not result.isError, result.content
                created = result.structuredContent
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(created['definitionId']))
        assert str(definition.validated_version_id) == created['projectVersionId']
        base = await session.scalar(select(BpmnDraftBase).where(BpmnDraftBase.definition_id == definition.id,
            BpmnDraftBase.validated_version_id == definition.validated_version_id))
        assert base is not None
        scope = {'project_id': UUID(project['id']), 'definition_id': definition.id,
            'board_id': UUID(created['boardId']), 'process_id': UUID(created['processId'])}
        await verify_draft_base(session, base, **scope)
        # The recovery snapshot must include metadata added after the XML import.
        snapshot = await read_draft_snapshot(session, base)
        recovery = snapshot.pop("flow_recovery")
        assert recovery["canonical_xml"] == (await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        assert canonical_draft_json(snapshot) == canonical_draft_json(native_snapshot(await load_draft_projection(session, base)))
    async def no_human_parse(*args, **kwargs): raise AssertionError('MCP creation should have prepared the first editor')
    monkeypatch.setattr('app.bpmn.normative_authoring_service._load_authority_state', no_human_parse)
    response = await client.post(f"/api/v1/projects/{project['id']}/bpmn/definitions/{created['definitionId']}/drafts/prepare",
        headers=auth, json={'board_id': created['boardId'], 'process_id': created['processId']})
    assert response.status_code == 200, response.text
    assert response.json()['prepared']
