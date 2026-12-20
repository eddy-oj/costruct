"""One bounded Undo retains signed identity, access, replay and final validation."""
from copy import deepcopy
from uuid import UUID,uuid4
import pytest
from lxml import etree
from pydantic import ValidationError
from sqlalchemy import select,func
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDraftEdit,BpmnDefinition,Board,CanvasNode,ProjectMembership
from app.security import create_access_token
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_restore_bundle import BpmnDraftRestoreElementsV1
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import save,labels,MODEL,BPMNDI,DC,DI
from test_bpmn_subprocess_geometry_drafts import subprocess_xml
from test_bpmn_subprocess_lifecycle_drafts import remove,rename,restore_operations


def bundle(operations):
    return BpmnDraftRestoreElementsV1(node_ids=[op.client_node_id for op in operations if op.kind=='restore_node'],
        flows=[op for op in operations if op.kind=='create_flow'])


async def ready(client,auth,xml=None):
    project,board,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=xml or subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        operations=restore_operations(state);definition_id=base.definition_id
        request={'base_id':str(base.id),'board_id':str(base.board_id),'process_id':str(base.process_id),
            'client_request_id':'bulk-undo','expected_board_revision':imported['board_revision']}
    return base_id,human,operations,request,{'Authorization':'Bearer '+create_access_token(human)},f'/api/v1/projects/{project["id"]}/bpmn/definitions/{definition_id}/drafts'


@pytest.mark.parametrize('validated_deletion',[False,True])
async def test_one_group_is_durable_replayable_and_materializes_exact_nodes_flows_and_labels(client,auth,validated_deletion):
    base_id,human,operations,request,headers,url=await ready(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=await load_draft_projection(session,base)
        original_labels=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        deletion=await save(session,base,human,request['expected_board_revision'],[remove()])
    if validated_deletion:
        result=await client.post(url+'/validate',headers=headers,json={k:v for k,v in {**request,'expected_board_revision':deletion['board_revision']}.items() if k!='client_request_id'})
        assert result.status_code==200,result.text
        assert result.json()['validated'];request.update(base_id=result.json()['base_id']);base_id=UUID(request['base_id']);revision=result.json()['board_revision']
    else:revision=deletion['board_revision']
    request.update(expected_board_revision=revision,operations=[bundle(operations).model_dump(mode='json')])
    first=await client.post(url+'/operations',headers=headers,json=request);assert first.status_code==200,first.text
    receipt=first.json();assert receipt['requires_validation']
    assert len(receipt['changed_nodes'])==6 and len(receipt['changed_edges'])==3
    assert (await client.post(url+'/operations',headers=headers,json=request)).json()==receipt
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        edit=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.base_id==base_id,BpmnDraftEdit.client_request_id=='bulk-undo'))
        assert edit.operations==request['operations']
        current=await load_draft_projection(session,base)
        assert {k:n.id for k,n in old.nodes_by_key.items()}=={k:n.id for k,n in current.nodes_by_key.items()}
        assert {k:e.id for k,e in old.edges_by_key.items()}=={k:e.id for k,e in current.edges_by_key.items()}
    validated=await client.post(url+'/validate',headers=headers,json={k:v for k,v in {**request,'expected_board_revision':receipt['board_revision']}.items() if k not in {'operations','client_request_id'}})
    assert validated.status_code==200,validated.text
    assert validated.json()['validated']
    # Exact reply recovery still works after the canonical baseline changes.
    assert (await client.post(url+'/operations',headers=headers,json=request)).json()==receipt
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,UUID(validated.json()['base_id']))
        assert labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)==original_labels


@pytest.mark.parametrize('failure',['unsigned-flow','changed-tombstone','revoked-access','unsigned-sibling','mixed-bundle'])
async def test_invalid_or_unauthorized_group_does_not_partially_restore_any_node(client,auth,failure):
    base_id,human,operations,request,headers,url=await ready(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=await load_draft_projection(session,base)
        deletion=await save(session,base,human,request['expected_board_revision'],[remove()])
        count=await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.board_id==base.board_id))
        if failure=='changed-tombstone':
            target=await session.get(CanvasNode,original.nodes_by_key['A'].id);target.label={**target.label,'text':'Unsigned change'}
        if failure=='revoked-access':
            member=await session.scalar(select(ProjectMembership).where(ProjectMembership.project_id==base.project_id,ProjectMembership.user_id==human));member.role='viewer'
        if failure=='unsigned-sibling':
            edit=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.board_id==base.board_id,BpmnDraftEdit.board_revision==deletion['board_revision']))
            rows=deepcopy(edit.before_rows);rows['nodes'][str(original.nodes_by_key['A'].id)]['label']['text']='Tampered sibling';edit.before_rows=rows
        await session.commit()
    grouped=bundle(operations)
    if failure=='unsigned-flow':grouped.flows[0]=grouped.flows[0].model_copy(update={'client_edge_id':uuid4()})
    if failure=='unsigned-sibling':grouped=BpmnDraftRestoreElementsV1(node_ids=[original.nodes_by_key['Sub'].id])
    request.update(expected_board_revision=deletion['board_revision'],operations=[grouped.model_dump(mode='json')])
    if failure=='mixed-bundle':request['operations'].append(operations[0].model_dump(mode='json'))
    response=await client.post(url+'/operations',headers=headers,json=request)
    assert response.status_code==(403 if failure=='revoked-access' else 422 if failure=='mixed-bundle' else 409),response.text
    async with SessionLocal() as session:
        assert (await session.get(Board,UUID(request['board_id']))).revision==deletion['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.board_id==UUID(request['board_id'])))==count
        assert all([(await session.get(CanvasNode,op.client_node_id)).deleted_at is not None for op in operations if op.kind=='restore_node'])


async def test_grouped_restore_does_not_force_an_unrelated_unfinished_title_to_be_valid(client,auth):
    base_id,human,operations,request,headers,url=await ready(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        blank=await save(session,base,human,request['expected_board_revision'],[rename('Outside','')])
        deletion=await save(session,base,human,blank['board_revision'],[remove()])
    request.update(expected_board_revision=deletion['board_revision'],operations=[bundle(operations).model_dump(mode='json')])
    restored=await client.post(url+'/operations',headers=headers,json=request);assert restored.status_code==200,restored.text
    assessment=await client.post(url+'/validate',headers=headers,json={k:v for k,v in {**request,'expected_board_revision':restored.json()['board_revision']}.items() if k not in {'operations','client_request_id'}})
    assert assessment.status_code==200,assessment.text
    assert not assessment.json()['validated']
    async with SessionLocal() as session:
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,base_id))
        assert state.nodes_by_key['Outside'].label['text']=='' and 'Sub' in state.nodes_by_key and len(state.edges_by_key)==3


@pytest.mark.parametrize('body',[{}, {'node_ids':[str(UUID(int=1))]*2}, {'node_ids':[str(UUID(int=i+1)) for i in range(1025)]}])
def test_empty_duplicate_and_oversized_restoration_envelopes_are_rejected(body):
    with pytest.raises(ValidationError):BpmnDraftRestoreElementsV1.model_validate({'kind':'restore_elements',**body})


def large_xml(count=260):
    root=etree.Element(f'{{{MODEL}}}definitions',nsmap={'b':MODEL,'bd':BPMNDI,'di':DI,'dc':DC},id='Defs',targetNamespace='urn:large-recovery')
    process=etree.SubElement(root,f'{{{MODEL}}}process',id='Process',name='Large recovery',isExecutable='false')
    sub=etree.SubElement(process,f'{{{MODEL}}}subProcess',id='Sub',name='Review group')
    diagram=etree.SubElement(root,f'{{{BPMNDI}}}BPMNDiagram',id='Diagram');plane=etree.SubElement(diagram,f'{{{BPMNDI}}}BPMNPlane',id='Plane',bpmnElement='Process')
    def shape(key,x,y,width,height):
        row=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',id=key+'Shape',bpmnElement=key)
        etree.SubElement(row,f'{{{DC}}}Bounds',x=str(x),y=str(y),width=str(width),height=str(height))
        return row
    shape('Sub',0,0,180*count+100,220).set('isExpanded','true')
    etree.SubElement(process,f'{{{MODEL}}}task',id='Outside',name='Outside task');shape('Outside',180*count+250,80,100,60)
    for index in range(count):
        key=f'Task_{index}';etree.SubElement(sub,f'{{{MODEL}}}task',id=key,name=key);shape(key,100+180*index,80,100,60)
    for index in range(count-1):
        key=f'Flow_{index}';etree.SubElement(sub,f'{{{MODEL}}}sequenceFlow',id=key,sourceRef=f'Task_{index}',targetRef=f'Task_{index+1}')
        edge=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNEdge',id=key+'Shape',bpmnElement=key)
        for x in (200+180*index,280+180*index):etree.SubElement(edge,f'{{{DI}}}waypoint',x=str(x),y='110')
    return etree.tostring(root).decode()


async def test_more_than_500_older_targets_use_bounded_sql_and_one_complete_restore(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1,BpmnPublicCreateFlowV1
    from app.bpmn.draft_service import save_draft_operations
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=large_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);by_id={n.id:key for key,n in state.nodes_by_key.items()}
        nodes=[state.nodes_by_key['Sub'],*[state.nodes_by_key[f'Task_{i}'] for i in range(260)]]
        flows=[BpmnPublicCreateFlowV1(client_edge_id=e.id,flow_kind=e.style['bpmnFlowKind'],source_node_key=by_id[e.source_node_id],target_node_key=by_id[e.target_node_id],source_side=e.source['port'],target_side=e.target['port'],source_offset=e.source.get('offset',.5),target_offset=e.target.get('offset',.5),label=e.label) for e in state.edges_by_key.values()]
        grouped=BpmnDraftRestoreElementsV1(node_ids=[n.id for n in nodes],flows=flows)
        latest=await save(session,base,human,imported['board_revision'],[remove()])
        for index in range(20):latest=await save(session,base,human,latest['board_revision'],[rename('Outside','Later title '+str(index))])
        request=dict(base=base,user_id=human,client_request_id='large-one-undo',expected_board_revision=latest['board_revision'],operations=[grouped])
        receipt=await save_draft_operations(session,**request);await session.commit()
        assert len(receipt['changed_nodes'])==261 and len(receipt['changed_edges'])==259
        assert await save_draft_operations(session,**request)==receipt
        current=await load_draft_projection(session,base)
        assert current.nodes_by_key['Outside'].label['text']=='Later title 19'
        assert {key:n.id for key,n in state.nodes_by_key.items()}=={key:n.id for key,n in current.nodes_by_key.items()}
        assert {key:e.id for key,e in state.edges_by_key.items()}=={key:e.id for key,e in current.edges_by_key.items()}
