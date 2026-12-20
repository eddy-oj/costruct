"""Reconnect freely beside unfinished edits, keeping identities and controls."""
from uuid import UUID
from copy import deepcopy
from lxml import etree
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDefinition,CanvasNode,CanvasEdge,Board
from app.bpmn.draft_journal import load_draft_projection,read_draft_chain
from app.bpmn.draft_service import materialize_draft_base,save_draft_operations
from app.bpmn.normative_authoring_contract import BpmnPublicRewireFlowV1,BpmnPublicMoveDiShapeV1,BpmnPublicTranslateDiAggregateV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import XML,MODEL,BPMNDI,DC,DI,title,save,labels


def fixture_xml(kind='sequence',prefixed=False,anonymous=False,default=False):
    root=etree.fromstring(XML.encode());process=root.find(f'{{{MODEL}}}process')
    process.remove(process.find(f'{{{MODEL}}}sequenceFlow[@id="BC"]'))
    edge=root.find(f'.//{{{BPMNDI}}}BPMNEdge[@bpmnElement="BC"]');edge.getparent().remove(edge)
    flow=process.find(f'{{{MODEL}}}sequenceFlow[@id="AB"]')
    if kind=='association':
        flow.tag=f'{{{MODEL}}}association';flow.attrib.pop('name',None)
    else:
        a=process.find(f'{{{MODEL}}}task[@id="A"]');b=process.find(f'{{{MODEL}}}task[@id="B"]')
        etree.SubElement(a,f'{{{MODEL}}}outgoing').text='AB';etree.SubElement(b,f'{{{MODEL}}}incoming').text='AB'
        if default:a.set('default','AB')
    if prefixed:
        replacement=etree.Element(root.tag,nsmap={**root.nsmap,'tns':root.get('targetNamespace')});replacement.attrib.update(root.attrib)
        for child in list(root):replacement.append(child)
        root=replacement
        for node in root.iter():
            if node.tag in {f'{{{MODEL}}}incoming',f'{{{MODEL}}}outgoing'}:node.text='tns:'+node.text
    if anonymous:
        for node in root.iter():
            if etree.QName(node).namespace in {BPMNDI,DC,DI}:node.attrib.pop('id',None)
    return etree.tostring(root).decode()


def rewire(source='B',target='C',points=True):
    return BpmnPublicRewireFlowV1(semantic_edge_key='AB',source_node_key=source,target_node_key=target,source_side='right',target_side='left',waypoints=[{'x':550,'y':200}] if points else [])


def move(node,key,dx):return BpmnPublicMoveDiShapeV1(semantic_node_key=key,x=node.x+dx,y=node.y,width=node.width,height=node.height)


@pytest.mark.parametrize('kind,prefixed,anonymous,default',[('sequence',False,False,True),('sequence',True,True,True),('association',False,True,False)])
async def test_rewire_reopens_beside_blank_title_routes_later_moves_and_validates_exact_identity(client,auth,kind,prefixed,anonymous,default):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml(kind,prefixed,anonymous,default))
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);edge_id=state.edges_by_key['AB'].id
        original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        saved=await save(session,base,human,imported['board_revision'],[title(''),rewire(),move(state.nodes_by_key['A'],'A',10),move(state.nodes_by_key['C'],'C',10)])
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);edge=state.edges_by_key['AB']
        assert edge.id==edge_id and edge.source_node_id==state.nodes_by_key['B'].id and edge.target_node_id==state.nodes_by_key['C'].id
        assert edge.source['x']==state.nodes_by_key['B'].x+state.nodes_by_key['B'].width
        assert edge.target['x']==state.nodes_by_key['C'].x
        assert edge.style['manualRoute'] and {'x':550,'y':200} in edge.waypoints
        assert state.nodes_by_key['A'].label['text']==''
        fixed=await save(session,base,human,saved['board_revision'],[title('Finished after reconnecting')])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=fixed['board_revision']);await session.commit();assert result['validated']
        final=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert final.edges_by_key['AB'].id==edge_id and final.edges_by_key['AB'].source_node_id==final.nodes_by_key['B'].id and final.edges_by_key['AB'].target_node_id==final.nodes_by_key['C'].id
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode());flow=root.find(f'.//{{{MODEL}}}'+('sequenceFlow' if kind=='sequence' else 'association')+'[@id="AB"]')
        assert flow.get('sourceRef')=='B' and flow.get('targetRef')=='C'
        if kind=='sequence':
            a=root.find(f'.//{{{MODEL}}}task[@id="A"]');b=root.find(f'.//{{{MODEL}}}task[@id="B"]');c=root.find(f'.//{{{MODEL}}}task[@id="C"]')
            assert not a.findall(f'{{{MODEL}}}outgoing') and not b.findall(f'{{{MODEL}}}incoming')
            assert [x.text for x in b.findall(f'{{{MODEL}}}outgoing')]==['AB'];assert [x.text for x in c.findall(f'{{{MODEL}}}incoming')]==['AB']
            if default:assert a.get('default') is None and b.get('default')=='AB'
        assert all(not edit.pending for edit in await read_draft_chain(session,base=base))


@pytest.mark.parametrize('protected',['source','target','ancestor','edge'])
async def test_rewire_protected_endpoints_or_connector_roll_back_atomic_batch(client,auth,protected):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        if protected=='edge':
            row=await session.get(CanvasEdge,state.edges_by_key['AB'].id);row.style={**row.style,'locked':True}
        else:
            row=await session.get(CanvasNode,state.nodes_by_key[{'source':'B','target':'C','ancestor':'LaneB'}[protected]].id);row.locked=True
        await session.commit()
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[title('Should roll back'),rewire()])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert state.edges_by_key['AB'].source_node_id==state.nodes_by_key['A'].id and state.edges_by_key['AB'].target_node_id==state.nodes_by_key['B'].id
        assert state.nodes_by_key['A'].label['text']=='First task'
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision'] and not await read_draft_chain(session,base=base)


async def test_rewire_undo_redo_and_request_replay_do_not_restore_stale_endpoints(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        args=dict(base=base,user_id=human,client_request_id='rewire-exact-replay',expected_board_revision=imported['board_revision'],operations=[rewire()])
        first=await save_draft_operations(session,**args);await session.commit()
        undo=await save(session,base,human,first['board_revision'],[rewire('A','B',False)])
        redo=await save(session,base,human,undo['board_revision'],[rewire()])
        assert await save_draft_operations(session,**args)==first
        state=await load_draft_projection(session,base);assert state.edges_by_key['AB'].target_node_id==state.nodes_by_key['C'].id
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=redo['board_revision']);await session.commit();assert result['validated']


async def test_group_translation_after_rewire_uses_current_endpoint_membership_for_route_and_label(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        before_labels=labels(original)
        receipt=await save(session,base,human,imported['board_revision'],[rewire(points=False),BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=0,dy=5),rewire('A','B',False),BpmnPublicTranslateDiAggregateV1(semantic_root_key='LaneA',dx=0,dy=-5)])
        state=await load_draft_projection(session,base);edge=state.edges_by_key['AB']
        assert edge.source_node_id==state.nodes_by_key['A'].id and edge.target_node_id==state.nodes_by_key['B'].id
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit();assert result['validated']
        after_labels=labels((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        assert after_labels['AB']==[(x,y-5,w,h) for x,y,w,h in before_labels['AB']]
        assert after_labels['A']==before_labels['A']


def two_defaults_xml():
    root=etree.fromstring(fixture_xml(default=True).encode());process=root.find(f'{{{MODEL}}}process');process.find(f'{{{MODEL}}}task[@id="B"]').set('default','BA')
    etree.SubElement(process,f'{{{MODEL}}}sequenceFlow',id='BA',sourceRef='B',targetRef='A')
    plane=root.find(f'.//{{{BPMNDI}}}BPMNPlane');edge=etree.SubElement(plane,f'{{{BPMNDI}}}BPMNEdge',id='BAEdge',bpmnElement='BA')
    for x,y in [(380,135),(300,135)]:etree.SubElement(edge,f'{{{DI}}}waypoint',x=str(x),y=str(y))
    return etree.tostring(root).decode()


async def test_conflicting_default_rewire_warns_without_reverting_or_overwriting_existing_default(client,auth):
    from app.security import create_access_token
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=two_defaults_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);original=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        receipt=await save(session,base,human,imported['board_revision'],[rewire(points=False)])
        response=await client.post(f'/api/v1/projects/{base.project_id}/bpmn/definitions/{base.definition_id}/drafts/validate',headers={'Authorization':'Bearer '+create_access_token(human)},json={'board_id':str(base.board_id),'process_id':str(base.process_id),'base_id':str(base.id),'expected_board_revision':receipt['board_revision']})
        assert response.status_code==200 and not response.json()['validated']
        assert 'already has a default connector' in __import__('json').dumps(response.json()['validation'])
        current_state=await load_draft_projection(session,base)
        warned={value for finding in response.json()['validation']['findings'] for value in finding.get('data',{}).get('node_ids',[])}
        assert warned=={str(current_state.nodes_by_key['B'].id),str(current_state.nodes_by_key['C'].id)}
        state=await load_draft_projection(session,base);assert state.edges_by_key['AB'].source_node_id==state.nodes_by_key['B'].id
        assert state.edges_by_key['AB'].target_node_id==state.nodes_by_key['C'].id
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==original
        assert all(edit.pending for edit in await read_draft_chain(session,base=base))


async def test_swapping_default_branch_owners_is_valid_and_does_not_depend_on_edge_iteration_order(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=two_defaults_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        other=BpmnPublicRewireFlowV1(semantic_edge_key='BA',source_node_key='A',target_node_key='B',source_side='right',target_side='left')
        receipt=await save(session,base,human,imported['board_revision'],[rewire(points=False),other])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=receipt['board_revision']);await session.commit();assert result['validated']
        root=etree.fromstring((await session.get(BpmnDefinition,base.definition_id)).canonical_xml.encode())
        assert root.find(f'.//{{{MODEL}}}task[@id="A"]').get('default')=='BA'
        assert root.find(f'.//{{{MODEL}}}task[@id="B"]').get('default')=='AB'


@pytest.mark.parametrize('source,target',[('B','Missing'),('B','B')])
async def test_rewire_cannot_escape_scope_or_create_same_node_attachment(client,auth,source,target):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=fixture_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        with pytest.raises(BpmnDomainError):await save(session,base,human,imported['board_revision'],[rewire(source,target)])
        await session.rollback();base=await session.get(BpmnDraftBase,base_id)
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']
        assert not await read_draft_chain(session,base=base)
