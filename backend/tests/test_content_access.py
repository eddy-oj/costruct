from __future__ import annotations

from uuid import uuid4

from httpx import AsyncClient

from test_api import create_project_board, enable_team_collaboration


async def register_member(
    client: AsyncClient,
    owner_auth: dict[str, str],
    project_id: str,
    *,
    email: str,
    role: str,
) -> tuple[dict, dict[str, str]]:
    registration = await client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "strong-test-password",
        "display_name": email.split("@", 1)[0].title(),
    })
    auth = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project_id}/memberships",
        headers=owner_auth,
        json={"email": email, "role": role},
    )
    assert membership.status_code == 201, membership.text
    return registration.json()["user"], auth


async def test_board_policy_hides_denied_users_and_caps_project_roles(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    viewer, viewer_auth = await register_member(
        client, auth, project["id"], email="access-viewer@example.com", role="viewer"
    )
    editor, editor_auth = await register_member(
        client, auth, project["id"], email="access-editor@example.com", role="editor"
    )

    saved = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/board/{board['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [
            {"user_id": viewer["id"], "permission": "edit"},
            {"user_id": editor["id"], "permission": "none"},
        ]},
    )
    assert saved.status_code == 200, saved.text
    viewer_row = next(item for item in saved.json()["members"] if item["user_id"] == viewer["id"])
    assert viewer_row["permission"] == "edit"
    assert viewer_row["effective_permission"] == "view"

    assert (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=viewer_auth)).status_code == 200
    denied = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=editor_auth)
    assert denied.status_code == 404
    assert (await client.get(f"/api/v1/projects/{project['id']}/boards", headers=editor_auth)).json() == []


async def test_item_folder_policy_redacts_canvas_content_and_rejects_view_only_edits(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    viewer, viewer_auth = await register_member(
        client, auth, project["id"], email="redacted@example.com", role="viewer"
    )
    editor, editor_auth = await register_member(
        client, auth, project["id"], email="readonly@example.com", role="editor"
    )
    folder = (await client.post(
        f"/api/v1/projects/{project['id']}/model-object-folders",
        headers=auth,
        json={"name": "Protected"},
    )).json()
    item = (await client.post(
        f"/api/v1/projects/{project['id']}/model-objects",
        headers=auth,
        json={
            "name": "Secret component", "object_type": "item", "icon": "S",
            "node_shape": "rectangle", "fill_color": "#111111",
            "border_color": "#ffffff", "text_color": "#ffffff",
        },
    )).json()
    moved = await client.patch(
        f"/api/v1/projects/{project['id']}/model-objects/{item['id']}",
        headers=auth,
        json={"folder_id": folder["id"]},
    )
    assert moved.status_code == 200, moved.text
    node_id = str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
                "clientRequestId": str(uuid4()), "baseRevision": 0,
                "operations": [{"entity": "node", "action": "create", "id": node_id, "data": {
                    "model_object_id": item["id"], "node_type": "item", "label": {"text": "Secret component"},
                    "payload": {"modelObjectReference": True, "modelObjectType": "item"},
                }}],
        },
    )
    assert created.status_code == 200, created.text
    restricted = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/model_object_folder/{folder['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [
            {"user_id": viewer["id"], "permission": "none"},
            {"user_id": editor["id"], "permission": "view"},
        ]},
    )
    assert restricted.status_code == 200, restricted.text

    owner_item = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects/{item['id']}", headers=auth
    )
    assert owner_item.status_code == 200, owner_item.text
    assert owner_item.json()["effective_permission"] == "edit"
    assert "model_object;dur=" in owner_item.headers["server-timing"]
    viewer_item = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects/{item['id']}", headers=viewer_auth
    )
    assert viewer_item.status_code == 404
    editor_item = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects/{item['id']}", headers=editor_auth
    )
    assert editor_item.status_code == 200, editor_item.text
    assert editor_item.json()["effective_permission"] == "view"

    viewer_snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=viewer_auth)
    assert viewer_snapshot.status_code == 200
    assert viewer_snapshot.json()["nodes"] == []
    editor_snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=editor_auth)
    assert editor_snapshot.json()["nodes"][0]["id"] == node_id
    assert editor_snapshot.json()["access"]["modelObjects"][item["id"]] == "view"

    cached_paint = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=editor_auth,
    )
    assert cached_paint.status_code == 200
    assert cached_paint.json()["nodes"]
    denied_after_cache = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/model_object_folder/{folder['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": []},
    )
    assert denied_after_cache.status_code == 200, denied_after_cache.text
    refreshed_paint = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=editor_auth,
    )
    assert refreshed_paint.status_code == 200
    assert refreshed_paint.json()["nodes"] == []
    assert refreshed_paint.json().get("paintStale") is None
    assert "snapshot_cache;desc=hit" not in refreshed_paint.headers["server-timing"]
    restored = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/model_object_folder/{folder['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [
            {"user_id": editor["id"], "permission": "view"},
        ]},
    )
    assert restored.status_code == 200, restored.text

    denied_edit = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=editor_auth,
        json={
            "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
            "operations": [{"entity": "node", "action": "update", "id": node_id, "data": {"x": 42}}],
        },
    )
    assert denied_edit.status_code == 403
    assert denied_edit.json()["detail"]["code"] == "content_access_read_only"


async def test_bpmn_source_link_requires_edit_access_to_the_source(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    editor, editor_auth = await register_member(
        client, auth, project["id"], email="source-readonly@example.com", role="editor"
    )
    folder = (await client.post(
        f"/api/v1/projects/{project['id']}/model-object-folders", headers=auth, json={"name": "Protected source"},
    )).json()
    source = (await client.post(
        f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
        json={"name": "Protected capability", "object_type": "item", "icon": "P"},
    )).json()
    assert (await client.patch(
        f"/api/v1/projects/{project['id']}/model-objects/{source['id']}", headers=auth, json={"folder_id": folder["id"]},
    )).status_code == 200
    process_id, task_id = str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": process_id, "data": {"node_type": "bpmnContainer", "label": {"text": "Process"}, "payload": {"bpmn_process_container_id": process_id}}},
            {"entity": "node", "action": "create", "id": task_id, "data": {"node_type": "bpmnTask", "parent_node_id": process_id, "label": {"text": "Task"}, "payload": {"bpmn_process_container_id": process_id}}},
        ],
    })
    assert created.status_code == 200, created.text
    restricted = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/model_object_folder/{folder['id']}", headers=auth,
        json={"mode": "restricted", "grants": [{"user_id": editor["id"], "permission": "view"}]},
    )
    assert restricted.status_code == 200, restricted.text
    denied = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=editor_auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": created.json()["revision"],
        "operations": [{"entity": "node", "action": "update", "id": task_id, "data": {"source_model_object_id": source["id"]}}],
    })
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "content_access_read_only"


async def test_item_folder_read_only_policy_blocks_filing_and_structure_changes(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    editor, editor_auth = await register_member(client, auth, project["id"], email="folder-structure@example.com", role="editor")
    base = f"/api/v1/projects/{project['id']}"
    folder = (await client.post(f"{base}/model-object-folders", headers=auth, json={"name": "Protected BPMN folder", "root_group": "bpmn"})).json()
    item = (await client.post(f"{base}/model-objects", headers=auth, json={"name": "Unfiled component", "object_type": "item", "icon": "S"})).json()
    policy = await client.put(f"{base}/content-access/model_object_folder/{folder['id']}", headers=auth, json={"mode": "restricted", "grants": [{"user_id": editor["id"], "permission": "view"}]})
    assert policy.status_code == 200, policy.text
    assert (await client.patch(f"{base}/model-objects/{item['id']}", headers=editor_auth, json={"folder_id": folder["id"]})).status_code == 403
    assert (await client.patch(f"{base}/model-object-folders/{folder['id']}", headers=editor_auth, json={"root_group": None})).status_code == 403
    assert (await client.post(f"{base}/model-object-folders", headers=editor_auth, json={"name": "Denied child", "parent_folder_id": folder["id"]})).status_code == 403
    assert (await client.delete(f"{base}/model-object-folders/{folder['id']}", headers=editor_auth)).status_code == 403
