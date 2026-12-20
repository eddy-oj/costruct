"""History previews retain access controls with bounded permission reads."""
from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4
import pytest
from sqlalchemy import event, select
from app import project_versions as history
from app.content_access import effective_permission
from app.database import SessionLocal, engine
from app.models import (Board, ModelObject, ModelObjectFolder, BoardFolder,
    ContentAccessPolicy, ContentAccessGrant, Project, ProjectMembership, User)
from test_bpmn_draft_journal import prepared


@pytest.mark.parametrize('role',['editor','viewer'])
async def test_version_preview_bulk_permissions_match_individual_rules_without_per_item_queries(client,auth,role):
    project,board,_imported,_base,human=await prepared(client,auth,second_editor=True)
    project_id=UUID(project['id'])
    async with SessionLocal() as session:
        member=await session.scalar(select(ProjectMembership).where(ProjectMembership.project_id==project_id,ProjectMembership.user_id==human));member.role=role
        owner=(await session.get(Project,project_id)).owner_id
        item_folder=ModelObjectFolder(project_id=project_id,name='Restricted items')
        board_folder=BoardFolder(project_id=project_id,name='Restricted boards')
        session.add_all([item_folder,board_folder]);await session.flush()
        objects=[ModelObject(project_id=project_id,folder_id=item_folder.id,object_type='bpmnTask',name=f'Item {i}') for i in range(60)]
        boards=[Board(project_id=project_id,folder_id=board_folder.id,name=f'Board {i}') for i in range(60)]
        session.add_all(objects+boards);await session.flush()
        for kind,folder_id in [('model_object_folder',item_folder.id),('board_folder',board_folder.id)]:
            policy=ContentAccessPolicy(project_id=project_id,resource_type=kind,resource_id=folder_id,created_by_id=owner,updated_by_id=owner);session.add(policy);await session.flush();session.add(ContentAccessGrant(policy_id=policy.id,user_id=human,permission='edit'))
        for kind,target in [('model_object',objects[0].id),('board',boards[0].id)]:
            session.add(ContentAccessPolicy(project_id=project_id,resource_type=kind,resource_id=target,created_by_id=owner,updated_by_id=owner))
        objects[-1].deleted_at=datetime.now(timezone.utc);boards[-1].deleted_at=datetime.now(timezone.utc)
        await session.commit()
        object_ids=[item.id for item in objects];board_ids=[item.id for item in boards]
        expected_objects={str(item) for item in object_ids[:-1] if await effective_permission(session,project_id,human,'model_object',item)!='none'}
        expected_boards={str(item) for item in board_ids[:-1] if await effective_permission(session,project_id,human,'board',item)!='none'}
        state={'schema_version':1,'sections':{'boards':{str(item):{'id':str(item)} for item in board_ids},'model_objects':{str(item):{'id':str(item)} for item in object_ids},'canvas_nodes':{},'canvas_edges':{}}}
        for index,item in enumerate(object_ids):
            key=str(uuid4());state['sections']['canvas_nodes'][key]={'id':key,'board_id':str(board_ids[1]),'model_object_id':str(item),'payload':{},'label':{'text':f'Item {index}'}}
        original=deepcopy(state);queries=[]
        def record(_conn,_cursor,statement,_params,_context,_many):queries.append(statement)
        event.listen(engine.sync_engine,'before_cursor_execute',record)
        try:filtered,protected=await history.filter_version_state_for_user(session,project_id,human,state)
        finally:event.remove(engine.sync_engine,'before_cursor_execute',record)
        assert len(queries)<=24, len(queries)
        assert set(filtered['sections']['boards'])==expected_boards
        assert set(filtered['sections']['model_objects'])==expected_objects
        assert {row['model_object_id'] for row in filtered['sections']['canvas_nodes'].values()}==expected_objects
        assert protected=={'boards':2,'items':2}
        assert state==original
        filtered['sections']['canvas_nodes'][next(iter(filtered['sections']['canvas_nodes']))]['label']['text']='Changed preview'
        assert state==original


async def test_board_history_preview_does_not_load_full_bpmn_authority(client,auth,monkeypatch):
    project,board,imported,_base,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        owner=(await session.get(Project,UUID(project['id']))).owner_id
        version=await history.create_project_version(session,UUID(project['id']),await session.get(User,owner),'Preview without authority hydration');await session.commit()
        async def unexpected(*_args,**_kwargs):raise AssertionError('Canvas preview loaded full BPMN authority')
        if hasattr(history,'_hydrate_bpmn_authority'):monkeypatch.setattr(history,'_hydrate_bpmn_authority',unexpected)
        preview=await history.project_version_board_snapshot(session,UUID(project['id']),version.id,UUID(board['id']),human)
        assert preview['board']['id']==board['id']
        assert any(node['id']==imported['process_id'] for node in preview['nodes'])
        assert 'bpmn_definitions' not in preview


async def test_board_save_authority_batch_ignores_unplaced_project_definitions(client,auth):
    from app.models import BpmnDefinition
    from app.routers.boards import _load_board_operation_batch
    project,board,imported,_base,_human=await prepared(client,auth)
    async with SessionLocal() as session:
        unrelated=ModelObject(project_id=UUID(project['id']),object_type='bpmnContainer',name='Unplaced process')
        session.add(unrelated);await session.flush()
        extra=BpmnDefinition(project_id=UUID(project['id']),process_model_object_id=unrelated.id,semantic_document={'unrelated':'Do not hydrate while editing this board'})
        session.add(extra);await session.commit()
        batch=await _load_board_operation_batch(session,await session.get(Board,UUID(board['id'])),[],{}, {})
        assert {definition.id for definition in batch.definitions_by_model_object_id.values()}=={UUID(imported['definition_id'])}


async def test_owned_board_preview_consumes_recovery_without_copying_or_exposing_it(client,auth,monkeypatch):
    from app.models import BpmnDraftBase
    from app.bpmn import draft_history
    from test_bpmn_flow_creation_drafts import documented_xml
    from test_bpmn_partial_geometry_drafts import title,save
    project,board,_imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    project_id=UUID(project['id'])
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        await save(session,base,human,(await session.get(Board,base.board_id)).revision,[title('Unfinished preview title')])
        owner=(await session.get(Project,project_id)).owner_id
        version=await history.create_project_version(session,project_id,await session.get(User,owner),'Owned preview');await session.commit()
        state=await history.reconstruct_version_state(session,version);original=deepcopy(state)
        default=draft_history.draft_view_state(state,project_id=project_id)
        assert state==original and default['sections'] is not state['sections']
        owned=deepcopy(state);sections=owned['sections'];recovery=deepcopy(sections['bpmn_draft_recovery'])
        consumed=draft_history.draft_view_state(owned,project_id=project_id,copy_state=False)
        assert consumed['sections'] is sections
        assert any(row.get('label',{}).get('text')=='Unfinished preview title' for row in sections['canvas_nodes'].values())
        assert sections['bpmn_draft_recovery']==recovery
        real_filter=history.filter_version_state_for_user
        async def inspect_filter(session,project_id,user_id,preview_state):
            assert 'bpmn_draft_recovery' not in preview_state['sections']
            assert 'bpmn_definitions' not in preview_state['sections']
            return await real_filter(session,project_id,user_id,preview_state)
        monkeypatch.setattr(history,'filter_version_state_for_user',inspect_filter)
        preview=await history.project_version_board_snapshot(session,project_id,version.id,UUID(board['id']),human)
        assert any(row.get('label',{}).get('text')=='Unfinished preview title' for row in preview['nodes'])
        assert state==original
