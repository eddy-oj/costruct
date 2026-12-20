"""Detachment remains a durable draft beside unfinished titles and manual routes."""
from uuid import UUID
from lxml import etree
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase, BpmnDefinition, CanvasNode, Board
from app.bpmn.draft_journal import load_draft_projection,read_draft_chain
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicDetachBoundaryEventV1,BpmnPublicEditElementV1,BpmnPublicMoveDiShapeV1,BpmnPublicSetDiEdgeRouteV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import MODEL,BPMNDI,DC,DI,save
from test_bpmn_normative_authoring_api import BOUNDARY_LANE_XML


def fixture_xml(*,other_lane=False,timer=False,anonymous=False):
    root=etree.fromstring(BOUNDARY_LANE_XML.encode());process=root.find(f'{{{MODEL}}}process');plane=root.find(f'.//{{{BPMNDI}}}BPMNPlane')
    if timer:
        definition=root.find(f'.//{{{MODEL}}}errorEventDefinition');definition.tag=f'{{{MODEL}}}timerEventDefinition'
        expression=etree.SubElement(definition,f'{{{MODEL}}}timeDuration');expression.text='PT5M'
    etree.SubElement(process,f'{{{MODEL}}}task',id='Receiver',name='Receive warning')
    lane=root.find(f'.//{{{MODEL}}}lane');etree.SubElement(lane,f'{{{MODEL}}}flowNodeRef').text='Receiver'
    etree.SubElement(process,f'{{{MODEL}}}sequenceFlow',id='EventFlow',sourceRef='ReceiptError',targetRef='Receiver')
    shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',bpmnElement='Receiver',id='ReceiverShape');etree.SubElement(shape,f'{{{DC}}}Bounds',x='450',y='110',width='100',height='80')
    edge=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNEdge',bpmnElement='EventFlow',id='EventFlowEdge')
    for x,y in [(318,155),(380,155),(380,150),(450,150)]:etree.SubElement(edge,f'{{{DI}}}waypoint',x=str(x),y=str(y))
    if other_lane:
        lane=etree.SubElement(process.find(f'{{{MODEL}}}laneSet'),f'{{{MODEL}}}lane',id='OtherLane',name='Other lane')
        shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',bpmnElement='OtherLane',id='OtherLaneShape');etree.SubElement(shape,f'{{{DC}}}Bounds',x='0',y='320',width='600',height='230')
        root.find(f'.//{{{BPMNDI}}}BPMNShape[@bpmnElement="BoundaryParticipant"]/{{{DC}}}Bounds').set('height','550')
    if anonymous:
        for element in plane.iter():
            if etree.QName(element).namespace in {BPMNDI,DC,DI}:element.attrib.pop('id',None)
    return etree.tostring(root).decode()


def edit(key,kind,name,subtype=''):
    return BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name=name,subtype=subtype)


@pytest.mark.parametrize('other_lane,timer,anonymous',[(False,False,False),(True,False,True),(False,True,True)])
async def test_detachment_reopens_preserves_definitions_routes_and_later_edits_then_validates(client,auth,other_lane,timer,anonymous):
    xml=fixture_xml(other_lane=other_lane,timer=timer,anonymous=anonymous)
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=xml)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);event=state.nodes_by_key['ReceiptError'];edge=state.edges_by_key['EventFlow']
        original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        definition=etree.fromstring(original.encode()).find(f'.//{{{MODEL}}}boundaryEvent/*');definition_bytes=etree.tostring(definition)
        first=await save(session,base,human,imported['board_revision'],[edit('Verify','bpmnTask','','task'),BpmnPublicSetDiEdgeRouteV1(semantic_edge_key='EventFlow',source_side=edge.source['port'],target_side=edge.target['port'],source_offset=edge.source['offset'],target_offset=edge.target['offset'],waypoints=[{'x':420,'y':240}])])
        target='OtherLane' if other_lane else 'Operations';y=380 if other_lane else 230
        operation=BpmnPublicDetachBoundaryEventV1(semantic_node_key='ReceiptError',target_lane_key=target,x=350,y=y,width=event.width,height=event.height)
        args=dict(base=base,user_id=human,client_request_id='detach-replay',expected_board_revision=first['board_revision'],operations=[operation])
        receipt=await save_draft_operations(session,**args);await session.commit()
        assert await save_draft_operations(session,**args)==receipt
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);event=state.nodes_by_key['ReceiptError']
        assert event.node_type=='bpmnIntermediateEvent' and event.parent_node_id==state.nodes_by_key[target].id
        assert event.payload['bpmn_kind']=='intermediateCatchEvent' and not event.payload.get('bpmn_attached_to_key')
        assert 'bpmn_cancel_activity' not in event.payload
        assert event.payload['bpmn_event_definition']==('timer' if timer else 'error')
        assert state.nodes_by_key['Verify'].label['text']==''
        assert state.edges_by_key['EventFlow'].style['manualRoute']
        assert {'x':420,'y':240} in state.edges_by_key['EventFlow'].waypoints
        fixed=await save(session,base,human,receipt['board_revision'],[edit('Verify','bpmnTask','Verify finished','task'),edit('ReceiptError','bpmnIntermediateEvent','Standalone event','timer' if timer else 'error'),BpmnPublicMoveDiShapeV1(semantic_node_key='ReceiptError',target_lane_key=target,x=370,y=y,width=event.width,height=event.height)])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fixed['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        event=state.nodes_by_key['ReceiptError'];assert event.node_type=='bpmnIntermediateEvent' and event.x==370
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode());standalone=root.find(f'.//{{{MODEL}}}intermediateCatchEvent[@id="ReceiptError"]')
        assert standalone is not None and standalone.get('name')=='Standalone event'
        assert 'attachedToRef' not in standalone.attrib and 'cancelActivity' not in standalone.attrib
        assert etree.tostring(standalone[0])==definition_bytes
        assert {'x':420,'y':240} in state.edges_by_key['EventFlow'].waypoints
        assert all(not record.pending for record in await read_draft_chain(session,base=base))


@pytest.mark.parametrize('protected',['event','host','lane'])
async def test_detachment_respects_locks_and_rolls_back_entire_request(client,auth,protected):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(other_lane=True))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        key={'event':'ReceiptError','host':'Verify','lane':'OtherLane'}[protected]
        row=await session.get(CanvasNode,state.nodes_by_key[key].id);row.locked=True;await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[edit('Receiver','bpmnTask','Changed','task'),BpmnPublicDetachBoundaryEventV1(semantic_node_key='ReceiptError',target_lane_key='OtherLane',x=350,y=380,width=36,height=36)])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.nodes_by_key['ReceiptError'].node_type=='bpmnBoundaryEvent'
        assert state.nodes_by_key['Receiver'].label['text']=='Receive warning'
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']
        assert not await read_draft_chain(session,base=base)


@pytest.mark.parametrize('subprocess_host',[False,True])
async def test_detach_and_convert_host_in_same_batch_preserve_event_semantic_owner(client,auth,subprocess_host):
    root=etree.fromstring(fixture_xml().encode())
    if subprocess_host:
        root.find(f'.//{{{MODEL}}}task[@id="Verify"]').tag=f'{{{MODEL}}}subProcess'
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        operations=[BpmnPublicDetachBoundaryEventV1(semantic_node_key='ReceiptError',target_lane_key='Operations',x=350,y=230,width=36,height=36)]
        if not subprocess_host:operations.append(edit('Verify','bpmnGateway','Decision after detaching','exclusive'))
        receipt=await save(session,base,human,imported['board_revision'],operations)
        state=await load_draft_projection(session,base)
        assert state.nodes_by_key['ReceiptError'].parent_node_id==state.nodes_by_key['Operations'].id
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit()
        assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['ReceiptError'].parent_node_id==state.nodes_by_key['Operations'].id
        assert state.nodes_by_key['ReceiptError'].node_type=='bpmnIntermediateEvent'
        assert state.nodes_by_key['Verify'].node_type==('bpmnSubProcess' if subprocess_host else 'bpmnGateway')


async def test_detach_without_swimlanes_keeps_process_parent_and_definitions(client,auth):
    root=etree.fromstring(fixture_xml().encode());process=root.find(f'{{{MODEL}}}process')
    process.remove(process.find(f'{{{MODEL}}}laneSet'))
    shape=root.find(f'.//{{{BPMNDI}}}BPMNShape[@bpmnElement="Operations"]');shape.getparent().remove(shape)
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        receipt=await save(session,base,human,imported['board_revision'],[BpmnPublicDetachBoundaryEventV1(semantic_node_key='ReceiptError',target_lane_key=None,x=350,y=230,width=36,height=36)])
        state=await load_draft_projection(session,base)
        assert state.nodes_by_key['ReceiptError'].parent_node_id==state.process.id
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit()
        assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.nodes_by_key['ReceiptError'].parent_node_id==state.process.id
        assert not state.nodes_by_key['ReceiptError'].payload.get('bpmn_lane_id')


async def test_batch_detachment_allocates_distinct_model_names_beside_existing_standalone_event(client,auth):
    root=etree.fromstring(fixture_xml().encode());process=root.find(f'{{{MODEL}}}process');lane=process.find(f'{{{MODEL}}}laneSet/{{{MODEL}}}lane');plane=root.find(f'.//{{{BPMNDI}}}BPMNPlane')
    receiver=process.find(f'{{{MODEL}}}task[@id="Receiver"]');receiver.tag=f'{{{MODEL}}}intermediateCatchEvent';receiver.set('name','Receipt error')
    event=etree.SubElement(process,f'{{{MODEL}}}boundaryEvent',id='SecondError',name='Receipt error (1)',attachedToRef='Verify')
    etree.SubElement(event,f'{{{MODEL}}}errorEventDefinition',id='SecondDefinition');etree.SubElement(lane,f'{{{MODEL}}}flowNodeRef').text='SecondError'
    shape=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNShape',bpmnElement='SecondError',id='SecondShape');etree.SubElement(shape,f'{{{DC}}}Bounds',x='222',y='182',width='36',height='36')
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=etree.tostring(root).decode())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        receipt=await save(session,base,human,imported['board_revision'],[BpmnPublicDetachBoundaryEventV1(semantic_node_key=key,target_lane_key='Operations',x=x,y=230,width=36,height=36) for key,x in [('ReceiptError',350),('SecondError',450)]])
        state=await load_draft_projection(session,base)
        names=[row['name'].casefold() for row in state.model_objects_by_id.values() if row['object_type']=='bpmnIntermediateEvent']
        assert len(names)==3 and len(set(names))==3
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit();assert result['validated']


@pytest.mark.parametrize('together',[False,True])
async def test_rename_before_detach_materializes_final_event_kind(client,auth,together):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);revision=imported['board_revision']
        rename=edit('ReceiptError','bpmnBoundaryEvent','Renamed before detaching','error')
        detach=BpmnPublicDetachBoundaryEventV1(semantic_node_key='ReceiptError',target_lane_key='Operations',x=350,y=230,width=36,height=36)
        if together:operations=[rename,detach]
        else:
            first=await save(session,base,human,revision,[rename]);revision=first['board_revision'];operations=[detach]
        receipt=await save(session,base,human,revision,operations)
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        event=state.nodes_by_key['ReceiptError']
        assert event.node_type=='bpmnIntermediateEvent' and event.label['text']=='Renamed before detaching'
        assert event.parent_node_id==state.nodes_by_key['Operations'].id
