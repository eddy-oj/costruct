from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import AsyncClient

from app.config import settings
from app.database import SessionLocal
from app.mcp_content import list_model_objects
from app.model_object_counts import refresh_stale_model_object_counts
from app.models import CanvasEdge, CanvasNode, Organization, Project


async def create_project_board(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Test project", "description": ""})).json()
    board_response = await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Plan"})
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


async def test_board_snapshot_keeps_free_and_partially_attached_lines(client: AsyncClient, auth: dict[str, str]):
    _project, board = await create_project_board(client, auth)
    source_id, target_id = str(uuid4()), str(uuid4())
    detached_id, partial_id, connected_id = str(uuid4()), str(uuid4()), str(uuid4())
    operations = [
        {"entity": "node", "action": "create", "id": source_id, "data": {
            "node_type": "rect", "x": 40, "y": 40, "width": 160, "height": 80,
            "style": {}, "label": {"text": "Source"}, "payload": {}, "sort_order": 0,
        }},
        {"entity": "node", "action": "create", "id": target_id, "data": {
            "node_type": "rect", "x": 360, "y": 40, "width": 160, "height": 80,
            "style": {}, "label": {"text": "Target"}, "payload": {}, "sort_order": 1,
        }},
        {"entity": "edge", "action": "create", "id": detached_id, "data": {
            "source_node_id": None, "target_node_id": None,
            "source": {"x": 60, "y": 260}, "target": {"x": 300, "y": 300},
            "waypoints": [], "routing": "straight", "style": {}, "label": "",
            "directed": False, "rewirable": True, "sort_order": 2,
        }},
        {"entity": "edge", "action": "create", "id": partial_id, "data": {
            "source_node_id": source_id, "target_node_id": None,
            "source": {"port": "right", "offset": 0.5}, "target": {"x": 300, "y": 210},
            "waypoints": [], "routing": "straight", "style": {}, "label": "",
            "directed": False, "rewirable": True, "sort_order": 3,
        }},
        {"entity": "edge", "action": "create", "id": connected_id, "data": {
            "source_node_id": source_id, "target_node_id": target_id,
            "source": {"port": "right", "offset": 0.5}, "target": {"port": "left", "offset": 0.5},
            "waypoints": [], "routing": "straight", "style": {}, "label": "",
            "directed": False, "rewirable": True, "sort_order": 4,
        }},
    ]
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "operations": operations,
    })
    assert created.status_code == 200, created.text

    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.status_code == 200, snapshot.text
    edges = {edge["id"]: edge for edge in snapshot.json()["edges"]}
    assert set(edges) == {detached_id, partial_id, connected_id}
    assert edges[detached_id]["source_node_id"] is None and edges[detached_id]["target_node_id"] is None
    assert edges[partial_id]["source_node_id"] == source_id and edges[partial_id]["target_node_id"] is None

    paint = await client.get(f"/api/v1/boards/{board['id']}/snapshot?projection=paint", headers=auth)
    assert paint.status_code == 200, paint.text
    assert len(paint.json()["edges"]) == 3


async def test_viewport_snapshot_returns_only_intersecting_revision_keyed_chunk(client: AsyncClient, auth: dict[str, str]):
    _project, board = await create_project_board(client, auth)
    visible_id, distant_id = str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "operations": [
            {"entity": "node", "action": "create", "id": visible_id, "data": {"node_type": "rect", "x": 10, "y": 10, "width": 100, "height": 50, "style": {}, "label": {"text": "Visible"}, "payload": {}, "sort_order": 0}},
            {"entity": "node", "action": "create", "id": distant_id, "data": {"node_type": "rect", "x": 10000, "y": 10000, "width": 100, "height": 50, "style": {}, "label": {"text": "Distant"}, "payload": {}, "sort_order": 1}},
        ],
    })
    assert created.status_code == 200, created.text
    response = await client.post(f"/api/v1/boards/{board['id']}/snapshot/viewport", headers=auth, json={
        "board_revision": created.json()["revision"], "camera": {},
        "viewport": {"left": 0, "top": 0, "right": 500, "bottom": 400},
        "known_chunk_ids": [], "overscan": 0,
    })
    assert response.status_code == 200, response.text
    chunk = response.json()["chunks"][0]
    assert [node["id"] for node in chunk["nodes"]] == [visible_id]
    repeated = await client.post(f"/api/v1/boards/{board['id']}/snapshot/viewport", headers=auth, json={
        "board_revision": created.json()["revision"], "camera": {},
        "viewport": {"left": 0, "top": 0, "right": 500, "bottom": 400},
        "known_chunk_ids": [chunk["id"]], "overscan": 0,
    })
    assert repeated.json()["chunks"] == []


async def test_lane_reorder_is_idempotent_and_revision_checked(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    timeline = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Plan'})).json()
    lanes = [
        (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': label})).json()
        for label in ('First', 'Second', 'Third')
    ]
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    request = {
        'clientRequestId': str(uuid4()), 'baseRevision': current['revision'],
        'laneId': lanes[2]['id'], 'targetLaneId': lanes[0]['id'], 'position': 'before',
    }
    moved = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes/reorder", headers=auth, json=request)
    assert moved.status_code == 200, moved.text
    assert [lane['id'] for lane in moved.json()['lanes']] == [lanes[2]['id'], lanes[0]['id'], lanes[1]['id']]
    repeated = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes/reorder", headers=auth, json=request)
    assert repeated.status_code == 200
    assert repeated.json() == moved.json()
    stale = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes/reorder", headers=auth, json={**request, 'clientRequestId': str(uuid4())})
    assert stale.status_code == 409
    invalid = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes/reorder", headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': moved.json()['revision'],
        'laneId': lanes[0]['id'], 'targetLaneId': lanes[0]['id'], 'position': 'after',
    })
    assert invalid.status_code == 422


async def test_nested_lane_moves_prevent_cycles_and_preserve_tree_order(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    timeline = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Nested plan'})).json()
    placed = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements/{timeline['id']}", headers=auth, json={"x": 80, "y": 80, "width": 900, "height": 560, "layer_index": 1})
    assert placed.status_code == 201, placed.text
    root = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'Data migration'})).json()
    other = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'Deployment'})).json()
    child = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'Extract', 'parent_id': root['id']})).json()
    assert child['parent_id'] == root['id']

    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    nested = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes/reorder", headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': current['revision'],
        'laneId': other['id'], 'targetLaneId': root['id'], 'position': 'inside',
    })
    assert nested.status_code == 200, nested.text
    assert [lane['label'] for lane in nested.json()['lanes']] == ['Data migration', 'Extract', 'Deployment']
    assert next(lane for lane in nested.json()['lanes'] if lane['id'] == other['id'])['parent_id'] == root['id']
    board_snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot?compact=true", headers=auth)).json()
    snapshot_child = next(lane for lane in board_snapshot['lanes'] if lane['id'] == child['id'])
    assert snapshot_child['parent_id'] == root['id']
    assert snapshot_child['sibling_order'] == 0

    cycle = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes/reorder", headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': nested.json()['revision'],
        'laneId': root['id'], 'targetLaneId': child['id'], 'position': 'inside',
    })
    assert cycle.status_code == 422
    assert cycle.json()['detail']['code'] == 'lane_cycle'
    removal = await client.get(f"/api/v1/timelines/{timeline['id']}/lanes/{root['id']}/removal-impact", headers=auth)
    assert removal.status_code == 409
    assert removal.json()['detail']['code'] == 'lane_has_children'

    preference = await client.put(f"/api/v1/timelines/{timeline['id']}/display-preferences", headers=auth, json={
        'setting': 'lane_hierarchy', 'value': 'level:1', 'scope': 'personal',
    })
    assert preference.status_code == 200, preference.text
    assert preference.json()['preference']['lane_hierarchy_filter'] == 'level:1'
    reloaded_preference = await client.get(f"/api/v1/timelines/{timeline['id']}/preferences", headers=auth)
    assert reloaded_preference.status_code == 200, reloaded_preference.text
    assert reloaded_preference.json()['lane_hierarchy_filter'] == 'level:1'
    hierarchy_preference = await client.put(f"/api/v1/timelines/{timeline['id']}/display-preferences", headers=auth, json={
        'setting': 'hierarchy', 'value': 'level:-2', 'scope': 'personal',
    })
    assert hierarchy_preference.status_code == 200, hierarchy_preference.text
    assert hierarchy_preference.json()['preference']['hierarchy_filter'] == 'level:-2'


async def test_model_object_catalogue_supports_adaptive_loading_and_search(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    base = f"/api/v1/projects/{project['id']}/model-objects"
    for name in ("Alpha service", "Beta role", "Gamma gateway"):
        response = await client.post(base, headers=auth, json={"name": name, "object_type": "item", "icon": "◆"})
        assert response.status_code == 201, response.text

    limited = (await client.get(f"{base}?limit=2", headers=auth)).json()
    assert len(limited) == 2
    searched = (await client.get(f"{base}?query=gAmMa&limit=20", headers=auth)).json()
    assert [item["name"] for item in searched] == ["Gamma gateway"]

    assert await refresh_stale_model_object_counts(stale_after=timedelta(0)) == 1
    refreshed_project = (await client.get(f"/api/v1/projects/{project['id']}", headers=auth)).json()
    assert refreshed_project["model_object_count"] == 3
    assert refreshed_project["model_object_counted_at"] is not None


async def test_model_object_summaries_are_lightweight_and_cursor_paginated(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    objects = f"/api/v1/projects/{project['id']}/model-objects"
    for name in ("Charlie", "Alpha", "Bravo"):
        response = await client.post(objects, headers=auth, json={"name": name, "object_type": "item", "icon": "◆"})
        assert response.status_code == 201, response.text

    summaries = f"/api/v1/projects/{project['id']}/model-object-summaries"
    first = await client.get(f"{summaries}?limit=2", headers=auth)
    assert first.status_code == 200, first.text
    assert [item["name"] for item in first.json()["items"]] == ["Alpha", "Bravo"]
    assert first.json()["next_cursor"]
    assert "metadata_values" not in first.json()["items"][0]

    second = await client.get(summaries, headers=auth, params={"limit": 2, "cursor": first.json()["next_cursor"]})
    assert second.status_code == 200, second.text
    assert [item["name"] for item in second.json()["items"]] == ["Charlie"]
    assert second.json()["next_cursor"] is None

    invalid = await client.get(f"{summaries}?cursor=not-a-cursor", headers=auth)
    assert invalid.status_code == 422


async def test_lane_removal_warns_about_shared_tasks_and_updates_every_timeline(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    first = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'First plan'})).json()
    second = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Second plan'})).json()
    source = (await client.post(f"/api/v1/timelines/{first['id']}/lanes", headers=auth, json={'label': 'Remove me'})).json()
    keeper = (await client.post(f"/api/v1/timelines/{first['id']}/lanes", headers=auth, json={'label': 'Keep me'})).json()
    other_lane = (await client.post(f"/api/v1/timelines/{second['id']}/lanes", headers=auth, json={'label': 'Other'})).json()

    async def task(title: str):
        response = await client.post('/api/v1/tasks', headers=auth, json={'project_id': project['id'], 'title': title})
        assert response.status_code == 201, response.text
        return response.json()

    async def entry(timeline_id: str, lane_id: str, task_id: str, parent_id: str | None = None):
        response = await client.post(f'/api/v1/timelines/{timeline_id}/tasks', headers=auth, json={
            'task_id': task_id, 'lane_id': lane_id, 'parent_id': parent_id,
            'start_date': '2026-09-01', 'finish_date': '2026-09-10',
        })
        assert response.status_code == 201, response.text
        return response.json()

    shared = await task('Shared')
    own = await task('Own')
    parent = await task('Retained parent')
    child = await task('Retained child')
    first_shared = await entry(first['id'], source['id'], shared['id'])
    await entry(first['id'], source['id'], own['id'], first_shared['id'])
    second_parent = await entry(second['id'], other_lane['id'], parent['id'])
    second_shared = await entry(second['id'], other_lane['id'], shared['id'], second_parent['id'])
    second_child = await entry(second['id'], other_lane['id'], child['id'], second_shared['id'])
    archived = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Archived plan'})).json()
    archived_lane = (await client.post(f"/api/v1/timelines/{archived['id']}/lanes", headers=auth, json={'label': 'Archive'})).json()
    await entry(archived['id'], archived_lane['id'], shared['id'])
    archived_delete = await client.delete(f"/api/v1/timelines/{archived['id']}", headers=auth)
    assert archived_delete.status_code == 204, archived_delete.text
    dependency = await client.post(f"/api/v1/timelines/{second['id']}/dependencies", headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': (await client.get(f"/api/v1/timelines/{second['id']}", headers=auth)).json()['revision'],
        'predecessor_id': second_shared['id'], 'successor_id': second_child['id'],
    })
    assert dependency.status_code == 201, dependency.text

    impact_url = f"/api/v1/timelines/{first['id']}/lanes/{source['id']}/removal-impact"
    remove_url = f"/api/v1/timelines/{first['id']}/lanes/{source['id']}/remove"
    impact = (await client.get(impact_url, headers=auth)).json()
    assert impact['timelineEntryCount'] == 2
    assert impact['projectTaskCount'] == 2
    assert impact['otherTimelines'] == [{'id': second['id'], 'name': 'Second plan', 'entryCount': 1}]
    stale = await client.post(remove_url, headers=auth, json={'clientRequestId': str(uuid4()), 'baseRevision': impact['baseRevision'], 'impactToken': '0' * 64})
    assert stale.status_code == 409
    assert len((await client.get(f"/api/v1/timelines/{first['id']}/tasks", headers=auth)).json()['timelineTasks']) == 2
    renamed = await client.patch(f"/api/v1/timelines/{second['id']}", headers=auth, json={'name': 'Second plan revised'})
    assert renamed.status_code == 200, renamed.text
    changed_impact = await client.post(remove_url, headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': impact['baseRevision'], 'impactToken': impact['impactToken'],
    })
    assert changed_impact.status_code == 409
    assert changed_impact.json()['detail']['code'] == 'lane_impact_changed'
    impact = (await client.get(impact_url, headers=auth)).json()
    assert impact['otherTimelines'][0]['name'] == 'Second plan revised'
    request = {'clientRequestId': str(uuid4()), 'baseRevision': impact['baseRevision'], 'impactToken': impact['impactToken']}
    removed = await client.post(remove_url, headers=auth, json=request)
    assert removed.status_code == 200, removed.text
    assert set(removed.json()['affectedTimelineIds']) == {first['id'], second['id'], archived['id']}
    assert (await client.post(remove_url, headers=auth, json=request)).json() == removed.json()
    assert (await client.get(f"/api/v1/timelines/{first['id']}/tasks", headers=auth)).json()['timelineTasks'] == []
    other_items = (await client.get(f"/api/v1/timelines/{second['id']}/tasks", headers=auth)).json()['timelineTasks']
    assert {item['id'] for item in other_items} == {second_parent['id'], second_child['id']}
    assert next(item for item in other_items if item['id'] == second_child['id'])['parent_id'] == second_parent['id']
    assert [lane['id'] for lane in (await client.get(f"/api/v1/timelines/{first['id']}", headers=auth)).json()['lanes']] == [keeper['id']]
    async with SessionLocal() as session:
        from sqlalchemy import select
        from app.models import ModelObject, Task, TimelineDependency, TimelineLane
        assert (await session.get(Task, UUID(shared['id']))).deleted_at is not None
        assert (await session.get(Task, UUID(own['id']))).deleted_at is not None
        assert (await session.get(ModelObject, UUID(shared['model_object_id']))).deleted_at is not None
        assert await session.get(TimelineLane, UUID(source['id'])) is None
        lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id == UUID(first['id']))))
        assert [(lane.id, lane.sort_order) for lane in lanes] == [(UUID(keeper['id']), 0)]
        assert list(await session.scalars(select(TimelineDependency).where(TimelineDependency.timeline_id == UUID(second['id'])))) == []


async def test_last_lane_cannot_be_removed(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    timeline = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Plan'})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'Only'})).json()
    impact = await client.get(f"/api/v1/timelines/{timeline['id']}/lanes/{lane['id']}/removal-impact", headers=auth)
    assert impact.status_code == 409
    assert impact.json()['detail']['code'] == 'last_lane'
    old_delete = await client.delete(f"/api/v1/lanes/{lane['id']}", headers=auth)
    assert old_delete.status_code == 409
    middle = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'Middle'})).json()
    await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'End'})
    assert (await client.delete(f"/api/v1/lanes/{middle['id']}", headers=auth)).status_code == 204
    replacement = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={'label': 'Replacement'})
    assert replacement.status_code == 201, replacement.text
    lane_orders = [item['sort_order'] for item in (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()['lanes']]
    assert lane_orders == sorted(lane_orders)
    assert len(set(lane_orders)) == 3


async def test_lane_removal_rejects_inaccessible_shared_timeline(client: AsyncClient, auth: dict[str, str], monkeypatch):
    project, _board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    registration = await client.post('/api/v1/auth/register', json={'email': 'lane-removal-editor@example.com', 'password': 'strong-test-password', 'display_name': 'Lane Editor'})
    editor_auth = {'Authorization': f"Bearer {registration.json()['access_token']}"}
    membership = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={
        'email': 'lane-removal-editor@example.com', 'role': 'editor',
    })
    assert membership.status_code == 201, membership.text
    first = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Editable'})).json()
    other = (await client.post('/api/v1/timelines', headers=auth, json={'project_id': project['id'], 'name': 'Protected'})).json()
    source = (await client.post(f"/api/v1/timelines/{first['id']}/lanes", headers=auth, json={'label': 'Source'})).json()
    await client.post(f"/api/v1/timelines/{first['id']}/lanes", headers=auth, json={'label': 'Keep'})
    other_lane = (await client.post(f"/api/v1/timelines/{other['id']}/lanes", headers=auth, json={'label': 'Keep'})).json()
    task = (await client.post('/api/v1/tasks', headers=auth, json={'project_id': project['id'], 'title': 'Shared'})).json()
    for timeline_id, lane_id in [(first['id'], source['id']), (other['id'], other_lane['id'])]:
        response = await client.post(f'/api/v1/timelines/{timeline_id}/tasks', headers=auth, json={
            'task_id': task['id'], 'lane_id': lane_id, 'start_date': '2026-09-01', 'finish_date': '2026-09-10',
        })
        assert response.status_code == 201, response.text
    owner_impact = (await client.get(f"/api/v1/timelines/{first['id']}/lanes/{source['id']}/removal-impact", headers=auth)).json()
    from fastapi import HTTPException
    from app.routers import timelines as timeline_router
    original_permission = timeline_router.require_content_permission

    async def deny_other_timeline(session, project_id, user, resource_type, resource_id, minimum="view"):
        if resource_id == UUID(other["model_object_id"]):
            raise HTTPException(status_code=403, detail={"code": "content_access_read_only"})
        return await original_permission(session, project_id, user, resource_type, resource_id, minimum)

    monkeypatch.setattr(timeline_router, "require_content_permission", deny_other_timeline)
    preview = await client.get(f"/api/v1/timelines/{first['id']}/lanes/{source['id']}/removal-impact", headers=editor_auth)
    assert preview.status_code in (403, 404)
    attempt = await client.post(f"/api/v1/timelines/{first['id']}/lanes/{source['id']}/remove", headers=editor_auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': owner_impact['baseRevision'], 'impactToken': owner_impact['impactToken'],
    })
    assert attempt.status_code in (403, 404)
    monkeypatch.undo()
    assert len((await client.get(f"/api/v1/timelines/{first['id']}/tasks", headers=auth)).json()['timelineTasks']) == 1
    assert len((await client.get(f"/api/v1/timelines/{other['id']}/tasks", headers=auth)).json()['timelineTasks']) == 1


async def enable_team_collaboration(project: dict) -> None:
    async with SessionLocal() as session:
        organization = await session.get(Organization, UUID(project["organization_id"]))
        assert organization is not None
        organization.plan_key = "team"
        organization.plan_source = "manual"
        await session.commit()


async def test_project_pane_preferences_are_database_backed_per_user(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    default_response = await client.get(f"/api/v1/projects/{project['id']}/preferences", headers=auth)
    assert default_response.status_code == 200
    assert default_response.json()["pane_state"] == {
        "explorer": {"pinned": False, "width": 320},
        "versions": {"pinned": False, "width": 500},
        "dbml": {"pinned": False, "width": 700, "database_id": None, "table_id": None},
    }
    assert default_response.json()["export_settings"] == {}
    assert default_response.json()["colour_presets"] == []
    assert default_response.json()["project_collaboration"] == {"live_cursors_enabled": False}
    assert default_response.json()["user_collaboration"] == {"share_cursor": False}

    pane_state = {
        "explorer": {"pinned": True, "width": 388},
        "versions": {"pinned": True, "width": 512},
        "dbml": {"pinned": True, "width": 760, "database_id": None, "table_id": None},
    }
    export_settings = {"format": "pdf", "scope": "selection", "includeProjectVersion": True}
    colour_presets = [
        {"id": "brand-primary", "name": "Brand primary", "colour": "#12ABCD"},
        {"id": "duplicate", "name": "Duplicate", "color": "#12abcd"},
        {"id": "invalid", "name": "Invalid", "colour": "blue"},
    ]
    saved = await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=auth, json={
        "pane_state": pane_state, "export_settings": export_settings, "colour_presets": colour_presets,
    })
    assert saved.status_code == 200, saved.text
    loaded = await client.get(f"/api/v1/projects/{project['id']}/preferences", headers=auth)
    assert loaded.json()["pane_state"] == pane_state
    assert loaded.json()["export_settings"] == export_settings
    assert loaded.json()["colour_presets"] == [
        {"id": "brand-primary", "name": "Brand primary", "colour": "#12abcd"},
    ]

    collaboration = await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=auth, json={
        "project_collaboration": {"live_cursors_enabled": True},
        "user_collaboration": {"share_cursor": True},
    })
    assert collaboration.status_code == 200, collaboration.text
    assert collaboration.json()["project_collaboration"] == {"live_cursors_enabled": True}
    assert collaboration.json()["user_collaboration"] == {"share_cursor": True}

    invalid = await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=auth, json={
        "pane_state": {**pane_state, "versions": {"pinned": True, "width": 40}},
    })
    assert invalid.status_code == 422

    await enable_team_collaboration(project)
    viewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "preference-viewer@example.com", "password": "strong-test-password", "display_name": "Preference Viewer",
    })
    viewer_auth = {"Authorization": f"Bearer {viewer_registration.json()['access_token']}"}
    assert (await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={
        "email": "preference-viewer@example.com", "role": "viewer",
    })).status_code == 201
    assert (await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=viewer_auth, json={
        "export_settings": {"format": "svg"},
    })).status_code == 200
    assert (await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=viewer_auth, json={
        "colour_presets": [{"name": "Not permitted", "colour": "#ffffff"}],
    })).status_code == 403
    assert (await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=viewer_auth, json={
        "user_collaboration": {"share_cursor": True},
    })).status_code == 200
    assert (await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=viewer_auth, json={
        "project_collaboration": {"live_cursors_enabled": False},
    })).status_code == 403


async def test_project_node_colour_defaults_are_validated_shared_and_editor_only(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    url = f"/api/v1/projects/{project['id']}/preferences"
    assert (await client.get(url, headers=auth)).json()["node_colour_defaults"] == {"version": 1, "kinds": {}}

    saved = await client.put(url, headers=auth, json={"node_colour_defaults": {"version": 1, "kinds": {
        "bpmnGroup": {"fill": "#ABCDEF", "fillOpacity": 1.7, "stroke": "not-a-colour", "textColor": "#123456", "extra": "#ffffff"},
        "bpmnEvent": {"fill": "#00ff00", "fillOpacity": 0.5, "textColor": "#ff0000"},
        "canvasText": {"textColor": "#222222"},
        "bpmnLane": {"fillOpacity": True},
        "unknownKind": {"fill": "#ffffff"},
    }}})
    assert saved.status_code == 200, saved.text
    expected = {"version": 1, "kinds": {
        "bpmnGroup": {"fill": "#abcdef", "fillOpacity": 1.0, "textColor": "#123456"},
        "bpmnEvent": {"fill": "#00ff00"},
        "canvasText": {"textColor": "#222222"},
    }}
    assert saved.json()["node_colour_defaults"] == expected

    await enable_team_collaboration(project)
    viewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "colour-viewer@example.com", "password": "strong-test-password", "display_name": "Colour Viewer",
    })
    viewer = {"Authorization": f"Bearer {viewer_registration.json()['access_token']}"}
    assert (await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={
        "email": "colour-viewer@example.com", "role": "viewer",
    })).status_code == 201
    shared = await client.get(url, headers=viewer)
    assert shared.status_code == 200
    assert shared.json()["node_colour_defaults"] == expected
    assert (await client.put(url, headers=viewer, json={
        "node_colour_defaults": {"kinds": {"bpmnGroup": {"fill": "#000000"}}},
    })).status_code == 403
    assert (await client.get(url, headers=auth)).json()["node_colour_defaults"] == expected

    cleared = await client.put(url, headers=auth, json={"node_colour_defaults": {"version": 1, "kinds": {}}})
    assert cleared.status_code == 200
    assert cleared.json()["node_colour_defaults"] == {"version": 1, "kinds": {}}


async def test_auth_refresh_rotation_and_concurrent_tab_recovery(client: AsyncClient):
    created = await client.post("/api/v1/auth/register", json={
        "email": "rotate@example.com", "password": "strong-test-password", "display_name": "Rotate",
    })
    assert created.status_code == 201
    assert settings.access_token_minutes == 15
    assert settings.refresh_session_hours == 3
    assert settings.effective_access_token_minutes == 12 * 60
    assert settings.effective_refresh_session_hours == 24
    access_payload = jwt.decode(created.json()["access_token"], settings.jwt_secret, algorithms=["HS256"])
    assert access_payload["exp"] - access_payload["iat"] == 12 * 60 * 60
    cookie = SimpleCookie()
    cookie.load(created.headers["set-cookie"])
    assert cookie["costruct_refresh"]["max-age"] == str(24 * 60 * 60)
    first_cookie = client.cookies.get("costruct_refresh")
    refresh_payload = jwt.decode(first_cookie, settings.jwt_secret, algorithms=["HS256"])
    assert refresh_payload["exp"] - refresh_payload["iat"] == 24 * 60 * 60
    refreshed = await client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200
    second_cookie = client.cookies.get("costruct_refresh")
    assert first_cookie != second_cookie
    client.cookies.set("costruct_refresh", first_cookie, path="/api/v1/auth")
    concurrent = await client.post("/api/v1/auth/refresh")
    assert concurrent.status_code == 200


async def test_board_operations_are_revisioned_and_idempotent(client: AsyncClient, auth: dict[str, str]):
    _, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    request_id = str(uuid4())
    payload = {
        "clientRequestId": request_id,
        "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": node_id,
            "data": {"node_type": "rect", "x": 10, "y": 20, "width": 160, "height": 80, "style": {}, "label": {"text": "Work"}, "payload": {}},
        }],
    }
    first = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json=payload)
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == 1
    repeated = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json=payload)
    assert repeated.status_code == 200
    assert repeated.json() == first.json()
    stale = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        **payload, "clientRequestId": str(uuid4()), "operations": [{"entity": "node", "action": "update", "id": node_id, "data": {"x": 25}}],
    })
    assert stale.status_code == 409
    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.json()["nodes"][0]["label"]["text"] == "Work"


async def test_board_operations_do_not_create_a_revision_for_exact_no_op_updates(
    client: AsyncClient,
    auth: dict[str, str],
):
    _, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": node_id,
            "data": {
                "node_type": "rect", "x": 10, "y": 20, "width": 160, "height": 80,
                "style": {"fill": "#ffffff"}, "label": {"text": "Work"},
                "payload": {"category": "test"},
            },
        }],
    })
    assert created.status_code == 200, created.text
    assert created.json()["revision"] == 1

    request_id = str(uuid4())
    unchanged_payload = {
        "clientRequestId": request_id,
        "baseRevision": 1,
        "operations": [{
            "entity": "node", "action": "update", "id": node_id,
            "data": {
                "x": 10,
                "payload_patch": {"set": {"category": "test"}, "unset": ["absent"]},
                "style_patch": {"set": {"fill": "#ffffff"}},
            },
        }],
    }
    unchanged = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json=unchanged_payload,
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["revision"] == 1
    assert unchanged.json()["nodes"] == []
    assert unchanged.json()["edges"] == []
    assert unchanged.json()["deletedIds"] == []

    repeated = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json=unchanged_payload,
    )
    assert repeated.status_code == 200
    assert repeated.json() == unchanged.json()

    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.status_code == 200
    assert snapshot.json()["board"]["revision"] == 1
    assert snapshot.json()["nodes"][0]["revision"] == 0

    changed = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": 1,
        "operations": [{
            "entity": "node", "action": "update", "id": node_id, "data": {"x": 11},
        }],
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()["revision"] == 2


async def test_board_operations_merge_small_canvas_object_patches_without_resending_large_payloads(client: AsyncClient, auth: dict[str, str]):
    _, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    source = "x" * 400_000
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{"entity": "node", "action": "create", "id": node_id, "data": {
            "node_type": "dbmlDatabase", "x": 10, "y": 20, "width": 800, "height": 600,
            "style": {"dbmlViewType": "logical", "obsolete": True}, "label": {"text": "Large schema"},
            "payload": {"dbmlContent": source, "dbmlAppliedContent": "saved separately", "obsolete": True},
        }}],
    })
    assert created.status_code == 200, created.text

    updated = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 1,
        "operations": [{"entity": "node", "action": "update", "id": node_id, "data": {
            "payload_patch": {"set": {"dbmlRelationshipsHidden": True}, "unset": ["obsolete"]},
            "style_patch": {"set": {"dbmlViewType": "conceptual"}, "unset": ["obsolete"]},
        }}],
    })
    assert updated.status_code == 200, updated.text
    saved = next(node for node in updated.json()["nodes"] if node["id"] == node_id)
    assert saved["payload"]["dbmlContent"] == source
    assert saved["payload"]["dbmlAppliedContent"] == "saved separately"
    assert saved["payload"]["dbmlRelationshipsHidden"] is True
    assert "obsolete" not in saved["payload"]
    assert saved["style"]["dbmlViewType"] == "conceptual"
    assert "obsolete" not in saved["style"]


async def test_board_patch_returns_realtime_project_sequence(client: AsyncClient, auth: dict[str, str]):
    _, board = await create_project_board(client, auth)

    patched = await client.patch(
        f"/api/v1/boards/{board['id']}",
        headers=auth,
        json={"camera": {"x": 120, "y": 80, "zoom": 0.75}},
    )

    assert patched.status_code == 200, patched.text
    assert patched.json()["revision"] == 1
    assert patched.json()["projectSequence"] > 0
    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert patched.json()["projectSequence"] == snapshot.json()["projectSequence"]


async def test_board_operations_accept_valid_org_chart_rewiring_and_reject_invalid_graphs(client: AsyncClient, auth: dict[str, str]):
    _, board = await create_project_board(client, auth)
    chart_id = str(uuid4())
    chief_id, operations_id, technology_id, finance_id = (str(uuid4()) for _ in range(4))
    operations_edge_id, technology_edge_id = str(uuid4()), str(uuid4())

    def role_operation(node_id: str, label: str, order: int):
        return {"entity": "node", "action": "create", "id": node_id, "data": {
            "node_type": "icon", "parent_node_id": chart_id, "x": order * 200, "y": 120,
            "width": 168, "height": 92, "style": {}, "label": {"text": label},
            "payload": {"orgChartRole": True, "orgChartId": chart_id}, "sort_order": order,
        }}

    def reporting_operation(edge_id: str, source_id: str, target_id: str, order: int):
        return {"entity": "edge", "action": "create", "id": edge_id, "data": {
            "source_node_id": source_id, "target_node_id": target_id,
            "source": {"port": "bottom"}, "target": {"port": "top"},
            "waypoints": [], "routing": "smoothstep", "style": {"orgChartReporting": True},
            "label": "", "directed": True, "rewirable": True, "sort_order": order,
        }}

    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": chart_id, "data": {
                "node_type": "container", "x": 0, "y": 0, "width": 900, "height": 520,
                "style": {}, "label": {"text": "Leadership"},
                "payload": {"orgChart": True, "orgChartId": chart_id}, "sort_order": 0,
            }},
            role_operation(chief_id, "Chief Executive", 1),
            role_operation(operations_id, "Operations", 2),
            role_operation(technology_id, "Technology", 3),
            role_operation(finance_id, "Finance", 4),
            reporting_operation(operations_edge_id, chief_id, operations_id, 5),
            reporting_operation(technology_edge_id, chief_id, technology_id, 6),
        ],
    })
    assert created.status_code == 200, created.text

    rewired = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 1,
        "operations": [{"entity": "edge", "action": "update", "id": operations_edge_id, "data": {
            "source_node_id": finance_id,
        }}],
    })
    assert rewired.status_code == 200, rewired.text

    invalid = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 2,
        "operations": [{"entity": "edge", "action": "update", "id": operations_edge_id, "data": {
            "target_node_id": technology_id,
        }}],
    })
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "org_chart_reporting_multiple_managers"
    marker_removal = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 2,
        "operations": [{"entity": "edge", "action": "update", "id": operations_edge_id, "data": {
            "style": {"stroke": "#64748b"},
        }}],
    })
    assert marker_removal.status_code == 422
    assert marker_removal.json()["detail"]["code"] == "org_chart_reporting_marker_required"
    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    saved_edge = next(item for item in snapshot.json()["edges"] if item["id"] == operations_edge_id)
    assert saved_edge["source_node_id"] == finance_id
    assert saved_edge["target_node_id"] == operations_id


@pytest.mark.parametrize(
    ("parent_sort_order", "child_sort_order"),
    [(1, 2), (2, 1)],
    ids=["parent-first", "child-first"],
)
async def test_board_can_be_duplicated_as_canvas_copies_reusing_project_items(
    client: AsyncClient,
    auth: dict[str, str],
    parent_sort_order: int,
    child_sort_order: int,
):
    project, board = await create_project_board(client, auth)
    parent_id, child_id, edge_id = str(uuid4()), str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": parent_id, "data": {
                "node_type": "container", "x": 20, "y": 30, "width": 500, "height": 300,
                "style": {"fill": "#123456"}, "label": {"text": "Group"},
                "payload": {"orgChartId": parent_id}, "sort_order": parent_sort_order,
            }},
            {"entity": "node", "action": "create", "id": child_id, "data": {
                "node_type": "role", "parent_node_id": parent_id, "x": 80, "y": 90,
                "width": 180, "height": 90, "style": {}, "label": {"text": "Architect"},
                "payload": {"orgChartId": parent_id}, "sort_order": child_sort_order,
            }},
            {"entity": "edge", "action": "create", "id": edge_id, "data": {
                "source_node_id": parent_id, "target_node_id": child_id,
                "source": {"port": "bottom"}, "target": {"port": "top"},
                "waypoints": [{"x": 120, "y": 150}], "routing": "smoothstep",
                "style": {"stroke": "#64748b"}, "label": "reports to", "directed": True,
                "sort_order": 3,
            }},
        ],
    })
    assert created.status_code == 200, created.text
    timeline = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements", headers=auth, json={
        "name": "Shared roadmap", "x": 560, "y": 40, "width": 720, "height": 320,
    })
    assert timeline.status_code == 201, timeline.text
    original = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()

    first = await client.post(f"/api/v1/boards/{board['id']}/duplicate", headers=auth)
    assert first.status_code == 201, first.text
    assert first.json()["name"] == "Plan (1)"
    second = await client.post(f"/api/v1/boards/{first.json()['id']}/duplicate", headers=auth)
    assert second.status_code == 201, second.text
    assert second.json()["name"] == "Plan (2)"

    copied = (await client.get(f"/api/v1/boards/{first.json()['id']}/snapshot", headers=auth)).json()
    assert copied["board"]["camera"] == original["board"]["camera"]
    assert copied["board"]["layers"] == original["board"]["layers"]
    assert len(copied["nodes"]) == len(original["nodes"]) == 3
    assert len(copied["edges"]) == len(original["edges"]) == 1
    assert len(copied["timelinePlacements"]) == len(original["timelinePlacements"]) == 1
    assert copied["timelinePlacements"][0]["timeline_id"] == original["timelinePlacements"][0]["timeline_id"]
    assert copied["timelinePlacements"][0]["canvas_node_id"] != original["timelinePlacements"][0]["canvas_node_id"]

    original_nodes = {node["label"]["text"]: node for node in original["nodes"]}
    copied_nodes = {node["label"]["text"]: node for node in copied["nodes"]}
    assert copied_nodes.keys() == original_nodes.keys()
    assert copied_nodes["Architect"]["id"] != original_nodes["Architect"]["id"]
    assert copied_nodes["Architect"]["model_object_id"] == original_nodes["Architect"]["model_object_id"]
    assert copied_nodes["Architect"]["parent_node_id"] == copied_nodes["Group"]["id"]
    assert copied_nodes["Architect"]["payload"]["orgChartId"] == copied_nodes["Group"]["id"]
    assert copied_nodes["Group"]["payload"]["orgChartId"] == copied_nodes["Group"]["id"]
    assert copied["edges"][0]["source_node_id"] == copied_nodes["Group"]["id"]
    assert copied["edges"][0]["target_node_id"] == copied_nodes["Architect"]["id"]
    assert copied["edges"][0]["model_object_id"] == original["edges"][0]["model_object_id"]


async def test_board_duplication_omits_edges_with_deleted_endpoints(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    live_source_id, live_target_id = uuid4(), uuid4()
    deleted_source_id, deleted_target_id = uuid4(), uuid4()
    valid_edge_id, one_ended_edge_id, dangling_edge_id = uuid4(), uuid4(), uuid4()

    operations = []
    for index, node_id in enumerate((live_source_id, live_target_id, deleted_source_id, deleted_target_id)):
        operations.append({
            "entity": "node", "action": "create", "id": str(node_id),
            "data": {
                "node_type": "icon", "x": 40 + index * 180, "y": 80,
                "width": 140, "height": 90, "style": {},
                "label": {"text": f"Node {index + 1}"}, "payload": {},
                "sort_order": index + 1,
            },
        })
    for edge_id, source_id, target_id, label in (
        (valid_edge_id, live_source_id, live_target_id, "valid"),
        (one_ended_edge_id, live_source_id, deleted_source_id, "one deleted endpoint"),
        (dangling_edge_id, deleted_source_id, deleted_target_id, "both endpoints deleted"),
    ):
        operations.append({
            "entity": "edge", "action": "create", "id": str(edge_id),
            "data": {
                "source_node_id": str(source_id), "target_node_id": str(target_id),
                "source": {}, "target": {}, "waypoints": [], "routing": "smoothstep",
                "style": {}, "label": label, "directed": True,
            },
        })
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "operations": operations,
    })
    assert created.status_code == 200, created.text

    async with SessionLocal() as session:
        deleted_at = datetime.now(timezone.utc)
        (await session.get(CanvasNode, deleted_source_id)).deleted_at = deleted_at
        (await session.get(CanvasNode, deleted_target_id)).deleted_at = deleted_at
        await session.commit()

    duplicated = await client.post(f"/api/v1/boards/{board['id']}/duplicate", headers=auth)
    assert duplicated.status_code == 201, duplicated.text
    copied = (await client.get(
        f"/api/v1/boards/{duplicated.json()['id']}/snapshot", headers=auth
    )).json()
    assert len(copied["nodes"]) == 2
    assert [edge["label"] for edge in copied["edges"]] == ["valid"]

    async with SessionLocal() as session:
        assert (await session.get(CanvasEdge, one_ended_edge_id)).deleted_at is None
        assert (await session.get(CanvasEdge, dangling_edge_id)).deleted_at is None


async def test_bpmn_board_duplication_offers_safe_modes_to_editors(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    process_id, task_id = str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": process_id, "data": {
                "node_type": "bpmnContainer", "x": 20, "y": 30, "width": 720, "height": 360,
                "style": {}, "label": {"text": "Order approval"},
                "payload": {"bpmn_kind": "container", "bpmn_process_container_id": process_id},
            }},
            {"entity": "node", "action": "create", "id": task_id, "data": {
                "node_type": "bpmnTask", "parent_node_id": process_id,
                "x": 120, "y": 140, "width": 160, "height": 90,
                "style": {}, "label": {"text": "Approve order"},
                "payload": {"bpmn_process_container_id": process_id},
            }},
        ],
    })
    assert created.status_code == 200, created.text
    original = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    original_process = next(node for node in original["nodes"] if node["id"] == process_id)

    options = await client.get(f"/api/v1/boards/{board['id']}/duplicate-options", headers=auth)
    assert options.status_code == 200, options.text
    assert options.json() == {
        "has_bpmn": True,
        "processes": [{"id": process_id, "name": "Order approval", "governed": False}],
        "modes": ["independent", "linked", "exclude"],
    }

    independent = await client.post(
        f"/api/v1/boards/{board['id']}/duplicate", headers=auth,
        json={"bpmn_mode": "independent"},
    )
    assert independent.status_code == 201, independent.text
    independent_snapshot = (await client.get(
        f"/api/v1/boards/{independent.json()['id']}/snapshot", headers=auth,
    )).json()
    independent_process = next(
        node for node in independent_snapshot["nodes"]
        if node["node_type"] == "bpmnContainer"
    )
    assert independent_process["model_object_id"] != original_process["model_object_id"]
    assert len([node for node in independent_snapshot["nodes"] if node["node_type"].startswith("bpmn")]) == 2

    linked = await client.post(
        f"/api/v1/boards/{board['id']}/duplicate", headers=auth,
        json={"bpmn_mode": "linked"},
    )
    assert linked.status_code == 201, linked.text
    linked_snapshot = (await client.get(
        f"/api/v1/boards/{linked.json()['id']}/snapshot", headers=auth,
    )).json()
    assert not [node for node in linked_snapshot["nodes"] if node["node_type"].startswith("bpmn")]
    process_link = next(node for node in linked_snapshot["nodes"] if node["payload"].get("boardReference"))
    assert process_link["payload"]["targetBoardId"] == board["id"]
    assert process_link["payload"]["contentLinks"][0]["nodeId"] == process_id

    excluded = await client.post(
        f"/api/v1/boards/{board['id']}/duplicate", headers=auth,
        json={"bpmn_mode": "exclude"},
    )
    assert excluded.status_code == 201, excluded.text
    excluded_snapshot = (await client.get(
        f"/api/v1/boards/{excluded.json()['id']}/snapshot", headers=auth,
    )).json()
    assert excluded_snapshot["nodes"] == []

    editor_registration = await client.post("/api/v1/auth/register", json={
        "email": "board-duplicate-editor@example.com",
        "password": "strong-test-password",
        "display_name": "Board Duplicate Editor",
    })
    editor_auth = {"Authorization": f"Bearer {editor_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships", headers=auth,
        json={"email": "board-duplicate-editor@example.com", "role": "editor"},
    )
    assert membership.status_code == 201, membership.text
    access = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/board/{board['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [{
            "user_id": editor_registration.json()["user"]["id"],
            "permission": "edit",
        }]},
    )
    assert access.status_code == 200, access.text
    editor_duplicate = await client.post(
        f"/api/v1/boards/{board['id']}/duplicate", headers=editor_auth,
        json={"bpmn_mode": "exclude"},
    )
    assert editor_duplicate.status_code == 201, editor_duplicate.text
    copied_for_editor = await client.get(
        f"/api/v1/boards/{editor_duplicate.json()['id']}/snapshot", headers=editor_auth,
    )
    assert copied_for_editor.status_code == 200, copied_for_editor.text
    view_only = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/board/{board['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [{
            "user_id": editor_registration.json()["user"]["id"],
            "permission": "view",
        }]},
    )
    assert view_only.status_code == 200, view_only.text
    denied = await client.post(
        f"/api/v1/boards/{board['id']}/duplicate", headers=editor_auth,
        json={"bpmn_mode": "exclude"},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "content_access_read_only"


async def test_bpmn_governance_access_protects_process_content(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    owner = (await client.get("/api/v1/auth/me", headers=auth)).json()
    editor_registration = await client.post("/api/v1/auth/register", json={
        "email": "process-editor@example.com", "password": "strong-test-password", "display_name": "Process Editor",
    })
    editor_auth = {"Authorization": f"Bearer {editor_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships", headers=auth,
        json={"email": "process-editor@example.com", "role": "editor"},
    )
    assert membership.status_code == 201, membership.text

    process_id, task_id = str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": process_id, "data": {
                "node_type": "bpmnContainer", "x": 0, "y": 0, "width": 720, "height": 360,
                "style": {}, "label": {"text": "Purchase to pay"},
                "payload": {"bpmn_kind": "container", "bpmn_financial_controls_access": {"enabled": False, "authorized_user_ids": []}},
            }},
            {"entity": "node", "action": "create", "id": task_id, "data": {
                "node_type": "bpmnTask", "parent_node_id": process_id, "x": 100, "y": 100,
                "width": 160, "height": 90, "style": {}, "label": {"text": "Approve invoice"},
                "payload": {"bpmn_process_container_id": process_id},
            }},
        ],
    })
    assert created.status_code == 200, created.text

    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    process_object_id = next(item["model_object_id"] for item in created.json()["nodes"] if item["id"] == process_id)
    process_item = next(item for item in catalogue if item["id"] == process_object_id)
    task_item = next(item for item in catalogue if item["id"] != process_object_id)
    assert process_item["bpmn_process_model_object_id"] == process_object_id
    assert task_item["bpmn_process_model_object_id"] == process_object_id

    enabled_payload = {
        "bpmn_kind": "container",
        "bpmn_financial_controls_access": {"enabled": True, "authorized_user_ids": [owner["id"]]},
    }
    protected = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": process_id, "data": {"payload": enabled_payload}}],
    })
    assert protected.status_code == 200, protected.text

    denied = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=editor_auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": protected.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"label": {"text": "Bypass approval"}}}],
    })
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "bpmn_control_access_denied"

    denied_edge = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=editor_auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": protected.json()["revision"],
        "operations": [{"entity": "edge", "action": "create", "id": str(uuid4()), "data": {
            "source_node_id": task_id, "target_node_id": task_id, "source": {}, "target": {},
            "waypoints": [], "routing": "smoothstep", "style": {"bpmnFlow": True}, "directed": True,
        }}],
    })
    assert denied_edge.status_code == 403
    assert denied_edge.json()["detail"]["code"] == "bpmn_control_access_denied"

    allowed = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": protected.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"label": {"text": "Approve and post"}}}],
    })
    assert allowed.status_code == 200, allowed.text

    cannot_manage = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=editor_auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": allowed.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": process_id, "data": {"payload": {
            **enabled_payload,
            "bpmn_financial_controls_access": {"enabled": False, "authorized_user_ids": []},
        }}}],
    })
    assert cannot_manage.status_code == 403
    assert cannot_manage.json()["detail"]["code"] == "bpmn_control_access_manage_denied"

    editor_id = editor_registration.json()["user"]["id"]
    expanded_access = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": allowed.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": process_id, "data": {"payload": {
            **enabled_payload,
            "bpmn_financial_controls_access": {"enabled": True, "authorized_user_ids": [owner["id"], editor_id]},
        }}}],
    })
    assert expanded_access.status_code == 200, expanded_access.text

    editor_allowed = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=editor_auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": expanded_access.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"label": {"text": "Editor approved"}}}],
    })
    assert editor_allowed.status_code == 200, editor_allowed.text

    removed = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": editor_allowed.json()["revision"],
        "operations": [
            {"entity": "node", "action": "delete", "id": task_id},
            {"entity": "node", "action": "delete", "id": process_id},
        ],
    })
    assert removed.status_code == 200, removed.text
    deleted_catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert next(item for item in deleted_catalogue if item["id"] == task_item["id"])["bpmn_process_model_object_id"] == process_object_id


async def test_bpmn_catalogue_graph_returns_the_complete_live_process(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    process_id, lane_id, task_id, flow_id = (str(uuid4()) for _ in range(4))
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": process_id, "data": {
                "node_type": "bpmnContainer", "x": 20, "y": 30, "width": 720, "height": 360,
                "style": {}, "label": {"text": "Order fulfilment"},
                "payload": {"bpmn_process_container_id": process_id},
            }},
            {"entity": "node", "action": "create", "id": lane_id, "data": {
                "node_type": "bpmnLane", "parent_node_id": process_id, "x": 36, "y": 78,
                "width": 688, "height": 150, "style": {}, "label": {"text": "Sales"},
                "payload": {"bpmn_process_container_id": process_id},
            }},
            {"entity": "node", "action": "create", "id": task_id, "data": {
                "node_type": "bpmnTask", "parent_node_id": lane_id, "x": 120, "y": 110,
                "width": 160, "height": 90, "style": {}, "label": {"text": "Confirm order"},
                "payload": {"bpmn_process_container_id": process_id, "bpmn_lane_id": lane_id},
            }},
            {"entity": "edge", "action": "create", "id": flow_id, "data": {
                "source_node_id": task_id, "target_node_id": task_id, "source": {"port": "right"},
                "target": {"port": "left"}, "waypoints": [], "routing": "smoothstep",
                "style": {"bpmnFlow": True}, "directed": True,
            }},
        ],
    })
    assert created.status_code == 200, created.text
    process_object_id = next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == process_id)

    response = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects/{process_object_id}/bpmn-graph",
        headers=auth,
    )

    assert response.status_code == 200, response.text
    graph = response.json()
    assert graph["source_board_id"] == board["id"]
    assert graph["process"]["id"] == process_id
    assert {node["id"] for node in graph["nodes"]} == {process_id, lane_id, task_id}
    assert [edge["id"] for edge in graph["edges"]] == [flow_id]


async def test_aesthetic_canvas_elements_remain_board_local_without_model_objects(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": node_id,
            "data": {"node_type": "container", "x": 10, "y": 20, "width": 300, "height": 200, "style": {}, "label": {"text": "Discovery"}, "payload": {}},
        }],
    })
    assert created.status_code == 200, created.text
    assert created.json()["nodes"][0]["model_object_id"] is None

    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert items == []

    updated = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{
            "entity": "node", "action": "update", "id": node_id,
            "data": {"label": {"text": "Delivery"}},
        }],
    })
    assert updated.status_code == 200, updated.text
    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert items == []

    deleted = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": updated.json()["revision"],
        "operations": [{"entity": "node", "action": "delete", "id": node_id}],
    })
    assert deleted.status_code == 200, deleted.text
    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert snapshot["nodes"] == []


async def test_ordinary_connectors_remain_board_local_without_model_objects(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    source_id, target_id, edge_id = str(uuid4()), str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": source_id, "data": {
                "node_type": "rect", "x": 10, "y": 20, "width": 160, "height": 80,
                "style": {}, "label": {"text": "Source"}, "payload": {},
            }},
            {"entity": "node", "action": "create", "id": target_id, "data": {
                "node_type": "rect", "x": 310, "y": 20, "width": 160, "height": 80,
                "style": {}, "label": {"text": "Target"}, "payload": {},
            }},
            {"entity": "edge", "action": "create", "id": edge_id, "data": {
                "source_node_id": source_id, "target_node_id": target_id,
                "source": {}, "target": {}, "waypoints": [], "routing": "straight",
                "style": {}, "label": "uses", "directed": True,
            }},
        ],
    })
    assert created.status_code == 200, created.text
    assert {node["model_object_id"] for node in created.json()["nodes"]} == {None}
    assert created.json()["edges"][0]["model_object_id"] is None
    assert (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json() == []


async def test_combined_timeline_view_is_canvas_only_and_deletes_without_touching_sources(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    first = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Governance"})).json()
    second = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Delivery"})).json()
    node_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": node_id,
            "data": {
                "node_type": "combinedTimelineView", "x": 10, "y": 20, "width": 960, "height": 480,
                "style": {}, "label": {"text": "Programme view"},
                "payload": {"liveView": True, "combinedTimelineIds": [first["id"], second["id"]], "grouping": "source"},
            },
        }],
    })
    assert created.status_code == 200, created.text
    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert {item["name"] for item in items} == {"Governance", "Delivery"}

    deleted = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{"entity": "node", "action": "delete", "id": node_id}],
    })
    assert deleted.status_code == 200, deleted.text
    assert (await client.get(f"/api/v1/timelines/{first['id']}", headers=auth)).status_code == 200
    assert (await client.get(f"/api/v1/timelines/{second['id']}", headers=auth)).status_code == 200


async def test_combined_timeline_view_creates_three_source_live_view_and_local_override(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    sources = []
    schedules = []
    for index, name in enumerate(("Product and design", "Technology delivery", "Change and rollout")):
        timeline = (await client.post("/api/v1/timelines", headers=auth, json={
            "project_id": project["id"], "name": name,
        })).json()
        lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
        task = (await client.post("/api/v1/tasks", headers=auth, json={
            "project_id": project["id"], "title": f"Workstream {index + 1}", "progress": index * 10,
        })).json()
        schedule = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"],
            "start_date": f"2026-10-0{index + 1}", "finish_date": f"2026-10-1{index + 1}",
        })).json()
        sources.append(timeline)
        schedules.append(schedule)

    created = await client.post(f"/api/v1/boards/{board['id']}/combined-timeline-views", headers=auth, json={
        "name": "PMO overview", "sourceTimelineIds": [item["id"] for item in sources], "mode": "live",
        "x": 120, "y": 300, "width": 1120, "height": 620,
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["view"]["mode"] == "live"
    assert len(body["sources"]) == 3
    assert body["node"]["payload"]["combinedViewId"] == body["view"]["id"]

    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert len(snapshot["combinedTimelineViews"]) == 1
    assert len(snapshot["combinedTimelineSources"]) == 3
    assert {item["id"] for item in snapshot["timelines"]} == {item["id"] for item in sources}

    override = await client.patch(
        f"/api/v1/combined-timeline-views/{body['view']['id']}/activities/{schedules[0]['id']}",
        headers=auth,
        json={
            "scope": "view_only", "baseRevision": body["view"]["revision"],
            "sourceRevision": schedules[0]["revision"], "title": "PMO-adjusted workstream", "startDate": "2026-10-05",
        },
    )
    assert override.status_code == 200, override.text
    assert override.json()["link"]["source_timeline_task_id"] == schedules[0]["id"]
    source_tasks = (await client.get(f"/api/v1/timelines/{sources[0]['id']}/tasks", headers=auth)).json()
    original_task_id = schedules[0]["task_id"]
    original = next(item for item in source_tasks["tasks"] if item["id"] == original_task_id)
    assert original["title"] == "Workstream 1"

    copied = await client.patch(f"/api/v1/combined-timeline-views/{body['view']['id']}", headers=auth, json={
        "baseRevision": override.json()["view"]["revision"], "mode": "copy",
    })
    assert copied.status_code == 200, copied.text
    assert copied.json()["view"]["mode"] == "copy"
    copied_snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert len(copied_snapshot["combinedTimelineActivityLinks"]) == 3

    live_again = await client.patch(f"/api/v1/combined-timeline-views/{body['view']['id']}", headers=auth, json={
        "baseRevision": copied.json()["view"]["revision"], "mode": "live",
    })
    assert live_again.status_code == 200, live_again.text
    assert live_again.json()["view"]["mode"] == "live"
    live_snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert live_snapshot["combinedTimelineActivityLinks"] == []


async def test_combined_timeline_copy_preserves_sources_and_can_update_both(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    timelines = []
    schedules = []
    for index in range(3):
        timeline = (await client.post("/api/v1/timelines", headers=auth, json={
            "project_id": project["id"], "name": f"Source {index + 1}",
        })).json()
        lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Plan"})).json()
        task = (await client.post("/api/v1/tasks", headers=auth, json={
            "project_id": project["id"], "title": f"Activity {index + 1}", "is_milestone": index == 2,
            "status": "in_progress" if index == 0 else "not_started", "progress": 35 if index == 0 else 0,
            "metadata_values": {"workstream": "technology"} if index == 0 else {},
        })).json()
        schedule = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "start_date": "2026-11-01", "finish_date": "2026-11-08",
        })).json()
        timelines.append(timeline)
        schedules.append(schedule)

    child_task = (await client.post("/api/v1/tasks", headers=auth, json={
        "project_id": project["id"], "title": "Nested delivery", "description": "Preserve hierarchy",
    })).json()
    child = (await client.post(f"/api/v1/timelines/{timelines[0]['id']}/tasks", headers=auth, json={
        "task_id": child_task["id"], "parent_id": schedules[0]["id"], "lane_id": schedules[0]["lane_id"],
        "start_date": "2026-11-03", "finish_date": "2026-11-06",
    })).json()
    dependency = await client.post(f"/api/v1/timelines/{timelines[0]['id']}/dependencies", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": (await client.get(f"/api/v1/timelines/{timelines[0]['id']}", headers=auth)).json()["revision"],
        "predecessor_id": schedules[0]["id"], "successor_id": child["id"], "dependency_type": "finish_to_start", "lag_days": 2,
    })
    assert dependency.status_code == 201, dependency.text
    assignment = await client.post(f"/api/v1/tasks/{schedules[0]['task_id']}/assignments", headers=auth, json={
        "subject_key": "platform-team", "subject_label": "Platform team", "responsibility": "responsible",
    })
    assert assignment.status_code == 201, assignment.text

    created = (await client.post(f"/api/v1/boards/{board['id']}/combined-timeline-views", headers=auth, json={
        "name": "Working PMO plan", "sourceTimelineIds": [item["id"] for item in timelines], "mode": "copy",
    })).json()
    assert created["view"]["working_timeline_id"]
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert len(snapshot["combinedTimelineActivityLinks"]) == 4
    copied_schedules = [item for item in snapshot["timelineTasks"] if item["timeline_id"] == created["view"]["working_timeline_id"]]
    assert len(copied_schedules) == 4
    parent_link = next(item for item in snapshot["combinedTimelineActivityLinks"] if item["source_timeline_task_id"] == schedules[0]["id"])
    child_link = next(item for item in snapshot["combinedTimelineActivityLinks"] if item["source_timeline_task_id"] == child["id"])
    copied_parent = next(item for item in copied_schedules if item["id"] == parent_link["copy_timeline_task_id"])
    copied_child = next(item for item in copied_schedules if item["id"] == child_link["copy_timeline_task_id"])
    assert copied_child["parent_id"] == copied_parent["id"]
    copied_parent_task = next(item for item in snapshot["tasks"] if item["id"] == copied_parent["task_id"])
    assert copied_parent_task["metadata_values"]["workstream"] == "technology"
    assert copied_parent_task["status"] == "in_progress"
    assert copied_parent_task["progress"] == 35
    assert any(item["task_id"] == copied_parent_task["id"] and item["subject_label"] == "Platform team" for item in snapshot["assignments"])
    assert any(item["timeline_id"] == created["view"]["working_timeline_id"] and item["predecessor_id"] == copied_parent["id"] and item["successor_id"] == copied_child["id"] and item["lag_days"] == 2 for item in snapshot["timelineDependencies"])

    link = snapshot["combinedTimelineActivityLinks"][0]
    updated = await client.patch(
        f"/api/v1/combined-timeline-views/{created['view']['id']}/activities/{link['copy_timeline_task_id']}",
        headers=auth,
        json={
            "scope": "view_and_source", "baseRevision": created["view"]["revision"],
            "sourceRevision": link["source_task_revision"], "title": "Aligned activity", "finishDate": "2026-11-12",
        },
    )
    assert updated.status_code == 200, updated.text
    refreshed = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    changed_link = next(item for item in refreshed["combinedTimelineActivityLinks"] if item["id"] == link["id"])
    source_schedule = next(item for item in refreshed["timelineTasks"] if item["id"] == changed_link["source_timeline_task_id"])
    copy_schedule = next(item for item in refreshed["timelineTasks"] if item["id"] == changed_link["copy_timeline_task_id"])
    assert source_schedule["finish_date"] == copy_schedule["finish_date"] == "2026-11-12"
    titles = {item["title"] for item in refreshed["tasks"] if item["id"] in {source_schedule["task_id"], copy_schedule["task_id"]}}
    assert titles == {"Aligned activity"}

    stale = await client.patch(f"/api/v1/combined-timeline-views/{created['view']['id']}", headers=auth, json={
        "baseRevision": created["view"]["revision"], "name": "Must not partially apply",
    })
    assert stale.status_code == 409
    unchanged = (await client.get(f"/api/v1/combined-timeline-views/{created['view']['id']}", headers=auth)).json()
    assert unchanged["view"]["name"] == "Working PMO plan"

    removed = await client.patch(f"/api/v1/combined-timeline-views/{created['view']['id']}", headers=auth, json={
        "baseRevision": updated.json()["view"]["revision"], "sourceTimelineIds": [timelines[1]["id"], timelines[2]["id"]],
    })
    assert removed.status_code == 200, removed.text
    after_removal = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    detached = [item for item in after_removal["combinedTimelineActivityLinks"] if item["source_timeline_id"] is None]
    assert len(detached) == 2
    assert len([item for item in after_removal["timelineTasks"] if item["timeline_id"] == created["view"]["working_timeline_id"]]) == 4

    assert (await client.delete(f"/api/v1/timelines/{timelines[1]['id']}", headers=auth)).status_code == 204
    missing_source_snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert any(item["timeline_id"] == timelines[1]["id"] for item in missing_source_snapshot["combinedTimelineSources"])


async def test_combined_timeline_copy_keeps_shared_activity_names_and_reports_every_impacted_timeline(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    timelines = [
        (await client.post("/api/v1/timelines", headers=auth, json={
            "project_id": project["id"], "name": name,
        })).json()
        for name in ("Product delivery", "Technology delivery")
    ]
    lanes = [
        (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
        for timeline in timelines
    ]
    task = (await client.post("/api/v1/tasks", headers=auth, json={
        "project_id": project["id"], "title": "Shared launch milestone", "is_milestone": True,
    })).json()
    schedules = [
        (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"],
            "start_date": "2026-12-12", "finish_date": "2026-12-12",
        })).json()
        for timeline, lane in zip(timelines, lanes, strict=True)
    ]
    created = (await client.post(f"/api/v1/boards/{board['id']}/combined-timeline-views", headers=auth, json={
        "name": "Shared activity PMO copy", "sourceTimelineIds": [item["id"] for item in timelines], "mode": "copy",
    })).json()
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    copied_schedule_ids = {
        item["copy_timeline_task_id"] for item in snapshot["combinedTimelineActivityLinks"]
    }
    copied_task_ids = {
        item["task_id"] for item in snapshot["timelineTasks"] if item["id"] in copied_schedule_ids
    }
    assert len(copied_task_ids) == 2
    assert {item["title"] for item in snapshot["tasks"] if item["id"] in copied_task_ids} == {"Shared launch milestone"}

    link = next(item for item in snapshot["combinedTimelineActivityLinks"] if item["source_timeline_task_id"] == schedules[0]["id"])
    updated = await client.patch(
        f"/api/v1/combined-timeline-views/{created['view']['id']}/activities/{link['copy_timeline_task_id']}",
        headers=auth,
        json={
            "scope": "view_and_source", "baseRevision": created["view"]["revision"],
            "sourceRevision": link["source_task_revision"], "title": "Shared launch approved",
        },
    )
    assert updated.status_code == 200, updated.text
    assert set(updated.json()["affectedTimelineNames"]) == {"Product delivery", "Technology delivery"}


async def test_combined_timeline_views_require_edit_access(client: AsyncClient, auth: dict[str, str]):
    from app.models import User
    from app.security import create_access_token

    project, board = await create_project_board(client, auth)
    sources = [
        (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": name})).json()
        for name in ("Product", "Delivery")
    ]
    created = (await client.post(f"/api/v1/boards/{board['id']}/combined-timeline-views", headers=auth, json={
        "name": "Governed PMO view", "sourceTimelineIds": [item["id"] for item in sources], "mode": "live",
    })).json()
    async with SessionLocal() as session:
        viewer_user = User(email="pmo-viewer@example.com", display_name="PMO viewer", password_hash="unused-test-password")
        session.add(viewer_user)
        await session.commit()
        viewer = {"Authorization": f"Bearer {create_access_token(viewer_user.id)}"}
    membership = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={
        "email": "pmo-viewer@example.com", "role": "viewer",
    })
    assert membership.status_code == 201, membership.text

    assert (await client.get(f"/api/v1/combined-timeline-views/{created['view']['id']}", headers=viewer)).status_code == 200
    denied_create = await client.post(f"/api/v1/boards/{board['id']}/combined-timeline-views", headers=viewer, json={
        "name": "Denied", "sourceTimelineIds": [item["id"] for item in sources], "mode": "live",
    })
    assert denied_create.status_code == 403
    denied_edit = await client.patch(f"/api/v1/combined-timeline-views/{created['view']['id']}", headers=viewer, json={
        "baseRevision": created["view"]["revision"], "name": "Denied",
    })
    assert denied_edit.status_code == 403




async def test_combined_timeline_display_preferences_and_timeline_rename_are_scoped(
    client: AsyncClient, auth: dict[str, str]
):
    from app.models import User
    from app.security import create_access_token

    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    second_board = (await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Linked plan",
    })).json()
    sources = [
        (await client.post("/api/v1/timelines", headers=auth, json={
            "project_id": project["id"], "name": name,
            "range_start": "2026-01-01", "range_end": "2026-12-31",
        })).json()
        for name in ("Product", "Delivery")
    ]
    lane = (await client.post(f"/api/v1/timelines/{sources[0]['id']}/lanes", headers=auth, json={"label": "Plan"})).json()
    source_task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Discovery"})).json()
    source_schedule = (await client.post(f"/api/v1/timelines/{sources[0]['id']}/tasks", headers=auth, json={
        "task_id": source_task["id"], "lane_id": lane["id"], "start_date": "2026-03-01", "finish_date": "2026-04-01",
    })).json()
    for target_board in (board, second_board):
        placed = await client.post(
            f"/api/v1/boards/{target_board['id']}/timeline-placements/{sources[0]['id']}",
            headers=auth, json={},
        )
        assert placed.status_code == 201, placed.text

    created = (await client.post(
        f"/api/v1/boards/{board['id']}/combined-timeline-views", headers=auth,
        json={"name": "Portfolio", "sourceTimelineIds": [item["id"] for item in sources], "mode": "live"},
    )).json()
    view_id = created["view"]["id"]
    local_override = await client.patch(
        f"/api/v1/combined-timeline-views/{view_id}/activities/{source_schedule['id']}", headers=auth,
        json={"scope": "view_only", "baseRevision": created["view"]["revision"], "sourceRevision": source_schedule["revision"], "title": "Discovery · PMO"},
    )
    assert local_override.status_code == 200, local_override.text
    defaults = (await client.get(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=auth)).json()
    assert defaults["hierarchyFilter"] == "level:1"
    assert defaults["gridFrequency"] == "auto"
    assert defaults["visibleRangeStart"] is None

    async with SessionLocal() as session:
        viewer_user = User(email="combined-preference-viewer@example.com", display_name="Preference viewer", **({"password_hash": "unused-test-password"} if hasattr(User, "password_hash") else {}))
        session.add(viewer_user)
        await session.commit()
        viewer = {"Authorization": f"Bearer {create_access_token(viewer_user.id)}"}
    membership = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={
        "email": "combined-preference-viewer@example.com", "role": "viewer",
    })
    assert membership.status_code == 201, membership.text
    source_preferences_before = (await client.get(f"/api/v1/timelines/{sources[0]['id']}/preferences", headers=auth)).json()

    for payload in (
        {"scope": "personal", "setting": "hierarchy", "value": "level:3"},
        {"scope": "personal", "setting": "grid", "value": "daily"},
        {"scope": "personal", "setting": "date_range", "start": "2026-03-01", "finish": "2026-06-30"},
    ):
        saved = await client.put(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=viewer, json=payload)
        assert saved.status_code == 200, saved.text
    owner_after_personal = (await client.get(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=auth)).json()
    assert owner_after_personal["hierarchyFilter"] == "level:1"
    assert owner_after_personal["gridFrequency"] == "auto"
    invalid_range = await client.put(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=viewer, json={
        "scope": "personal", "setting": "date_range", "start": "2026-08-01", "finish": "2026-07-31",
    })
    assert invalid_range.status_code == 422
    unchanged_after_invalid = (await client.get(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=viewer)).json()
    assert unchanged_after_invalid["visibleRangeStart"] == "2026-03-01"
    assert unchanged_after_invalid["visibleRangeEnd"] == "2026-06-30"
    denied = await client.put(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=viewer, json={
        "scope": "project", "setting": "grid", "value": "monthly", "baseRevision": defaults["revision"],
    })
    assert denied.status_code == 403

    shared_grid = await client.put(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=auth, json={
        "scope": "project", "setting": "grid", "value": "monthly", "baseRevision": defaults["revision"],
    })
    assert shared_grid.status_code == 200, shared_grid.text
    shared_grid_body = shared_grid.json()
    viewer_after = (await client.get(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=viewer)).json()
    assert viewer_after["gridFrequency"] == "monthly"
    assert viewer_after["personalOverrides"]["grid"] is False
    assert viewer_after["hierarchyFilter"] == "level:3"
    assert viewer_after["visibleRangeStart"] == "2026-03-01"

    shared_range = await client.put(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=auth, json={
        "scope": "project", "setting": "date_range", "start": "2026-02-01", "finish": "2026-11-30",
        "baseRevision": shared_grid_body["preference"]["revision"],
    })
    assert shared_range.status_code == 200, shared_range.text
    viewer_after_range = (await client.get(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=viewer)).json()
    assert viewer_after_range["visibleRangeStart"] == "2026-02-01"
    assert viewer_after_range["personalOverrides"]["dateRange"] is False
    unchanged_source = (await client.get(f"/api/v1/timelines/{sources[0]['id']}", headers=auth)).json()
    assert unchanged_source["range_start"] == "2026-01-01"
    assert unchanged_source["range_end"] == "2026-12-31"
    assert (await client.get(f"/api/v1/timelines/{sources[0]['id']}/preferences", headers=auth)).json() == source_preferences_before

    stale = await client.put(f"/api/v1/combined-timeline-views/{view_id}/preferences", headers=auth, json={
        "scope": "project", "setting": "hierarchy", "value": "all", "baseRevision": defaults["revision"],
    })
    assert stale.status_code == 409

    renamed = await client.patch(f"/api/v1/timelines/{sources[0]['id']}", headers=auth, json={"name": "Product delivery"})
    assert renamed.status_code == 200, renamed.text
    for target_board in (board, second_board):
        snapshot = (await client.get(f"/api/v1/boards/{target_board['id']}/snapshot", headers=auth)).json()
        placement = next(item for item in snapshot["nodes"] if item["node_type"] == "timeline")
        assert placement["label"]["text"] == "Product delivery"
        if target_board["id"] == board["id"]:
            source = next(item for item in snapshot["combinedTimelineSources"] if item["timeline_id"] == sources[0]["id"])
            assert source["timeline_name"] == "Product delivery"
            link = next(item for item in snapshot["combinedTimelineActivityLinks"] if item["source_timeline_id"] == sources[0]["id"])
            assert link["source_timeline_name"] == "Product delivery"
    objects = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    renamed_object = next(item for item in objects if item["id"] == sources[0]["model_object_id"])
    assert renamed_object["name"] == "Product delivery"


async def test_stock_canvas_item_remains_a_canvas_annotation(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": str(uuid4()),
            "data": {
                "node_type": "icon", "x": 120, "y": 80, "width": 120, "height": 94,
                "style": {}, "label": {"text": "Database"},
                "payload": {
                    "icon": "▤", "stockItemKey": "database",
                    "stockItemCategory": "Data & storage", "canvasStockItem": True,
                },
            },
        }],
    })
    assert created.status_code == 200, created.text

    node = created.json()["nodes"][0]
    assert node["model_object_id"] is None
    assert node["node_semantics"] == "canvas_annotation"
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert [item["id"] for item in snapshot["stockCanvasItems"]] == [node["id"]]
    assert snapshot["modelObjectPlacements"] == []
    assert (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json() == []


async def test_legacy_stock_hybrids_are_reported_and_require_explicit_migration(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    reusable = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Provider Hypervisor", "object_type": "item", "icon": "◆",
    })).json()
    placement_id, decoration_id = uuid4(), uuid4()
    async with SessionLocal() as session:
        for node_id in (placement_id, decoration_id):
            session.add(CanvasNode(
                id=node_id,
                board_id=UUID(board["id"]),
                model_object_id=UUID(reusable["id"]),
                node_type="icon",
                label={"text": "Provider Hypervisor"},
                payload={"canvasStockItem": True, "icon": "◆"},
            ))
        await session.commit()

    before = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert {item["id"] for item in before["invalidHybridNodes"]} == {str(placement_id), str(decoration_id)}
    assert before["modelObjectPlacements"] == []

    migrated = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "update", "id": str(placement_id), "data": {
                "payload": {"modelObjectReference": True, "modelObjectType": "item", "icon": "◆"},
            }},
            {"entity": "node", "action": "update", "id": str(decoration_id), "data": {
                "model_object_id": None,
                "payload": {"canvasStockItem": True, "canvasAnnotation": True, "icon": "◆"},
            }},
        ],
    })
    assert migrated.status_code == 200, migrated.text
    after = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert {item["id"] for item in after["modelObjectPlacements"]} == {str(placement_id)}
    assert {item["id"] for item in after["stockCanvasItems"]} == {str(decoration_id)}
    assert after["invalidHybridNodes"] == []


async def test_model_objects_can_have_repeated_independent_canvas_references(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    reusable = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "System 1", "object_type": "item", "icon": "◆",
    })).json()
    model_object_id = reusable["id"]
    original_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": original_id,
            "data": {
                "node_type": "icon", "x": 40, "y": 40, "width": 120, "height": 94,
                "model_object_id": model_object_id,
                "style": {}, "label": {"text": "System 1"},
                "payload": {"modelObjectReference": True, "modelObjectType": "item", "icon": "◆"},
            },
        }],
    })
    assert created.status_code == 200, created.text
    assert created.json()["nodes"][0]["model_object_id"] == model_object_id

    reference_ids = [str(uuid4()), str(uuid4())]
    references = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{
            "entity": "node", "action": "create", "id": node_id,
            "data": {
                "model_object_id": model_object_id,
                "node_type": "icon", "x": 240 + index * 180, "y": 160, "width": 150, "height": 100,
                "style": {"fill": "#101c2d"}, "label": {"text": "System 1"},
                "payload": {"modelObjectReference": True, "modelObjectType": "item", "icon": "◆"},
            },
        } for index, node_id in enumerate(reference_ids)],
    })
    assert references.status_code == 200, references.text
    assert {node["model_object_id"] for node in references.json()["nodes"]} == {model_object_id}
    first_snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert [node["model_object_id"] for node in first_snapshot["nodes"]].count(model_object_id) == 3

    renamed_reference = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": references.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": reference_ids[0], "data": {"label": {"text": "Local caption"}}}],
    })
    assert renamed_reference.status_code == 200, renamed_reference.text
    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert next(item for item in catalogue if item["id"] == model_object_id)["name"] == "System 1"

    deleted_original = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": renamed_reference.json()["revision"],
        "operations": [{"entity": "node", "action": "delete", "id": original_id}],
    })
    assert deleted_original.status_code == 200, deleted_original.text
    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert model_object_id in {item["id"] for item in catalogue}

    second_board_response = await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Architecture"})
    assert second_board_response.status_code == 201, second_board_response.text
    second_board = second_board_response.json()
    cross_board = await client.post(f"/api/v1/boards/{second_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": str(uuid4()),
            "data": {
                "model_object_id": model_object_id,
                "node_type": "icon", "x": 100, "y": 100, "width": 150, "height": 100,
                "style": {}, "label": {"text": "System 1"}, "payload": {"modelObjectReference": True},
            },
        }],
    })
    assert cross_board.status_code == 200, cross_board.text
    assert cross_board.json()["nodes"][0]["model_object_id"] == model_object_id


async def test_canvas_reference_can_change_item_without_replacing_node_or_edges(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    original = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Original item", "object_type": "item",
    })).json()
    replacement = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Replacement item", "object_type": "item",
    })).json()
    reference_id, neighbour_id, edge_id = str(uuid4()), str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": reference_id, "data": {
                "model_object_id": original["id"], "node_type": "icon", "x": 40, "y": 40,
                "width": 150, "height": 100, "style": {}, "label": {"text": "Original item"},
                "payload": {"modelObjectReference": True, "modelObjectType": "item"},
            }},
            {"entity": "node", "action": "create", "id": neighbour_id, "data": {
                "node_type": "rect", "x": 280, "y": 40, "width": 150, "height": 100,
                "style": {}, "label": {"text": "Neighbour"}, "payload": {},
            }},
            {"entity": "edge", "action": "create", "id": edge_id, "data": {
                "source_node_id": reference_id, "target_node_id": neighbour_id,
                "source": {}, "target": {}, "waypoints": [], "routing": "straight",
                "style": {}, "label": "connected", "directed": True,
            }},
        ],
    })
    assert created.status_code == 200, created.text

    changed = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": reference_id, "data": {
            "model_object_id": replacement["id"], "node_type": "icon",
            "label": {"text": "Replacement item"},
            "payload": {"modelObjectReference": True, "modelObjectType": "item"},
        }}],
    })
    assert changed.status_code == 200, changed.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    changed_node = next(node for node in snapshot["nodes"] if node["id"] == reference_id)
    assert changed_node["model_object_id"] == replacement["id"]
    assert changed_node["label"]["text"] == "Replacement item"
    assert len(snapshot["nodes"]) == 2
    assert [(edge["id"], edge["source_node_id"], edge["target_node_id"]) for edge in snapshot["edges"]] == [
        (edge_id, reference_id, neighbour_id),
    ]


async def test_explorer_resource_details_and_item_edits_apply_across_project(client: AsyncClient, auth: dict[str, str]):
    project, first_board = await create_project_board(client, auth)
    second_board = (await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Delivery",
    })).json()
    original_id = str(uuid4())
    reusable = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Core system", "object_type": "item", "icon": "◆",
    })).json()
    object_id = reusable["id"]
    original = await client.post(f"/api/v1/boards/{first_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{"entity": "node", "action": "create", "id": original_id, "data": {
            "model_object_id": object_id, "node_type": "icon", "x": 20, "y": 20, "width": 120, "height": 94,
            "style": {}, "label": {"text": "Core system"},
            "payload": {"modelObjectReference": True, "modelObjectType": "item"},
        }}],
    })
    assert original.status_code == 200, original.text
    assert original.json()["nodes"][0]["model_object_id"] == object_id
    reference_id = str(uuid4())
    reference = await client.post(f"/api/v1/boards/{second_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{"entity": "node", "action": "create", "id": reference_id, "data": {
            "model_object_id": object_id, "node_type": "icon", "x": 40, "y": 40,
            "width": 150, "height": 100, "style": {}, "label": {"text": "Local caption"},
            "payload": {"modelObjectReference": True},
        }}],
    })
    assert reference.status_code == 200, reference.text

    details = await client.get(f"/api/v1/projects/{project['id']}/model-objects/{object_id}/details", headers=auth)
    assert details.status_code == 200, details.text
    assert {key: details.json()[key] for key in ("id", "name", "resource_type", "usage_count")} == {
        "id": object_id, "name": "Core system", "resource_type": "item", "usage_count": 2,
    }
    assert {placement["canvas_node_id"] for placement in details.json()["placements"]} == {original_id, reference_id}
    assert {placement["link_type"] for placement in details.json()["placements"]} == {"primary"}
    board_details = await client.get(f"/api/v1/boards/{first_board['id']}/details", headers=auth)
    assert board_details.json()["usage_count"] == 1

    renamed = await client.patch(f"/api/v1/projects/{project['id']}/model-objects/{object_id}", headers=auth, json={
        "name": "Platform", "icon": "★", "node_shape": "circle",
        "fill_color": "#112233", "border_color": "#445566", "text_color": "#DDEEFF",
    })
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Platform"
    for board, node_id, expected_label in [
        (first_board, original_id, "Platform"),
        (second_board, reference_id, "Local caption"),
    ]:
        snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
        node = next(node for node in snapshot["nodes"] if node["id"] == node_id)
        assert node["label"]["text"] == expected_label
        assert node["payload"]["icon"] == "★"
        assert node["payload"]["nodeShape"] == "circle"
        assert node["style"]["fill"] == "#112233"
        assert node["style"]["stroke"] == "#445566"
        assert node["style"]["textColor"] == "#ddeeff"

    deleted = await client.delete(f"/api/v1/projects/{project['id']}/model-objects/{object_id}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    assert (await client.get(f"/api/v1/projects/{project['id']}/model-objects/{object_id}/details", headers=auth)).status_code == 404
    for board in (first_board, second_board):
        snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
        assert object_id not in {node["model_object_id"] for node in snapshot["nodes"]}


async def test_bpmn_source_links_are_persisted_located_renamed_and_unlinked(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    source = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Treasury", "object_type": "item", "icon": "◆",
    })).json()
    process_id, pool_id, lane_id, task_id = (str(uuid4()) for _ in range(4))
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": process_id, "data": {
                "node_type": "bpmnContainer", "x": 0, "y": 0, "width": 900, "height": 500,
                "style": {}, "label": {"text": "Payments"}, "payload": {"bpmn_process_container_id": process_id},
            }},
            {"entity": "node", "action": "create", "id": pool_id, "data": {
                "node_type": "bpmnPool", "parent_node_id": process_id, "x": 24, "y": 60, "width": 850, "height": 350,
                "style": {}, "label": {"text": "Finance"}, "payload": {"bpmn_process_container_id": process_id},
            }},
            {"entity": "node", "action": "create", "id": lane_id, "data": {
                "source_model_object_id": source["id"], "node_type": "bpmnLane", "parent_node_id": pool_id,
                "x": 40, "y": 110, "width": 818, "height": 150, "style": {}, "label": {"text": "Treasury"},
                "payload": {"bpmn_process_container_id": process_id},
            }},
            {"entity": "node", "action": "create", "id": task_id, "data": {
                "source_model_object_id": source["id"], "node_type": "bpmnTask", "parent_node_id": lane_id,
                "x": 150, "y": 140, "width": 160, "height": 90, "style": {}, "label": {"text": "Custom approval"},
                "payload": {"bpmn_process_container_id": process_id, "bpmn_lane_id": lane_id},
            }},
        ],
    })
    assert created.status_code == 200, created.text
    linked = {node["id"]: node for node in created.json()["nodes"] if node["id"] in {lane_id, task_id}}
    assert all(node["source_model_object_id"] == source["id"] for node in linked.values())
    assert all("sourceModelObjectId" not in node["payload"] for node in linked.values())

    unlinked = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"source_model_object_id": None}}],
    })
    assert unlinked.status_code == 200, unlinked.text
    assert next(node for node in unlinked.json()["nodes"] if node["id"] == task_id)["source_model_object_id"] is None
    relinked = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": unlinked.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"source_model_object_id": source["id"]}}],
    })
    assert relinked.status_code == 200, relinked.text
    assert next(node for node in relinked.json()["nodes"] if node["id"] == task_id)["source_model_object_id"] == source["id"]

    invalid_container_link = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": relinked.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": process_id, "data": {"source_model_object_id": source["id"]}}],
    })
    assert invalid_container_link.status_code == 422
    assert invalid_container_link.json()["detail"]["code"] == "invalid_bpmn_source_reference"
    missing_source = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": relinked.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"source_model_object_id": str(uuid4())}}],
    })
    assert missing_source.status_code == 422
    assert missing_source.json()["detail"]["code"] == "invalid_bpmn_source_reference"
    await enable_team_collaboration(project)
    other_project, _ = await create_project_board(client, auth)
    foreign_source = (await client.post(f"/api/v1/projects/{other_project['id']}/model-objects", headers=auth, json={
        "name": "Foreign source", "object_type": "item", "icon": "◆",
    })).json()
    cross_project_source = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": relinked.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"source_model_object_id": foreign_source["id"]}}],
    })
    assert cross_project_source.status_code == 422
    assert cross_project_source.json()["detail"]["code"] == "invalid_bpmn_source_reference"

    details = await client.get(f"/api/v1/projects/{project['id']}/model-objects/{source['id']}/details", headers=auth)
    assert details.status_code == 200, details.text
    assert details.json()["usage_count"] == 2
    placements = {placement["canvas_node_id"]: placement for placement in details.json()["placements"]}
    assert placements[lane_id] == {
        "board_id": board["id"], "board_name": "Plan", "canvas_node_id": lane_id,
        "node_type": "bpmnLane", "label": "Treasury", "link_type": "bpmn_source",
        "process_id": process_id, "process_name": "Payments", "pool_id": pool_id,
        "pool_name": "Finance", "lane_id": lane_id, "lane_name": "Treasury",
    }
    assert placements[task_id]["lane_id"] == lane_id
    assert placements[task_id]["pool_id"] == pool_id
    assert placements[task_id]["process_id"] == process_id
    user_id = UUID((await client.get("/api/v1/auth/me", headers=auth)).json()["id"])
    mcp_result = await list_model_objects(UUID(project["id"]), query="Treasury", detail="full", limit=10, user_id=user_id)
    mcp_source = next(item for item in mcp_result["items"] if item["id"] == source["id"])
    assert mcp_source["usage_count"] == 2
    assert {placement["canvas_node_id"] for placement in mcp_source["placements"]} == {lane_id, task_id}

    renamed = await client.patch(f"/api/v1/projects/{project['id']}/model-objects/{source['id']}", headers=auth, json={"name": "Group Treasury"})
    assert renamed.status_code == 200, renamed.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    renamed_nodes = {node["id"]: node for node in snapshot["nodes"]}
    assert renamed_nodes[lane_id]["label"]["text"] == "Group Treasury"
    assert renamed_nodes[task_id]["label"]["text"] == "Custom approval"

    deleted = await client.delete(f"/api/v1/projects/{project['id']}/model-objects/{source['id']}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    surviving = {node["id"]: node for node in snapshot["nodes"]}
    assert surviving[lane_id]["source_model_object_id"] is None
    assert surviving[lane_id]["label"]["text"] == "Group Treasury"
    assert surviving[task_id]["source_model_object_id"] is None
    assert surviving[task_id]["label"]["text"] == "Custom approval"


async def test_project_user_details_edits_and_deletes_update_canvas_references(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    registered = await client.post("/api/v1/auth/register", json={
        "email": "resource-user@example.com", "password": "strong-test-password", "display_name": "Resource User",
    })
    user_id = registered.json()["user"]["id"]
    membership = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={
        "email": "resource-user@example.com", "role": "viewer",
    })
    assert membership.status_code == 201, membership.text
    node_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{"entity": "node", "action": "create", "id": node_id, "data": {
            "node_type": "icon", "x": 20, "y": 20, "width": 150, "height": 100,
            "style": {}, "label": {"text": "Resource User"},
            "payload": {"projectUserReference": True, "projectUserId": user_id, "projectUserRole": "viewer"},
        }}],
    })
    assert created.status_code == 200, created.text

    details = await client.get(f"/api/v1/projects/{project['id']}/memberships/users/{user_id}/details", headers=auth)
    assert details.json()["usage_count"] == 1
    changed = await client.patch(f"/api/v1/projects/{project['id']}/memberships/{membership.json()['id']}", headers=auth, json={"role": "editor"})
    assert changed.status_code == 200, changed.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert next(node for node in snapshot["nodes"] if node["id"] == node_id)["payload"]["projectUserRole"] == "editor"

    removed = await client.delete(f"/api/v1/projects/{project['id']}/memberships/{membership.json()['id']}", headers=auth)
    assert removed.status_code == 204, removed.text
    assert (await client.get(f"/api/v1/projects/{project['id']}/memberships/users/{user_id}/details", headers=auth)).status_code == 404
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert node_id not in {node["id"] for node in snapshot["nodes"]}


async def test_reusable_item_can_be_created_with_default_canvas_appearance(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    response = await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "  Customer platform  ",
        "icon": "★",
        "node_shape": "circle",
        "fill_color": "#112233",
        "border_color": "#445566",
        "text_color": "#DDEEFF",
    })

    assert response.status_code == 201, response.text
    item = response.json()
    assert item["name"] == "Customer platform"
    assert item["object_type"] == "item"
    assert "board_id" not in item
    assert item["metadata_values"] == {
        "glyph": "★",
        "node_shape": "circle",
        "node_fill_color": "#112233",
        "node_border_color": "#445566",
        "node_text_color": "#ddeeff",
    }
    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert [candidate["id"] for candidate in catalogue] == [item["id"]]


async def test_reusable_role_uses_the_existing_model_object_catalogue(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    response = await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Operations Lead", "object_type": "role", "icon": "OL",
        "node_shape": "rounded_rectangle", "fill_color": "#12303a",
        "border_color": "#67e8f9", "text_color": "#e2e8f0",
    })

    assert response.status_code == 201, response.text
    assert response.json()["object_type"] == "role"
    invalid = await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Legacy concept", "object_type": "concept", "icon": "LC",
    })
    assert invalid.status_code == 422
    unused_group = await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Unused group", "object_type": "roleGroup", "icon": "RG",
    })
    assert unused_group.status_code == 422


async def test_reusable_item_can_be_duplicated_as_an_independent_catalogue_item(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    original = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Customer platform",
        "icon": "★",
        "node_shape": "circle",
        "fill_color": "#112233",
        "border_color": "#445566",
        "text_color": "#ddeeff",
    })).json()

    first = await client.post(
        f"/api/v1/projects/{project['id']}/model-objects/{original['id']}/duplicate", headers=auth,
    )
    second = await client.post(
        f"/api/v1/projects/{project['id']}/model-objects/{original['id']}/duplicate", headers=auth,
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["id"] != original["id"]
    assert first.json()["name"] == "Customer platform (Copy)"
    assert second.json()["name"] == "Customer platform (Copy) (1)"
    assert first.json()["metadata_values"] == original["metadata_values"]


async def test_item_folders_are_crud_and_connections_are_excluded_from_explorer(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    reusable = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Scope", "object_type": "item", "icon": "◆",
    })).json()
    object_id = reusable["id"]
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {
                "entity": "node", "action": "create", "id": str(uuid4()),
                "data": {
                    "model_object_id": object_id,
                    "node_type": "icon", "x": 10, "y": 20, "width": 120, "height": 94,
                    "style": {}, "label": {"text": "Scope"},
                    "payload": {"modelObjectReference": True, "modelObjectType": "item", "icon": "◆"},
                },
            },
            {
                "entity": "edge", "action": "create", "id": str(uuid4()),
                "data": {"source_node_id": None, "target_node_id": None, "label": "Visual link", "directed": True, "style": {}, "routing": "straight", "waypoints": []},
            },
        ],
    })
    assert created.status_code == 200, created.text
    assert created.json()["nodes"][0]["model_object_id"] == object_id

    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert {item["id"] for item in items} == {object_id}
    assert items[0]["folder_id"] is None

    folder_response = await client.post(
        f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth, json={"name": "  Delivery  "},
    )
    assert folder_response.status_code == 201, folder_response.text
    folder = folder_response.json()
    assert folder["name"] == "Delivery"

    duplicate = await client.post(
        f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth, json={"name": "Delivery"},
    )
    assert duplicate.status_code == 409

    moved = await client.patch(
        f"/api/v1/projects/{project['id']}/model-objects/{object_id}", headers=auth, json={"folder_id": folder["id"]},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["folder_id"] == folder["id"]
    foldered_items = (await client.get(
        f"/api/v1/projects/{project['id']}/model-objects?foldered_only=true", headers=auth,
    )).json()
    assert [item["id"] for item in foldered_items] == [object_id]

    renamed = await client.patch(
        f"/api/v1/projects/{project['id']}/model-object-folders/{folder['id']}", headers=auth, json={"name": "Build"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Build"
    folders = (await client.get(f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth)).json()
    assert [item["name"] for item in folders] == ["Build"]

    deleted = await client.delete(f"/api/v1/projects/{project['id']}/model-object-folders/{folder['id']}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert items[0]["folder_id"] is None
    assert (await client.get(
        f"/api/v1/projects/{project['id']}/model-objects?foldered_only=true", headers=auth,
    )).json() == []
    assert (await client.get(f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth)).json() == []


async def test_model_object_search_ranks_an_exact_name_before_the_result_limit(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    exact = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Paylocity (1)", "object_type": "role", "icon": "P",
    })).json()
    for index in range(8):
        response = await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
            "name": f"Paylocity (1) activity {index + 1}", "object_type": "item", "icon": "P",
        })
        assert response.status_code == 201, response.text

    results = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects?query=paylocity%20%281%29&limit=8", headers=auth,
    )

    assert results.status_code == 200, results.text
    assert results.json()[0]["id"] == exact["id"]
    assert len(results.json()) == 8


async def test_board_folders_can_be_created_from_the_explorer(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    created = await client.post(
        f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "  Delivery  "},
    )
    assert created.status_code == 201, created.text
    folder = created.json()
    assert folder["name"] == "Delivery"
    assert folder["parent_folder_id"] is None
    assert folder["sort_order"] == 0

    duplicate = await client.post(
        f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "Delivery"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "folder_name_exists"

    folders = (await client.get(f"/api/v1/projects/{project['id']}/board-folders", headers=auth)).json()
    assert [(item["id"], item["name"]) for item in folders] == [(folder["id"], "Delivery")]

    child = (await client.post(
        f"/api/v1/projects/{project['id']}/board-folders", headers=auth,
        json={"name": "Current", "parent_folder_id": folder["id"]},
    )).json()
    grandchild = (await client.post(
        f"/api/v1/projects/{project['id']}/board-folders", headers=auth,
        json={"name": "Nested", "parent_folder_id": child["id"]},
    )).json()
    cycle = await client.patch(
        f"/api/v1/projects/{project['id']}/board-folders/{child['id']}", headers=auth,
        json={"parent_folder_id": grandchild["id"]},
    )
    assert cycle.status_code == 422
    assert cycle.json()["detail"]["code"] == "folder_cycle"
    updated = await client.patch(
        f"/api/v1/projects/{project['id']}/board-folders/{child['id']}", headers=auth,
        json={"name": "Archive", "parent_folder_id": None},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Archive"
    assert updated.json()["parent_folder_id"] is None


async def test_item_folders_support_nested_moves_and_both_delete_modes(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)

    async def create_folder(name: str, parent_folder_id: str | None = None) -> dict:
        response = await client.post(
            f"/api/v1/projects/{project['id']}/model-object-folders",
            headers=auth,
            json={"name": name, "parent_folder_id": parent_folder_id},
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def create_item(name: str, folder_id: str) -> dict:
        response = await client.post(
            f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={"name": name},
        )
        assert response.status_code == 201, response.text
        item = response.json()
        moved = await client.patch(
            f"/api/v1/projects/{project['id']}/model-objects/{item['id']}", headers=auth, json={"folder_id": folder_id},
        )
        assert moved.status_code == 200, moved.text
        return moved.json()

    root = await create_folder("Root")
    child = await create_folder("Child", root["id"])
    grandchild = await create_folder("Grandchild", child["id"])
    child_item = await create_item("Child item", child["id"])
    grandchild_item = await create_item("Grandchild item", grandchild["id"])

    cycle = await client.patch(
        f"/api/v1/projects/{project['id']}/model-object-folders/{root['id']}",
        headers=auth,
        json={"parent_folder_id": grandchild["id"]},
    )
    assert cycle.status_code == 422
    assert cycle.json()["detail"]["code"] == "folder_cycle"

    removed_only = await client.delete(
        f"/api/v1/projects/{project['id']}/model-object-folders/{child['id']}?recursive=false", headers=auth,
    )
    assert removed_only.status_code == 204, removed_only.text
    folders = (await client.get(
        f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth,
    )).json()
    folders_by_id = {folder["id"]: folder for folder in folders}
    assert child["id"] not in folders_by_id
    assert folders_by_id[grandchild["id"]]["parent_folder_id"] == root["id"]
    items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    items_by_id = {item["id"]: item for item in items}
    assert items_by_id[child_item["id"]]["folder_id"] == root["id"]
    assert items_by_id[grandchild_item["id"]]["folder_id"] == grandchild["id"]

    recursive_root = await create_folder("Recursive root")
    recursive_child = await create_folder("Recursive child", recursive_root["id"])
    deleted_item = await create_item("Delete with tree", recursive_child["id"])
    removed_tree = await client.delete(
        f"/api/v1/projects/{project['id']}/model-object-folders/{recursive_root['id']}?recursive=true", headers=auth,
    )
    assert removed_tree.status_code == 204, removed_tree.text
    remaining_folders = (await client.get(
        f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth,
    )).json()
    assert recursive_root["id"] not in {folder["id"] for folder in remaining_folders}
    assert recursive_child["id"] not in {folder["id"] for folder in remaining_folders}
    remaining_items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert deleted_item["id"] not in {item["id"] for item in remaining_items}


async def test_board_folders_support_both_delete_modes_and_active_editor_guard(client: AsyncClient, auth: dict[str, str]):
    from datetime import datetime, timezone
    from app.models import ProjectPresenceLease

    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    root = (await client.post(f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "Root"})).json()
    child = (await client.post(f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "Child", "parent_folder_id": root["id"]})).json()
    assert (await client.patch(f"/api/v1/boards/{board['id']}", headers=auth, json={"folder_id": root["id"]})).status_code == 200
    kept = await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{root['id']}?recursive=false", headers=auth)
    assert kept.status_code == 204, kept.text
    folders = (await client.get(f"/api/v1/projects/{project['id']}/board-folders", headers=auth)).json()
    assert {folder["id"]: folder["parent_folder_id"] for folder in folders}[child["id"]] is None
    assert {item["id"]: item["folder_id"] for item in (await client.get(f"/api/v1/projects/{project['id']}/boards", headers=auth)).json()}[board["id"]] is None

    assert (await client.patch(f"/api/v1/boards/{board['id']}", headers=auth, json={"folder_id": child["id"]})).status_code == 200
    editor_response = await client.post("/api/v1/auth/register", json={"email": "folder-editor@example.com", "password": "strong-test-password", "display_name": "Folder editor"})
    assert editor_response.status_code == 201, editor_response.text
    editor_auth = {"Authorization": f"Bearer {editor_response.json()['access_token']}"}
    assert (await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={"email": "folder-editor@example.com", "role": "editor"})).status_code == 201
    owner_id = (await client.get("/api/v1/auth/me", headers=auth)).json()["id"]
    async with SessionLocal() as session:
        session.add(ProjectPresenceLease(id=uuid4(), project_id=UUID(project["id"]), user_id=UUID(owner_id), board_id=UUID(board["id"]), connected_at=datetime.now(timezone.utc), last_seen_at=datetime.now(timezone.utc), last_activity_at=datetime.now(timezone.utc)))
        await session.commit()
    blocked = await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{child['id']}?recursive=true", headers=editor_auth)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "folder_board_in_use"
    removed = await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{child['id']}?recursive=true", headers=auth)
    assert removed.status_code == 204, removed.text
    assert child["id"] not in {folder["id"] for folder in (await client.get(f"/api/v1/projects/{project['id']}/board-folders", headers=auth)).json()}
    assert board["id"] not in {item["id"] for item in (await client.get(f"/api/v1/projects/{project['id']}/boards", headers=auth)).json()}

    free_folder = (await client.post(f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "Free"})).json()
    free_board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Free board"})).json()
    assert (await client.patch(f"/api/v1/boards/{free_board['id']}", headers=auth, json={"folder_id": free_folder["id"]})).status_code == 200
    editor_removed = await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{free_folder['id']}?recursive=true", headers=editor_auth)
    assert editor_removed.status_code == 204, editor_removed.text

    restricted_folder = (await client.post(f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "Restricted"})).json()
    restricted_board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Restricted board"})).json()
    assert (await client.patch(f"/api/v1/boards/{restricted_board['id']}", headers=auth, json={"folder_id": restricted_folder["id"]})).status_code == 200
    restricted = await client.put(f"/api/v1/projects/{project['id']}/content-access/board/{restricted_board['id']}", headers=auth, json={"mode": "restricted", "grants": []})
    assert restricted.status_code == 200, restricted.text
    denied = await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{restricted_folder['id']}?recursive=true", headers=editor_auth)
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "folder_delete_access_denied"
    assert (await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{restricted_folder['id']}?recursive=true", headers=auth)).status_code == 204

    policy_folder = (await client.post(f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={"name": "Policy folder"})).json()
    policy_board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Policy board"})).json()
    assert (await client.patch(f"/api/v1/boards/{policy_board['id']}", headers=auth, json={"folder_id": policy_folder["id"]})).status_code == 200
    policy = await client.put(f"/api/v1/projects/{project['id']}/content-access/board_folder/{policy_folder['id']}", headers=auth, json={"mode": "restricted", "grants": []})
    assert policy.status_code == 200, policy.text
    assert (await client.delete(f"/api/v1/projects/{project['id']}/board-folders/{policy_folder['id']}?recursive=false", headers=auth)).status_code == 204
    assert (await client.get(f"/api/v1/projects/{project['id']}/content-access/board/{policy_board['id']}", headers=auth)).json()["mode"] == "restricted"


async def test_new_timeline_placement_contains_example_hierarchy(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    created = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements", headers=auth, json={
        "name": "Example timeline", "x": 80, "y": 80, "width": 720, "height": 320, "layer_index": 2, "include_demo_items": True,
    })
    assert created.status_code == 201, created.text
    assert created.json()["node"]["layer_index"] == 2
    assert [lane["label"] for lane in created.json()["lanes"]] == ["Planning", "Delivery"]
    assert created.json()["timeline"]["model_object_id"] == created.json()["node"]["model_object_id"]

    project_items = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    timeline_items = [item for item in project_items if item["object_type"] == "timeline"]
    assert timeline_items == [{
        **timeline_items[0],
        "id": created.json()["timeline"]["model_object_id"],
        "name": "Example timeline",
    }]
    assert timeline_items[0]["timeline_id"] == created.json()["timeline"]["id"]
    activity_items = [item for item in project_items if item["object_type"] == "activity"]
    assert len(activity_items) == 6
    assert all(item["timeline_ids"] == [created.json()["timeline"]["id"]] for item in activity_items)
    assert all(item["timeline_model_object_ids"] == [created.json()["timeline"]["model_object_id"]] for item in activity_items)

    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert len(snapshot["lanes"]) == 2
    assert len(snapshot["tasks"]) == 6
    assert len(snapshot["timelineTasks"]) == 6

    tasks_by_title = {task["title"]: task for task in snapshot["tasks"]}
    schedules_by_task = {item["task_id"]: item for item in snapshot["timelineTasks"]}
    schedule = lambda title: schedules_by_task[tasks_by_title[title]["id"]]

    plan = schedule("Plan the project")
    requirements = schedule("Define requirements")
    success_measures = schedule("Agree success measures")
    delivery = schedule("Deliver the work")
    first_version = schedule("Build first version")
    outcome = schedule("Share the outcome")

    assert plan["parent_id"] is None
    assert requirements["parent_id"] == plan["id"]
    assert success_measures["parent_id"] == requirements["id"]
    assert delivery["parent_id"] is None
    assert first_version["parent_id"] == delivery["id"]
    assert outcome["parent_id"] == delivery["id"]
    assert tasks_by_title["Share the outcome"]["is_milestone"] is True
    assert requirements["lane_id"] == plan["lane_id"]
    assert success_measures["lane_id"] == plan["lane_id"]
    assert first_version["lane_id"] == delivery["lane_id"]
    assert plan["start_date"] <= requirements["start_date"] <= requirements["finish_date"] <= plan["finish_date"]
    assert requirements["start_date"] <= success_measures["start_date"] <= success_measures["finish_date"] <= requirements["finish_date"]


async def test_new_timeline_placement_is_empty_unless_demo_items_are_requested(client: AsyncClient, auth: dict[str, str]):
    _, board = await create_project_board(client, auth)
    created = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements", headers=auth, json={
        "name": "Empty timeline", "x": 80, "y": 80, "width": 720, "height": 320,
    })

    assert created.status_code == 201, created.text
    assert created.json()["tasks"] == []
    assert created.json()["timelineTasks"] == []


async def test_new_canvas_items_receive_incrementing_project_unique_names(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)

    timeline_names = []
    for _ in range(3):
        response = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements", headers=auth, json={
            "name": "Project timeline", "x": 80, "y": 80, "width": 720, "height": 320,
        })
        assert response.status_code == 201, response.text
        result = response.json()
        timeline_names.append(result["timeline"]["name"])
        assert result["node"]["label"]["text"] == result["timeline"]["name"]

    assert timeline_names == ["Project timeline", "Project timeline (1)", "Project timeline (2)"]

    stock_nodes = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": 3,
        "operations": [{
            "entity": "node", "action": "create", "id": str(uuid4()),
            "data": {
                "node_type": "icon", "x": 100 + index * 140, "y": 500,
                "width": 120, "height": 94, "style": {}, "label": {"text": "Database"},
                "payload": {"canvasStockItem": True, "stockItemKey": "database", "stockItemCategory": "Data", "icon": "▤"},
            },
        } for index in range(3)],
    })
    assert stock_nodes.status_code == 200, stock_nodes.text
    assert [node["label"]["text"] for node in stock_nodes.json()["nodes"]] == ["Database"] * 3
    assert all(node["model_object_id"] is None for node in stock_nodes.json()["nodes"])

    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    names = [item["name"] for item in catalogue]
    assert len(names) == len({name.casefold() for name in names})


async def test_timeline_history_restore_recreates_and_removes_scheduled_activities(client: AsyncClient, auth: dict[str, str]):
    _, board = await create_project_board(client, auth)
    created = (await client.post(f"/api/v1/boards/{board['id']}/timeline-placements", headers=auth, json={
        "name": "History timeline", "x": 80, "y": 80, "width": 720, "height": 320, "include_demo_items": True,
    })).json()
    timeline_id = created["timeline"]["id"]

    async def snapshot():
        return (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()

    def history_state(value: dict) -> dict:
        schedules = [item for item in value["timelineTasks"] if item["timeline_id"] == timeline_id]
        task_ids = {item["task_id"] for item in schedules}
        timeline = next(item for item in value["timelines"] if item["id"] == timeline_id)
        return {
            "timeline": {key: timeline[key] for key in ("name", "range_start", "range_end", "display_config")},
            "lanes": [{key: item[key] for key in ("id", "label", "sort_order", "collapsed", "base_height")}
                      for item in value["lanes"] if item["timeline_id"] == timeline_id],
            "tasks": [{key: item[key] for key in ("id", "title", "description", "status", "progress", "is_milestone", "metadata_values")}
                      for item in value["tasks"] if item["id"] in task_ids],
            "timelineTasks": [{key: item[key] for key in ("id", "task_id", "parent_id", "sibling_order", "lane_id", "stack_index", "start_date", "finish_date")}
                              for item in schedules],
            "dependencies": [{key: item[key] for key in ("id", "predecessor_id", "successor_id", "dependency_type", "lag_days")}
                             for item in value["timelineDependencies"] if item["timeline_id"] == timeline_id],
            "assignments": [item for item in value["assignments"] if item["task_id"] in task_ids],
        }

    initial = await snapshot()
    leaf = next(item for item in initial["timelineTasks"] if not any(child["parent_id"] == item["id"] for child in initial["timelineTasks"]))
    assignment = await client.post(f"/api/v1/tasks/{leaf['task_id']}/assignments", headers=auth, json={
        "subject_key": "delivery-team", "subject_label": "Delivery team", "responsibility": "responsible",
    })
    assert assignment.status_code == 201, assignment.text
    before = await snapshot()
    before_state = history_state(before)
    deleted = await client.post(f"/api/v1/timelines/{timeline_id}/tasks/{leaf['id']}/delete", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": next(item for item in before["timelines"] if item["id"] == timeline_id)["revision"],
    })
    assert deleted.status_code == 200, deleted.text
    after_delete = await snapshot()
    after_state = history_state(after_delete)
    assert leaf["id"] not in {item["id"] for item in after_delete["timelineTasks"]}

    restored = await client.post(f"/api/v1/timelines/{timeline_id}/history/restore", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": next(item for item in after_delete["timelines"] if item["id"] == timeline_id)["revision"],
        "state": before_state,
    })
    assert restored.status_code == 200, restored.text
    after_undo = await snapshot()
    assert leaf["id"] in {item["id"] for item in after_undo["timelineTasks"]}

    redone = await client.post(f"/api/v1/timelines/{timeline_id}/history/restore", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": restored.json()["revision"], "state": after_state,
    })
    assert redone.status_code == 200, redone.text
    after_redo = await snapshot()
    assert leaf["id"] not in {item["id"] for item in after_redo["timelineTasks"]}
    duplicate_assignment = await client.post(f"/api/v1/tasks/{leaf['task_id']}/assignments", headers=auth, json={
        "subject_key": "delivery-team", "subject_label": "Delivery team", "responsibility": "responsible",
    })
    assert duplicate_assignment.status_code == 409


async def test_child_schedule_must_fit_parent(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    parent_task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Parent"})).json()
    child_task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Child"})).json()
    today = date.today()
    parent = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": parent_task["id"], "lane_id": lane["id"], "start_date": today.isoformat(),
        "finish_date": (today + timedelta(days=10)).isoformat(), "sibling_order": 0,
    })).json()
    child_response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": child_task["id"], "lane_id": lane["id"], "parent_id": parent["id"],
        "start_date": (today + timedelta(days=2)).isoformat(), "finish_date": (today + timedelta(days=5)).isoformat(), "sibling_order": 0,
    })
    assert child_response.status_code == 201, child_response.text
    child = child_response.json()
    latest = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    invalid = await client.post(f"/api/v1/timelines/{timeline['id']}/schedule/bulk", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": latest["revision"],
        "changes": [{"timeline_task_id": child["id"], "start_date": (today - timedelta(days=1)).isoformat(), "finish_date": (today + timedelta(days=2)).isoformat()}],
    })
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "outside_parent_range"


async def test_timeline_task_relative_insertion_derives_hierarchy_and_reindexes_siblings(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    other_timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Other"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    decoy_lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Decoy"})).json()
    other_lane = (await client.post(f"/api/v1/timelines/{other_timeline['id']}/lanes", headers=auth, json={"label": "Other"})).json()
    today = date.today()

    async def new_task(title: str) -> dict:
        response = await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})
        assert response.status_code == 201, response.text
        return response.json()

    async def schedule(task: dict, *, parent_id: str | None = None, sibling_order: int = 0, target_timeline: dict = timeline, target_lane: dict = lane) -> dict:
        response = await client.post(f"/api/v1/timelines/{target_timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": target_lane["id"], "parent_id": parent_id,
            "sibling_order": sibling_order, "start_date": today.isoformat(),
            "finish_date": (today + timedelta(days=10)).isoformat(),
        })
        assert response.status_code == 201, response.text
        return response.json()

    root_a = await schedule(await new_task("Root A"), sibling_order=4)
    root_b = await schedule(await new_task("Root B"), sibling_order=9)
    child_a = await schedule(await new_task("Child A"), parent_id=root_a["id"], sibling_order=3)
    child_b = await schedule(await new_task("Child B"), parent_id=root_a["id"], sibling_order=8)

    before_task = await new_task("Before root B")
    before_response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": before_task["id"], "lane_id": decoy_lane["id"], "parent_id": child_a["id"],
        "sibling_order": 99, "start_date": today.isoformat(), "finish_date": (today + timedelta(days=10)).isoformat(),
        "relativeToTimelineTaskId": root_b["id"], "relativePosition": "before",
    })
    assert before_response.status_code == 201, before_response.text
    inserted_root = before_response.json()
    assert inserted_root["parent_id"] is None
    assert inserted_root["lane_id"] == lane["id"]

    after_task = await new_task("After child A")
    after_response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": after_task["id"], "lane_id": decoy_lane["id"], "sibling_order": 99,
        "start_date": today.isoformat(), "finish_date": (today + timedelta(days=10)).isoformat(),
        "relativeToTimelineTaskId": child_a["id"], "relativePosition": "after",
    })
    assert after_response.status_code == 201, after_response.text
    inserted_child = after_response.json()
    assert inserted_child["parent_id"] == root_a["id"]
    assert inserted_child["lane_id"] == lane["id"]

    saved = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"]
    roots = sorted((item for item in saved if item["parent_id"] is None), key=lambda item: item["sibling_order"])
    children = sorted((item for item in saved if item["parent_id"] == root_a["id"]), key=lambda item: item["sibling_order"])
    assert [item["id"] for item in roots] == [root_a["id"], inserted_root["id"], root_b["id"]]
    assert [item["sibling_order"] for item in roots] == [0, 1, 2]
    assert [item["id"] for item in children] == [child_a["id"], inserted_child["id"], child_b["id"]]
    assert [item["sibling_order"] for item in children] == [0, 1, 2]

    other_anchor = await schedule(await new_task("Other anchor"), target_timeline=other_timeline, target_lane=other_lane)
    cross_task = await new_task("Cross timeline")
    cross = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": cross_task["id"], "lane_id": lane["id"], "start_date": today.isoformat(),
        "finish_date": today.isoformat(), "relativeToTimelineTaskId": other_anchor["id"], "relativePosition": "after",
    })
    assert cross.status_code == 422
    assert cross.json()["detail"]["code"] == "invalid_wbs_target"

    incomplete_task = await new_task("Incomplete relative payload")
    incomplete = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": incomplete_task["id"], "lane_id": lane["id"], "start_date": today.isoformat(),
        "finish_date": today.isoformat(), "relativePosition": "after",
    })
    assert incomplete.status_code == 422


async def test_timeline_import_previews_then_atomically_applies_smart_reconciliation(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Imported plan"})).json()
    request_id = str(uuid4())
    rows = [
        {
            "rowNumber": 2, "outline": "1", "activity": "Delivery", "lane": "Programme",
            "start": "2026-08-10", "finish": "2026-08-12", "status": "In progress", "progress": "120%",
            "assignments": "Test Planner (accountable)", "dependencies": "", "metadata": {"Phase": "Build"},
        },
        {
            "rowNumber": 3, "outline": "1.1", "activity": "Launch", "lane": "Different lane",
            "start": "2026-08-09", "finish": "2026-08-13", "status": "Done", "progress": "100",
            "assignments": "Missing Person (responsible)", "dependencies": "1 FS+2d", "metadata": {"Phase": "Release"},
        },
    ]
    preview = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": request_id, "baseRevision": 0, "dryRun": True, "rows": rows,
    })
    assert preview.status_code == 200, preview.text
    report = preview.json()
    assert report["summary"] == {**report["summary"], "acceptedRows": 2, "createdActivities": 2, "createdLanes": 1, "createdDependencies": 1}
    assert any(issue["category"] == "Value amendments" for issue in report["issues"])
    assert any(issue["category"] == "Hierarchy amendments" for issue in report["issues"])
    assert any(issue["category"] == "Created references" for issue in report["issues"])
    assert (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"] == []

    applied = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": request_id, "baseRevision": 0, "dryRun": False, "rows": rows,
    })
    assert applied.status_code == 200, applied.text
    assert applied.json()["dryRun"] is False
    imported = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()
    assert len(imported["timelineTasks"]) == 2
    tasks = {task["title"]: task for task in imported["tasks"]}
    assert tasks["Delivery"]["progress"] == 100
    assert tasks["Delivery"]["status"] == "in_progress"
    assert tasks["Launch"]["metadata_values"]["Phase"] == "Release"
    schedules = {task["title"]: next(item for item in imported["timelineTasks"] if item["task_id"] == task["id"]) for task in imported["tasks"]}
    assert schedules["Launch"]["parent_id"] == schedules["Delivery"]["id"]
    assert schedules["Launch"]["lane_id"] == schedules["Delivery"]["lane_id"]
    assert schedules["Delivery"]["start_date"] == "2026-08-09"
    assert schedules["Delivery"]["finish_date"] == "2026-08-13"


async def test_timeline_import_resolves_comma_separated_outline_dependencies(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Dependency import"})).json()
    placed = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements/{timeline['id']}", headers=auth, json={"x": 80, "y": 80, "width": 900, "height": 560, "layer_index": 1})
    assert placed.status_code == 201, placed.text
    rows = [
        {"rowNumber": 2, "outline": "1", "activity": "Plan", "lane": "Delivery", "start": "2026-08-01", "finish": "2026-08-02", "status": "", "progress": "", "assignments": "", "dependencies": "", "metadata": {}},
        {"rowNumber": 3, "outline": "2", "activity": "Approve", "lane": "Delivery", "start": "2026-08-01", "finish": "2026-08-03", "status": "", "progress": "", "assignments": "", "dependencies": "", "metadata": {}},
        {"rowNumber": 4, "outline": "3", "activity": "Build", "lane": "Delivery", "start": "2026-08-04", "finish": "2026-08-08", "status": "", "progress": "", "assignments": "", "dependencies": "1 FS+2d, 2 SS-1d", "metadata": {}},
    ]

    applied = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "dryRun": False, "rows": rows,
    })
    assert applied.status_code == 200, applied.text
    assert applied.json()["summary"]["createdDependencies"] == 2

    imported = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    task_by_title = {task["title"]: task for task in imported["tasks"]}
    schedule_by_title = {
        title: next(item for item in imported["timelineTasks"] if item["task_id"] == task["id"])
        for title, task in task_by_title.items()
    }
    dependencies = {
        (item["predecessor_id"], item["successor_id"]): (item["dependency_type"], item["lag_days"])
        for item in imported["timelineDependencies"]
    }
    build_id = schedule_by_title["Build"]["id"]
    assert dependencies[(schedule_by_title["Plan"]["id"], build_id)] == ("finish_to_start", 2)
    assert dependencies[(schedule_by_title["Approve"]["id"], build_id)] == ("start_to_start", -1)


async def test_timeline_import_round_trips_notes_without_erasing_absent_values(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Notes import"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    task = (await client.post("/api/v1/tasks", headers=auth, json={
        "project_id": project["id"], "title": "Existing item", "description": "Keep this existing explanation.",
    })).json()
    scheduled = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": task["id"], "lane_id": lane["id"], "start_date": "2026-08-10", "finish_date": "2026-08-12", "sibling_order": 0,
    })
    assert scheduled.status_code == 201, scheduled.text

    row = {
        "rowNumber": 2, "outline": "1", "activity": "Existing item", "lane": "Delivery",
        "start": "2026-08-10", "finish": "2026-08-12", "status": "Blocked", "progress": "0",
        "assignments": "", "dependencies": "", "metadata": {},
    }
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    preserved = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"], "dryRun": False, "rows": [row],
    })
    assert preserved.status_code == 200, preserved.text
    assert not any(issue["category"] == "Missing notes" for issue in preserved.json()["issues"])
    imported = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()
    assert next(item for item in imported["tasks"] if item["id"] == task["id"])["description"] == "Keep this existing explanation."

    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    cleared = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"], "dryRun": False, "rows": [{**row, "notes": ""}],
    })
    assert cleared.status_code == 200, cleared.text
    assert any(issue["category"] == "Missing notes" for issue in cleared.json()["issues"])
    imported = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()
    assert next(item for item in imported["tasks"] if item["id"] == task["id"])["description"] == ""


async def test_timeline_import_inherits_dates_creates_pending_users_and_uses_claim_invitations(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={
        "project_id": project["id"], "name": "Mapped workbook",
    })).json()
    rows = [
        {
            "rowNumber": 2, "outline": "1", "activity": "Parent", "lane": "Governance",
            "start": "2026-07-01", "finish": "2026-07-10", "status": "In Progress", "progress": "",
            "assignments": "New Person (accountable) / Delivery Lead (responsible)", "dependencies": "", "metadata": {},
        },
        {
            "rowNumber": 3, "outline": "1.1", "activity": "Inherited child", "lane": "",
            "start": "", "finish": "", "status": "Complete", "progress": "100",
            "assignments": "", "dependencies": "", "metadata": {},
        },
        {
            "rowNumber": 4, "outline": "2", "activity": "Undated root", "lane": "Governance",
            "start": "", "finish": "", "status": "", "progress": "",
            "assignments": "", "dependencies": "", "metadata": {},
        },
    ]
    applied = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "dryRun": False, "rows": rows,
    })
    assert applied.status_code == 200, applied.text
    assert applied.json()["summary"]["createdProjectUsers"] == 2

    imported = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()
    tasks = {item["title"]: item for item in imported["tasks"]}
    schedules = {task["title"]: next(item for item in imported["timelineTasks"] if item["task_id"] == task["id"]) for task in imported["tasks"]}
    assert schedules["Inherited child"]["start_date"] == "2026-07-01"
    assert schedules["Inherited child"]["finish_date"] == "2026-07-10"
    assert "_costruct_date_warnings" not in tasks["Inherited child"]["metadata_values"]
    assert tasks["Undated root"]["metadata_values"]["_costruct_date_warnings"] == {"start": True, "finish": True}

    users = (await client.get(f"/api/v1/projects/{project['id']}/memberships", headers=auth)).json()
    pending = next(item for item in users if item["display_name"] == "New Person")
    assert pending["needs_email"] is True
    assert pending["email"] == ""
    blocked = await client.patch(f"/api/v1/projects/{project['id']}/memberships/{pending['id']}", headers=auth, json={
        "email": "new.person@example.com", "role": "viewer",
    })
    assert blocked.status_code == 422, blocked.text
    invited = await client.post(
        f"/api/v1/projects/{project['id']}/memberships/{pending['id']}/claim-invitation",
        headers=auth,
        json={"email": "new.person@example.com", "role": "viewer"},
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["claim_membership_id"] == pending["id"]
    still_pending = (await client.get(f"/api/v1/projects/{project['id']}/memberships", headers=auth)).json()
    assert next(item for item in still_pending if item["id"] == pending["id"])["needs_email"] is True

    placed = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements/{timeline['id']}", headers=auth, json={
        "x": 120, "y": 80, "width": 900, "height": 560, "layer_index": 3,
    })
    assert placed.status_code == 201, placed.text
    assert placed.json()["node"]["layer_index"] == 3
    assert placed.json()["node"]["payload"]["timelineId"] == timeline["id"]
    duplicate = await client.post(f"/api/v1/boards/{board['id']}/timeline-placements/{timeline['id']}", headers=auth, json={
        "x": 180, "y": 120,
    })
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "timeline_already_placed"


async def test_timeline_import_can_skip_rows_with_missing_dates(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={
        "project_id": project["id"], "name": "Strict workbook",
    })).json()
    rows = [
        {"rowNumber": 2, "outline": "1", "activity": "Dated", "start": "2026-08-01", "finish": "2026-08-03"},
        {"rowNumber": 3, "outline": "2", "activity": "Undated", "start": "", "finish": ""},
    ]
    preview = await client.post(f"/api/v1/timelines/{timeline['id']}/import", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "dryRun": True,
        "missingDateStrategy": "skip_row", "rows": rows,
    })
    assert preview.status_code == 200, preview.text
    report = preview.json()
    assert report["summary"]["acceptedRows"] == 1
    assert report["summary"]["skippedRows"] == 1
    assert any(issue["category"] == "Missing dates" and issue["severity"] == "error" for issue in report["issues"])


async def test_deleting_timeline_activity_preserves_task_and_promotes_children(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    today = date.today()

    async def create_item(title: str, start: int, finish: int, parent_id: str | None = None, sibling_order: int = 0):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "parent_id": parent_id,
            "start_date": (today + timedelta(days=start)).isoformat(),
            "finish_date": (today + timedelta(days=finish)).isoformat(),
            "sibling_order": sibling_order,
        })
        assert response.status_code == 201, response.text
        return task, response.json()

    _, root = await create_item("Root", 0, 20)
    removed_task, removed = await create_item("Remove placement", 2, 15, root["id"])
    _, child = await create_item("Retained child", 4, 8, removed["id"])
    _, sibling = await create_item("Sibling", 16, 18, root["id"], 1)
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    request_id = str(uuid4())
    payload = {"clientRequestId": request_id, "baseRevision": current["revision"]}

    deleted = await client.post(
        f"/api/v1/timelines/{timeline['id']}/tasks/{removed['id']}/delete",
        headers=auth, json=payload,
    )
    assert deleted.status_code == 200, deleted.text
    result = deleted.json()
    assert result["deletedTimelineTaskIds"] == [removed["id"]]
    changed = {item["id"]: item for item in result["timelineTasks"]}
    assert changed[child["id"]]["parent_id"] == root["id"]
    assert changed[child["id"]]["sibling_order"] == 0

    schedules = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"]
    saved = {item["id"]: item for item in schedules}
    assert removed["id"] not in saved
    assert saved[child["id"]]["parent_id"] == root["id"]
    assert saved[sibling["id"]]["sibling_order"] == 1
    project_tasks = (await client.get(f"/api/v1/projects/{project['id']}/tasks", headers=auth)).json()
    assert removed_task["id"] in {item["id"] for item in project_tasks}

    repeated = await client.post(
        f"/api/v1/timelines/{timeline['id']}/tasks/{removed['id']}/delete",
        headers=auth, json=payload,
    )
    assert repeated.status_code == 200
    assert repeated.json() == result


async def test_existing_model_object_can_be_reused_as_a_timeline_task(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    reusable = (await client.post(f"/api/v1/projects/{project['id']}/model-objects", headers=auth, json={
        "name": "Customer portal", "object_type": "item", "icon": "◆",
    })).json()
    model_object_id = reusable["id"]
    node_id = str(uuid4())
    created_node = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{"entity": "node", "action": "create", "id": node_id, "data": {
            "model_object_id": model_object_id,
            "node_type": "icon", "x": 20, "y": 30, "width": 150, "height": 100,
            "style": {}, "label": {"text": "Customer portal"},
            "payload": {"modelObjectReference": True, "modelObjectType": "item"},
        }}],
    })
    assert created_node.status_code == 200, created_node.text
    assert created_node.json()["nodes"][0]["model_object_id"] == model_object_id
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={
        "project_id": project["id"], "name": "Delivery",
    })).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Work"})).json()

    task_payload = {
        "project_id": project["id"], "model_object_id": model_object_id, "title": "Ignored duplicate title",
        "status": "not_started", "progress": 0, "is_milestone": False, "metadata_values": {},
    }
    created_task = await client.post("/api/v1/tasks", headers=auth, json=task_payload)
    assert created_task.status_code == 201, created_task.text
    task = created_task.json()
    assert task["model_object_id"] == model_object_id
    assert task["title"] == "Customer portal"

    repeated = await client.post("/api/v1/tasks", headers=auth, json=task_payload)
    assert repeated.status_code == 201
    assert repeated.json()["id"] == task["id"]

    scheduled = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": task["id"], "lane_id": lane["id"], "sibling_order": 0, "stack_index": 0,
        "start_date": "2026-08-17", "finish_date": "2026-08-21",
    })
    assert scheduled.status_code == 201, scheduled.text
    timeline_state = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()
    assert [item["id"] for item in timeline_state["tasks"]] == [task["id"]]
    assert timeline_state["timelineTasks"][0] == {
        **timeline_state["timelineTasks"][0],
        "task_id": task["id"], "lane_id": lane["id"],
        "start_date": "2026-08-17", "finish_date": "2026-08-21", "stack_index": 0,
    }
    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    source = next(item for item in catalogue if item["id"] == model_object_id)
    assert source["object_type"] == "item"
    assert source["name"] == "Customer portal"


async def test_bulk_deleting_timeline_activities_is_atomic_and_promotes_retained_descendants(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    today = date.today().isoformat()

    async def create_item(title: str, order: int, parent_id: str | None = None) -> dict:
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "parent_id": parent_id,
            "start_date": today, "finish_date": today, "sibling_order": order,
        })
        assert response.status_code == 201, response.text
        return response.json()

    parent = await create_item("Parent", 0)
    child = await create_item("Child", 0, parent["id"])
    grandchild = await create_item("Grandchild", 0, child["id"])
    sibling = await create_item("Sibling", 1)
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks/delete-bulk", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "timeline_task_ids": [parent["id"], child["id"]],
    })

    assert response.status_code == 200, response.text
    assert set(response.json()["deletedTimelineTaskIds"]) == {parent["id"], child["id"]}
    remaining = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"]
    by_id = {item["id"]: item for item in remaining}
    assert set(by_id) == {grandchild["id"], sibling["id"]}
    assert by_id[grandchild["id"]]["parent_id"] is None
    assert by_id[grandchild["id"]]["sibling_order"] == 0
    assert by_id[sibling["id"]]["sibling_order"] == 1


async def test_bulk_wbs_move_preserves_selected_row_order(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    today = date.today().isoformat()
    records = []
    for order, title in enumerate(["A", "B", "C", "D"]):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "start_date": today,
            "finish_date": today, "sibling_order": order,
        })
        assert response.status_code == 201, response.text
        records.append(response.json())

    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    moved = await client.post(f"/api/v1/timelines/{timeline['id']}/wbs/move-bulk", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "timeline_task_ids": [records[1]["id"], records[2]["id"]],
        "target_timeline_task_id": records[3]["id"], "position": "after",
    })
    assert moved.status_code == 200, moved.text
    schedules = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"]
    ordered_ids = [item["id"] for item in sorted(schedules, key=lambda item: item["sibling_order"])]
    assert ordered_ids == [records[0]["id"], records[3]["id"], records[1]["id"], records[2]["id"]]


async def test_canvas_wbs_move_keeps_outline_and_visual_stack_in_the_same_order(
    client: AsyncClient, auth: dict[str, str]
):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Planning"})).json()
    today = date.today().isoformat()
    records = []
    for order, title in enumerate(["Confirm scope", "Build experience"]):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        record = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "start_date": today,
            "finish_date": today, "sibling_order": order, "stack_index": order,
        })).json()
        records.append(record)

    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    moved = await client.post(f"/api/v1/timelines/{timeline['id']}/wbs/move", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "timeline_task_id": records[0]["id"], "target_timeline_task_id": records[1]["id"],
        "position": "after", "syncStackOrder": True,
    })
    assert moved.status_code == 200, moved.text
    persisted = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"]
    assert [item["id"] for item in sorted(persisted, key=lambda item: item["sibling_order"])] == [records[1]["id"], records[0]["id"]]
    assert [item["id"] for item in sorted(persisted, key=lambda item: item["stack_index"])] == [records[1]["id"], records[0]["id"]]


async def test_canvas_wbs_move_reorders_a_complete_parent_branch_and_syncs_preorder(
    client: AsyncClient, auth: dict[str, str]
):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Planning"})).json()
    today = date.today().isoformat()

    async def create_item(title: str, sibling_order: int, stack_index: int, parent_id: str | None = None):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "parent_id": parent_id,
            "start_date": today, "finish_date": today,
            "sibling_order": sibling_order, "stack_index": stack_index,
        })
        assert response.status_code == 201, response.text
        return response.json()

    s11 = await create_item("S11", 0, 0)
    s13 = await create_item("S13", 1, 1)
    s12 = await create_item("S12", 2, 2)
    child_one = await create_item("S12.1", 0, 3, s12["id"])
    child_two = await create_item("S12.2", 1, 4, s12["id"])

    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    moved = await client.post(f"/api/v1/timelines/{timeline['id']}/wbs/move", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "timeline_task_id": s12["id"], "target_timeline_task_id": s13["id"],
        "position": "before", "syncStackOrder": True,
    })
    assert moved.status_code == 200, moved.text

    persisted = (await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)).json()["timelineTasks"]
    by_id = {item["id"]: item for item in persisted}
    assert [item["id"] for item in sorted((item for item in persisted if item["parent_id"] is None), key=lambda item: item["sibling_order"])] == [
        s11["id"], s12["id"], s13["id"],
    ]
    assert [item["id"] for item in sorted(persisted, key=lambda item: item["stack_index"])] == [
        s11["id"], s12["id"], child_one["id"], child_two["id"], s13["id"],
    ]
    assert by_id[child_one["id"]]["parent_id"] == s12["id"]
    assert by_id[child_two["id"]]["parent_id"] == s12["id"]


async def test_timeline_dependencies_are_revisioned_idempotent_and_acyclic(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    today = date.today().isoformat()
    items = []
    for title in ["First", "Second", "Third"]:
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        item = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "start_date": today, "finish_date": today,
        })).json()
        items.append(item)

    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    request_id = str(uuid4())
    payload = {
        "clientRequestId": request_id, "baseRevision": current["revision"],
        "predecessor_id": items[0]["id"], "successor_id": items[1]["id"],
        "dependency_type": "finish_to_start", "lag_days": 0,
    }
    created = await client.post(f"/api/v1/timelines/{timeline['id']}/dependencies", headers=auth, json=payload)
    assert created.status_code == 201, created.text
    result = created.json()
    dependency = result["timelineDependencies"][0]
    assert dependency["predecessor_id"] == items[0]["id"]
    assert dependency["successor_id"] == items[1]["id"]

    repeated = await client.post(f"/api/v1/timelines/{timeline['id']}/dependencies", headers=auth, json=payload)
    assert repeated.status_code == 201
    assert repeated.json() == result

    cycle = await client.post(f"/api/v1/timelines/{timeline['id']}/dependencies", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": result["revision"],
        "predecessor_id": items[1]["id"], "successor_id": items[0]["id"],
    })
    assert cycle.status_code == 422
    assert cycle.json()["detail"]["code"] == "dependency_cycle"

    deleted = await client.post(
        f"/api/v1/timelines/{timeline['id']}/dependencies/{dependency['id']}/delete",
        headers=auth, json={"clientRequestId": str(uuid4()), "baseRevision": result["revision"]},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deletedDependencyIds"] == [dependency["id"]]


async def test_hierarchy_inherits_lane_and_subtree_moves_atomically(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    first_lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "First"})).json()
    second_lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Second"})).json()
    today = date.today()

    async def create_item(title: str, start: int, finish: int, parent_id: str | None = None):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": first_lane["id"], "parent_id": parent_id,
            "start_date": (today + timedelta(days=start)).isoformat(),
            "finish_date": (today + timedelta(days=finish)).isoformat(),
        })
        assert response.status_code == 201, response.text
        return response.json()

    parent = await create_item("Parent", 0, 10)
    child = await create_item("Child", 2, 6, parent["id"])
    grandchild = await create_item("Grandchild", 3, 4, child["id"])
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    rejected_lane = await client.post(f"/api/v1/timelines/{timeline['id']}/schedule/bulk", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "changes": [{"timeline_task_id": child["id"], "lane_id": second_lane["id"], "start_date": child["start_date"], "finish_date": child["finish_date"]}],
    })
    assert rejected_lane.status_code == 422
    assert rejected_lane.json()["detail"]["code"] == "child_lane_locked"

    moved = await client.post(f"/api/v1/timelines/{timeline['id']}/move-subtree", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "timeline_task_id": parent["id"], "day_delta": 5, "lane_id": second_lane["id"], "stack_delta": 0,
    })
    assert moved.status_code == 200, moved.text
    records = {item["id"]: item for item in moved.json()["timelineTasks"]}
    assert set(records) == {parent["id"], child["id"], grandchild["id"]}
    assert all(item["lane_id"] == second_lane["id"] for item in records.values())
    assert records[parent["id"]]["start_date"] == (today + timedelta(days=5)).isoformat()
    assert records[child["id"]]["start_date"] == (today + timedelta(days=7)).isoformat()
    assert records[grandchild["id"]]["start_date"] == (today + timedelta(days=8)).isoformat()


async def test_child_move_can_expand_every_required_ancestor(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    today = date.today()

    async def create_item(title: str, start: int, finish: int, parent_id: str | None = None):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "parent_id": parent_id,
            "start_date": (today + timedelta(days=start)).isoformat(), "finish_date": (today + timedelta(days=finish)).isoformat(),
        })
        assert response.status_code == 201, response.text
        return response.json()

    grandparent = await create_item("Grandparent", 10, 30)
    parent = await create_item("Parent", 12, 24, grandparent["id"])
    child = await create_item("Child", 16, 18, parent["id"])
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    expanded = await client.post(f"/api/v1/timelines/{timeline['id']}/move-subtree", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
        "timeline_task_id": child["id"], "day_delta": -10, "stack_delta": 0,
        "rangeResolution": "expand_ancestors",
    })
    assert expanded.status_code == 200, expanded.text
    records = {item["id"]: item for item in expanded.json()["timelineTasks"]}
    expected_start = (today + timedelta(days=6)).isoformat()
    assert records[child["id"]]["start_date"] == expected_start
    assert records[parent["id"]]["start_date"] == expected_start
    assert records[grandparent["id"]]["start_date"] == expected_start


async def test_wbs_can_indent_and_outdent_at_arbitrary_depth(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    today = date.today().isoformat()
    records = []
    for order, title in enumerate(["Level 1", "Level 2", "Level 3"]):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        record = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane["id"], "start_date": today, "finish_date": today, "sibling_order": order,
        })).json()
        records.append(record)

    async def move(source: dict, target: dict, position: str):
        current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/wbs/move", headers=auth, json={
            "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
            "timeline_task_id": source["id"], "target_timeline_task_id": target["id"], "position": position,
        })
        assert response.status_code == 200, response.text
        return response.json()

    await move(records[1], records[0], "indent")
    await move(records[2], records[0], "indent")
    nested = await move(records[2], records[1], "indent")
    level_three = next(item for item in nested["timelineTasks"] if item["id"] == records[2]["id"])
    assert level_three["parent_id"] == records[1]["id"]

    outdented = await move(records[2], records[1], "outdent")
    level_two = next(item for item in outdented["timelineTasks"] if item["id"] == records[2]["id"])
    assert level_two["parent_id"] == records[0]["id"]


async def test_wbs_reparent_requires_and_applies_explicit_range_resolution(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    source_lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Source"})).json()
    parent_lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Parent"})).json()
    today = date.today()

    async def create_item(title: str, start: int, finish: int, lane_id: str, parent_id: str | None = None):
        task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": title})).json()
        response = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
            "task_id": task["id"], "lane_id": lane_id, "parent_id": parent_id,
            "start_date": (today + timedelta(days=start)).isoformat(),
            "finish_date": (today + timedelta(days=finish)).isoformat(),
        })
        assert response.status_code == 201, response.text
        return response.json()

    async def reparent(source_id: str, target_id: str, resolution: str):
        current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
        return await client.post(f"/api/v1/timelines/{timeline['id']}/wbs/move", headers=auth, json={
            "clientRequestId": str(uuid4()), "baseRevision": current["revision"],
            "timeline_task_id": source_id, "target_timeline_task_id": target_id,
            "position": "reparent", "rangeResolution": resolution,
        })

    clip_parent = await create_item("Clip parent", 10, 20, parent_lane["id"])
    clip_source = await create_item("Clip source", 1, 4, source_lane["id"])
    clip_child = await create_item("Clip descendant", 2, 3, source_lane["id"], clip_source["id"])
    rejected = await reparent(clip_source["id"], clip_parent["id"], "reject")
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "reparent_range_conflict"

    clipped = await reparent(clip_source["id"], clip_parent["id"], "clip_child")
    assert clipped.status_code == 200, clipped.text
    clipped_records = {item["id"]: item for item in clipped.json()["timelineTasks"]}
    assert clipped_records[clip_source["id"]]["parent_id"] == clip_parent["id"]
    assert clipped_records[clip_source["id"]]["start_date"] == (today + timedelta(days=10)).isoformat()
    assert clipped_records[clip_source["id"]]["finish_date"] <= clip_parent["finish_date"]
    assert clipped_records[clip_child["id"]]["lane_id"] == parent_lane["id"]

    grandparent = await create_item("Grandparent", 30, 40, parent_lane["id"])
    expand_parent = await create_item("Expand parent", 32, 35, parent_lane["id"], grandparent["id"])
    expand_source = await create_item("Expand source", 20, 22, source_lane["id"])
    expanded = await reparent(expand_source["id"], expand_parent["id"], "expand_parent")
    assert expanded.status_code == 200, expanded.text
    expanded_records = {item["id"]: item for item in expanded.json()["timelineTasks"]}
    assert expanded_records[expand_source["id"]]["parent_id"] == expand_parent["id"]
    assert expanded_records[expand_parent["id"]]["start_date"] == (today + timedelta(days=20)).isoformat()
    assert expanded_records[grandparent["id"]]["start_date"] == (today + timedelta(days=20)).isoformat()


async def test_new_lane_revision_can_be_used_for_immediate_drop(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    first_lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "First"})).json()
    task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Move me"})).json()
    today = date.today()
    item = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": task["id"], "lane_id": first_lane["id"], "start_date": today.isoformat(), "finish_date": (today + timedelta(days=2)).isoformat(),
    })).json()

    created_lane = await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Second"})
    assert created_lane.status_code == 201, created_lane.text
    lane = created_lane.json()
    moved = await client.post(f"/api/v1/timelines/{timeline['id']}/schedule/bulk", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": lane["timelineRevision"],
        "changes": [{"timeline_task_id": item["id"], "lane_id": lane["id"], "start_date": item["start_date"], "finish_date": item["finish_date"]}],
    })
    assert moved.status_code == 200, moved.text
    assert moved.json()["timelineTasks"][0]["lane_id"] == lane["id"]


async def test_adjust_parent_clamps_descendants_atomically(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={"project_id": project["id"], "name": "Timeline"})).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Delivery"})).json()
    parent_task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Parent"})).json()
    child_task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Child"})).json()
    today = date.today()
    parent = (await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={"task_id": parent_task["id"], "lane_id": lane["id"], "start_date": today.isoformat(), "finish_date": (today + timedelta(days=20)).isoformat()})).json()
    await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={"task_id": child_task["id"], "lane_id": lane["id"], "parent_id": parent["id"], "start_date": (today + timedelta(days=10)).isoformat(), "finish_date": (today + timedelta(days=15)).isoformat()})
    current = (await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)).json()
    adjusted = await client.post(f"/api/v1/timelines/{timeline['id']}/adjust-parent", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current["revision"], "timeline_task_id": parent["id"],
        "start_date": today.isoformat(), "finish_date": (today + timedelta(days=8)).isoformat(),
    })
    assert adjusted.status_code == 200, adjusted.text
    records = adjusted.json()["timelineTasks"]
    assert len(records) == 2
    child = next(item for item in records if item["id"] != parent["id"])
    assert child["finish_date"] <= (today + timedelta(days=8)).isoformat()


async def test_project_roles_enforce_view_edit_and_admin_boundaries(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    registered = await client.post("/api/v1/auth/register", json={"email": "member@example.com", "password": "strong-test-password", "display_name": "Member"})
    member_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    membership = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={"email": "member@example.com", "role": "viewer"})
    assert membership.status_code == 201
    owner_roster = await client.get(f"/api/v1/projects/{project['id']}/memberships", headers=auth)
    assert owner_roster.status_code == 200
    assert [(item["display_name"], item["role"]) for item in owner_roster.json()] == [("Test Planner", "owner"), ("Member", "viewer")]
    assert owner_roster.json()[0]["id"] is None
    member_roster = await client.get(f"/api/v1/projects/{project['id']}/memberships", headers=member_auth)
    assert member_roster.status_code == 200
    assert {item["user_id"] for item in member_roster.json()} == {registered.json()["user"]["id"], owner_roster.json()[0]["user_id"]}
    assert (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=member_auth)).status_code == 200
    denied_edit = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=member_auth, json={"clientRequestId": str(uuid4()), "baseRevision": 0, "operations": [{"entity": "node", "action": "create", "id": str(uuid4()), "data": {"node_type": "rect"}}]})
    assert denied_edit.status_code == 403
    membership_id = membership.json()["id"]
    assert (await client.patch(f"/api/v1/projects/{project['id']}/memberships/{membership_id}", headers=auth, json={"role": "editor"})).status_code == 200
    allowed_edit = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=member_auth, json={"clientRequestId": str(uuid4()), "baseRevision": 0, "operations": [{"entity": "node", "action": "create", "id": str(uuid4()), "data": {"node_type": "rect"}}]})
    assert allowed_edit.status_code == 200
    task = (await client.post("/api/v1/tasks", headers=auth, json={"project_id": project["id"], "title": "Owned activity"})).json()
    assigned = await client.post(f"/api/v1/tasks/{task['id']}/assignments", headers=member_auth, json={
        "user_id": registered.json()["user"]["id"], "subject_key": "spoofed", "subject_label": "Spoofed",
        "responsibility": "responsible",
    })
    assert assigned.status_code == 201, assigned.text
    assert assigned.json()["subject_key"] == f"user:{registered.json()['user']['id']}"
    assert assigned.json()["subject_label"] == "Member"
    outsider = await client.post("/api/v1/auth/register", json={"email": "outsider@example.com", "password": "strong-test-password", "display_name": "Outsider"})
    rejected_assignee = await client.post(f"/api/v1/tasks/{task['id']}/assignments", headers=member_auth, json={
        "user_id": outsider.json()["user"]["id"], "subject_key": "outsider", "subject_label": "Outsider",
        "responsibility": "responsible",
    })
    assert rejected_assignee.status_code == 422
    assert rejected_assignee.json()["detail"]["code"] == "assignee_not_project_user"
    denied_admin = await client.post("/api/v1/boards", headers=member_auth, json={"project_id": project["id"], "name": "Denied"})
    assert denied_admin.status_code == 403
    assert (await client.patch(f"/api/v1/projects/{project['id']}/memberships/{membership_id}", headers=auth, json={"role": "administrator"})).status_code == 200
    allowed_admin = await client.post("/api/v1/boards", headers=member_auth, json={"project_id": project["id"], "name": "Allowed"})
    assert allowed_admin.status_code == 201


async def test_only_project_owner_can_delete_project(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    registered = await client.post("/api/v1/auth/register", json={
        "email": "delete-project-member@example.com",
        "password": "strong-test-password",
        "display_name": "Project Member",
    })
    member_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": "delete-project-member@example.com", "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text

    denied = await client.delete(f"/api/v1/projects/{project['id']}", headers=member_auth)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Only the project owner can delete this project"

    deleted = await client.delete(f"/api/v1/projects/{project['id']}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    assert all(item["id"] != project["id"] for item in (await client.get("/api/v1/projects", headers=auth)).json())
    assert (await client.get(f"/api/v1/projects/{project['id']}", headers=auth)).status_code == 404
    assert (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).status_code == 404
    assert (await client.delete(f"/api/v1/projects/{project['id']}", headers=auth)).status_code == 404

    async with SessionLocal() as session:
        saved = await session.get(Project, UUID(project["id"]))
        assert saved is not None and saved.deleted_at is not None


async def test_public_pricing_uses_the_authoritative_entitlement_catalogue(client: AsyncClient):
    response = await client.get("/api/v1/public/plans")
    assert response.status_code == 200, response.text
    plans = response.json()
    # Individual is retired: Team costs the same per editor and starts at one.
    assert [plan["key"] for plan in plans] == ["free", "team", "enterprise"]
    assert plans[0]["price_monthly_usd"] == 0
    assert plans[1]["deployments"]["hosted"]["monthly"]["amount_usd"] == 6
    assert plans[1]["deployments"]["hosted"]["monthly"]["pricing_unit"] == "editor"
    assert plans[1]["deployments"]["hosted"]["monthly"]["minimum_seats"] == 1
    assert plans[1]["deployments"]["hosted"]["yearly"]["amount_usd"] == 60
    assert plans[1]["max_historical_model_count"] == 200
    # Extra-seat add-ons are not sold separately; Team is priced per editor.
    assert plans[1]["per_seat_price_monthly_usd"] is None
    assert plans[1]["extra_seat_checkout_available"] is False
    assert "Additional editor seats available" not in plans[1]["features"]
    assert all(plan["limits"]["ai_credits"] is None for plan in plans)
    packs = (await client.get("/api/v1/public/credit-packs")).json()
    assert [(pack["name"], pack["price_usd"]) for pack in packs] == [
        ("Starter Pack", 5), ("Basic Pack", 10), ("Plus Pack", 25), ("Power Pack", 50),
    ]


async def test_organization_admin_lists_and_manages_project_access_without_content_access(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    administrator = await client.post("/api/v1/auth/register", json={
        "email": "workspace-admin@example.com",
        "password": "strong-test-password",
        "display_name": "Workspace Admin",
    })
    administrator_auth = {"Authorization": f"Bearer {administrator.json()['access_token']}"}
    ordinary_member = await client.post("/api/v1/auth/register", json={
        "email": "workspace-member@example.com",
        "password": "strong-test-password",
        "display_name": "Workspace Member",
    })
    ordinary_member_auth = {"Authorization": f"Bearer {ordinary_member.json()['access_token']}"}
    organization_id = project["organization_id"]
    assert (await client.post(f"/api/v1/organizations/{organization_id}/members", headers=auth, json={
        "email": "workspace-admin@example.com", "role": "administrator",
    })).status_code == 201
    assert (await client.post(f"/api/v1/organizations/{organization_id}/members", headers=auth, json={
        "email": "workspace-member@example.com", "role": "member",
    })).status_code == 201

    administrator_projects = (await client.get("/api/v1/projects", headers=administrator_auth)).json()
    access_card = next(item for item in administrator_projects if item["id"] == project["id"])
    assert access_card == {
        "id": project["id"],
        "name": project["name"],
        "description": project["description"],
        "owner_id": project["owner_id"],
        "organization_id": organization_id,
        "project_role": None,
        "member_count": 1,
        "model_object_count": 0,
        "model_object_counted_at": None,
        "can_open": False,
        "can_manage_access": True,
    }
    assert (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=administrator_auth)).status_code == 404
    roster = await client.get(f"/api/v1/projects/{project['id']}/memberships", headers=administrator_auth)
    assert roster.status_code == 200
    assert [item["role"] for item in roster.json()] == ["owner"]

    self_membership = await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=administrator_auth, json={
        "email": "workspace-admin@example.com", "role": "viewer",
    })
    assert self_membership.status_code == 201, self_membership.text
    updated_card = next(item for item in (await client.get("/api/v1/projects", headers=administrator_auth)).json() if item["id"] == project["id"])
    assert updated_card["project_role"] == "viewer"
    assert updated_card["can_open"] is True
    assert updated_card["member_count"] == 2
    assert (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=administrator_auth)).status_code == 200

    ordinary_projects = (await client.get("/api/v1/projects", headers=ordinary_member_auth)).json()
    assert all(item["id"] != project["id"] for item in ordinary_projects)
    assert (await client.get(f"/api/v1/projects/{project['id']}/memberships", headers=ordinary_member_auth)).status_code == 404


async def test_timeline_view_preferences_are_personal_and_shared_range_reset_is_atomic(
    client: AsyncClient, auth: dict[str, str]
):
    project, _board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    timeline_response = await client.post("/api/v1/timelines", headers=auth, json={
        "project_id": project["id"],
        "name": "Long programme",
        "range_start": "2026-08-16",
        "range_end": "2029-07-14",
        "display_config": {"rangeMode": "fixed", "gridFrequency": "weekly"},
    })
    assert timeline_response.status_code == 201, timeline_response.text
    timeline = timeline_response.json()

    viewer = await client.post("/api/v1/auth/register", json={
        "email": "timeline-viewer@example.com", "password": "strong-test-password", "display_name": "Timeline Viewer",
    })
    editor = await client.post("/api/v1/auth/register", json={
        "email": "timeline-editor@example.com", "password": "strong-test-password", "display_name": "Timeline Editor",
    })
    viewer_auth = {"Authorization": f"Bearer {viewer.json()['access_token']}"}
    editor_auth = {"Authorization": f"Bearer {editor.json()['access_token']}"}
    assert (await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={"email": "timeline-viewer@example.com", "role": "viewer"})).status_code == 201
    assert (await client.post(f"/api/v1/projects/{project['id']}/memberships", headers=auth, json={"email": "timeline-editor@example.com", "role": "editor"})).status_code == 201

    inherited = (await client.get(f"/api/v1/timelines/{timeline['id']}/preferences", headers=viewer_auth)).json()
    assert inherited["grid_frequency"] == "weekly"
    assert inherited["shared_grid_frequency"] == "weekly"
    assert inherited["shared_hierarchy_filter"] == "all"
    assert inherited["personal_overrides"] == {"hierarchy": False, "lane_hierarchy": False, "grid": False, "date_range": False}
    assert inherited["user_filter_ids"] == []
    assert inherited["sort_mode"] == "outline"
    saved = await client.put(f"/api/v1/timelines/{timeline['id']}/preferences", headers=viewer_auth, json={
        "hierarchy_filter": "level:2",
        "expanded_branches": ["branch-a"],
        "table_preferences": {"frozenColumnCount": 2},
        "user_filter_ids": [str(uuid4()), str(uuid4())],
        "sort_mode": "start_asc",
        "grid_frequency": "auto",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["personal_overrides"]["hierarchy"] is True
    assert saved.json()["personal_overrides"]["grid"] is True
    personal = await client.put(f"/api/v1/timelines/{timeline['id']}/visible-range", headers=viewer_auth, json={
        "scope": "personal", "start": "2027-01-01", "finish": "2027-06-30",
    })
    assert personal.status_code == 200, personal.text
    assert personal.json()["preference"]["visible_range_start"] == "2027-01-01"
    assert (await client.put(f"/api/v1/timelines/{timeline['id']}/visible-range", headers=viewer_auth, json={
        "scope": "project", "start": "2027-01-01", "finish": "2027-06-30",
    })).status_code == 403
    assert (await client.put(f"/api/v1/timelines/{timeline['id']}/preferences", headers=viewer_auth, json={
        "visible_range_start": "2027-01-01",
    })).status_code == 422
    assert (await client.put(f"/api/v1/timelines/{timeline['id']}/visible-range", headers=viewer_auth, json={
        "scope": "personal", "start": "2027-06-30", "finish": "2027-01-01",
    })).status_code == 422

    editor_saved = await client.put(f"/api/v1/timelines/{timeline['id']}/preferences", headers=editor_auth, json={
        "hierarchy_filter": "all",
        "expanded_branches": [],
        "table_preferences": {"columnOrder": ["activity"]},
        "user_filter_ids": [],
        "sort_mode": "start_desc",
        "grid_frequency": "monthly",
        "visible_range_start": "2028-01-01",
        "visible_range_end": "2028-12-31",
    })
    assert editor_saved.status_code == 200, editor_saved.text
    denied_shared_grid = await client.put(f"/api/v1/timelines/{timeline['id']}/display-preferences", headers=viewer_auth, json={
        "scope": "project", "setting": "grid", "value": "daily", "baseRevision": timeline["revision"],
    })
    assert denied_shared_grid.status_code == 403
    shared_grid = await client.put(f"/api/v1/timelines/{timeline['id']}/display-preferences", headers=editor_auth, json={
        "scope": "project", "setting": "grid", "value": "daily", "baseRevision": timeline["revision"],
    })
    assert shared_grid.status_code == 200, shared_grid.text
    assert shared_grid.json()["preference"]["shared_grid_frequency"] == "daily"
    shared_hierarchy = await client.put(f"/api/v1/timelines/{timeline['id']}/display-preferences", headers=editor_auth, json={
        "scope": "project", "setting": "hierarchy", "value": "level:1", "baseRevision": shared_grid.json()["timeline"]["revision"],
    })
    assert shared_hierarchy.status_code == 200, shared_hierarchy.text
    stale_shared = await client.put(f"/api/v1/timelines/{timeline['id']}/display-preferences", headers=editor_auth, json={
        "scope": "project", "setting": "grid", "value": "monthly", "baseRevision": timeline["revision"],
    })
    assert stale_shared.status_code == 409
    shared = await client.put(f"/api/v1/timelines/{timeline['id']}/visible-range", headers=editor_auth, json={
        "scope": "project", "start": "2026-09-01", "finish": "2029-06-30",
    })
    assert shared.status_code == 200, shared.text
    assert shared.json()["timeline"]["range_start"] == "2026-09-01"

    viewer_after = (await client.get(f"/api/v1/timelines/{timeline['id']}/preferences", headers=viewer_auth)).json()
    editor_after = (await client.get(f"/api/v1/timelines/{timeline['id']}/preferences", headers=editor_auth)).json()
    assert viewer_after["visible_range_start"] is None and viewer_after["visible_range_end"] is None
    assert viewer_after["grid_frequency"] == "daily"
    assert viewer_after["hierarchy_filter"] == "level:1"
    assert viewer_after["personal_overrides"] == {"hierarchy": False, "lane_hierarchy": False, "grid": False, "date_range": False}
    assert viewer_after["table_preferences"] == {"frozenColumnCount": 2}
    assert viewer_after["user_filter_ids"] == saved.json()["user_filter_ids"]
    assert viewer_after["sort_mode"] == "start_asc"
    assert editor_after["visible_range_start"] is None and editor_after["visible_range_end"] is None
    assert editor_after["grid_frequency"] == "daily"
    assert editor_after["hierarchy_filter"] == "level:1"
    assert editor_after["table_preferences"] == {"columnOrder": ["activity"]}
    assert editor_after["user_filter_ids"] == []
    assert editor_after["sort_mode"] == "start_desc"

    invalid_sort = await client.put(f"/api/v1/timelines/{timeline['id']}/preferences", headers=viewer_auth, json={
        "sort_mode": "finish_asc",
    })
    assert invalid_sort.status_code == 422
async def test_board_can_be_dragged_into_and_out_of_an_explorer_folder(client, auth):
    project_response = await client.post('/api/v1/projects', headers=auth, json={'name': 'Board filing', 'description': ''})
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post('/api/v1/boards', headers=auth, json={'project_id': project['id'], 'name': 'Filed board'})
    assert board_response.status_code == 201, board_response.text
    board = board_response.json()
    folder_response = await client.post(f"/api/v1/projects/{project['id']}/board-folders", headers=auth, json={'name': 'Operations'})
    assert folder_response.status_code == 201, folder_response.text
    folder = folder_response.json()

    filed = await client.patch(f"/api/v1/boards/{board['id']}", headers=auth, json={'folder_id': folder['id']})
    assert filed.status_code == 200, filed.text
    assert filed.json()['folder_id'] == folder['id']
    listed = await client.get(f"/api/v1/projects/{project['id']}/boards", headers=auth)
    assert next(item for item in listed.json() if item['id'] == board['id'])['folder_id'] == folder['id']

    unfiled = await client.patch(f"/api/v1/boards/{board['id']}", headers=auth, json={'folder_id': None})
    assert unfiled.status_code == 200, unfiled.text
    assert unfiled.json()['folder_id'] is None


async def test_bpmn_default_folder_persistence_moves_and_versions(client: AsyncClient, auth: dict[str, str]):
    from app.models import ModelObject, ModelObjectFolder
    from app.project_versions import SECTION_FIELDS, _restore_rows

    project, _ = await create_project_board(client, auth)
    base = f"/api/v1/projects/{project['id']}"

    async def folder(name, **location):
        response = await client.post(f"{base}/model-object-folders", headers=auth, json={"name": name, **location})
        assert response.status_code == 201, response.text
        return response.json()

    root = await folder("BPMN subprocesses", root_group="bpmn")
    nested = await folder("Nested processes", parent_folder_id=root["id"])
    ordinary = await folder("Operations")
    assert root["root_group"] == "bpmn"
    assert nested["root_group"] is None
    assert ordinary["root_group"] is None
    listed = (await client.get(f"{base}/model-object-folders", headers=auth)).json()
    assert next(f for f in listed if f["id"] == root["id"])["root_group"] == "bpmn"

    invalid = await client.post(f"{base}/model-object-folders", headers=auth, json={
        "name": "Invalid", "parent_folder_id": root["id"], "root_group": "bpmn",
    })
    assert invalid.status_code == 422
    cycle = await client.patch(f"{base}/model-object-folders/{root['id']}", headers=auth, json={"parent_folder_id": nested["id"]})
    assert cycle.status_code == 422

    async with SessionLocal() as session:
        process = ModelObject(project_id=UUID(project["id"]), object_type="bpmnContainer", name="Purchase to pay")
        session.add(process)
        await session.commit()
        process_id = str(process.id)
    for destination in [nested["id"], ordinary["id"], None]:
        moved = await client.patch(f"{base}/model-objects/{process_id}", headers=auth, json={"folder_id": destination})
        assert moved.status_code == 200, moved.text
        assert moved.json()["folder_id"] == destination
        assert moved.json()["object_type"] == "bpmnContainer"

    baseline = await client.post(f"{base}/versions", headers=auth, json={"label": "BPMN folders"})
    assert baseline.status_code == 201, baseline.text
    moved_root = await client.patch(f"{base}/model-object-folders/{root['id']}", headers=auth, json={"parent_folder_id": ordinary["id"]})
    assert moved_root.status_code == 200, moved_root.text
    assert moved_root.json()["root_group"] is None
    restored = await client.post(f"{base}/versions/{baseline.json()['id']}/restore", headers=auth, json={"confirmation": "RESTORE"})
    assert restored.status_code == 200, restored.text
    listed = (await client.get(f"{base}/model-object-folders", headers=auth)).json()
    assert next(f for f in listed if f["id"] == root["id"])["root_group"] == "bpmn"

    deleted = await client.delete(f"{base}/model-object-folders/{root['id']}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    listed = (await client.get(f"{base}/model-object-folders", headers=auth)).json()
    promoted = next(f for f in listed if f["id"] == nested["id"])
    assert promoted["parent_folder_id"] is None
    assert promoted["root_group"] == "bpmn"
    moved_out = await client.patch(f"{base}/model-object-folders/{nested['id']}", headers=auth, json={"parent_folder_id": None})
    assert moved_out.json()["root_group"] is None
    moved_back = await client.patch(f"{base}/model-object-folders/{nested['id']}", headers=auth, json={"parent_folder_id": None, "root_group": "bpmn"})
    assert moved_back.json()["root_group"] == "bpmn"

    # Snapshots created before root_group existed must clear, rather than retain, the marker.
    old_row = {key: value for key, value in promoted.items() if key != "root_group"}
    async with SessionLocal() as session:
        await _restore_rows(session, ModelObjectFolder, {nested["id"]: old_row}, SECTION_FIELDS["model_object_folders"][1], deferred_fields=("parent_folder_id",))
        await session.commit()
        assert (await session.get(ModelObjectFolder, UUID(nested["id"]))).root_group is None


async def test_viewers_cannot_change_bpmn_folder_placement(client: AsyncClient, auth: dict[str, str]):
    from app.models import ModelObject, User
    from app.security import create_access_token

    project, _ = await create_project_board(client, auth)
    base = f"/api/v1/projects/{project['id']}"
    async with SessionLocal() as session:
        viewer_user = User(email="folder-viewer@example.com", display_name="Folder viewer", **({"password_hash": "unused-test-password"} if hasattr(User, "password_hash") else {}))
        session.add(viewer_user)
        await session.commit()
        viewer = {"Authorization": f"Bearer {create_access_token(viewer_user.id)}"}
    membership = await client.post(f"{base}/memberships", headers=auth, json={"email": "folder-viewer@example.com", "role": "viewer"})
    assert membership.status_code in (200, 201), membership.text
    folder = (await client.post(f"{base}/model-object-folders", headers=auth, json={"name": "BPMN child", "root_group": "bpmn"})).json()
    async with SessionLocal() as session:
        process = ModelObject(project_id=UUID(project["id"]), object_type="bpmnContainer", name="Read only process")
        session.add(process)
        await session.commit()
        process_id = str(process.id)
    assert (await client.post(f"{base}/model-object-folders", headers=viewer, json={"name": "Denied", "root_group": "bpmn"})).status_code == 403
    assert (await client.patch(f"{base}/model-object-folders/{folder['id']}", headers=viewer, json={"root_group": None})).status_code == 403
    assert (await client.patch(f"{base}/model-objects/{process_id}", headers=viewer, json={"folder_id": folder['id']})).status_code == 403
