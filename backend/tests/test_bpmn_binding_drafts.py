"""AI and process settings stay durable while other edits are incomplete."""
from uuid import UUID
import pytest
from sqlalchemy import func,select
from app.database import SessionLocal
from app.models import Board,BpmnDefinition,BpmnDraftBase,ProjectVersion
from app.bpmn.draft_journal import load_draft_projection,read_draft_chain
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_normative_authoring_api import BOUNDARY_LANE_XML

AI={"schema_version":3,"agent_classification":"non-deterministic"}
VIEW={"schema_version":1,"view_kind":"execution_detail","lane_basis":"execution_actor"}

def edit(key='Activity',name='Edited activity',kind='bpmnTask',**extra):
    return BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name=name,subtype='task' if kind=='bpmnTask' else '',**extra)

async def save(session,base,human,revision,operation):
    result=await save_draft_operations(session,base=base,user_id=human,client_request_id=__import__('uuid').uuid4().hex,
        expected_board_revision=revision,operations=[operation]);await session.commit();return result

async def test_ai_classification_survives_unfinished_other_title_later_rename_and_final_xml(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
        first=await save(session,base,human,imported['board_revision'],edit('End','',kind='bpmnEndEvent'))
        second=await save(session,base,human,first['board_revision'],edit(agent_binding=AI))
        assert second['changed_nodes'][0]['payload']['bpmn_agent_activity_binding']==AI
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==old
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        third=await save(session,base,human,second['board_revision'],edit(name='Renamed classified activity'))
        fourth=await save(session,base,human,third['board_revision'],edit('End','Finished end',kind='bpmnEndEvent'))
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fourth['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])));node=state.nodes_by_key['Activity']
        assert node.label['text']=='Renamed classified activity' and node.payload['bpmn_agent_activity_binding']==AI
        assert state.model_objects_by_id[node.model_object_id]['metadata_values']['bpmn_agent_activity_binding']==AI
        assert 'agentActivityBinding' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions+1

async def test_clearing_ai_then_renaming_does_not_restore_old_classification(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        first=await save(session,base,human,imported['board_revision'],edit(agent_binding=AI))
        second=await save(session,base,human,first['board_revision'],edit(agent_binding=None))
        third=await save(session,base,human,second['board_revision'],edit(name='No AI classification'))
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=third['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert not state.nodes_by_key['Activity'].payload.get('bpmn_agent_activity_binding')
        assert 'agentActivityBinding' not in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml

@pytest.mark.parametrize('clear',[False,True])
async def test_process_view_in_participant_view_survives_later_name_and_preserves_process_docs(client,auth,clear):
    xml=BOUNDARY_LANE_XML.replace(' <bpmn:process id="BoundaryProcess" name="Boundary detach" isExecutable="false">',
        ' <bpmn:process id="BoundaryProcess" name="Boundary detach" isExecutable="false"><bpmn:documentation>Keep process notes.</bpmn:documentation>')
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=xml)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);key=state.process.payload['bpmn_semantic_key']
        first=await save(session,base,human,imported['board_revision'],edit(key,'Edited process',kind='bpmnContainer',view_binding=VIEW))
        assert first['changed_nodes'][0]['payload']['bpmn_process_view_binding']==VIEW
        revision=first['board_revision']
        if clear:revision=(await save(session,base,human,revision,edit(key,'Edited process',kind='bpmnContainer',view_binding=None)))['board_revision']
        final=await save(session,base,human,revision,edit(key,'Renamed process',kind='bpmnContainer'))
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=final['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.process.payload.get('bpmn_process_view_binding')==(None if clear else VIEW)
        from lxml import etree
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode());assert 'Keep process notes.' in etree.tostring(root).decode()
        extensions=root.xpath("//*[local-name()='processViewBinding']")
        assert len(extensions)==(0 if clear else 1)
        if extensions:assert etree.QName(extensions[0].getparent().getparent()).localname=='process'


def advanced(verified=False):
    contract={'key':'contract','version':'1','digest':'sha256:'+'a'*64}
    return {'schema_version':2,'participation_mode':'delegated_executor','executor_kind':'agent',
        'mapping_state':'verified' if verified else 'needs_review','agent_capability':{'capability_key':'helper','name':'Helper'},
        'agent_release':{'agent_key':'helper','version':1,'digest':'sha256:'+'b'*64} if verified else None,
        'accountable_business_role':{'role_key':'reviewer','role_version':1,'name':'Reviewer'},
        'business_role_relationship':'assists','business_role_assumption':{'mode':'delegated-assistance','may_act_as_role':False,'authority_inherited_from_role':False},
        'application_role':{'role_key':'helper-app','name':'Helper app','role_version':1,'release_digest':'sha256:'+'c'*64} if verified else None,
        'agent_classification':'non-deterministic','authority_level':'R1','permitted_action_keys':['propose'] if verified else [],'permitted_tool_keys':[],
        'human_review_activity_id':'MissingReview','manual_takeover_activity_id':'MissingTakeover','failure_boundary_event_id':'MissingFailure',
        'input_references':['invoice'],'citation_classes':['invoice'],'output_reference':'proposal','input_definition_releases':[contract] if verified else [],
        'output_contract':contract if verified else None,'evaluation_release':contract if verified else None,
        'tool_policy':{'mode':'no-tools' if verified else 'unresolved','tool_keys':[]},'takeover_procedure':contract if verified else None,
        'evidence_required':True,'unresolved_reasons':[] if verified else ['References need attention.']}

async def test_incomplete_advanced_participation_saves_and_validate_returns_node_warning_then_clear_fixes_it(client,auth):
    from app.security import create_access_token
    p,b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        saved=await save(session,base,human,imported['board_revision'],edit(agent_binding=advanced()))
        node=saved['changed_nodes'][0]
    headers={'Authorization':'Bearer '+create_access_token(human)}
    prefix=f"/api/v1/projects/{p['id']}/bpmn/definitions/{imported['definition_id']}/drafts"
    response=await client.post(prefix+'/validate',headers=headers,json={'board_id':b['id'],'process_id':imported['process_id'],
        'base_id':str(base_id),'expected_board_revision':saved['board_revision']})
    assert response.status_code==200,response.text
    warning=response.json();assert not warning['validated'] and warning['requires_validation']
    finding=warning['validation']['findings'][0];assert finding['code']=='bpmn_normative_projection_failed'
    assert finding['data']['node_ids']==[node['id']] and finding['suggested_fix']
    assert 'input_value' not in finding['message'] and 'MissingReview' not in finding['message']
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['Activity'].payload.get('bpmn_agent_activity_binding')
        fixed=await save(session,base,human,saved['board_revision'],edit(agent_binding=None))
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fixed['board_revision']);await session.commit();assert result['validated']

async def test_a_new_client_verified_assignment_is_saved_as_needing_review(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);saved=await save(session,base,human,imported['board_revision'],edit(agent_binding=advanced(True)))
        binding=saved['changed_nodes'][0]['payload']['bpmn_agent_activity_binding']
        assert binding['mapping_state']=='needs_review' and binding['unresolved_reasons']


def test_unchanged_verified_assignment_keeps_its_exact_state():
    from pydantic import TypeAdapter
    from app.bpmn.schemas import BpmnAgentActivityBinding
    from app.bpmn.binding_proposals import draft_agent_binding
    binding=TypeAdapter(BpmnAgentActivityBinding).validate_python(advanced(True))
    assert draft_agent_binding(binding,binding.model_dump(mode='json'))==binding

@pytest.mark.parametrize('field,value,kind',[('view_binding',VIEW,'bpmnTask'),('agent_binding',AI,'bpmnLane')])
async def test_settings_cannot_be_silently_attached_to_the_wrong_kind(client,auth,field,value,kind):
    _p,_b,imported,base_id,human=await prepared(client,auth,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],edit('Verify' if kind=='bpmnTask' else 'Operations',kind=kind,**{field:value}))


async def test_blank_primary_participant_name_is_a_durable_draft_with_warning_then_correction(client,auth):
    from app.security import create_access_token
    p,b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);key=state.process.payload['bpmn_semantic_key']
        saved=await save(session,base,human,imported['board_revision'],edit(key,'Process with unfinished pool',kind='bpmnContainer',primary_participant_name=''))
        assert saved['changed_nodes'][0]['payload']['bpmn_participant_name']==''
    headers={'Authorization':'Bearer '+create_access_token(human)}
    response=await client.post(f"/api/v1/projects/{p['id']}/bpmn/definitions/{imported['definition_id']}/drafts/validate",headers=headers,
        json={'board_id':b['id'],'process_id':imported['process_id'],'base_id':str(base_id),'expected_board_revision':saved['board_revision']})
    assert response.status_code==200,response.text
    finding=response.json()['validation']['findings'][0];assert finding['code']=='bpmn_primary_participant_name_required' and finding['data']['node_ids']==[saved['changed_nodes'][0]['id']]
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        fixed=await save(session,base,human,saved['board_revision'],edit(key,'Final process',kind='bpmnContainer',primary_participant_name='New operations team'))
        renamed=await save(session,base,human,fixed['board_revision'],edit(key,'Final renamed process',kind='bpmnContainer'))
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=renamed['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.process.payload['bpmn_participant_name']=='New operations team'
        assert 'New operations team' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml


def test_invalid_previous_metadata_cannot_verify_or_break_a_new_assignment():
    from pydantic import TypeAdapter
    from app.bpmn.schemas import BpmnAgentActivityBinding
    from app.bpmn.binding_proposals import draft_agent_binding
    binding=TypeAdapter(BpmnAgentActivityBinding).validate_python(advanced(True))
    assert draft_agent_binding(binding,{'schema_version':2}).mapping_state=='needs_review'
