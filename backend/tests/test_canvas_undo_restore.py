from uuid import uuid4

from httpx import AsyncClient


async def test_delete_undo_restores_original_canvas_identity_and_keeps_cross_board_protection(client: AsyncClient, auth):
    project = (await client.post('/api/v1/projects', headers=auth, json={'name': 'Undo restoration', 'description': ''})).json()
    board = (await client.post('/api/v1/boards', headers=auth, json={'name': 'Canvas', 'project_id': project['id']})).json()
    other = (await client.post('/api/v1/boards', headers=auth, json={'name': 'Other canvas', 'project_id': project['id']})).json()
    node_id = str(uuid4())
    data = {'node_type': 'rect', 'x': 20, 'y': 40, 'width': 160, 'height': 80, 'label': {'text': 'Keep my edits'}, 'style': {'cornerRadius': 'pill'}, 'payload': {'canvasAnnotation': True}}
    async def send(board_id, revision, action):
        return await client.post(f'/api/v1/boards/{board_id}/operations', headers=auth, json={'clientRequestId': str(uuid4()), 'baseRevision': revision, 'operations': [{'entity': 'node', 'action': action, 'id': node_id, 'data': data if action == 'create' else {}}]})
    created = await send(board['id'], 0, 'create')
    assert created.status_code == 200, created.text
    revision = created.json()['revision']
    for _ in range(3):
        deleted = await send(board['id'], revision, 'delete')
        assert deleted.status_code == 200, deleted.text
        revision = deleted.json()['revision']
        hijack = await send(other['id'], 0, 'create')
        assert hijack.status_code == 422, hijack.text
        restored = await send(board['id'], revision, 'create')
        assert restored.status_code == 200, restored.text
        revision = restored.json()['revision']
        assert restored.json()['nodes'][0]['id'] == node_id
        assert restored.json()['nodes'][0]['label']['text'] == 'Keep my edits'
        duplicate = await send(board['id'], revision, 'create')
        assert duplicate.status_code == 422, duplicate.text
    snapshot = (await client.get(f'/api/v1/boards/{board["id"]}/snapshot', headers=auth)).json()
    assert len(snapshot['nodes']) == 1
    assert snapshot['nodes'][0]['id'] == node_id
