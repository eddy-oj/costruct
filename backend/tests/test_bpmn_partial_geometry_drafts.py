"""Container drafts preserve scoped geometry and optional DI identities."""
from copy import deepcopy
from uuid import UUID
from lxml import etree
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDefinition,CanvasNode,CanvasEdge,Board
from app.bpmn.draft_journal import load_draft_projection,read_draft_chain
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicTranslateDiAggregateV1,BpmnPublicMoveDiShapeV1,BpmnPublicEditElementV1,BpmnPublicSetDiEdgeRouteV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_normative_authoring_api import BOUNDARY_LANE_XML

MODEL='http://www.omg.org/spec/BPMN/20100524/MODEL';BPMNDI='http://www.omg.org/spec/BPMN/20100524/DI';DC='http://www.omg.org/spec/DD/20100524/DC';DI='http://www.omg.org/spec/DD/20100524/DI'
XML=f"""<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}" xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions" targetNamespace="urn:partial-group">
<bpmn:process id="Process" name="Partial group" isExecutable="false"><bpmn:laneSet id="Lanes">
<bpmn:lane id="LaneA" name="First lane"><bpmn:flowNodeRef>A</bpmn:flowNodeRef><bpmn:flowNodeRef>B</bpmn:flowNodeRef></bpmn:lane>
<bpmn:lane id="LaneB" name="Second lane"><bpmn:flowNodeRef>C</bpmn:flowNodeRef></bpmn:lane></bpmn:laneSet>
<bpmn:task id="A" name="First task"/><bpmn:task id="B" name="Second task"/><bpmn:task id="C" name="Other task"/>
<bpmn:sequenceFlow id="AB" name="Internal" sourceRef="A" targetRef="B"/><bpmn:sequenceFlow id="BC" name="Boundary" sourceRef="B" targetRef="C"/>
</bpmn:process><bpmn:collaboration id="Collaboration"><bpmn:participant id="Participant" name="Primary pool" processRef="Process"/></bpmn:collaboration>
<bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="Collaboration">
<bpmndi:BPMNShape id="PoolShape" bpmnElement="Participant" isHorizontal="true"><dc:Bounds x="0" y="0" width="900" height="400"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="LaneAShape" bpmnElement="LaneA"><dc:Bounds x="0" y="50" width="900" height="175"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="LaneBShape" bpmnElement="LaneB"><dc:Bounds x="0" y="225" width="900" height="175"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="AShape" bpmnElement="A"><dc:Bounds x="180" y="95" width="120" height="80"/><bpmndi:BPMNLabel><dc:Bounds x="190" y="180" width="100" height="20"/></bpmndi:BPMNLabel></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="BShape" bpmnElement="B"><dc:Bounds x="380" y="95" width="120" height="80"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="CShape" bpmnElement="C"><dc:Bounds x="600" y="275" width="120" height="80"/></bpmndi:BPMNShape>
<bpmndi:BPMNEdge id="ABEdge" bpmnElement="AB"><di:waypoint x="300" y="135"/><di:waypoint x="380" y="135"/><bpmndi:BPMNLabel><dc:Bounds x="310" y="110" width="60" height="20"/></bpmndi:BPMNLabel></bpmndi:BPMNEdge>
<bpmndi:BPMNEdge id="BCEdge" bpmnElement="BC"><di:waypoint x="500" y="135"/><di:waypoint x="550" y="135"/><di:waypoint x="550" y="315"/><di:waypoint x="600" y="315"/><bpmndi:BPMNLabel><dc:Bounds x="560" y="220" width="60" height="20"/></bpmndi:BPMNLabel></bpmndi:BPMNEdge>
</bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>"""

def title(name,**kwargs):return BpmnPublicEditElementV1(semantic_node_key='A',node_type='bpmnTask',subtype='task',name=name,**kwargs)
async def save(session,base,actor,revision,operations):
    from uuid import uuid4
    receipt=await save_draft_operations(session,base=base,user_id=actor,client_request_id=uuid4().hex,expected_board_revision=revision,operations=operations);await session.commit();return receipt

def labels(xml):
    root=etree.fromstring(xml.encode());return {shape.get('bpmnElement'):[tuple(float(b.get(f)) for f in ('x','y','width','height')) for b in shape.findall(f'{{{BPMNDI}}}BPMNLabel/{{{DC}}}Bounds')] for shape in root.iter() if shape.tag in {f'{{{BPMNDI}}}BPMNShape',f'{{{BPMNDI}}}BPMNEdge'}}

@pytest.mark.parametrize('anonymous',[False,True])
async def test_lane_group_beside_unfinished_title_moves_only_descendants_and_preserves_internal_boundary_routes_labels_and_anonymous_di(client,auth,anonymous):
    xml=XML
    if anonymous:
        root=etree.fromstring(xml.encode())
        for e in root.iter():
            if etree.QName(e).namespace in {BPMNDI,DC,DI}:e.attrib.pop('id',None)
        xml=etree.tostring(root).decode()
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=xml)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        before={k:(n.x,n.y,n.width,n.height,n.parent_node_id) for k,n in state.nodes_by_key.items()};before_labels=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        edge=state.edges_by_key['BC'];route=BpmnPublicSetDiEdgeRouteV1(semantic_edge_key='BC',source_side=edge.source['port'],target_side=edge.target['port'],source_offset=edge.source['offset'],target_offset=edge.target['offset'],waypoints=[{'x':550,'y':135},{'x':550,'y':315}])
        first=await save(session,base,human,imported['board_revision'],[route,title('')])
        # An unrelated locked node must not block this lane's edit.
        other=await session.get(CanvasNode,state.nodes_by_key['C'].id);other.locked=True;await session.commit()
        moved=await save(session,base,human,first['board_revision'],[BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=0,dy=10)])
        assert len(moved['changed_nodes'])==3 and len(moved['changed_edges'])==2
        state=await load_draft_projection(session,base)
        for k,n in state.nodes_by_key.items():assert (n.x,n.y,n.width,n.height,n.parent_node_id)==(before[k][0],before[k][1]+(10 if k in {'LaneA','A','B'} else 0),*before[k][2:])
        assert state.edges_by_key['BC'].style['manualRoute'];wanted_routes={k:deepcopy(e.waypoints) for k,e in state.edges_by_key.items()}
        corrected=await save(session,base,human,moved['board_revision'],[title('Finished task',agent_binding={'schema_version':3,'agent_classification':'non-deterministic'})])
        from app.security import create_access_token
        scope={'board_id':str(base.board_id),'process_id':str(base.process_id),'base_id':str(base.id),'expected_board_revision':corrected['board_revision']}
        assessment=await client.post(f'/api/v1/projects/{base.project_id}/bpmn/definitions/{base.definition_id}/drafts/validate',headers={'Authorization':'Bearer '+create_access_token(human)},json=scope)
        assert assessment.status_code==200,assessment.text
        assert not assessment.json()['validated'] and 'LaneA' in __import__('json').dumps(assessment.json()['validation'])
        targets={value for finding in assessment.json()['validation']['findings'] for value in finding.get('data',{}).get('node_ids',[])}
        assert targets=={str(state.nodes_by_key['LaneA'].id),str(state.nodes_by_key['LaneB'].id)}
        state=await load_draft_projection(session,base)
        assert state.nodes_by_key['A'].y==before['A'][1]+10
        # Align the other lane and outer pool after exploring the invalid layout.
        other_lane=state.nodes_by_key['LaneB'];pool=state.process
        fixed=await save(session,base,human,corrected['board_revision'],[
            BpmnPublicMoveDiShapeV1(semantic_node_key='LaneB',x=other_lane.x,y=other_lane.y+10,width=other_lane.width,height=other_lane.height),
            BpmnPublicMoveDiShapeV1(semantic_node_key=pool.payload['bpmn_semantic_key'],x=pool.x,y=pool.y+10,width=pool.width,height=pool.height),
        ])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fixed['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        for k in ('LaneA','A','B','LaneB','C'):
            n=state.nodes_by_key[k];assert (n.x,n.y,n.width,n.height)==(before[k][0],before[k][1]+(10 if k in {'LaneA','A','B','LaneB'} else 0),*before[k][2:4])
        assert {k:e.waypoints for k,e in state.edges_by_key.items()}==wanted_routes
        after_labels=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        for k in ('A','AB'):assert after_labels[k]==[(x,y+10,w,h) for x,y,w,h in before_labels[k]]
        assert after_labels['BC']==before_labels['BC']
        assert all(not edit.pending for edit in await read_draft_chain(session,base=base))

@pytest.mark.parametrize('target',['Operations','ReceiptError','BoundaryProcess'])
async def test_lane_boundary_and_primary_pool_bounds_save_without_changing_membership(client,auth,target):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        key=state.process.payload['bpmn_semantic_key'] if target=='BoundaryProcess' else target;node=state.nodes_by_key[key]
        operation=BpmnPublicMoveDiShapeV1(semantic_node_key=key,x=node.x,y=node.y+(5 if target=='ReceiptError' else 0),width=node.width,height=node.height+(10 if target!='ReceiptError' else 0),target_lane_key=('Operations' if target in {'Operations','ReceiptError'} else None))
        saved=await save(session,base,human,imported['board_revision'],[operation]);assert saved['requires_validation']
        state=await load_draft_projection(session,base);after=state.nodes_by_key[key]
        assert (after.x,after.y,after.width,after.height)==(operation.x,operation.y,operation.width,operation.height)
        assert after.parent_node_id==node.parent_node_id
        # Return an exploratory resize to a valid partition before final Validate.
        if target!='ReceiptError':saved=await save(session,base,human,saved['board_revision'],[operation.model_copy(update={'height':node.height})])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
        if target=='ReceiptError':assert 'attachedToRef="Verify"' in (await session.get(BpmnDefinition,base.definition_id)).canonical_xml

async def test_locked_affected_connector_prevents_lane_translation_atomically(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);edge=await session.get(CanvasEdge,state.edges_by_key['BC'].id);edge.style={**edge.style,'locked':True};await session.commit()
        before={k:(n.x,n.y) for k,n in state.nodes_by_key.items()}
        with pytest.raises(BpmnDomainError):await save_draft_operations(session,base=base,user_id=human,client_request_id='locked-partial',expected_board_revision=imported['board_revision'],operations=[BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=0,dy=10)])
        await session.rollback()
        base=await session.get(BpmnDraftBase,base_id)
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']
        assert {k:(n.x,n.y) for k,n in (await load_draft_projection(session,base)).nodes_by_key.items()}==before
        assert not await read_draft_chain(session,base=base)


async def test_primary_pool_and_lane_resize_keep_the_final_new_sizes(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);lane=state.nodes_by_key['Operations'];pool=state.process
        saved=await save(session,base,human,imported['board_revision'],[
            BpmnPublicMoveDiShapeV1(semantic_node_key='Operations',x=lane.x,y=lane.y,width=lane.width,height=lane.height+20),
            BpmnPublicMoveDiShapeV1(semantic_node_key=pool.payload['bpmn_semantic_key'],x=pool.x,y=pool.y,width=pool.width,height=pool.height+20),
        ])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
        final=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert final.nodes_by_key['Operations'].height==lane.height+20
        assert final.process.height==pool.height+20


async def test_secondary_pool_moves_as_one_draft_and_receipt_includes_derived_frame_changes(client,auth):
    root=etree.fromstring(XML.encode());collaboration=root.find(f'{{{MODEL}}}collaboration')
    etree.SubElement(collaboration,f'{{{MODEL}}}participant',id='OtherPool',name='External participant')
    plane=root.find(f'{{{BPMNDI}}}BPMNDiagram/{{{BPMNDI}}}BPMNPlane');shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',id='OtherShape',bpmnElement='OtherPool')
    etree.SubElement(shape,f'{{{DC}}}Bounds',x='1000',y='0',width='350',height='400')
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);pool=state.nodes_by_key['OtherPool'];before={k:(n.x,n.y,n.width,n.height) for k,n in state.nodes_by_key.items()}
        saved=await save(session,base,human,imported['board_revision'],[BpmnPublicTranslateDiAggregateV1(semantic_root_key='OtherPool',dx=80,dy=0)])
        assert len(saved['changed_nodes'])==1
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
        final=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert (final.nodes_by_key['OtherPool'].x,final.nodes_by_key['OtherPool'].y)==(pool.x+80,pool.y)
        assert all((final.nodes_by_key[k].x,final.nodes_by_key[k].y)==before[k][:2] for k in ('A','B','C','LaneA','LaneB'))
        if (final.process.x,final.process.y,final.process.width,final.process.height)!=before[state.process.payload['bpmn_semantic_key']]:
            assert any(row['id']==str(final.process.id) for row in result['changed_nodes'])


async def test_nested_task_move_keeps_existing_outer_lane_and_subprocess_membership(client,auth):
    root=etree.fromstring(BOUNDARY_LANE_XML.encode());process=root.find(f'{{{MODEL}}}process');lane=process.find(f'{{{MODEL}}}laneSet/{{{MODEL}}}lane')
    for ref in list(lane):lane.remove(ref)
    etree.SubElement(lane,f'{{{MODEL}}}flowNodeRef').text='Sub'
    for node in list(process):
        if node.tag in {f'{{{MODEL}}}task',f'{{{MODEL}}}boundaryEvent'}:process.remove(node)
    sub=etree.SubElement(process,f'{{{MODEL}}}subProcess',id='Sub',name='Nested process');etree.SubElement(sub,f'{{{MODEL}}}task',id='Inner',name='Nested task')
    plane=root.find(f'{{{BPMNDI}}}BPMNDiagram/{{{BPMNDI}}}BPMNPlane')
    for shape in list(plane):
        if shape.get('bpmnElement') in {'Verify','ReceiptError'}:plane.remove(shape)
    shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',id='SubShape',bpmnElement='Sub',isExpanded='true');etree.SubElement(shape,f'{{{DC}}}Bounds',x='100',y='90',width='450',height='200')
    shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',id='InnerShape',bpmnElement='Inner');etree.SubElement(shape,f'{{{DC}}}Bounds',x='180',y='140',width='120',height='80')
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);inner=state.nodes_by_key['Inner']
        assert inner.parent_node_id==state.nodes_by_key['Sub'].id
        saved=await save(session,base,human,imported['board_revision'],[BpmnPublicMoveDiShapeV1(semantic_node_key='Inner',x=inner.x+10,y=inner.y+5,width=inner.width,height=inner.height,target_lane_key='Operations')])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
        final=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert final.nodes_by_key['Inner'].parent_node_id==final.nodes_by_key['Sub'].id
        xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        root=etree.fromstring(xml.encode());refs=root.find(f'{{{MODEL}}}process/{{{MODEL}}}laneSet/{{{MODEL}}}lane').findall(f'{{{MODEL}}}flowNodeRef')
        assert [ref.text for ref in refs]==['Sub']


@pytest.mark.parametrize('code,with_report,status',[('bpmn_draft_authority_drift',True,409),('bpmn_normative_validation_failed',False,422)])
async def test_integrity_and_unreported_validation_failures_are_not_relabelled_as_model_warnings(client,auth,monkeypatch,code,with_report,status):
    from app.routers import bpmn_drafts
    from app.bpmn.schemas import BpmnValidationFinding,BpmnValidationReport
    from app.security import create_access_token
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        saved=await save(session,base,human,imported['board_revision'],[title('Pending title')])
        scope={'board_id':str(base.board_id),'process_id':str(base.process_id),'base_id':str(base.id),'expected_board_revision':saved['board_revision']}
        url=f'/api/v1/projects/{base.project_id}/bpmn/definitions/{base.definition_id}/drafts/validate'
    report=BpmnValidationReport(phase='xml_di',valid=False,error_count=1,warning_count=0,findings=[BpmnValidationFinding(code='test_integrity_finding',severity='error',message='A check failed',element_refs=['xml:A'])]) if with_report else None
    async def fail(*args,**kwargs):raise BpmnDomainError(code,'A required integrity check failed',report=report)
    monkeypatch.setattr(bpmn_drafts,'materialize_draft_base',fail)
    response=await client.post(url,headers={'Authorization':'Bearer '+create_access_token(human)},json=scope)
    assert response.status_code==status,response.text
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        assert (await load_draft_projection(session,base)).nodes_by_key['A'].label['text']=='Pending title'
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))


async def test_warning_targets_stay_inside_the_owning_process_when_other_nodes_reuse_xml_ids(client,auth):
    from uuid import uuid4
    from app.models import ModelObject
    from app.security import create_access_token
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        objects=[ModelObject(id=uuid4(),project_id=base.project_id,object_type=kind,name=name,metadata_values={}) for kind,name in [('bpmnContainer','Other process'),('bpmnLane','Unrelated lane')]]
        session.add_all(objects);await session.flush()
        other_root=CanvasNode(id=uuid4(),board_id=base.board_id,model_object_id=objects[0].id,node_type='bpmnContainer',x=1200,y=0,width=800,height=400,payload={'bpmn_semantic_key':'OtherProcess'},label={'text':'Other process'})
        other_lane=CanvasNode(id=uuid4(),board_id=base.board_id,model_object_id=objects[1].id,node_type='bpmnLane',parent_node_id=other_root.id,x=1200,y=50,width=800,height=350,payload={'bpmn_semantic_key':'LaneB','bpmn_process_container_id':str(other_root.id)},label={'text':'Unrelated lane'})
        session.add_all([other_root,other_lane]);await session.commit()
        saved=await save(session,base,human,imported['board_revision'],[BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=0,dy=10)])
        response=await client.post(f'/api/v1/projects/{base.project_id}/bpmn/definitions/{base.definition_id}/drafts/validate',headers={'Authorization':'Bearer '+create_access_token(human)},json={'board_id':str(base.board_id),'process_id':str(base.process_id),'base_id':str(base.id),'expected_board_revision':saved['board_revision']})
        assert response.status_code==200,response.text
        targets={value for finding in response.json()['validation']['findings'] for value in finding.get('data',{}).get('node_ids',[])}
        assert targets=={str(state.nodes_by_key['LaneA'].id),str(state.nodes_by_key['LaneB'].id)}
        assert str(other_lane.id) not in targets


async def test_blank_title_warning_targets_only_the_unnamed_task_after_a_group_move(client,auth):
    from app.security import create_access_token
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        saved=await save(session,base,human,imported['board_revision'],[BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=0,dy=10),title('')])
        response=await client.post(f'/api/v1/projects/{base.project_id}/bpmn/definitions/{base.definition_id}/drafts/validate',headers={'Authorization':'Bearer '+create_access_token(human)},json={'board_id':str(base.board_id),'process_id':str(base.process_id),'base_id':str(base.id),'expected_board_revision':saved['board_revision']})
        assert response.status_code==200 and not response.json()['validated']
        finding=next(f for f in response.json()['validation']['findings'] if f['code']=='bpmn_element_name_required')
        assert finding['data']['node_ids']==[str(state.nodes_by_key['A'].id)]
        assert (await load_draft_projection(session,base)).nodes_by_key['A'].label['text']==''
