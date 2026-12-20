from uuid import uuid4

import pytest
from httpx import AsyncClient


async def setup_items(client, auth):
    project = (await client.post('/api/v1/projects', headers=auth, json={'name': 'Editing'})).json()
    base = f"/api/v1/projects/{project['id']}/model-objects"
    item = (await client.post(base, headers=auth, json={'name': 'Original', 'fill_color': '#112233'})).json()
    placements = []
    for custom in [False, True]:
        board = (await client.post('/api/v1/boards', headers=auth, json={'project_id': project['id'], 'name': str(custom)})).json()
        node_id = str(uuid4())
        response = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
            'clientRequestId': str(uuid4()), 'baseRevision': board['revision'],
            'operations': [{'entity': 'node', 'action': 'create', 'id': node_id, 'data': {
                'model_object_id': item['id'], 'node_type': 'icon', 'x': 80, 'y': 120, 'width': 150, 'height': 100,
                'style': {'fill': '#abcdef' if custom else '#112233', 'stroke': '#445566', 'textColor': '#e2e8f0', 'cornerRadius': 25},
                'label': {'text': 'DATA\nCustom' if custom else 'Original', 'fontSize': 29 if custom else 14, 'fontFamily': 'Georgia' if custom else 'Archivo'},
                'payload': {'modelObjectReference': True, 'modelObjectType': 'item', 'icon': '◆', 'nodeShape': 'rounded_rectangle'},
                'layer_index': 0, 'sort_order': 0,
            }}],
        })
        assert response.status_code == 200, response.text
        placements.append((board['id'], node_id))
    return base, item, placements


async def read_node(client, auth, placement):
    board_id, node_id = placement
    snapshot = (await client.get(f'/api/v1/boards/{board_id}/snapshot', headers=auth)).json()
    return next(node for node in snapshot['nodes'] if node['id'] == node_id), snapshot['board']['revision']


@pytest.mark.parametrize('propagation', ['preserve_custom', 'all', None])
async def test_project_appearance_is_field_level_across_boards(client: AsyncClient, auth, propagation):
    base, item, placements = await setup_items(client, auth)
    before = [await read_node(client, auth, p) for p in placements]
    patch = {'fill_color': '#ff0000', 'font_size': 32, 'font_family': 'Arial', 'text_opacity': .4, 'text_align': 'left'}
    if propagation:
        patch['appearance_propagation'] = propagation
    response = await client.patch(f"{base}/{item['id']}", headers=auth, json=patch)
    assert response.status_code == 200, response.text
    assert response.json()['metadata_values']['node_font_size'] == 32
    for index, placement in enumerate(placements):
        node, revision = await read_node(client, auth, placement)
        preserve = index == 1 and propagation == 'preserve_custom'
        assert node['style']['fill'] == ('#abcdef' if preserve else '#ff0000')
        assert node['label']['fontSize'] == (29 if preserve else 32)
        assert node['label']['fontFamily'] == ('Georgia' if preserve else 'Arial')
        assert node['style']['stroke'] == '#445566'
        assert node['style']['cornerRadius'] == 25
        assert node['style']['textColor'] == '#e2e8f0'
        assert 'textColorExplicit' not in node['style']
        assert node['style']['textOpacity'] == .4
        assert node['label']['textAlign'] == 'left'
        assert node['label']['text'] == before[index][0]['label']['text']
        assert revision > before[index][1]


async def test_rename_and_noop_preserve_styling_and_custom_labels(client: AsyncClient, auth):
    base, item, placements = await setup_items(client, auth)
    before = [await read_node(client, auth, p) for p in placements]
    response = await client.patch(f"{base}/{item['id']}", headers=auth, json={'name': 'Renamed'})
    assert response.status_code == 200, response.text
    for index, placement in enumerate(placements):
        node, _ = await read_node(client, auth, placement)
        assert node['style'] == before[index][0]['style']
        assert node['label']['fontSize'] == before[index][0]['label']['fontSize']
        assert node['label']['text'] == ('Renamed' if index == 0 else 'DATA\nCustom')
        if index == 1:
            assert await read_node(client, auth, placement) == before[index]
    before_noop = [await read_node(client, auth, p) for p in placements]
    assert (await client.patch(f"{base}/{item['id']}", headers=auth, json={'name': 'Renamed'})).status_code == 200
    assert [await read_node(client, auth, p) for p in placements] == before_noop


async def test_explicit_text_color_and_unchanged_custom_node_revision(client: AsyncClient, auth):
    base, item, placements = await setup_items(client, auth)
    custom_before = await read_node(client, auth, placements[1])
    response = await client.patch(f"{base}/{item['id']}", headers=auth, json={'fill_color': '#ffff00', 'appearance_propagation': 'preserve_custom'})
    assert response.status_code == 200
    assert await read_node(client, auth, placements[1]) == custom_before
    response = await client.patch(f"{base}/{item['id']}", headers=auth, json={'text_color': '#e2e8f0', 'appearance_propagation': 'all'})
    assert response.status_code == 200
    assert response.json()['metadata_values']['node_text_color_explicit'] is True
    for p in placements:
        node, _ = await read_node(client, auth, p)
        assert node['style']['textColorExplicit'] is True


@pytest.mark.parametrize('patch', [{'font_size': 401}, {'fill_opacity': -1}, {'font_family': 'Unknown'}, {'corner_radius': 1000}, {'corner_radius': None}, {'appearance_propagation': 'wrong'}])
async def test_invalid_appearance_is_rejected(client: AsyncClient, auth, patch):
    base, item, placements = await setup_items(client, auth)
    before = [await read_node(client, auth, p) for p in placements]
    response = await client.patch(f"{base}/{item['id']}", headers=auth, json=patch)
    assert response.status_code == 422, response.text
    assert [await read_node(client, auth, p) for p in placements] == before
