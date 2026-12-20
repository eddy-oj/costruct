from app.bpmn.standard_import import parse_standard_bpmn_document, project_bpmn_normative_document
from app.bpmn.normative_authoring_contract import BpmnPublicCreatePoolFromLanesV1
from app.bpmn.pool_from_lanes import create_pool_from_lanes
from app.bpmn.normative_codec import serialize_bpmn_normative_document
from app.bpmn.xml_validation import validate_bpmn_xml
from app.bpmn.schemas import BpmnDomainError
import pytest

XML='''<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Defs" targetNamespace="urn:test">
<bpmn:process id="Process" name="Work" isExecutable="false"><bpmn:laneSet id="Lanes"><bpmn:lane id="LaneA" name="Operations"><bpmn:flowNodeRef>A</bpmn:flowNodeRef></bpmn:lane><bpmn:lane id="LaneB" name="Sales"><bpmn:flowNodeRef>B</bpmn:flowNodeRef></bpmn:lane></bpmn:laneSet><bpmn:task id="A" name="A"/><bpmn:task id="B" name="B"/><bpmn:sequenceFlow id="Flow" sourceRef="A" targetRef="B"/></bpmn:process>
<bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="Process">
<bpmndi:BPMNShape id="SA" bpmnElement="LaneA" isHorizontal="true"><dc:Bounds x="100" y="100" width="600" height="200"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="SB" bpmnElement="LaneB" isHorizontal="true"><dc:Bounds x="100" y="300" width="600" height="200"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="S1" bpmnElement="A"><dc:Bounds x="200" y="150" width="100" height="80"/></bpmndi:BPMNShape>
<bpmndi:BPMNShape id="S2" bpmnElement="B"><dc:Bounds x="200" y="350" width="100" height="80"/></bpmndi:BPMNShape>
<bpmndi:BPMNEdge id="E" bpmnElement="Flow"><di:waypoint x="250" y="230"/><di:waypoint x="250" y="350"/></bpmndi:BPMNEdge>
</bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>'''
def operation(keys=None):
 return BpmnPublicCreatePoolFromLanesV1(name='New',pool_key='NewPool',semantic_lane_keys=keys or ['LaneA'],shapes=[dict(semantic_node_key='NewPool',x=800,y=100,width=650,height=300),dict(semantic_node_key='LaneA',x=820,y=150,width=600,height=200),dict(semantic_node_key='A',x=920,y=200,width=100,height=80)])
def test_create_pool_preserves_ids_and_converts_boundary_sequence_flow():
 doc=parse_standard_bpmn_document(XML)
 candidate=create_pool_from_lanes(doc,operation())
 xml=serialize_bpmn_normative_document(candidate)
 report=validate_bpmn_xml(xml,normative_authority=True)
 assert not [f for f in report.report.findings if f.severity=='error'], report.report
 projected=project_bpmn_normative_document(candidate).document
 assert next(l for l in projected.lanes if l.key=='LaneA').pool_key=='NewPool'
 assert next(f for f in projected.flows if f.key=='Flow').flow_kind=='message'
 assert next(s for s in projected.diagram.shapes if s.key=='A').x==920
 assert 'id="A"' in xml

def test_retains_internal_sequence_flows_and_rejects_conditions():
 doc=parse_standard_bpmn_document(XML)
 candidate=create_pool_from_lanes(doc,operation(['LaneA','LaneB']))
 projected=project_bpmn_normative_document(candidate).document
 assert next(f for f in projected.flows if f.key=='Flow').flow_kind=='sequence'
 conditional=XML.replace('<bpmn:sequenceFlow id="Flow" sourceRef="A" targetRef="B"/>','<bpmn:sequenceFlow id="Flow" sourceRef="A" targetRef="B"><bpmn:conditionExpression>yes</bpmn:conditionExpression></bpmn:sequenceFlow>')
 with pytest.raises(BpmnDomainError,match='sequence-only'):
  create_pool_from_lanes(parse_standard_bpmn_document(conditional),operation())

async def test_pool_canonical_api_save_reload_and_undo(client, auth):
 from test_bpmn_normative_authoring_api import _import_definition, _authority_page, _mutation_payload, _definition_path, _persisted_document
 api_xml=XML.replace('<bpmn:process id="Process"', '<bpmn:collaboration id="Collaboration"><bpmn:participant id="Original" name="Original" processRef="Process"/></bpmn:collaboration><bpmn:process id="Process"').replace('<bpmndi:BPMNPlane id="Plane" bpmnElement="Process">','<bpmndi:BPMNPlane id="Plane" bpmnElement="Collaboration"><bpmndi:BPMNShape id="OriginalShape" bpmnElement="Original" isHorizontal="true"><dc:Bounds x="76" y="40" width="648" height="480"/></bpmndi:BPMNShape>')
 project, board, imported=await _import_definition(client,auth,xml=api_xml)
 _,authority=await _authority_page(client,auth,project,board,imported)
 from app.database import SessionLocal
 from app.models import BpmnDefinition
 from uuid import UUID
 async with SessionLocal() as session:
  definition=await session.get(BpmnDefinition,UUID(imported['definition_id']))
  original_version=str(definition.validated_version_id)
 path=f'{_definition_path(project,imported)}/normative/operations'
 response=await client.post(path,headers=auth,json=_mutation_payload(board=board,imported=imported,authority=authority,operations=[operation().model_dump(mode='json')]))
 assert response.status_code==200,response.text
 _,document=await _persisted_document(imported['definition_id'])
 assert next(l for l in document.lanes if l.key=='LaneA').pool_key=='NewPool'
 _,authority=await _authority_page(client,auth,project,board,imported)
 moved=await client.post(path,headers=auth,json=_mutation_payload(board=board,imported=imported,authority=authority,operations=[dict(kind='move_di_shape',semantic_node_key=document.process.key,x=50,y=0,width=1600,height=800),dict(kind='move_di_shape',semantic_node_key='A',x=950,y=200,width=100,height=80,target_lane_key='LaneA')]))
 assert moved.status_code==200,moved.text
 _,authority=await _authority_page(client,auth,project,board,imported)
 response=await client.post(path,headers=auth,json=_mutation_payload(board=board,imported=imported,authority=authority,operations=[{'kind':'restore_definition_version','version_id':original_version}]))
 assert response.status_code==200,response.text
 _,document=await _persisted_document(imported['definition_id'])
 assert next(l for l in document.lanes if l.key=='LaneA').pool_key is None

def test_adopting_all_lanes_retains_empty_source_and_can_create_empty_pool():
 doc=parse_standard_bpmn_document(XML)
 candidate=create_pool_from_lanes(doc,operation(['LaneA','LaneB']))
 old_process=next(o for o in candidate.occurrences if o.xml_id=='Process')
 projected=project_bpmn_normative_document(candidate,selected_process_occurrence_key=old_process.key).document
 assert len(projected.pools)==2
 empty=BpmnPublicCreatePoolFromLanesV1(name='Empty',pool_key='EmptyPool',semantic_lane_keys=[],shapes=[dict(semantic_node_key='EmptyPool',x=1600,y=100,width=500,height=200)])
 candidate=create_pool_from_lanes(projected,empty)
 projected=project_bpmn_normative_document(candidate).document
 assert len(projected.pools)==3
 assert any(pool.key=='NewPool' for pool in projected.pools)
 assert any(pool.key=='EmptyPool' for pool in projected.pools)

async def test_space_shape_batch_preserves_lanes_and_exported_geometry(client,auth):
 from test_bpmn_normative_authoring_api import _import_definition, _authority_page, _mutation_payload, _definition_path, _persisted_document
 api_xml=XML.replace('<bpmn:process id="Process"','<bpmn:collaboration id="Collaboration"><bpmn:participant id="Original" name="Original" processRef="Process"/></bpmn:collaboration><bpmn:process id="Process"').replace('<bpmndi:BPMNPlane id="Plane" bpmnElement="Process">','<bpmndi:BPMNPlane id="Plane" bpmnElement="Collaboration"><bpmndi:BPMNShape id="OriginalShape" bpmnElement="Original" isHorizontal="true"><dc:Bounds x="76" y="40" width="648" height="480"/></bpmndi:BPMNShape>')
 project,board,imported=await _import_definition(client,auth,xml=api_xml)
 _,authority=await _authority_page(client,auth,project,board,imported)
 operations=[dict(kind='move_di_shape',semantic_node_key=key,x=x,y=y,width=w,height=h,target_lane_key=lane) for key,x,y,w,h,lane in [('Original',76,40,748,480,None),('LaneA',100,100,700,200,None),('LaneB',100,300,700,200,None),('A',300,150,100,80,'LaneA')]]
 operations[0]['edge_routes']=[dict(kind='set_di_edge_route',semantic_edge_key='Flow',source_side='bottom',source_offset=.5,target_side='top',target_offset=.5,waypoints=[dict(x=350,y=260),dict(x=250,y=260)])]
 response=await client.post(f'{_definition_path(project,imported)}/normative/operations',headers=auth,json=_mutation_payload(board=board,imported=imported,authority=authority,operations=operations))
 assert response.status_code==200,response.text
 _,doc=await _persisted_document(imported['definition_id'])
 assert next(s for s in doc.diagram.shapes if s.key=='A').x==300
 assert next(s for s in doc.diagram.shapes if s.key=='LaneA').width==700
 assert next(n for n in doc.nodes if n.key=='A').lane_key=='LaneA'
 assert [(p.x,p.y) for p in next(e for e in doc.diagram.edges if e.key=='Flow').waypoints]==[(350,260),(250,260)]
 export=await client.get(f'{_definition_path(project,imported)}/export',headers=auth)
 assert export.status_code==200,export.text
 assert 'width="700' in export.text

def test_pool_retains_nested_lane_identity_and_imported_extensions():
 xml=XML.replace('id="Defs"','xmlns:vendor="urn:vendor" id="Defs"').replace('<bpmn:task id="A" name="A"/>','<bpmn:task id="A" name="A"><bpmn:extensionElements><vendor:flag value="keep"/></bpmn:extensionElements></bpmn:task>')
 xml=xml.replace('<bpmn:lane id="LaneA" name="Operations"><bpmn:flowNodeRef>A</bpmn:flowNodeRef></bpmn:lane>','<bpmn:lane id="LaneA" name="Operations"><bpmn:childLaneSet id="NestedSet"><bpmn:lane id="Nested" name="Nested"><bpmn:flowNodeRef>A</bpmn:flowNodeRef></bpmn:lane></bpmn:childLaneSet></bpmn:lane>')
 xml=xml.replace('<bpmndi:BPMNShape id="S1"','<bpmndi:BPMNShape id="NestedShape" bpmnElement="Nested" isHorizontal="true"><dc:Bounds x="180" y="100" width="520" height="200"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="S1"')
 doc=parse_standard_bpmn_document(xml)
 op=BpmnPublicCreatePoolFromLanesV1(name='Nested participant',pool_key='NestedPool',semantic_lane_keys=['Nested'],shapes=[dict(semantic_node_key='NestedPool',x=800,y=100,width=650,height=300),dict(semantic_node_key='Nested',x=820,y=150,width=600,height=200),dict(semantic_node_key='A',x=940,y=200,width=100,height=80)])
 candidate=create_pool_from_lanes(doc,op)
 result=project_bpmn_normative_document(candidate).document
 assert next(l for l in result.lanes if l.key=='Nested').pool_key=='NestedPool'
 assert next(l for l in result.lanes if l.key=='LaneA').key=='LaneA'
 assert 'value="keep"' in serialize_bpmn_normative_document(candidate)
