"""Lane assignments remain editable and durable alongside unfinished drafts."""
from copy import deepcopy
import json
from pathlib import Path
from uuid import UUID,uuid4
import pytest
from sqlalchemy import func,select
from app.database import SessionLocal
from app.models import Board,BpmnDefinition,BpmnDraftBase,CanvasNode,ProjectVersion
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_service import materialize_draft_base,save_draft_operations
from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
from test_bpmn_draft_journal import prepared
from test_bpmn_normative_authoring_api import BOUNDARY_LANE_XML


def actor():
    path=Path(__file__).parent/'fixtures/bpmn_lane_actor_binding_v1.json'
    return json.loads(path.read_text())['lanes'][0]['actor_binding']


def lane(name='Assigned lane',**kwargs):
    return BpmnPublicEditElementV1(semantic_node_key='Operations',node_type='bpmnLane',name=name,subtype='',**kwargs)


async def persist(session,base,actor_id,revision,operation,request):
    result=await save_draft_operations(session,base=base,user_id=actor_id,client_request_id=request,
        expected_board_revision=revision,operations=[operation])
    await session.commit();return result


async def test_actor_assignment_saves_after_an_unfinished_title_and_survives_a_later_lane_rename(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);definition=await session.get(BpmnDefinition,base.definition_id)
        original_xml=definition.canonical_xml;versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
        first=await persist(session,base,human,imported['board_revision'],BpmnPublicEditElementV1(semantic_node_key='Verify',node_type='bpmnTask',name='',subtype='task'),'unfinished-task')
        second=await persist(session,base,human,first['board_revision'],lane(actor_binding=actor()),'assign-actor')
        assert second['requires_validation'] and len(second['changed_nodes'])==1
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions
        state=await load_draft_projection(session,base)
        binding=state.nodes_by_key['Operations'].payload['bpmn_actor_binding']
        assert binding['mapping_state']=='draft' and binding['primary_business_role']['name']=='Invoice Reviewer'
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        third=await persist(session,base,human,second['board_revision'],lane(name='Renamed assigned lane'),'rename-assigned-lane')
        fourth=await persist(session,base,human,third['board_revision'],BpmnPublicEditElementV1(semantic_node_key='Verify',node_type='bpmnTask',name='Finished title',subtype='task'),'correct-title')
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fourth['board_revision'])
        await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['Operations'].label['text']=='Renamed assigned lane'
        assert state.nodes_by_key['Operations'].payload['bpmn_actor_binding']['primary_business_role']['name']=='Invoice Reviewer'
        assert state.model_objects_by_id[state.nodes_by_key['Operations'].model_object_id]['metadata_values']['bpmn_actor_binding']['mapping_state']=='draft'
        assert 'laneActorBinding' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions+1


async def test_clearing_actor_after_assignment_then_renaming_cannot_restore_the_old_assignment(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        first=await persist(session,base,human,imported['board_revision'],lane(actor_binding=actor()),'assign-before-clear')
        second=await persist(session,base,human,first['board_revision'],lane(actor_binding=None),'clear-actor')
        third=await persist(session,base,human,second['board_revision'],lane(name='Unassigned renamed lane'),'rename-after-clear')
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=third['board_revision'])
        await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert not state.nodes_by_key['Operations'].payload.get('bpmn_actor_binding')
        assert 'laneActorBinding' not in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


async def test_native_actor_changes_never_promote_client_verification_claims(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    value={'schema_version':1,'actor_kind':'system','mapping_state':'verified',
        'source_reference':{'kind':'linked_record','locator':'systems/demo','digest':'sha256:'+'a'*64},
        'non_human_actor':{'actor_key':'demo-system','name':'Demo system'}}
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        result=await persist(session,base,human,imported['board_revision'],lane(actor_binding=value),'system-proposal')
        assert result['changed_nodes'][0]['payload']['bpmn_actor_binding']['mapping_state']=='needs_review'


async def test_a_locked_lane_keeps_its_actor_and_rejects_the_assignment(client,auth):
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        item=await session.get(CanvasNode,state.nodes_by_key['Operations'].id);item.locked=True
        # Locking is presentation/access state outside the semantic fingerprint.
        await session.commit()
        with pytest.raises(BpmnDomainError):
            await save_draft_operations(session,base=base,user_id=human,client_request_id='locked-actor',
                expected_board_revision=imported['board_revision'],operations=[lane(actor_binding=actor())])
        await session.rollback()


async def catalogue_role(session,project_id):
    from app.models import DefinitionSource,DefinitionIdentity,DefinitionRevision,ModelObject,Project
    owner=(await session.get(Project,project_id)).owner_id
    source=DefinitionSource(project_id=project_id,created_by_id=owner,name='Draft role catalogue',endpoint_url='https://catalogue.invalid',
        encrypted_config='',trusted_key_id='test-only',trusted_public_key='test-only',state='active',verification_state='verified',role_binding_policy='catalogue_required')
    session.add(source);await session.flush()
    model=ModelObject(project_id=project_id,object_type='business_role',name='Official reviewer',metadata_values={});session.add(model);await session.flush()
    identity=DefinitionIdentity(project_id=project_id,source_id=source.id,model_object_id=model.id,definition_kind='business_role',
        semantic_key='roles/official-reviewer',canonical_name='Official reviewer',verification_state='verified')
    session.add(identity);await session.flush()
    revision=DefinitionRevision(identity_id=identity.id,source_revision_id='role-v1',source_release_id='roles-v1',source_version='1',lifecycle='active',
        authoritative=True,semantic_digest='sha256:'+'c'*64,digest_contract_version=1,canonical_name='Official reviewer',snapshot_digest='sha256:'+'d'*64,
        payload={'kind':'client','release_key':'official-roles','role_release_digest':'sha256:'+'b'*64,'role_key':'official-reviewer','role_version':1,'application_roles':[]})
    session.add(revision);await session.flush();identity.current_revision_id=revision.id
    await session.commit();return source,identity,revision


async def test_unavailable_role_saves_as_a_proposal_and_optional_validation_returns_a_lane_warning(client,auth):
    from app.security import create_access_token
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);source,identity,revision=await catalogue_role(session,base.project_id)
        correct_revision=revision.id
    headers={'Authorization':'Bearer '+create_access_token(human)}
    prefix=f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}/drafts"
    scope={'board_id':board['id'],'process_id':imported['process_id']}
    original=lane(actor_binding=actor(),actor_binding_source_revision_id=uuid4()).model_dump(mode='json',exclude_unset=True)
    original['kind']='edit_element'
    saved=await client.post(prefix+'/operations',headers=headers,json={**scope,'base_id':str(base_id),'client_request_id':'unavailable-role-draft',
        'expected_board_revision':imported['board_revision'],'operations':[original]})
    assert saved.status_code==200,saved.text
    receipt=saved.json();node=receipt['changed_nodes'][0]
    assert node['payload']['bpmn_actor_binding']['mapping_state']=='needs_review'
    assert node['payload']['bpmn_actor_binding']['source_reference']['kind']=='manual'
    assessment=await client.post(prefix+'/validate',headers=headers,json={**scope,'base_id':str(base_id),'expected_board_revision':receipt['board_revision']})
    assert assessment.status_code==200,assessment.text
    warning=assessment.json();assert not warning['validated'] and warning['requires_validation']
    finding=warning['validation']['findings'][0]
    assert finding['code']=='bpmn_lane_actor_source_unresolved' and finding['data']['node_ids']==[node['id']]
    assert finding['suggested_fix']
    fixed=lane(name='Corrected role lane',actor_binding=actor(),actor_binding_source_revision_id=correct_revision).model_dump(mode='json',exclude_unset=True)
    fixed['kind']='edit_element'
    saved=await client.post(prefix+'/operations',headers=headers,json={**scope,'base_id':str(base_id),'client_request_id':'correct-role-draft',
        'expected_board_revision':receipt['board_revision'],'operations':[fixed]})
    assert saved.status_code==200,saved.text
    fixed_receipt=saved.json();binding=fixed_receipt['changed_nodes'][0]['payload']['bpmn_actor_binding']
    assert binding['primary_business_role']['name']=='Official reviewer'
    assert binding['source_reference']['revision_id']==str(correct_revision)
    assert binding['mapping_state']=='needs_review'
    validated=await client.post(prefix+'/validate',headers=headers,json={**scope,'base_id':str(base_id),'expected_board_revision':fixed_receipt['board_revision']})
    assert validated.status_code==200,validated.text
    assert validated.json()['validated']


async def test_required_catalogue_does_not_prevent_saving_a_manual_role_proposal(client,auth):
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);await catalogue_role(session,base.project_id)
        receipt=await persist(session,base,human,imported['board_revision'],lane(actor_binding=actor()),'manual-proposal')
        assert receipt['changed_nodes'][0]['payload']['bpmn_actor_binding']['mapping_state']=='needs_review'
        with pytest.raises(BpmnDomainError) as failed:
            await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision'])
        assert failed.value.code=='bpmn_lane_actor_source_unresolved'


async def test_catalogue_resolution_replaces_client_role_content_with_the_exact_selected_revision(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);source,identity,revision=await catalogue_role(session,base.project_id)
        value=actor();value['primary_business_role']['name']='Client supplied misleading name'
        receipt=await persist(session,base,human,imported['board_revision'],lane(actor_binding=value,actor_binding_source_revision_id=revision.id),'exact-role')
        binding=receipt['changed_nodes'][0]['payload']['bpmn_actor_binding']
        assert binding['primary_business_role']['name']=='Official reviewer' and binding['primary_business_role']['role_key']=='official-reviewer'
        assert binding['source_reference']['digest']=='sha256:'+'c'*64
        assert binding['role_release']['release_key']=='official-roles'


async def test_unchanged_verified_actor_is_not_demoted_by_a_lane_title_edit(client,auth):
    from lxml import etree
    from app.bpmn.element_edit import write_lane_actor_binding_xml
    from app.bpmn.schemas import BpmnLaneActorBindingV1
    value={'schema_version':1,'actor_kind':'system','mapping_state':'verified',
        'source_reference':{'kind':'linked_record','locator':'systems/verified','digest':'sha256:'+'a'*64},
        'non_human_actor':{'actor_key':'verified-system','name':'Verified system'}}
    root=etree.fromstring(BOUNDARY_LANE_XML.encode())
    write_lane_actor_binding_xml(root,'Operations',BpmnLaneActorBindingV1.model_validate(value))
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        receipt=await persist(session,base,human,imported['board_revision'],lane(name='Only the lane title changed',actor_binding=value),'unchanged-verified-actor')
        assert receipt['changed_nodes'][0]['payload']['bpmn_actor_binding']['mapping_state']=='verified'
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision'])
        await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['Operations'].payload['bpmn_actor_binding']['mapping_state']=='verified'


async def test_retiring_an_actor_is_preserved_through_native_save_and_validation(client,auth):
    value={'schema_version':1,'actor_kind':'system','mapping_state':'retired',
        'source_reference':{'kind':'linked_record','locator':'systems/old','digest':'sha256:'+'a'*64},
        'non_human_actor':{'actor_key':'old-system','name':'Old system'}}
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        receipt=await persist(session,base,human,imported['board_revision'],lane(actor_binding=value),'retired-actor')
        assert receipt['changed_nodes'][0]['payload']['bpmn_actor_binding']['mapping_state']=='retired'
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision'])
        await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['Operations'].payload['bpmn_actor_binding']['mapping_state']=='retired'


async def test_actor_fields_cannot_be_applied_to_a_task(client,auth):
    from app.bpmn.schemas import BpmnDomainError
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        with pytest.raises(BpmnDomainError) as invalid:
            await save_draft_operations(session,base=base,user_id=human,client_request_id='actor-on-task',expected_board_revision=imported['board_revision'],
                operations=[BpmnPublicEditElementV1(semantic_node_key='Verify',node_type='bpmnTask',name='Verify',subtype='task',actor_binding=actor())])
        assert invalid.value.code=='bpmn_lane_actor_binding_invalid'
        await session.rollback()


async def test_selecting_a_catalogue_role_requires_view_access_to_that_role(client,auth):
    from app.models import ContentAccessPolicy
    from fastapi import HTTPException
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);source,identity,revision=await catalogue_role(session,base.project_id)
        session.add(ContentAccessPolicy(project_id=base.project_id,resource_type='model_object',resource_id=identity.model_object_id,
            created_by_id=source.created_by_id,updated_by_id=source.created_by_id))
        await session.commit()
        with pytest.raises(HTTPException) as hidden:
            await save_draft_operations(session,base=base,user_id=human,client_request_id='hidden-role',expected_board_revision=imported['board_revision'],
                operations=[lane(actor_binding=actor(),actor_binding_source_revision_id=revision.id)])
        assert hidden.value.status_code==404
        await session.rollback()


def test_selected_role_revision_cannot_silently_ignore_a_missing_assignment():
    from pydantic import ValidationError
    with pytest.raises(ValidationError,match="requires the actor assignment"):
        lane(actor_binding_source_revision_id=uuid4())
