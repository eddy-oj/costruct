"""Bulk authorization must retain per-resource scope and current restrictions."""
from uuid import UUID,uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy import func,select,update
from app.database import SessionLocal
from app.models import (Board,BpmnDraftBase,BpmnDraftEdit,ContentAccessGrant,ContentAccessPolicy,
    ModelObject,ModelObjectFolder,Project,ProjectMembership,utc_now)
from app.content_access_bulk import require_model_object_edit_permissions
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_service import save_draft_operations
from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
from test_bpmn_draft_journal import prepared
from test_bpmn_normative_authoring_api import _import_definition


async def policy(session,project_id,resource_type,resource_id,owner):
    row=ContentAccessPolicy(project_id=project_id,resource_type=resource_type,resource_id=resource_id,
        created_by_id=owner,updated_by_id=owner)
    session.add(row);await session.flush();return row


def edits():
    return [BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name='Bulk '+key,subtype=subtype)
        for key,kind,subtype in [('Activity','bpmnTask','task'),('End','bpmnEndEvent','')]]


@pytest.mark.parametrize('permission,status',[('none',404),('view',403)])
async def test_nearer_item_policy_rejects_entire_bulk_without_partial_changes(client,auth,permission,status):
    project,board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        owner=(await session.get(Project,UUID(project['id']))).owner_id
        folder=ModelObjectFolder(project_id=base.project_id,name='Inherited protected work');session.add(folder);await session.flush()
        inherited=await policy(session,base.project_id,'model_object_folder',folder.id,owner)
        session.add(ContentAccessGrant(policy_id=inherited.id,user_id=actor,permission='edit'))
        for key in ('Activity','End'):(await session.get(ModelObject,state.nodes_by_key[key].model_object_id)).folder_id=folder.id
        denied=await policy(session,base.project_id,'model_object',state.nodes_by_key['End'].model_object_id,owner)
        if permission!='none':session.add(ContentAccessGrant(policy_id=denied.id,user_id=actor,permission=permission))
        await session.commit()
        with pytest.raises(HTTPException) as error:
            await save_draft_operations(session,base=base,user_id=actor,client_request_id='denied-multi-edit',
                expected_board_revision=imported['board_revision'],operations=edits())
        assert error.value.status_code==status
        await session.rollback()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['Activity'].label['text']=='Do work'
        assert state.nodes_by_key['End'].label['text']=='End'
        assert (await session.get(Board,UUID(board['id']))).revision==imported['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit))==0


async def test_direct_edit_grants_override_inherited_denial_for_all_bulk_targets(client,auth):
    project,_board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        owner=(await session.get(Project,base.project_id)).owner_id
        folder=ModelObjectFolder(project_id=base.project_id,name='Denied inherited folder');session.add(folder);await session.flush()
        await policy(session,base.project_id,'model_object_folder',folder.id,owner)
        for key in ('Activity','End'):
            item=await session.get(ModelObject,state.nodes_by_key[key].model_object_id);item.folder_id=folder.id
            allowed=await policy(session,base.project_id,'model_object',item.id,owner)
            session.add(ContentAccessGrant(policy_id=allowed.id,user_id=actor,permission='edit'))
        await session.commit()
        result=await save_draft_operations(session,base=base,user_id=actor,client_request_id='direct-grant-bulk',
            expected_board_revision=imported['board_revision'],operations=edits())
        await session.commit();assert len(result['changed_nodes'])==2


@pytest.mark.parametrize('kind',['missing','foreign','deleted'])
async def test_admin_bulk_check_still_rejects_missing_foreign_or_deleted_resources(client,auth,kind):
    project,_board,_imported,base_id,actor=await prepared(client,auth,second_editor=True)
    foreign=None
    if kind=='foreign':
        _p,_b,other=await _import_definition(client,auth);foreign=UUID(other['process_id'])
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        actor=(await session.get(Project,base.project_id)).owner_id
        valid=state.nodes_by_key['Activity'].model_object_id
        if kind=='missing':invalid=uuid4()
        elif kind=='foreign':
            from app.models import CanvasNode
            invalid=(await session.get(CanvasNode,foreign)).model_object_id
        else:
            item=await session.get(ModelObject,state.nodes_by_key['End'].model_object_id);item.deleted_at=utc_now();invalid=item.id;await session.flush()
        with pytest.raises(HTTPException) as error:
            await require_model_object_edit_permissions(session,UUID(project['id']),actor,{valid,invalid})
        assert error.value.status_code==404


async def test_cached_grant_revoked_at_writer_boundary_is_fresh_for_the_bulk(client,auth,monkeypatch):
    from app import board_revisions
    project,board,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        owner=(await session.get(Project,base.project_id)).owner_id
        controlled=await policy(session,base.project_id,'model_object',state.nodes_by_key['Activity'].model_object_id,owner)
        grant=ContentAccessGrant(policy_id=controlled.id,user_id=actor,permission='edit');session.add(grant);await session.commit()
        original=board_revisions.claim_board_revision
        async def revoke_before_claim(session,**kwargs):
            await session.execute(update(ContentAccessGrant).where(ContentAccessGrant.id==grant.id).values(permission='view')
                .execution_options(synchronize_session=False))
            return await original(session,**kwargs)
        monkeypatch.setattr(board_revisions,'claim_board_revision',revoke_before_claim)
        with pytest.raises(HTTPException) as error:
            await save_draft_operations(session,base=base,user_id=actor,client_request_id='cached-revoked-bulk',
                expected_board_revision=imported['board_revision'],operations=edits())
        assert error.value.status_code==403 and grant.permission=='view'
        await session.rollback()
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==imported['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit))==0


async def test_bulk_item_grants_cannot_raise_a_viewers_project_ceiling(client,auth):
    _project,_board,_imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        owner=(await session.get(Project,base.project_id)).owner_id;ids=set()
        for key in ('Activity','End'):
            item_id=state.nodes_by_key[key].model_object_id;ids.add(item_id)
            controlled=await policy(session,base.project_id,'model_object',item_id,owner)
            session.add(ContentAccessGrant(policy_id=controlled.id,user_id=actor,permission='edit'))
        await session.execute(update(ProjectMembership).where(ProjectMembership.project_id==base.project_id,ProjectMembership.user_id==actor).values(role='viewer'))
        await session.commit()
        with pytest.raises(HTTPException) as error:await require_model_object_edit_permissions(session,base.project_id,actor,ids)
        assert error.value.status_code==403
