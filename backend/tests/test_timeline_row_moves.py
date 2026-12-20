from uuid import uuid4

import pytest



async def make_outline(client, auth):
    async def post(url, data):
        response = await client.post('/api/v1' + url, headers=auth, json=data)
        assert response.status_code in (200, 201), response.text
        return response.json()

    project = await post('/projects', {'name': 'Row movement'})
    timeline = await post('/timelines', {'project_id': project['id'], 'name': 'Outline'})
    lane = await post(f"/timelines/{timeline['id']}/lanes", {'label': 'Delivery'})
    tasks, rows = [], []
    for title, parent_index, order in [('A', None, 0), ('B', 0, 0), ('C', 1, 0), ('D', 0, 1), ('E', None, 1), ('F', 4, 0)]:
        task = await post('/tasks', {'project_id': project['id'], 'title': title})
        tasks.append(task)
        rows.append(await post(f"/timelines/{timeline['id']}/tasks", {
            'task_id': task['id'], 'lane_id': lane['id'], 'parent_id': rows[parent_index]['id'] if parent_index is not None else None,
            'sibling_order': order, 'stack_index': len(rows), 'start_date': '2026-09-01', 'finish_date': '2026-09-10',
        }))
    return timeline, lane, tasks, rows


async def current(client, auth, timeline):
    base = f"/api/v1/timelines/{timeline['id']}"
    response = await client.get(base, headers=auth)
    rows = (await client.get(base + '/tasks', headers=auth)).json()['timelineTasks']
    return response.json(), rows


def state(timeline, lane, tasks, rows):
    return {
        'timeline': {key: timeline[key] for key in ('name', 'range_start', 'range_end', 'display_config')},
        'lanes': [{key: lane[key] for key in ('id', 'label', 'sort_order', 'collapsed', 'base_height')}],
        'tasks': [{key: task[key] for key in ('id', 'title', 'description', 'status', 'progress', 'is_milestone', 'metadata_values')} for task in tasks],
        'timelineTasks': [{key: row[key] for key in ('id', 'task_id', 'parent_id', 'sibling_order', 'lane_id', 'stack_index', 'start_date', 'finish_date')} for row in rows],
        'dependencies': [], 'assignments': [],
    }


@pytest.mark.parametrize('position', ['root_before', 'root_after'])
async def test_promote_branch_persists_and_supports_undo_redo(client, auth, position):
    timeline, lane, tasks, original = await make_outline(client, auth)
    before_timeline, before_rows = await current(client, auth, timeline)
    payload = {'clientRequestId': str(uuid4()), 'baseRevision': before_timeline['revision'],
               'timeline_task_id': original[1]['id'], 'target_timeline_task_id': original[0]['id'], 'position': position}
    url = f"/api/v1/timelines/{timeline['id']}/wbs/move"
    result = await client.post(url, headers=auth, json=payload)
    assert result.status_code == 200, result.text
    after_timeline, after_rows = await current(client, auth, timeline)
    by_id = {row['id']: row for row in after_rows}
    assert by_id[original[1]['id']]['parent_id'] is None
    assert by_id[original[2]['id']]['parent_id'] == original[1]['id']
    assert by_id[original[3]['id']]['sibling_order'] == 0
    root_order = [row['id'] for row in sorted(after_rows, key=lambda row: row['sibling_order']) if row['parent_id'] is None]
    assert root_order == [original[i]['id'] for i in ([1, 0, 4] if position == 'root_before' else [0, 1, 4])]
    for row in original:
        for key in ('task_id', 'lane_id', 'start_date', 'finish_date', 'stack_index'):
            assert by_id[row['id']][key] == row[key]
    # Retrying the same save does not apply it again; a new stale save is rejected.
    replay = await client.post(url, headers=auth, json=payload)
    assert replay.status_code == 200, replay.text
    stale = await client.post(url, headers=auth, json={**payload, 'clientRequestId': str(uuid4())})
    assert stale.status_code == 409, stale.text
    revision = after_timeline['revision']
    for expected in (state(before_timeline, lane, tasks, before_rows), state(after_timeline, lane, tasks, after_rows)):
        restored = await client.post(f"/api/v1/timelines/{timeline['id']}/history/restore", headers=auth, json={
            'clientRequestId': str(uuid4()), 'baseRevision': revision, 'state': expected,
        })
        assert restored.status_code == 200, restored.text
        saved_timeline, saved_rows = await current(client, auth, timeline)
        revision = saved_timeline['revision']
        actual = {row['id']: (row['parent_id'], row['sibling_order']) for row in saved_rows}
        assert actual == {row['id']: (row['parent_id'], row['sibling_order']) for row in expected['timelineTasks']}


async def test_bulk_promotion_is_atomic_and_preserves_outline_order(client, auth):
    timeline, _, _, rows = await make_outline(client, auth)
    latest, _ = await current(client, auth, timeline)
    result = await client.post(f"/api/v1/timelines/{timeline['id']}/wbs/move-bulk", headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': latest['revision'],
        'timeline_task_ids': [rows[i]['id'] for i in (5, 2, 1, 3)],
        'target_timeline_task_id': rows[4]['id'], 'position': 'root_after',
    })
    assert result.status_code == 200, result.text
    latest, saved = await current(client, auth, timeline)
    roots = [row['id'] for row in sorted(saved, key=lambda row: row['sibling_order']) if row['parent_id'] is None]
    assert roots == [rows[i]['id'] for i in (0, 4, 1, 3, 5)]
    assert next(row for row in saved if row['id'] == rows[2]['id'])['parent_id'] == rows[1]['id']
    assert [row['sibling_order'] for row in sorted(saved, key=lambda row: row['sibling_order']) if row['parent_id'] is None] == list(range(5))


@pytest.mark.parametrize('bulk', [False, True])
async def test_root_moves_reject_invalid_targets_and_unauthorized_edits(client, auth, bulk):
    timeline, _, _, rows = await make_outline(client, auth)
    latest, before = await current(client, auth, timeline)
    source = {'timeline_task_ids': [rows[1]['id']]} if bulk else {'timeline_task_id': rows[1]['id']}
    payload = {**source, 'clientRequestId': str(uuid4()), 'baseRevision': latest['revision'],
               'target_timeline_task_id': rows[2]['id'], 'position': 'root_after'}
    url = f"/api/v1/timelines/{timeline['id']}/wbs/" + ('move-bulk' if bulk else 'move')
    invalid = await client.post(url, headers=auth, json=payload)
    assert invalid.status_code == 422, invalid.text
    registered = await client.post('/api/v1/auth/register', json={'email': f'outsider-{uuid4()}@example.com', 'password': 'strong-test-password', 'display_name': 'Outside user'})
    assert registered.status_code == 201, registered.text
    outsider = {'Authorization': f"Bearer {registered.json()['access_token']}"}
    unauthorized = await client.post(url, headers=outsider, json={**payload, 'target_timeline_task_id': rows[0]['id']})
    assert unauthorized.status_code in (403, 404), unauthorized.text
    after_timeline, after = await current(client, auth, timeline)
    assert after_timeline['revision'] == latest['revision']
    assert sorted(after, key=lambda row: row['id']) == sorted(before, key=lambda row: row['id'])
