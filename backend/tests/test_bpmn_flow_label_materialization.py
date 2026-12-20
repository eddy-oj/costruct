"""Validate must visit the edit stream a bounded number of times."""
from uuid import UUID
from lxml import etree
from app.database import SessionLocal
from app.models import BpmnDraftBase
from app.bpmn.draft_journal import native_snapshot,canonical_draft_json
from app.bpmn.draft_materialization import DraftMaterialization
from app.bpmn.normative_authoring_contract import BpmnPublicCreateFlowV1
from app.bpmn.normative_authoring_service import _load_authority_state
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import XML,MODEL,BPMNDI,DI
import json


async def test_many_connector_labels_do_not_rescan_every_operation_for_each_connector(client,auth):
    from test_bpmn_partial_geometry_drafts import DC
    root=etree.Element(f'{{{MODEL}}}definitions',nsmap={'b':MODEL,'bd':BPMNDI,'di':DI,'dc':DC},id='Defs',targetNamespace='urn:linear-validation')
    process=etree.SubElement(root,f'{{{MODEL}}}process',id='Process',name='Validation chain',isExecutable='false')
    diagram=etree.SubElement(root,f'{{{BPMNDI}}}BPMNDiagram',id='Diagram')
    plane=etree.SubElement(diagram,f'{{{BPMNDI}}}BPMNPlane',id='Plane',bpmnElement='Process')
    for index in range(70):
        key=f'Task_{index}';etree.SubElement(process,f'{{{MODEL}}}task',id=key,name=key)
        shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',id=key+'Shape',bpmnElement=key)
        etree.SubElement(shape,f'{{{DC}}}Bounds',x=str(100+index*180),y='100',width='120',height='80')
    for index in range(69):
        key=f'Flow_{index}';etree.SubElement(process,f'{{{MODEL}}}sequenceFlow',id=key,sourceRef=f'Task_{index}',targetRef=f'Task_{index+1}')
        edge=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNEdge',id=key+'Shape',bpmnElement=key)
        for x in (220+index*180,280+index*180):etree.SubElement(edge,f'{{{DI}}}waypoint',x=str(x),y='140')
    _p,_b,_imported,base_id,_human=await prepared(client,auth,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        state=await _load_authority_state(session,project_id=base.project_id,definition_id=base.definition_id,board_id=base.board_id,process_id=base.process_id,lock=False)
        rows=json.loads(canonical_draft_json(native_snapshot(state)));by_id={node.id:key for key,node in state.nodes_by_key.items()}
        operations=[]
        for key,edge in state.edges_by_key.items():
            rows['edges'][str(edge.id)]['label']='Restored '+key
            operations.append(BpmnPublicCreateFlowV1(client_edge_id=edge.id,flow_kind=edge.style['bpmnFlowKind'],source_node_key=by_id[edge.source_node_id],target_node_key=by_id[edge.target_node_id],source_side=edge.source['port'],target_side=edge.target['port']))
        iterations=[]
        class CountedOperations(tuple):
            def __iter__(self):iterations.append(1);return super().__iter__()
        draft=DraftMaterialization(CountedOperations(operations),rows,{'nodes':set(),'edges':set(rows['edges']),'model_objects':set()})
        _candidate,xml,_proof=draft.build(state)
        assert len(iterations)<=5
        result=etree.fromstring(xml.encode())
        assert {edge.get('id'):edge.get('name') for edge in result.iter(f'{{{MODEL}}}sequenceFlow')}=={key:'Restored '+key for key in state.edges_by_key}
