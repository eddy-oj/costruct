"""Project checkpoints must preserve unfinished connector membership and XML."""
from uuid import UUID
from lxml import etree
import pytest
from sqlalchemy import delete,select
from app.database import SessionLocal
from app.models import Board,BpmnDefinition,BpmnDraftBase,BpmnDraftEdit,CanvasEdge,ProjectVersion,User
from app.project_versions import create_project_version,reconstruct_version_state
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_history import draft_view_state,context_from_state,SECTION
from app.bpmn.draft_service import materialize_draft_base
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import MODEL,title,save
from test_bpmn_flow_creation_drafts import creation,restore_operation,documented_xml,validate
from test_bpmn_flow_deletion_drafts import remove


@pytest.mark.parametrize('mode',['create','delete','undo','external_restore'])
@pytest.mark.parametrize('sparse',[False,True])
async def test_unfinished_flow_checkpoint_preview_and_restore_survive_live_journal_cleanup(client,auth,mode,sparse):
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base);restore=restore_operation(original)
        fresh=creation();fresh_key='Flow_'+fresh.client_edge_id.hex
        revision=imported['board_revision']
        if mode=='external_restore':
            removed=await save(session,base,human,revision,[remove()]);base=await validate(session,base,human,removed);revision=(await session.get(Board,base.board_id)).revision
            current=await save(session,base,human,revision,[title(''),restore])
        elif mode=='create':current=await save(session,base,human,revision,[title(''),fresh])
        elif mode=='delete':current=await save(session,base,human,revision,[title(''),remove()])
        else:
            removed=await save(session,base,human,revision,[title(''),remove()]);current=await save(session,base,human,removed['board_revision'],[restore])
        visible=await load_draft_projection(session,base);expected_ids={key:str(row.id) for key,row in visible.edges_by_key.items()}
        if mode=='create':
            edge=await session.get(CanvasEdge,fresh.client_edge_id);edge.style={**edge.style,'stroke':'#345678','strokeWidth':3.5};await session.commit()
        overrides=None
        if sparse:
            from app.project_versions import SECTION_FIELDS
            from app.serialization import model_dict
            from app.bpmn.draft_journal import canonical_draft_json
            import json
            current_board=await session.get(Board,base.board_id)
            changed_id=fresh.client_edge_id if mode=='create' else restore.client_edge_id
            changed=await session.get(CanvasEdge,changed_id)
            overrides={'boards':{str(base.board_id):json.loads(canonical_draft_json(model_dict(current_board,*SECTION_FIELDS['boards'][1])))},
                'canvas_edges':{str(changed_id):None if changed.deleted_at else json.loads(canonical_draft_json(model_dict(changed,*SECTION_FIELDS['canvas_edges'][1])))}}
        version=await create_project_version(session,base.project_id,await session.get(User,human),'Unfinished structural draft checkpoint',state_overrides=overrides);await session.commit();version_id=version.id
        state=await reconstruct_version_state(session,version)
        original_edge_present=mode!='external_restore'
        assert (str(restore.client_edge_id) in state['sections']['canvas_edges'])==original_edge_present
        assert str(fresh.client_edge_id) not in state['sections']['canvas_edges']
        preview=draft_view_state(state,project_id=base.project_id)
        assert set(preview['sections']['canvas_edges'])==set(expected_ids.values())
        if mode=='create':assert preview['sections']['canvas_edges'][str(fresh.client_edge_id)]['style']['stroke']=='#345678'
        fixed=await save(session,base,human,current['board_revision'],[title('Later finished state')]);await validate(session,base,human,fixed)
        definition_id=base.definition_id
        await session.execute(delete(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id));await session.execute(delete(BpmnDraftBase).where(BpmnDraftBase.definition_id==definition_id));await session.commit()
    response=await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore",headers=auth,json={'confirmation':'RESTORE'})
    assert response.status_code==200,response.json()
    async with SessionLocal() as session:
        latest=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==definition_id,BpmnDraftEdit.pending.is_(True)).order_by(BpmnDraftEdit.board_revision.desc()))
        assert latest is not None
        restored_base=await session.get(BpmnDraftBase,latest.base_id);visible=await load_draft_projection(session,restored_base)
        assert {key:str(row.id) for key,row in visible.edges_by_key.items()}==expected_ids
        assert visible.nodes_by_key['A'].label['text']==''
        if mode=='create':assert visible.edges_by_key[fresh_key].style['stroke']=='#345678'
        fixed=await save(session,restored_base,latest.actor_id,(await session.get(Board,restored_base.board_id)).revision,[title('Recovered and finished')]);final=await load_draft_projection(session,await validate(session,restored_base,latest.actor_id,fixed))
        assert {key:str(row.id) for key,row in final.edges_by_key.items()}==expected_ids
        if mode=='create':
            assert final.edges_by_key[fresh_key].style['stroke']=='#345678'
            assert final.edges_by_key[fresh_key].style['strokeWidth']==3.5
        if mode in {'undo','external_restore'}:
            xml=etree.fromstring((await session.get(BpmnDefinition,definition_id)).canonical_xml.encode())
            assert xml.find(f'.//{{{MODEL}}}sequenceFlow[@id="AB"]/{{{MODEL}}}conditionExpression').text=='approval == accepted'


async def test_external_restoration_survives_repeated_undo_redo_and_a_deleted_checkpoint(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base);restore=restore_operation(original)
        receipt=await save(session,base,human,imported['board_revision'],[remove()]);base=await validate(session,base,human,receipt)
        revision=(await session.get(Board,base.board_id)).revision
        for operation in (restore,remove(),restore,remove()):
            receipt=await save(session,base,human,revision,[operation]);revision=receipt['board_revision']
        version=await create_project_version(session,base.project_id,await session.get(User,human),'Deleted after repeated Undo');await session.commit()
        state=await reconstruct_version_state(session,version);context=context_from_state(state,project_id=base.project_id)
        capsule=next(iter(context.values()))[0]
        assert str(restore.client_edge_id) in capsule['flow_fragments']
        # The XML remains recoverable even while its connector is deleted.
        receipt=await save(session,base,human,revision,[restore])
        final=await load_draft_projection(session,await validate(session,base,human,receipt))
        assert final.edges_by_key['AB'].id==restore.client_edge_id


@pytest.mark.parametrize('damage',['scope','identity','presence','business_fields'])
async def test_signed_structural_presentation_rows_cannot_change_graph_or_scope(client,auth,damage):
    from copy import deepcopy
    from app.bpmn.draft_journal import _seal
    from app.bpmn.draft_history import unpack_capsule
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);operation=creation()
        await save(session,base,human,imported['board_revision'],[operation])
        version=await create_project_version(session,base.project_id,await session.get(User,human),'Structure integrity');await session.commit()
        state=await reconstruct_version_state(session,version);context=context_from_state(state,project_id=base.project_id);capsule=deepcopy(next(iter(context.values()))[0]);row=capsule['membership_rows']['edges'][str(operation.client_edge_id)]
        if damage=='scope':row['board_id']='another-board'
        elif damage=='identity':row['id']='another-edge'
        elif damage=='presence':capsule['membership_rows']['edges'][str(operation.client_edge_id)]=None
        else:row['label']='A different unsigned business projection'
        body={key:value for key,value in capsule.items() if key!='signature'};capsule['signature']=_seal('history',body)
        with pytest.raises(BpmnDomainError):unpack_capsule(capsule,project_id=base.project_id)


@pytest.mark.parametrize('damage',['missing','signature','user','revision','row','scope'])
async def test_private_history_creation_proof_cannot_be_reused_or_widened(client,auth,damage):
    from copy import deepcopy
    from uuid import uuid4
    from app.bpmn.draft_membership_history import issue_replay_rows
    from app.bpmn.draft_journal import append_verified_draft_rows,read_draft_chain
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);operation=creation();key='Flow_'+operation.client_edge_id.hex
        first=await save(session,base,human,imported['board_revision'],[operation]);chain=await read_draft_chain(session,base=base)
        after={'edges':{str(operation.client_edge_id):deepcopy(chain[0].after_rows['edges'][str(operation.client_edge_id)])}}
        removed=await save(session,base,human,first['board_revision'],[remove(key)]);revision=removed['board_revision'];after['edges'][str(operation.client_edge_id)]['revision']=(await session.get(CanvasEdge,operation.client_edge_id)).revision+1
        before={'edges':{str(operation.client_edge_id):None}};request='private-recovery-proof'
        if damage=='scope':after['edges'][str(operation.client_edge_id)]['board_id']=str(uuid4())
        proof=issue_replay_rows(base,uuid4() if damage=='user' else human,request,revision-1 if damage=='revision' else revision,before,after)
        if damage=='signature':proof['signature']='0'*64
        elif damage=='row':after['edges'][str(operation.client_edge_id)]['label']='Changed after proof'
        with pytest.raises(BpmnDomainError):
            await append_verified_draft_rows(session,base=base,user_id=human,client_request_id=request,expected_board_revision=revision,operations=[operation.model_dump(mode='json')],before_rows=before,after_rows=after,_history_replay=None if damage=='missing' else proof)
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert (await session.get(CanvasEdge,operation.client_edge_id)).deleted_at is not None
        assert (await session.get(Board,base.board_id)).revision==revision


async def test_legacy_declarationless_structural_checkpoint_remains_restorable(client,auth,monkeypatch):
    from app.bpmn.draft_materialization import DraftMaterialization
    from app.bpmn.verified_xml import VerifiedNormativeXml
    project,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);restore=restore_operation(state)
        removed=await save(session,base,human,imported['board_revision'],[remove()])
        original_build=DraftMaterialization.build
        def old_writer(self,state):
            _candidate,xml,_proof=original_build(self,state)
            xml=xml.split('?>\n',1)[1] if xml.startswith('<?xml') else xml
            proof=VerifiedNormativeXml.parse(xml)
            return proof.document,xml,proof
        with monkeypatch.context() as patch:
            patch.setattr(DraftMaterialization,'build',old_writer)
            base=await validate(session,base,human,removed)
        legacy=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        assert not legacy.startswith('<?xml')
        await save(session,base,human,(await session.get(Board,base.board_id)).revision,[restore])
        version=await create_project_version(session,base.project_id,await session.get(User,human),'Legacy headerless XML checkpoint');await session.commit();version_id=version.id
    response=await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore",headers=auth,json={'confirmation':'RESTORE'})
    assert response.status_code==200,response.json()


def test_legacy_xml_declaration_compatibility_requires_exact_source_bytes():
    import hashlib
    from types import SimpleNamespace
    from app.bpmn.verified_xml import matches_legacy_declarationless_xml
    stored='<definitions xmlns="urn:example"/>'
    document=SimpleNamespace(source_sha256=hashlib.sha256(stored.encode()).hexdigest(),source_bytes=len(stored.encode()))
    serialized="<?xml version='1.0' encoding='UTF-8'?>\n"+stored
    assert matches_legacy_declarationless_xml(document,serialized,stored)
    assert not matches_legacy_declarationless_xml(document,serialized.replace('example','changed'),stored)
    assert not matches_legacy_declarationless_xml(document,serialized,stored+' ')
    assert not matches_legacy_declarationless_xml(SimpleNamespace(source_sha256='0'*64,source_bytes=document.source_bytes),serialized,stored)
    assert not matches_legacy_declarationless_xml(SimpleNamespace(source_sha256=document.source_sha256,source_bytes=1),serialized,stored)


@pytest.mark.parametrize('mode',['create','delete'])
async def test_viewers_see_structural_draft_preview_without_recovery_secrets_or_restore_access(client,auth,mode):
    import json
    from app.models import ProjectMembership
    from app.security import create_access_token
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=documented_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);old_id=str(state.edges_by_key['AB'].id);operation=creation()
        current=await save(session,base,human,imported['board_revision'],[title(''),operation if mode=='create' else remove()])
        version=await create_project_version(session,base.project_id,await session.get(User,human),'Shared structural preview');await session.commit();version_id=version.id
        membership=await session.scalar(select(ProjectMembership).where(ProjectMembership.project_id==base.project_id,ProjectMembership.user_id==human));membership.role='viewer';await session.commit()
    viewer={'Authorization':'Bearer '+create_access_token(human)}
    response=await client.get(f"/api/v1/projects/{project['id']}/versions/{version_id}/boards/{board['id']}/snapshot",headers=viewer)
    assert response.status_code==200,response.json()
    edge_ids={edge['id'] for edge in response.json()['edges']}
    assert edge_ids==({old_id,str(operation.client_edge_id)} if mode=='create' else set())
    body=json.dumps(response.json())
    assert all(secret not in body for secret in ('before_rows','membership_rows','flow_fragments','resolution_signature'))
    denied=await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore",headers=viewer,json={'confirmation':'RESTORE'})
    assert denied.status_code==403
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(board['id']))).revision==current['board_revision']
