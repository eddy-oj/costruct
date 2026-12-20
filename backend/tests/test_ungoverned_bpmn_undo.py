"""Undo restores deleted shapes in canvas-only BPMN processes without blocking the save."""
from uuid import uuid4

from httpx import AsyncClient


async def _canvas_process(client: AsyncClient, auth):
    project = (await client.post('/api/v1/projects', headers=auth, json={'name': 'Ungoverned undo', 'description': ''})).json()
    board = (await client.post('/api/v1/boards', headers=auth, json={'name': 'Process canvas', 'project_id': project['id']})).json()
    container_id, task_id, gateway_id, flow_id = (str(uuid4()) for _ in range(4))
    nodes = {
        container_id: {'node_type': 'bpmnContainer', 'x': 0, 'y': 0, 'width': 800, 'height': 400, 'label': {'text': 'Claims'}},
        task_id: {'node_type': 'bpmnTask', 'x': 60, 'y': 120, 'width': 140, 'height': 80, 'label': {'text': 'Review claim'}, 'parent_node_id': container_id},
        gateway_id: {'node_type': 'bpmnGateway', 'x': 300, 'y': 135, 'width': 50, 'height': 50, 'label': {'text': 'Approved?'}, 'parent_node_id': container_id},
    }
    operations = [{'entity': 'node', 'action': 'create', 'id': key, 'data': value} for key, value in nodes.items()]
    operations.append({'entity': 'edge', 'action': 'create', 'id': flow_id, 'data': {
        'source_node_id': task_id, 'target_node_id': gateway_id, 'directed': True, 'style': {'bpmnFlow': True},
    }})
    created = await client.post(f'/api/v1/boards/{board["id"]}/operations', headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': 0, 'operations': operations,
    })
    assert created.status_code == 200, created.text
    saved = created.json()
    gateway = next(item for item in saved['nodes'] if item['id'] == gateway_id)
    flow = next(item for item in saved['edges'] if item['id'] == flow_id)
    return board, saved['revision'], container_id, task_id, gateway, flow


async def _send(client: AsyncClient, auth, board, revision, operations):
    return await client.post(f'/api/v1/boards/{board["id"]}/operations', headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': revision, 'operations': operations,
    })


async def test_undo_restores_deleted_gateway_and_connector_with_other_pending_edits(client: AsyncClient, auth):
    board, revision, container_id, task_id, gateway, flow = await _canvas_process(client, auth)
    deleted = await _send(client, auth, board, revision, [
        {'entity': 'edge', 'action': 'delete', 'id': flow['id'], 'data': {}},
        {'entity': 'node', 'action': 'delete', 'id': gateway['id'], 'data': {}},
    ])
    assert deleted.status_code == 200, deleted.text

    new_task_id = str(uuid4())
    gateway_data = {key: gateway[key] for key in ('node_type', 'x', 'y', 'width', 'height', 'label', 'parent_node_id', 'model_object_id')}
    flow_data = {key: flow[key] for key in ('source_node_id', 'target_node_id', 'directed', 'style', 'model_object_id')}
    restored = await _send(client, auth, board, deleted.json()['revision'], [
        {'entity': 'node', 'action': 'create', 'id': gateway['id'], 'data': gateway_data},
        {'entity': 'edge', 'action': 'create', 'id': flow['id'], 'data': flow_data},
        {'entity': 'node', 'action': 'create', 'id': new_task_id, 'data': {
            'node_type': 'bpmnTask', 'x': 420, 'y': 120, 'width': 140, 'height': 80,
            'label': {'text': 'Pay claim'}, 'parent_node_id': container_id,
        }},
        {'entity': 'node', 'action': 'update', 'id': task_id, 'data': {'label': {'text': 'Assess claim'}}},
    ])
    assert restored.status_code == 200, restored.text

    snapshot = (await client.get(f'/api/v1/boards/{board["id"]}/snapshot', headers=auth)).json()
    nodes = {item['id']: item for item in snapshot['nodes']}
    edges = {item['id']: item for item in snapshot['edges']}
    assert nodes[gateway['id']]['model_object_id'] == gateway['model_object_id']
    assert edges[flow['id']]['model_object_id'] == flow['model_object_id']
    assert nodes[new_task_id]['label']['text'] == 'Pay claim'
    assert nodes[task_id]['label']['text'] == 'Assess claim'


async def test_restoring_a_deleted_shape_as_a_different_type_is_still_a_duplicate(client: AsyncClient, auth):
    board, revision, _container_id, _task_id, gateway, _flow = await _canvas_process(client, auth)
    deleted = await _send(client, auth, board, revision, [{'entity': 'node', 'action': 'delete', 'id': gateway['id'], 'data': {}}])
    assert deleted.status_code == 200, deleted.text
    gateway_data = {key: gateway[key] for key in ('x', 'y', 'width', 'height', 'label', 'parent_node_id', 'model_object_id')}
    rejected = await _send(client, auth, board, deleted.json()['revision'], [
        {'entity': 'node', 'action': 'create', 'id': gateway['id'], 'data': {**gateway_data, 'node_type': 'bpmnTask'}},
    ])
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()['detail']['code'] == 'duplicate_entity'
