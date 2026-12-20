from __future__ import annotations

from uuid import UUID
from xml.etree import ElementTree

import pytest
from sqlalchemy import select

from app.bpmn.service import _load_canvas_state, _post_report, bpmn_canvas_state_digest
from app.database import SessionLocal
from app.models import Board, BpmnDefinition, CanvasEdge, Project, User
from app.project_versions import create_project_version
from test_bpmn_normative_authoring_api import (
    BASE_XML, _authority_page, _definition_path, _import_definition,
    _mutation_payload, _persisted_document,
)

# A valid imported diagonal sequence flow must keep its exact DI points.
DIAGONAL_XML = BASE_XML.replace(
    'x="100" y="120"', 'x="100" y="20"',
).replace('x="136" y="138"', 'x="136" y="38"')


async def legacy_routing(project, board, imported, *, corrupt_geometry=False):
    """Recreate the old writer's rows AND matching immutable evidence."""
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported['definition_id']))
        saved_board = await session.get(Board, UUID(board['id']))
        state = await _load_canvas_state(session, board=saved_board, process_id=UUID(imported['process_id']))
        edge = state.edges_by_key['Flow_1']
        assert edge.routing == 'straight'
        edge.routing = 'smoothstep'
        if corrupt_geometry:
            edge.source = {**edge.source, 'x': edge.source['x'] + 7}
        definition.validation_report = {
            **definition.validation_report,
            'canvas_state': {
                **definition.validation_report['canvas_state'],
                'sha256': bpmn_canvas_state_digest(state.process, state.nodes_by_key, state.edges_by_key, state.model_objects_by_id),
            },
        }
        project_row = await session.get(Project, UUID(project['id']))
        user = await session.get(User, project_row.owner_id)
        version = await create_project_version(session, project_row.id, user, 'Historical routing writer')
        definition.validated_version_id = version.id
        await session.commit()


async def move(client, auth, project, board, imported, x, y):
    _, authority = await _authority_page(client, auth, project, board, imported)
    return await client.post(
        f'{_definition_path(project, imported)}/normative/operations', headers=auth,
        json=_mutation_payload(board=board, imported=imported, authority=authority, operations=[{
            'kind': 'move_di_shape', 'semantic_node_key': 'Activity',
            'x': x, 'y': y, 'width': 100, 'height': 80, 'target_lane_key': None,
        }]),
    )


@pytest.mark.parametrize('position', [(240, 118), (220, 98)])
async def test_move_repairs_only_legacy_routing_and_refreshes_authority(client, auth, position):
    project, board, imported = await _import_definition(client, auth, xml=DIAGONAL_XML)
    await legacy_routing(project, board, imported)
    # Reads accept the compatible old representation but never rewrite it.
    await _authority_page(client, auth, project, board, imported)
    async with SessionLocal() as session:
        edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == UUID(board['id']))))
        edge = next(e for e in edges if (e.style or {}).get('bpmn_semantic_key') == 'Flow_1')
        assert edge.routing == 'smoothstep'
    response = await move(client, auth, project, board, imported, *position)
    assert response.status_code == 200, response.text
    await _authority_page(client, auth, project, board, imported)
    async with SessionLocal() as session:
        edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == UUID(board['id']))))
        edge = next(e for e in edges if (e.style or {}).get('bpmn_semantic_key') == 'Flow_1')
        assert edge.routing == 'straight'
        assert edge.source['x'] == 136
        assert edge.source['y'] == 38
        assert edge.waypoints == []
        definition = await session.get(BpmnDefinition, UUID(imported['definition_id']))
        assert str(definition.validated_version_id) == response.json()['current_version_id']


async def test_legacy_routing_does_not_hide_coordinate_drift(client, auth):
    project, board, imported = await _import_definition(client, auth, xml=DIAGONAL_XML)
    await legacy_routing(project, board, imported, corrupt_geometry=True)
    response = await client.get(f'{_definition_path(project, imported)}/normative/authority', headers=auth,
        params={'board_id': board['id'], 'process_id': imported['process_id']})
    assert response.status_code == 422
    assert response.json()['detail']['code'] == 'bpmn_normative_authority_drift'


async def test_overlap_repeated_moves_and_undo_redo_positions_survive_export(client, auth):
    project, board, imported = await _import_definition(client, auth)
    for position in [(390, 98), (220, 98), (390, 98)]:
        response = await move(client, auth, project, board, imported, *position)
        assert response.status_code == 200, response.text
        _, document = await _persisted_document(imported['definition_id'])
        shape = next(item for item in document.diagram.shapes if item.key == 'Activity')
        assert (shape.x, shape.y) == position
        await _authority_page(client, auth, project, board, imported)
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported['definition_id']))
        reports = definition.validation_report
        assert reports['layout_validation']['status'] == 'pending'
        saved_board = await session.get(Board, UUID(board['id']))
        state = await _load_canvas_state(session, board=saved_board, process_id=UUID(imported['process_id']))
        reviewed = _post_report(state.document, state.process, state.nodes_by_key, state.edges_by_key)
        assert any(f.code == 'node_overlap' and f.severity == 'warning' for f in reviewed.findings)
        assert all(reports[phase]['valid'] for phase in ('post_validation', 'xml_validation'))
    exported = await client.get(f'{_definition_path(project, imported)}/export', headers=auth)
    assert exported.status_code == 200, exported.text
    root = ElementTree.fromstring(exported.text)
    shape = root.find('.//{http://www.omg.org/spec/BPMN/20100524/DI}BPMNShape[@bpmnElement="Activity"]')
    assert shape is not None
    bounds = shape.find('{http://www.omg.org/spec/DD/20100524/DC}Bounds')
    assert bounds is not None
    assert (float(bounds.attrib['x']), float(bounds.attrib['y'])) == (390, 98)
