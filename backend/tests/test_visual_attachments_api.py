from __future__ import annotations

from uuid import UUID, uuid4

from httpx import AsyncClient

from app.database import SessionLocal
from app.models import CanvasEdge, CanvasNode, ModelObject
from test_api import enable_team_collaboration
from test_content_access import register_member


async def create_project_board(client: AsyncClient, auth: dict[str, str], *, name: str = "Canvas"):
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Visual attachment test", "description": ""},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": name},
    )
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


def node_create(node_id: str, node_type: str, *, parent_node_id: str | None = None, payload=None, **data):
    return {
        "entity": "node",
        "action": "create",
        "id": node_id,
        "data": {
            "node_type": node_type,
            "x": 20,
            "y": 20,
            "width": 180,
            "height": 100,
            "style": {},
            "label": {"text": node_id},
            "layer_index": 0,
            "parent_node_id": parent_node_id,
            "payload": payload or {},
            **data,
        },
    }


async def test_visual_group_creation_is_disabled_but_legacy_groups_can_be_dissolved(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    rejected_group_id = str(uuid4())
    rejected_create = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [node_create(
                rejected_group_id,
                "container",
                payload={"visualGroup": True},
            )],
        },
    )
    assert rejected_create.status_code == 422
    assert rejected_create.json()["detail"]["code"] == "visual_group_creation_disabled"

    parent_id, child_id = str(uuid4()), str(uuid4())
    ordinary_hierarchy = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                node_create(parent_id, "rect", payload={"visualGroup": False}),
                node_create(child_id, "rect", parent_node_id=parent_id),
            ],
        },
    )
    assert ordinary_hierarchy.status_code == 200, ordinary_hierarchy.text
    revision = ordinary_hierarchy.json()["revision"]

    rejected_conversion = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{
                "entity": "node",
                "action": "update",
                "id": parent_id,
                "data": {"payload": {"visualGroup": True}},
            }],
        },
    )
    assert rejected_conversion.status_code == 422
    assert rejected_conversion.json()["detail"]["code"] == "visual_group_creation_disabled"

    legacy_group_id, legacy_member_id = uuid4(), uuid4()
    async with SessionLocal() as session:
        session.add_all([
            CanvasNode(
                id=legacy_group_id,
                board_id=UUID(board["id"]),
                node_type="container",
                label={"text": "Legacy group"},
                payload={"visualGroup": True},
            ),
            CanvasNode(
                id=legacy_member_id,
                board_id=UUID(board["id"]),
                node_type="rect",
                label={"text": "Legacy member"},
                parent_node_id=legacy_group_id,
            ),
        ])
        await session.commit()

    rejected_membership = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{
                "entity": "node",
                "action": "update",
                "id": child_id,
                "data": {"parent_node_id": str(legacy_group_id)},
            }],
        },
    )
    assert rejected_membership.status_code == 422
    assert rejected_membership.json()["detail"]["code"] == "visual_group_creation_disabled"

    dissolved = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [
                {
                    "entity": "node",
                    "action": "update",
                    "id": str(legacy_member_id),
                    "data": {"parent_node_id": None},
                },
                {
                    "entity": "node",
                    "action": "update",
                    "id": str(legacy_group_id),
                    "data": {"payload": {"visualGroup": False}},
                },
            ],
        },
    )
    assert dissolved.status_code == 200, dissolved.text


async def test_visual_attachment_is_persisted_and_exposed_without_a_canvas_edge(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    parent_id, child_id = str(uuid4()), str(uuid4())
    response = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                node_create(parent_id, "rect"),
                node_create(
                    child_id,
                    "text",
                    parent_node_id=parent_id,
                    payload={"parentRelation": "visual_attachment"},
                ),
            ],
        },
    )
    assert response.status_code == 200, response.text

    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert snapshot["edges"] == []
    assert next(node for node in snapshot["nodes"] if node["id"] == child_id)["parent_node_id"] == parent_id
    assert snapshot["relationships"] == [{
        "id": snapshot["relationships"][0]["id"],
        "boardId": board["id"],
        "boardName": "Canvas",
        "source": parent_id,
        "target": child_id,
        "sourceModelObjectId": None,
        "targetModelObjectId": None,
        "direction": "source-to-target",
        "label": "Attached",
        "hierarchical": False,
        "kind": "attachment",
        "semanticType": "attachment",
        "bpmnType": None,
    }]
    repeated_snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert repeated_snapshot["relationships"][0]["id"] == snapshot["relationships"][0]["id"]

    neighborhood = await client.get(
        f"/api/v1/projects/{project['id']}/relationships",
        headers=auth,
        params={"node_id": parent_id, "board_id": board["id"], "scope": "board", "depth": 1},
    )
    assert neighborhood.status_code == 200, neighborhood.text
    assert neighborhood.json()["relationships"] == snapshot["relationships"]
    assert {node["id"] for node in neighborhood.json()["nodes"]} == {parent_id, child_id}


async def test_relationship_neighborhood_has_deterministic_hops_and_repeated_project_placements(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth, name="Primary")
    second_board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Repeated placement"},
    )).json()
    object_ids = [uuid4() for _ in range(4)]
    node_ids = [uuid4() for _ in range(4)]
    repeated_id = uuid4()
    async with SessionLocal() as session:
        session.add_all([
            ModelObject(
                id=object_id,
                project_id=UUID(project["id"]),
                object_type="canvas_node",
                name=f"Item {index}",
                metadata_values={},
            )
            for index, object_id in enumerate(object_ids)
        ])
        await session.flush()
        session.add_all([
            CanvasNode(
                id=node_id,
                board_id=UUID(board["id"]),
                model_object_id=object_ids[index],
                node_type="rect",
                label={"text": f"Item {index}"},
                payload={"modelObjectReference": True},
                sort_order=index,
            )
            for index, node_id in enumerate(node_ids)
        ])
        session.add(CanvasNode(
            id=repeated_id,
            board_id=UUID(second_board["id"]),
            model_object_id=object_ids[0],
            node_type="rect",
            label={"text": "Item 0 repeated"},
            payload={"modelObjectReference": True},
        ))
        await session.flush()
        session.add_all([
            CanvasEdge(
                id=uuid4(),
                board_id=UUID(board["id"]),
                source_node_id=node_ids[index],
                target_node_id=node_ids[index + 1],
                source={},
                target={},
                waypoints=[],
                routing="smoothstep",
                style={"relationshipType": "business-flow"},
                label="Next",
                directed=True,
                rewirable=False,
                sort_order=index,
            )
            for index in range(3)
        ])
        await session.commit()

    for depth, expected_hops in [(1, [0, 1]), (2, [0, 1, 2]), (3, [0, 1, 2, 3])]:
        response = await client.get(
            f"/api/v1/projects/{project['id']}/relationships",
            headers=auth,
            params={"node_id": str(node_ids[0]), "board_id": board["id"], "scope": "board", "depth": depth},
        )
        assert response.status_code == 200, response.text
        assert [item["hop"] for item in response.json()["nodes"]] == expected_hops
        assert {item["semanticType"] for item in response.json()["relationships"]} == {"business-flow"}

    project_response = await client.get(
        f"/api/v1/projects/{project['id']}/relationships",
        headers=auth,
        params={"node_id": str(node_ids[0]), "board_id": board["id"], "scope": "project", "depth": 1},
    )
    assert project_response.status_code == 200, project_response.text
    assert {str(node_ids[0]), str(repeated_id)} <= set(project_response.json()["startingNodeIds"])
    assert {
        item["id"] for item in project_response.json()["nodes"] if item["hop"] == 0
    } == {str(node_ids[0]), str(repeated_id)}


async def test_relationship_neighborhood_does_not_cross_or_count_a_hidden_bridge(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth, name="Permission boundary")
    await enable_team_collaboration(project)
    viewer, viewer_auth = await register_member(
        client,
        auth,
        project["id"],
        email="relationship-viewer@example.com",
        role="viewer",
    )
    protected_folder = (await client.post(
        f"/api/v1/projects/{project['id']}/model-object-folders",
        headers=auth,
        json={"name": "Protected bridge"},
    )).json()
    object_ids = [uuid4() for _ in range(3)]
    node_ids = [uuid4() for _ in range(3)]
    async with SessionLocal() as session:
        session.add_all([
            ModelObject(
                id=object_id,
                project_id=UUID(project["id"]),
                object_type="canvas_node",
                name=f"Permission item {index}",
                metadata_values={},
                folder_id=UUID(protected_folder["id"]) if index == 1 else None,
            )
            for index, object_id in enumerate(object_ids)
        ])
        await session.flush()
        session.add_all([
            CanvasNode(
                id=node_id,
                board_id=UUID(board["id"]),
                model_object_id=object_ids[index],
                node_type="rect",
                label={"text": f"Permission item {index}"},
                payload={"modelObjectReference": True},
                sort_order=index,
            )
            for index, node_id in enumerate(node_ids)
        ])
        await session.flush()
        session.add_all([
            CanvasEdge(
                id=uuid4(),
                board_id=UUID(board["id"]),
                source_node_id=node_ids[index],
                target_node_id=node_ids[index + 1],
                source={},
                target={},
                waypoints=[],
                routing="smoothstep",
                style={},
                label="Connects",
                directed=True,
                rewirable=False,
                sort_order=index,
            )
            for index in range(2)
        ])
        await session.commit()

    restricted = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/model_object_folder/{protected_folder['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [{"user_id": viewer["id"], "permission": "none"}]},
    )
    assert restricted.status_code == 200, restricted.text

    response = await client.get(
        f"/api/v1/projects/{project['id']}/relationships",
        headers=viewer_auth,
        params={"node_id": str(node_ids[0]), "board_id": board["id"], "scope": "board", "depth": 3},
    )
    assert response.status_code == 200, response.text
    assert response.json()["startingNodeIds"] == [str(node_ids[0])]
    assert [item["id"] for item in response.json()["nodes"]] == [str(node_ids[0])]
    assert response.json()["relationships"] == []
    assert response.json()["counts"] == {
        "totalNodes": 1,
        "totalRelationships": 0,
        "returnedNodes": 1,
        "returnedRelationships": 0,
    }

    hidden_start = await client.get(
        f"/api/v1/projects/{project['id']}/relationships",
        headers=viewer_auth,
        params={"node_id": str(node_ids[1]), "board_id": board["id"], "scope": "board", "depth": 1},
    )
    assert hidden_start.status_code == 404


async def test_relationship_neighborhood_filters_before_route_caps(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth, name="Large relationship map")
    node_count = 252
    object_ids = [uuid4() for _ in range(node_count)]
    node_ids = [uuid4() for _ in range(node_count)]
    async with SessionLocal() as session:
        session.add_all([
            ModelObject(
                id=object_id,
                project_id=UUID(project["id"]),
                object_type="canvas_node",
                name=f"Scale item {index}",
                metadata_values={},
            )
            for index, object_id in enumerate(object_ids)
        ])
        await session.flush()
        session.add_all([
            CanvasNode(
                id=node_id,
                board_id=UUID(board["id"]),
                model_object_id=object_ids[index],
                node_type="rect",
                label={"text": f"Scale item {index}"},
                payload={"modelObjectReference": True},
                sort_order=index,
            )
            for index, node_id in enumerate(node_ids)
        ])
        await session.flush()
        session.add_all([
            CanvasEdge(
                id=uuid4(),
                board_id=UUID(board["id"]),
                source_node_id=node_ids[0],
                target_node_id=node_ids[index],
                source={},
                target={},
                waypoints=[],
                routing="smoothstep",
                style={"relationshipType": "business-flow" if index == node_count - 1 else "enablement"},
                label="Target relationship" if index == node_count - 1 else "Enables",
                directed=True,
                rewirable=False,
                sort_order=index,
            )
            for index in range(1, node_count)
        ])
        await session.commit()

    unfiltered = await client.get(
        f"/api/v1/projects/{project['id']}/relationships",
        headers=auth,
        params={"node_id": str(node_ids[0]), "board_id": board["id"], "scope": "board", "depth": 1},
    )
    assert unfiltered.status_code == 200, unfiltered.text
    assert unfiltered.json()["truncated"] is True
    assert unfiltered.json()["counts"] == {
        "totalNodes": 252,
        "totalRelationships": 251,
        "returnedNodes": 250,
        "returnedRelationships": 249,
    }

    filtered = await client.get(
        f"/api/v1/projects/{project['id']}/relationships",
        headers=auth,
        params={
            "node_id": str(node_ids[0]),
            "board_id": board["id"],
            "scope": "board",
            "depth": 1,
            "semantic_type": "business-flow",
            "direction": "outgoing",
            "query": "scale item 251",
        },
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["truncated"] is False
    assert filtered.json()["counts"]["totalRelationships"] == 1
    assert filtered.json()["relationships"][0]["label"] == "Target relationship"
    assert {item["id"] for item in filtered.json()["nodes"]} == {str(node_ids[0]), str(node_ids[-1])}


async def test_parent_batch_validation_rejects_cycles_and_non_live_or_ineligible_parents(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    parent_id, child_id = str(uuid4()), str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                node_create(parent_id, "rect"),
                node_create(
                    child_id,
                    "text",
                    parent_node_id=parent_id,
                    payload={"parentRelation": "visual_attachment"},
                ),
            ],
        },
    )
    assert created.status_code == 200, created.text
    revision = created.json()["revision"]

    cycle = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{
                "entity": "node",
                "action": "update",
                "id": parent_id,
                "data": {"parent_node_id": child_id},
            }],
        },
    )
    assert cycle.status_code == 422
    assert cycle.json()["detail"]["code"] == "canvas_parent_cycle"

    second_board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Other board"},
    )).json()
    foreign_parent_id = str(uuid4())
    foreign = await client.post(
        f"/api/v1/boards/{second_board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [node_create(foreign_parent_id, "rect")],
        },
    )
    assert foreign.status_code == 200, foreign.text

    cross_board = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{
                "entity": "node",
                "action": "update",
                "id": child_id,
                "data": {"parent_node_id": foreign_parent_id},
            }],
        },
    )
    assert cross_board.status_code == 422
    assert cross_board.json()["detail"]["code"] == "invalid_canvas_parent"

    invalid_child = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{
                "entity": "node",
                "action": "update",
                "id": child_id,
                "data": {"node_type": "container", "payload": {"parentRelation": "visual_attachment"}},
            }],
        },
    )
    assert invalid_child.status_code == 422
    assert invalid_child.json()["detail"]["code"] == "visual_attachment_invalid_child"

    semantic_child = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{
                "entity": "node",
                "action": "update",
                "id": child_id,
                "data": {"payload": {
                    "parentRelation": "visual_attachment",
                    "modelObjectReference": True,
                }},
            }],
        },
    )
    assert semantic_child.status_code == 422
    assert semantic_child.json()["detail"]["code"] == "visual_attachment_semantic_child"


async def test_attached_parent_delete_requires_and_accepts_descendant_cascade(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    parent_id, child_id = str(uuid4()), str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                node_create(parent_id, "rect"),
                node_create(
                    child_id,
                    "text",
                    parent_node_id=parent_id,
                    payload={"parentRelation": "visual_attachment"},
                ),
            ],
        },
    )
    assert created.status_code == 200, created.text
    revision = created.json()["revision"]

    orphaning = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [{"entity": "node", "action": "delete", "id": parent_id}],
        },
    )
    assert orphaning.status_code == 422
    assert orphaning.json()["detail"]["code"] == "canvas_parent_delete_requires_descendants"

    cascaded = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": revision,
            "operations": [
                {"entity": "node", "action": "delete", "id": child_id},
                {"entity": "node", "action": "delete", "id": parent_id},
            ],
        },
    )
    assert cascaded.status_code == 200, cascaded.text
    assert set(cascaded.json()["deletedIds"]) == {parent_id, child_id}
    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.status_code == 200
    assert snapshot.json()["nodes"] == []
    assert snapshot.json()["relationships"] == []
