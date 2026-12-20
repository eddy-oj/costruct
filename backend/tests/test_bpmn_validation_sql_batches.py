"""Large validated saves retain history/signoffs with bounded database work."""
from uuid import UUID,uuid4
import pytest
from sqlalchemy import event,select,func
from app.database import SessionLocal,engine
from app.models import (Board,Project,ProjectVersion,ProjectVersionSubject,User,VersionSignoffPolicy,
    VersionSubjectSignoff,BpmnDraftBase,ModelObject)
from app.project_versions import create_project_version,reconstruct_version_state
from app.version_governance import index_project_version
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicTranslateDiAggregateV1
from app.bpmn.service import _materialize_canvas_model_objects
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_draft_service import save

async def test_501_changed_subjects_batch_clocks_and_policies_keep_signoffs_history_and_idempotence(client,auth):
    response=await client.post('/api/v1/projects',headers=auth,json={'name':'Many version subjects'});assert response.status_code==201;project_id=UUID(response.json()['id'])
    async with SessionLocal() as session:
        project=await session.get(Project,project_id)
        if hasattr(project,'organization_id'):
            from app.models import Organization
            organization=await session.get(Organization,project.organization_id)
            if hasattr(organization,'plan_key'):organization.plan_key='enterprise'
            if hasattr(organization,'entitlement_override_plan_key'):organization.entitlement_override_plan_key='enterprise'
            await session.commit()
    response=await client.post('/api/v1/projects',headers=auth,json={'name':'Other history scope'});assert response.status_code==201;other_project_id=UUID(response.json()['id'])
    async with SessionLocal() as session:
        project=await session.get(Project,project_id);owner=await session.get(User,project.owner_id)
        boards=[Board(id=uuid4(),project_id=project_id,name=f'Board {i}') for i in range(501)]
        session.add_all(boards);await session.flush()
        session.add_all([VersionSignoffPolicy(project_id=project_id,subject_type='board',subject_id=b.id,
            signer_id=owner.id,assigned_by_id=owner.id,active=(i!=500)) for i,b in enumerate(boards)])
        # Same resource ID in another scope/type must not influence this board.
        session.add(VersionSignoffPolicy(project_id=other_project_id,subject_type='board',subject_id=boards[500].id,signer_id=owner.id,active=True))
        session.add(VersionSignoffPolicy(project_id=project_id,subject_type='other',subject_id=boards[500].id,signer_id=owner.id,active=True))
        await session.flush()
        first=await create_project_version(session,project_id,owner,'First 501 boards');await session.commit()
        first_subjects=list(await session.scalars(select(ProjectVersionSubject).where(ProjectVersionSubject.version_id==first.id,ProjectVersionSubject.subject_type=='board')))
        assert len(first_subjects)==501 and all(s.subject_sequence==1 for s in first_subjects)
        approvals=list(await session.scalars(select(VersionSubjectSignoff).where(VersionSubjectSignoff.version_subject_id.in_([s.id for s in first_subjects]))))
        first_snapshot=await reconstruct_version_state(session,first)
        assert len(approvals)==500;approvals[0].status='approved'
        session.add(ProjectVersionSubject(project_id=project_id,version_id=first.id,subject_type='other',subject_id=boards[0].id,
            subject_name='Other type clock',subject_sequence=90,change_kind='added'))
        for b in boards:b.name+=' changed'
        await session.flush()
        reads=[]
        def count_reads(conn,cursor,statement,parameters,context,many):
            sql=' '.join(statement.lower().split())
            if sql.startswith('select ') and ('from project_version_subjects' in sql or 'from version_signoff_policies' in sql):reads.append(sql)
        event.listen(engine.sync_engine,'before_cursor_execute',count_reads)
        try:second=await create_project_version(session,project_id,owner,'Second 501 boards');await session.commit()
        finally:event.remove(engine.sync_engine,'before_cursor_execute',count_reads)
        assert len(reads)<=6, len(reads)
        subjects=list(await session.scalars(select(ProjectVersionSubject).where(ProjectVersionSubject.version_id==second.id,ProjectVersionSubject.subject_type=='board')))
        assert {s.subject_id for s in subjects}=={b.id for b in boards}
        assert all(s.subject_sequence==2 and s.subject_name.endswith(' changed') for s in subjects)
        assert all(s.access_resource_type=='board' and s.access_resource_id==s.subject_id for s in subjects)
        pending=list(await session.scalars(select(VersionSubjectSignoff).where(VersionSubjectSignoff.version_subject_id.in_([s.id for s in subjects]))))
        assert len(pending)==500 and all(s.status=='pending' and s.signer_id==owner.id for s in pending)
        assert approvals[0].status=='approved'
        snapshot=await reconstruct_version_state(session,second)
        before_count=await session.scalar(select(func.count()).select_from(VersionSubjectSignoff))
        again=await index_project_version(session,second,first_snapshot,snapshot)
        assert {s.id for s in again}=={s.id for s in subjects}
        assert await session.scalar(select(func.count()).select_from(VersionSubjectSignoff))==before_count
        await session.rollback()

async def test_whole_process_validation_reads_catalogue_rows_in_groups_and_batches_node_writes(client,auth):
    _p,_b,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        before={k:(n.x,n.y) for k,n in state.nodes_by_key.items()}
        receipt=await save(session,base,actor,imported['board_revision'],BpmnPublicTranslateDiAggregateV1(
            semantic_root_key=state.process.payload['bpmn_semantic_key'],dx=80,dy=60),request='batch-projection-models')
        singleton_reads=[];updates=[];active_get=['outside_get']
        original_get=session.get
        async def tracked_get(*args,**kwargs):
            import inspect
            previous=active_get[0];active_get[0]=inspect.currentframe().f_back.f_code.co_name
            try:return await original_get(*args,**kwargs)
            finally:active_get[0]=previous
        session.get=tracked_get
        def count_sql(conn,cursor,statement,parameters,context,many):
            sql=' '.join(statement.lower().split())
            if sql.startswith('select ') and 'from model_objects' in sql and 'where model_objects.id = ' in sql:singleton_reads.append(active_get[0])
            if sql.startswith('update canvas_nodes set '):updates.append(sql)
        event.listen(engine.sync_engine,'before_cursor_execute',count_sql)
        try:result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=receipt['board_revision']);await session.commit()
        finally:
            event.remove(engine.sync_engine,'before_cursor_execute',count_sql)
            session.get=original_get
        # Fresh access checks can read their resource. Projection must not
        # perform a separate catalogue read for every moved node.
        assert result['validated'] and all(caller=='resource_record' for caller in singleton_reads), singleton_reads
        assert len(singleton_reads)<=3, singleton_reads
        assert len(updates)<=4,len(updates)
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert all((n.x,n.y)==(before[k][0]+80,before[k][1]+60) for k,n in state.nodes_by_key.items())

@pytest.mark.parametrize('damage',['name','semantic_metadata','deleted'])
async def test_group_catalogue_load_rejects_stale_snapshots_before_projection(client,auth,damage):
    _p,_b,_imported,base_id,_actor=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        target=await session.get(ModelObject,state.nodes_by_key['Activity'].model_object_id)
        if damage=='name':target.name='Changed outside verified projection'
        elif damage=='semantic_metadata':target.metadata_values={**target.metadata_values,'bpmn_semantic_key':'DifferentIdentity'}
        else:
            from app.models import utc_now
            target.deleted_at=utc_now()
        await session.flush()
        with pytest.raises(BpmnDomainError):await _materialize_canvas_model_objects(session,state,frozenset({'Activity'}))
        await session.rollback()
