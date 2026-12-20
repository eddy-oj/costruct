import asyncio
from uuid import uuid4

from httpx import AsyncClient

from app import model_explorer


async def create_explorer_graph(client: AsyncClient, auth: dict[str, str]) -> tuple[dict, dict, dict[str, str]]:
    project = (await client.post(
        "/api/v1/projects", headers=auth,
        json={"name": "Model explorer", "description": ""},
    )).json()
    board = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Object relationships"},
    )).json()
    node_ids = {name: str(uuid4()) for name in ("order", "payment", "settlement")}
    object_ids = {}
    for name in node_ids:
        response = await client.post(
            f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
            json={"name": name.title(), "object_type": "item", "icon": "◆"},
        )
        assert response.status_code == 201, response.text
        object_ids[name] = response.json()["id"]

    def node(name: str, x: int) -> dict:
        return {
            "entity": "node", "action": "create", "id": node_ids[name],
            "data": {
                "node_type": "icon", "x": x, "y": 80, "width": 180, "height": 72,
                "model_object_id": object_ids[name],
                "style": {}, "label": {"text": name.title()},
                "payload": {"modelObjectReference": True}, "sort_order": x,
            },
        }

    def edge(source: str, target: str, order: int) -> dict:
        return {
            "entity": "edge", "action": "create", "id": str(uuid4()),
            "data": {
                "source_node_id": node_ids[source], "target_node_id": node_ids[target],
                "source": {}, "target": {}, "waypoints": [], "routing": "smoothstep",
                "style": {"relationshipType": "business-flow"}, "label": "Next",
                "directed": True, "rewirable": True, "sort_order": order,
            },
        }

    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations", headers=auth,
        json={
            "clientRequestId": str(uuid4()), "baseRevision": 0,
            "operations": [
                node("order", 40), node("payment", 260), node("settlement", 480),
                edge("order", "payment", 4), edge("payment", "settlement", 5),
            ],
        },
    )
    assert created.status_code == 200, created.text
    return project, board, object_ids


async def test_model_explorer_endpoint_returns_bounded_multi_hop_objects(client: AsyncClient, auth: dict[str, str]):
    project, board, objects = await create_explorer_graph(client, auth)
    response = await client.get(
        f"/api/v1/projects/{project['id']}/model-explorer", headers=auth,
        params={"focus_object_id": objects["order"], "depth": 2},
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["focusObjectId"] == objects["order"]
    assert {item["name"] for item in result["objects"]} == {"Order", "Payment", "Settlement"}
    assert [item["hop"] for item in result["objects"]] == [0, 1, 2]
    assert result["counts"] == {
        "totalObjects": 3, "totalRelationships": 2,
        "returnedObjects": 3, "returnedRelationships": 2,
    }
    assert all(item["occurrences"][0]["boardId"] == board["id"] for item in result["relationships"])


async def test_model_object_directory_can_be_filtered_to_a_board_and_object_type(client: AsyncClient, auth: dict[str, str]):
    project, board, _ = await create_explorer_graph(client, auth)
    orphan = await client.post(
        f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
        json={"name": "Unplaced role", "object_type": "role", "icon": "R"},
    )
    assert orphan.status_code == 201, orphan.text

    board_items = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
        params={"board_id": board["id"], "object_type": "item"},
    )
    assert board_items.status_code == 200, board_items.text
    assert {item["name"] for item in board_items.json()} == {"Order", "Payment", "Settlement"}

    board_roles = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects", headers=auth,
        params={"board_id": board["id"], "object_type": "role"},
    )
    assert board_roles.status_code == 200, board_roles.text
    assert board_roles.json() == []


async def test_model_explorer_stale_lineage_board_is_generic_not_found(client: AsyncClient, auth: dict[str, str]):
    project, _, objects = await create_explorer_graph(client, auth)
    response = await client.get(
        f"/api/v1/projects/{project['id']}/model-explorer", headers=auth,
        params={
            "focus_object_id": objects["order"], "view": "lineage",
            "board_id": str(uuid4()),
        },
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Content resource not found"}


async def test_model_explorer_frontier_limit_returns_narrowing_guidance(
    client: AsyncClient, auth: dict[str, str], monkeypatch,
):
    project, _, objects = await create_explorer_graph(client, auth)
    monkeypatch.setattr(model_explorer, "MAX_FRONTIER_EDGES", 1)
    response = await client.get(
        f"/api/v1/projects/{project['id']}/model-explorer", headers=auth,
        params={"focus_object_id": objects["payment"]},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "This object has too many relationships for one request. Choose a more specific object."


async def test_model_explorer_timeout_is_reported_as_a_recoverable_limit(
    client: AsyncClient, auth: dict[str, str], monkeypatch,
):
    project, _, objects = await create_explorer_graph(client, auth)

    async def slow_neighborhood(*_args, **_kwargs):
        await asyncio.sleep(0.05)
        return {}

    monkeypatch.setattr(model_explorer, "_model_object_neighborhood", slow_neighborhood)
    monkeypatch.setattr(model_explorer, "MAX_EXPLORER_QUERY_SECONDS", 0.001)
    response = await client.get(
        f"/api/v1/projects/{project['id']}/model-explorer", headers=auth,
        params={"focus_object_id": objects["order"]},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "This neighbourhood took too long to explore. Reduce the levels or choose a relationship type."
