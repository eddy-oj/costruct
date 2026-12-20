from uuid import UUID, uuid4

from sqlalchemy import event

from app.database import SessionLocal, engine
from app.models import CanvasNode
from app.routers import boards as boards_router
from test_api import create_project_board, enable_team_collaboration
from test_content_access import register_member


async def test_first_paint_contains_filtered_links_and_rechecks_cached_access(client, auth):
    project, board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    _viewer, viewer_auth = await register_member(
        client, auth, project["id"], email="links-viewer@example.com", role="viewer",
    )
    target = (await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Linked board",
    })).json()
    process_id, source_id = uuid4(), uuid4()
    links = [
        {"id": str(uuid4()), "kind": "board", "label": "Board", "boardId": target["id"]},
        {"id": str(uuid4()), "kind": "process", "label": "Moved process", "boardId": board["id"], "nodeId": str(process_id)},
        {"id": str(uuid4()), "kind": "url", "label": "Catalogue", "url": "https://example.com/catalogue"},
        {"id": str(uuid4()), "kind": "board", "label": "Missing", "boardId": str(uuid4())},
    ]
    async with SessionLocal() as session:
        session.add_all([
            CanvasNode(id=process_id, board_id=UUID(target["id"]), node_type="bpmnContainer", payload={"bpmn_kind": "container"}),
            CanvasNode(id=source_id, board_id=UUID(board["id"]), node_type="rect", payload={"contentLinks": links, "linkDisplay": "list"}),
        ])
        await session.commit()

    async def paint_links():
        response = await client.get(f"/api/v1/boards/{board['id']}/snapshot?projection=paint", headers=viewer_auth)
        assert response.status_code == 200, response.text
        snapshot = response.json()
        row = next(row for row in snapshot["nodes"] if row[0] == str(source_id))
        assert snapshot["contentLinksDeferred"] == []
        assert snapshot["detailsDeferred"] == []
        assert row[11]["linkDisplay"] == "list"
        return row[11]["contentLinks"], response

    expected = [links[0], {**links[1], "boardId": target["id"]}, links[2]]
    assert (await paint_links())[0] == expected
    cached_links, cached_response = await paint_links()
    assert cached_links == expected
    assert "snapshot_cache;desc=hit" in cached_response.headers["server-timing"]
    restricted = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/board/{target['id']}",
        headers=auth, json={"mode": "restricted", "grants": []},
    )
    assert restricted.status_code == 200, restricted.text
    assert (await paint_links())[0] == [links[2]]


async def test_link_destination_queries_do_not_grow_with_card_count(client, auth):
    project, board = await create_project_board(client, auth)
    link = {"id": str(uuid4()), "kind": "board", "label": "Open", "boardId": board["id"]}
    values = {uuid4(): [link] for _ in range(24)}
    counts = []
    async with SessionLocal() as session:
        for sources in [dict(list(values.items())[:1]), values]:
            statements = []

            def record(_connection, _cursor, statement, _parameters, _context, _many):
                statements.append(statement)

            event.listen(engine.sync_engine, "before_cursor_execute", record)
            try:
                result, _permissions = await boards_router._visible_content_links_by_node(
                    session, project_id=UUID(project["id"]), user_id=uuid4(),
                    role="viewer", values_by_node_id=sources,
                )
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", record)
            assert result == sources
            counts.append(len(statements))
    assert counts[0] == counts[1]
    assert counts[1] <= 6


async def test_legacy_links_do_not_block_moving_or_restyling_a_card(client, auth):
    project, board = await create_project_board(client, auth)
    target = (await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Architecture",
    })).json()
    legacy = [{"id": str(uuid4()), "kind": "board", "label": "Target architecture", "boardId": target["id"], "nodeId": str(uuid4())}]
    node_id = uuid4()
    async with SessionLocal() as session:
        session.add(CanvasNode(id=node_id, board_id=UUID(board["id"]), node_type="rect", payload={"contentLinks": legacy}))
        await session.commit()

    async def operate(data):
        current = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()["board"]["revision"]
        return await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
            "clientRequestId": str(uuid4()), "baseRevision": current,
            "operations": [{"entity": "node", "action": "update", "id": str(node_id), "data": data}],
        })

    moved = await operate({"x": 400, "y": 200, "style": {"fill": "#123456"}})
    assert moved.status_code == 200, moved.text
    unchanged = await operate({"payload": {"contentLinks": legacy, "note": "kept"}})
    assert unchanged.status_code == 200, unchanged.text

    still_invalid = await operate({"payload": {"contentLinks": [{**legacy[0], "label": "Renamed"}]}})
    assert still_invalid.status_code == 422
    assert still_invalid.json()["detail"]["code"] == "invalid_content_links"
    repaired = await operate({"payload": {"contentLinks": [{key: value for key, value in legacy[0].items() if key != "nodeId"}]}})
    assert repaired.status_code == 200, repaired.text


async def test_first_paint_knows_how_a_database_draws_its_tables(client, auth):
    _project, board = await create_project_board(client, auth)
    database_id = uuid4()
    async with SessionLocal() as session:
        session.add(CanvasNode(
            id=database_id, board_id=UUID(board["id"]), node_type="dbmlDatabase", width=900, height=600,
            style={"dbmlViewType": "conceptual", "dbmlLayoutMode": "balanced", "dbmlViewLayouts": {"version": 1, "views": {}}},
            payload={"dbmlHeaderColor": "#9c4f3f", "dbmlTableCount": 3, "dbmlAppliedContent": "Table a {}" * 50},
        ))
        await session.commit()
    response = await client.get(f"/api/v1/boards/{board['id']}/snapshot?projection=paint", headers=auth)
    assert response.status_code == 200, response.text
    snapshot = response.json()
    row = next(row for row in snapshot["nodes"] if row[0] == str(database_id))
    style = snapshot["nodeStyles"][row[7]]
    assert style == {"dbmlViewType": "conceptual", "dbmlLayoutMode": "balanced"}
    payload = dict(zip(boards_router.PAINT_DBML_PAYLOAD_FIELD_ORDER["dbmlDatabase"], row[11]))
    assert payload["dbmlHeaderColor"] == "#9c4f3f"
    assert payload["dbmlTableCount"] == 3


async def test_one_unreadable_link_does_not_hide_the_others(client, auth):
    project, board = await create_project_board(client, auth)
    target = (await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Architecture",
    })).json()
    legacy_id, kept_id, node_id = str(uuid4()), str(uuid4()), uuid4()
    stored = [
        {"id": legacy_id, "kind": "board", "label": "Target architecture", "boardId": target["id"], "nodeId": str(uuid4())},
        {"id": "not-a-uuid", "kind": "board", "label": "Broken", "boardId": target["id"]},
        {"id": kept_id, "kind": "url", "label": "Catalogue", "url": "https://example.com/catalogue"},
    ]
    async with SessionLocal() as session:
        session.add(CanvasNode(id=node_id, board_id=UUID(board["id"]), node_type="rect", payload={"contentLinks": stored}))
        await session.commit()

    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    node = next(item for item in snapshot["nodes"] if item["id"] == str(node_id))
    assert node["payload"]["contentLinks"] == [
        {"id": legacy_id, "kind": "board", "label": "Target architecture", "boardId": target["id"]},
        stored[2],
    ]


async def test_migration_strips_element_targets_from_stored_board_links(client, auth):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from app.models import Board

    path = Path(__file__).resolve().parents[1] / "alembic/versions/o2d3e4f5a6b7_strip_element_targets_from_board_links.py"
    spec = importlib.util.spec_from_file_location("strip_board_link_targets_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    project, board = await create_project_board(client, auth)
    target = (await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Architecture",
    })).json()
    legacy = {"id": str(uuid4()), "kind": "board", "label": "Target", "boardId": target["id"], "nodeId": str(uuid4())}
    process = {"id": str(uuid4()), "kind": "process", "label": "Flow", "boardId": target["id"], "nodeId": str(uuid4())}
    legacy_node, process_node = uuid4(), uuid4()
    async with SessionLocal() as session:
        session.add(CanvasNode(id=legacy_node, board_id=UUID(board["id"]), node_type="rect", payload={"contentLinks": [legacy], "note": "kept"}))
        session.add(CanvasNode(id=process_node, board_id=UUID(board["id"]), node_type="rect", payload={"contentLinks": [process]}))
        await session.commit()
        board_revision = (await session.get(Board, UUID(board["id"]))).revision

    def upgrade(connection):
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()

    async with engine.begin() as connection:
        await connection.run_sync(upgrade)

    async with SessionLocal() as session:
        cleaned = await session.get(CanvasNode, legacy_node)
        untouched = await session.get(CanvasNode, process_node)
        assert cleaned.payload == {"contentLinks": [{key: value for key, value in legacy.items() if key != "nodeId"}], "note": "kept"}
        assert cleaned.revision == 1
        assert untouched.payload == {"contentLinks": [process]} and untouched.revision == 0
        assert (await session.get(Board, UUID(board["id"]))).revision == board_revision + 1
