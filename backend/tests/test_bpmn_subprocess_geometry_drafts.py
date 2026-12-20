"""A human can move a nested subprocess without committing unfinished work."""
from copy import deepcopy
from uuid import UUID

from lxml import etree
import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import BpmnDefinition, BpmnDraftBase, Board, CanvasNode, ProjectVersion
from app.bpmn.draft_journal import load_draft_projection, read_draft_chain
from app.bpmn.draft_service import materialize_draft_base, save_draft_operations
from app.bpmn.normative_authoring_contract import (
    BpmnPublicEditElementV1, BpmnPublicSetDiEdgeRouteV1, BpmnPublicTranslateDiAggregateV1,
)
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import MODEL, BPMNDI, DC, DI, labels, save


def subprocess_xml(*, anonymous=False):
    root = etree.Element(f'{{{MODEL}}}definitions', nsmap={'bpmn': MODEL, 'bpmndi': BPMNDI, 'dc': DC, 'di': DI},
                         id='Definitions', targetNamespace='urn:nested-draft')
    process = etree.SubElement(root, f'{{{MODEL}}}process', id='Process', name='Nested groups', isExecutable='false')
    lanes = etree.SubElement(process, f'{{{MODEL}}}laneSet', id='Lanes')
    lane = etree.SubElement(lanes, f'{{{MODEL}}}lane', id='Lane', name='Operations')
    for key in ('Sub', 'Alert', 'Outside'):
        etree.SubElement(lane, f'{{{MODEL}}}flowNodeRef').text = key
    sub = etree.SubElement(process, f'{{{MODEL}}}subProcess', id='Sub', name='Review group')
    etree.SubElement(sub, f'{{{MODEL}}}task', id='A', name='First review')
    deep = etree.SubElement(sub, f'{{{MODEL}}}subProcess', id='Deep', name='Nested review')
    for key in ('X', 'Y'):
        etree.SubElement(deep, f'{{{MODEL}}}task', id=key, name='Review '+key)
    etree.SubElement(deep, f'{{{MODEL}}}sequenceFlow', id='XY', name='Nested route', sourceRef='X', targetRef='Y')
    etree.SubElement(sub, f'{{{MODEL}}}sequenceFlow', id='AD', name='Internal route', sourceRef='A', targetRef='Deep')
    alert = etree.SubElement(process, f'{{{MODEL}}}boundaryEvent', id='Alert', name='Review alert', attachedToRef='Sub')
    etree.SubElement(alert, f'{{{MODEL}}}errorEventDefinition', id='Error')
    etree.SubElement(process, f'{{{MODEL}}}task', id='Outside', name='Unchanged task')
    etree.SubElement(process, f'{{{MODEL}}}sequenceFlow', id='Exit', name='Exit route', sourceRef='Sub', targetRef='Outside')
    collaboration = etree.SubElement(root, f'{{{MODEL}}}collaboration', id='Collaboration')
    etree.SubElement(collaboration, f'{{{MODEL}}}participant', id='Pool', name='Review pool', processRef='Process')
    diagram = etree.SubElement(root, f'{{{BPMNDI}}}BPMNDiagram', id='Diagram')
    plane = etree.SubElement(diagram, f'{{{BPMNDI}}}BPMNPlane', id='Plane', bpmnElement='Collaboration')
    bounds = {'Pool': (0, 0, 1100, 600), 'Lane': (0, 50, 1100, 550),
              'Sub': (100, 100, 700, 360), 'A': (140, 220, 80, 60), 'Deep': (300, 160, 380, 230),
              'X': (350, 240, 80, 60), 'Y': (500, 240, 80, 60), 'Alert': (782, 262, 36, 36),
              'Outside': (900, 240, 100, 80)}
    for key, box in bounds.items():
        shape = etree.SubElement(plane, f'{{{BPMNDI}}}BPMNShape', id=key+'Shape', bpmnElement=key)
        if key in {'Sub', 'Deep'}: shape.set('isExpanded', 'true')
        etree.SubElement(shape, f'{{{DC}}}Bounds', **dict(zip(('x','y','width','height'), map(str, box))))
        if key == 'A':
            label = etree.SubElement(shape, f'{{{BPMNDI}}}BPMNLabel')
            etree.SubElement(label, f'{{{DC}}}Bounds', x='140', y='290', width='80', height='20')
    for key, points in {'XY': [(430, 270), (500, 270)], 'AD': [(220, 250), (260, 250), (260, 275), (300, 275)],
                        'Exit': [(800, 280), (850, 280), (850, 280), (900, 280)]}.items():
        edge = etree.SubElement(plane, f'{{{BPMNDI}}}BPMNEdge', id=key+'Edge', bpmnElement=key)
        for x, y in points: etree.SubElement(edge, f'{{{DI}}}waypoint', x=str(x), y=str(y))
        label = etree.SubElement(edge, f'{{{BPMNDI}}}BPMNLabel')
        etree.SubElement(label, f'{{{DC}}}Bounds', x=str(points[0][0]), y=str(points[0][1]-25), width='60', height='20')
    if anonymous:
        for element in root.iter():
            if etree.QName(element).namespace in {BPMNDI, DC, DI}: element.attrib.pop('id', None)
    return etree.tostring(root).decode()


@pytest.mark.parametrize('anonymous', [False, True])
async def test_nested_subprocess_draft_moves_only_its_tree_and_preserves_routes_labels_and_attachment(client, auth, anonymous):
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=subprocess_xml(anonymous=anonymous))
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        before = {key: (n.x, n.y, n.width, n.height, n.parent_node_id) for key,n in state.nodes_by_key.items()}
        assert state.nodes_by_key['Alert'].parent_node_id == state.nodes_by_key['Sub'].id
        definition = await session.get(BpmnDefinition, base.definition_id)
        original_xml, before_labels = definition.canonical_xml, labels(definition.canonical_xml)
        versions = await session.scalar(select(func.count()).select_from(ProjectVersion))
        edge = state.edges_by_key['Exit']
        first = await save(session, base, human, imported['board_revision'], [
            BpmnPublicEditElementV1(semantic_node_key='A', node_type='bpmnTask', subtype='task', name=''),
            BpmnPublicSetDiEdgeRouteV1(semantic_edge_key='Exit', source_side=edge.source['port'], source_offset=edge.source['offset'],
                target_side=edge.target['port'], target_offset=edge.target['offset'], waypoints=[{'x':850,'y':280}]),
        ])
        outside = await session.get(CanvasNode, state.nodes_by_key['Outside'].id)
        outside.locked = True
        await session.commit()
        moved = await save(session, base, human, first['board_revision'], [
            BpmnPublicTranslateDiAggregateV1(semantic_root_key='Sub', dx=10, dy=10),
            BpmnPublicTranslateDiAggregateV1(semantic_root_key='Deep', dx=10, dy=0),
        ])
        state = await load_draft_projection(session, base)
        moved_keys = {'Sub','A','Deep','X','Y','Alert'}
        for key, n in state.nodes_by_key.items():
            dx = (10 if key in moved_keys else 0) + (10 if key in {'Deep','X','Y'} else 0)
            assert (n.x,n.y,n.width,n.height,n.parent_node_id) == (before[key][0]+dx,before[key][1]+(10 if key in moved_keys else 0),*before[key][2:])
        assert len(moved['changed_nodes']) == 6
        assert state.nodes_by_key['A'].label['text'] == ''
        assert (await session.get(BpmnDefinition, base.definition_id)).canonical_xml == original_xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions
        wanted = {key: deepcopy(e.waypoints) for key,e in state.edges_by_key.items()}
        corrected = await save(session, base, human, moved['board_revision'], [
            BpmnPublicEditElementV1(semantic_node_key='A', node_type='bpmnTask', subtype='task', name='Finished review'),
        ])
        result = await materialize_draft_base(session, base=base, user_id=human, expected_board_revision=corrected['board_revision'])
        await session.commit()
        assert result['validated']
        final = await load_draft_projection(session, await session.get(BpmnDraftBase, UUID(result['base_id'])))
        for key, node in state.nodes_by_key.items():
            n = final.nodes_by_key[key]
            assert (n.x,n.y,n.width,n.height,n.parent_node_id) == (node.x,node.y,node.width,node.height,node.parent_node_id)
        assert {key:e.waypoints for key,e in final.edges_by_key.items()} == wanted
        xml = (await session.get(BpmnDefinition, base.definition_id)).canonical_xml
        after_labels = labels(xml)
        for key, dx in [('A',10),('AD',10),('XY',20)]:
            assert after_labels[key] == [(x+dx,y+10,w,h) for x,y,w,h in before_labels[key]]
        assert after_labels['Exit'] == before_labels['Exit']
        assert 'attachedToRef="Sub"' in xml
        assert await session.scalar(select(func.count()).select_from(ProjectVersion)) == versions+1
        assert all(not edit.pending for edit in await read_draft_chain(session, base=base))


async def test_locked_nested_descendant_stops_group_move_without_partial_writes(client, auth):
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=subprocess_xml())
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        state = await load_draft_projection(session, base)
        locked = await session.get(CanvasNode, state.nodes_by_key['X'].id)
        locked.locked = True
        await session.commit()
        before = {key:(n.x,n.y) for key,n in state.nodes_by_key.items()}
        with pytest.raises(BpmnDomainError) as error:
            await save_draft_operations(session, base=base, user_id=human, client_request_id='locked-nested',
                expected_board_revision=imported['board_revision'],
                operations=[BpmnPublicTranslateDiAggregateV1(semantic_root_key='Sub', dx=10, dy=10)])
        assert error.value.code == 'bpmn_element_protected'
        await session.rollback()
        base = await session.get(BpmnDraftBase, base_id)
        assert (await session.get(Board, base.board_id)).revision == imported['board_revision']
        assert {key:(n.x,n.y) for key,n in (await load_draft_projection(session, base)).nodes_by_key.items()} == before
        assert not await read_draft_chain(session, base=base)
