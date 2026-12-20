import json
from types import SimpleNamespace
from uuid import UUID, uuid4

from app.config import settings
from app.database import SessionLocal, engine
from app.models import CanvasNode
from app.routers import boards as boards_router
from fastapi import BackgroundTasks
from httpx import AsyncClient
from sqlalchemy import event, select


async def create_project_board(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Save performance", "description": ""},
    )).json()
    board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Large board"},
    )).json()
    return project, board


def test_detail_node_view_reuses_json_containers_without_recursive_copy():
    board_id = uuid4()
    style = {"dbmlViewLayouts": {"version": 1, "views": {"logical": {"nodes": {}}}}}
    governance = {"classifications": [{"name": "restricted"}]}
    payload = {
        "dbmlDatabase": True,
        "dbmlAppliedContent": "Table users { id int [pk] }" * 10_000,
        "dbmlGovernance": governance,
    }
    node = boards_router.CanvasNode(
        id=uuid4(),
        board_id=board_id,
        node_type="dbmlDatabase",
        x=0,
        y=0,
        width=100,
        height=100,
        style=style,
        label={"text": "Warehouse"},
        layer_index=0,
        lift=0,
        locked=False,
        hidden=False,
        payload=payload,
        sort_order=0,
        revision=1,
    )

    value = boards_router.detail_node_view(node, essential=True)

    assert value["style"] is style
    assert value["payload"]["dbmlGovernance"] is governance
    assert value["payload"]["dbmlAppliedContent"] == payload["dbmlAppliedContent"]


def test_paint_edge_view_keeps_accessible_and_theme_specific_style():
    edge = SimpleNamespace(
        id=uuid4(), model_object_id=None, source_node_id=uuid4(), target_node_id=uuid4(),
        source={"port": "right", "offset": 0.5}, target={"port": "left", "offset": 0.5},
        waypoints=[], routing="smoothstep",
        style={
            "stroke": "#334155", "strokeLightTheme": "#1f5670", "strokeDarkTheme": "#9ad5eb",
            "accessibleLabel": "Primary route from First to Second", "specialistPrivateField": "not-for-paint",
        },
        label="", directed=True, rewirable=False, sort_order=1, revision=1,
    )

    value = boards_router.paint_edge_view(edge)

    assert value["style"] == {
        "stroke": "#334155",
        "strokeLightTheme": "#1f5670",
        "strokeDarkTheme": "#9ad5eb",
        "accessibleLabel": "Primary route from First to Second",
    }


def test_compact_bpmn_definition_reuses_persisted_authoring_hash(monkeypatch):
    graph_sha256 = "a" * 64
    definition = SimpleNamespace(
        semantic_document={
            "name": "Approval",
            "normative_document": {"format": "costruct.bpmn.normative-document.v1", "occurrences": []},
        },
        validation_report={
            "semantic_sha256": "semantic",
            "di_validation": {"sha256": "diagram"},
            "normative_authoring_graph_sha256": graph_sha256,
        },
    )
    monkeypatch.setattr(
        boards_router,
        "normative_authoring_graph_sha256",
        lambda _document: (_ for _ in ()).throw(AssertionError("hash should not be recomputed")),
    )

    semantic, authority = boards_router.compact_bpmn_semantic_document(definition)

    assert semantic == {"name": "Approval"}
    assert authority is not None
    assert authority["graphSha256"] == graph_sha256


async def test_compact_snapshot_removes_only_reconstructable_duplicates(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": node_id,
                "data": {
                    "node_type": "dbmlDatabase",
                    "label": {"text": f"Warehouse {'x' * 2_000}"},
                    "style": {
                        "fill": "#ffffff",
                        "dbmlViewLayouts": {"logical": {"x": 120, "y": 80}},
                    },
                    "payload": {
                        "dbmlDatabase": True,
                        "dbmlContent": "Table users { id int [pk] }",
                        "dbmlAppliedContent": "Table users { id int [pk] }",
                        "dbmlVersions": [{"id": "large-version", "content": "large"}],
                        "dbmlExampleRows": [{"id": "row-1", "values": {"id": "1"}}],
                    },
                },
            }],
        },
    )
    assert created.status_code == 200, created.text

    full = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot",
        headers=auth,
    )).json()
    compact = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?compact=true",
        headers=auth,
    )).json()
    background_compact = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot/background-full",
        headers=auth,
    )).json()
    paint_statements: list[str] = []

    def record_paint_statement(_connection, _cursor, statement, _parameters, _context, _many):
        paint_statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record_paint_statement)
    try:
        paint_response = await client.get(
            f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
            headers=auth,
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_paint_statement)
    paint = paint_response.json()
    details = (await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={"board_revision": paint["board"]["revision"], "node_ids": [node_id]},
    )).json()
    background_details = (await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/background-details",
        headers=auth,
        json={
            "board_revision": paint["board"]["revision"],
            "node_ids": [node_id],
            "include_ancestors": False,
            "detail_level": "complete",
        },
    )).json()

    assert full["modelObjectPlacements"] == full["nodes"]
    assert "relationships" in full
    assert full["nodes"][0]["payload"]["dbmlVersions"]
    assert full["nodes"][0]["payload"]["dbmlContent"]
    assert "modelObjectPlacements" not in compact
    assert "canvasAnnotations" not in compact
    assert "stockCanvasItems" not in compact
    assert "invalidHybridNodes" not in compact
    assert "relationships" not in compact
    assert "dbmlVersions" not in compact["nodes"][0]["payload"]
    assert "dbmlContent" not in compact["nodes"][0]["payload"]
    assert compact["nodes"][0]["payload"]["dbmlAppliedContent"] == "Table users { id int [pk] }"
    assert paint["projection"] == "paint"
    assert paint["paintFormat"] == "tuple-v1"
    assert paint["nodes"][0][0] == node_id
    assert paint["detailsDeferred"] == [0]
    assert paint["nodeStyles"] == [{}]
    assert "dbmlDatabase" not in json.dumps(paint["nodes"])
    assert not any("paint_payload_" in statement for statement in paint_statements)
    assert "dbmlAppliedContent" not in json.dumps(paint)
    assert "dbmlExampleRows" not in json.dumps(paint)
    assert "dbmlViewLayouts" not in json.dumps(paint)
    assert details["boardRevision"] == paint["board"]["revision"]
    assert details["nodes"][0]["payload"]["dbmlAppliedContent"] == "Table users { id int [pk] }"
    assert "dbmlViewLayouts" in details["nodes"][0]["style"]
    assert details["hydration"] == "complete"
    assert background_details == details
    assert background_compact == compact
    assert "snapshot_total;dur=" in paint_response.headers["server-timing"]
    assert "compression;dur=" in paint_response.headers["server-timing"]

    cached_response = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )
    assert cached_response.json() == paint
    assert "snapshot_cache;desc=hit" in cached_response.headers["server-timing"]


async def test_snapshot_details_rejects_stale_board_revision(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    response = await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={"board_revision": board["revision"] + 1, "node_ids": [str(uuid4())]},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "board_revision_conflict"


async def test_paint_snapshot_defers_large_inline_image_sources(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    image_source = "data:image/png;base64," + ("a" * 900_000)
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": node_id,
                "data": {
                    "node_type": "image",
                    "x": 0,
                    "y": 0,
                    "width": 640,
                    "height": 360,
                    "style": {},
                    "label": {"text": "Architecture"},
                    "payload": {"src": image_source},
                },
            }],
        },
    )
    assert created.status_code == 200, created.text

    paint_response = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )
    paint = paint_response.json()
    details = (await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={"board_revision": paint["board"]["revision"], "node_ids": [node_id]},
    )).json()

    assert paint_response.status_code == 200
    assert paint["nodes"][0][11] == {}
    assert paint["detailsDeferred"] == [0]
    assert len(paint_response.content) < 10_000
    assert details["nodes"][0]["payload"]["src"] == image_source


async def test_essential_snapshot_details_exclude_database_history_and_duplicate_schema(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    schema = "Table users { id int [pk] }" * 5_000
    versions = [{"id": str(index), "content": schema} for index in range(3)]
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": node_id,
                "data": {
                    "node_type": "dbmlDatabase",
                    "style": {"dbmlViewLayouts": {"version": 1, "views": {}}},
                    "payload": {
                        "dbmlDatabase": True,
                        "dbmlContent": schema,
                        "dbmlAppliedContent": schema,
                        "dbmlVersions": versions,
                        "dbmlExampleRows": [{"id": "example"}],
                        "contentLinks": [],
                    },
                },
            }],
        },
    )
    assert created.status_code == 200, created.text

    async with SessionLocal() as session:
        editor_source = await session.scalar(select(CanvasNode.editor_source).where(
            CanvasNode.id == UUID(node_id),
        ))
    assert editor_source == schema

    essential_response = await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={
            "board_revision": created.json()["revision"],
            "node_ids": [node_id],
            "detail_level": "essential",
        },
    )
    complete_response = await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={
            "board_revision": created.json()["revision"],
            "node_ids": [node_id],
            "detail_level": "complete",
        },
    )
    essential = essential_response.json()
    complete = complete_response.json()
    essential_payload = essential["nodes"][0]["payload"]

    assert essential_response.status_code == 200
    assert essential["hydration"] == "essential"
    assert essential_payload["dbmlAppliedContent"] == schema
    assert "dbmlContent" not in essential_payload
    assert "dbmlVersions" not in essential_payload
    assert "dbmlExampleRows" not in essential_payload
    assert "contentLinks" not in essential_payload
    assert "dbmlViewLayouts" not in essential["nodes"][0]["style"]
    assert complete["hydration"] == "complete"
    assert complete["nodes"][0]["style"]["dbmlViewLayouts"]
    assert "dbmlVersions" not in complete["nodes"][0]["payload"]
    assert complete["nodes"][0]["payload"]["dbmlExampleRows"] == [{"id": "example"}]
    assert len(essential_response.content) < len(schema) * 2
    assert len(complete_response.content) < len(schema) * 2


async def test_paint_snapshot_cache_survives_api_memory_reset(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
    tmp_path,
):
    _project, board = await create_project_board(client, auth)
    cache_dir = tmp_path / "paint-cache"
    monkeypatch.setattr(settings, "paint_snapshot_cache_dir", str(cache_dir))
    boards_router._paint_snapshot_cache.clear()

    first = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )
    assert first.status_code == 200
    assert list(cache_dir.glob("*.json"))

    # Model a new API process: only the mounted disk cache remains.
    boards_router._paint_snapshot_cache.clear()
    restored = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )

    assert restored.json() == first.json()
    assert "snapshot_cache;desc=hit" in restored.headers["server-timing"]
    assert "snapshot_cache_tier;desc=disk" in restored.headers["server-timing"]


async def test_paint_snapshot_disk_write_is_deferred_until_after_response(
    monkeypatch,
    tmp_path,
):
    cache_dir = tmp_path / "paint-cache"
    monkeypatch.setattr(settings, "paint_snapshot_cache_dir", str(cache_dir))
    boards_router._paint_snapshot_cache.clear()
    board_id = uuid4()
    user_id = uuid4()
    key = (
        boards_router.PAINT_SNAPSHOT_CACHE_VERSION,
        board_id,
        user_id,
        1,
        False,
    )
    background_tasks = BackgroundTasks()

    await boards_router.cache_paint_snapshot(
        key,
        {"projectSequence": 1, "board": {"id": str(board_id)}},
        permission_model_object_ids=set(),
        permission_board_ids={board_id},
        permission_signature="test-signature",
        background_tasks=background_tasks,
    )

    assert key in boards_router._paint_snapshot_cache
    assert not list(cache_dir.glob("*.json"))
    assert len(background_tasks.tasks) == 2

    await background_tasks()

    assert list(cache_dir.glob("*.json"))
    assert list(cache_dir.glob("*.latest"))


async def test_prior_paint_revision_is_shown_while_current_revision_rebuilds(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
    tmp_path,
):
    _project, board = await create_project_board(client, auth)
    cache_dir = tmp_path / "paint-cache"
    monkeypatch.setattr(settings, "paint_snapshot_cache_dir", str(cache_dir))
    boards_router._paint_snapshot_cache.clear()

    initial = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )
    changed = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": initial.json()["board"]["revision"],
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": str(uuid4()),
                "data": {
                    "node_type": "rect",
                    "x": 10,
                    "y": 20,
                    "width": 100,
                    "height": 80,
                    "label": {"text": "New revision"},
                    "style": {},
                    "payload": {"canvasAnnotation": True},
                },
            }],
        },
    )
    stale = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )

    assert changed.status_code == 200, changed.text
    assert stale.status_code == 200
    assert stale.json()["paintStale"] is True
    assert stale.json()["board"]["revision"] == initial.json()["board"]["revision"]
    assert stale.json()["currentBoardRevision"] == changed.json()["revision"]
    assert "snapshot_cache;desc=stale" in stale.headers["server-timing"]

    refreshed = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot/background-paint",
        headers=auth,
    )
    exact = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )

    assert refreshed.status_code == 200
    assert refreshed.json()["board"]["revision"] == changed.json()["revision"]
    assert refreshed.json().get("paintStale") is None
    assert exact.json() == refreshed.json()
    assert "snapshot_cache;desc=hit" in exact.headers["server-timing"]


async def test_paint_snapshot_cache_survives_unrelated_project_sequence_changes(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    _project, board = await create_project_board(client, auth)
    sequences = iter((101, 102))

    async def changing_project_sequence(*_args, **_kwargs):
        return next(sequences)

    monkeypatch.setattr(
        boards_router, "current_project_sequence", changing_project_sequence
    )
    boards_router._paint_snapshot_cache.clear()
    first = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )
    second = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?projection=paint",
        headers=auth,
    )

    assert first.status_code == 200
    assert first.json()["projectSequence"] == 101
    assert second.json()["projectSequence"] == 102
    assert {
        key: value for key, value in second.json().items() if key != "projectSequence"
    } == {
        key: value for key, value in first.json().items() if key != "projectSequence"
    }
    assert "snapshot_cache;desc=hit" in second.headers["server-timing"]


async def test_background_details_do_not_repeat_large_ancestors(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    root_id, child_id = str(uuid4()), str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                {
                    "entity": "node",
                    "action": "create",
                    "id": root_id,
                    "data": {
                        "node_type": "dbmlDatabase",
                        "label": {"text": "Large parent"},
                        "style": {},
                        "payload": {"dbmlDatabase": True, "dbmlContent": "x" * 100_000},
                    },
                },
                {
                    "entity": "node",
                    "action": "create",
                    "id": child_id,
                    "data": {
                        "node_type": "dbmlTable",
                        "parent_node_id": root_id,
                        "label": {"text": "Small child"},
                        "style": {},
                        "payload": {"dbmlDatabaseId": root_id, "dbmlTableName": "child"},
                    },
                },
            ],
        },
    )
    assert created.status_code == 200, created.text

    background = await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={
            "board_revision": created.json()["revision"],
            "node_ids": [child_id],
            "include_ancestors": False,
        },
    )
    selected = await client.post(
        f"/api/v1/boards/{board['id']}/snapshot/details",
        headers=auth,
        json={
            "board_revision": created.json()["revision"],
            "node_ids": [child_id],
            "include_ancestors": True,
        },
    )

    assert [node["id"] for node in background.json()["nodes"]] == [child_id]
    assert {node["id"] for node in selected.json()["nodes"]} == {root_id, child_id}
    assert len(background.content) < len(selected.content) / 10
    assert "details_total;dur=" in background.headers["server-timing"]


async def test_large_geometry_save_is_bounded_and_preserves_every_object(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    node_ids = [str(uuid4()) for _ in range(250)]
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                {
                    "entity": "node",
                    "action": "create",
                    "id": node_id,
                    "data": {
                        "node_type": "rect",
                        "x": index,
                        "y": index,
                        "width": 160,
                        "height": 80,
                        "style": {},
                        "label": {"text": f"Object {index}"},
                        "payload": {},
                    },
                }
                for index, node_id in enumerate(node_ids)
            ],
        },
    )
    assert created.status_code == 200, created.text

    statements: list[str] = []

    def record_statement(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
    request_id = str(uuid4())
    try:
        moved = await client.post(
            f"/api/v1/boards/{board['id']}/operations",
            headers=auth,
            json={
                "clientRequestId": request_id,
                "baseRevision": created.json()["revision"],
                "operations": [
                    {
                        "entity": "node",
                        "action": "update",
                        "id": node_id,
                        "data": {"x": index + 1000, "y": index + 2000},
                    }
                    for index, node_id in enumerate(node_ids)
                ],
            },
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_statement)

    assert moved.status_code == 200, moved.text
    assert len(statements) <= 25
    assert len(moved.content) < 80_000
    assert len(moved.json()["nodes"]) == len(node_ids)
    assert set(moved.json()["nodes"][0]) == {"id", "model_object_id", "revision"}

    repeated = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": request_id,
            "baseRevision": created.json()["revision"],
            "operations": [{
                "entity": "node", "action": "update", "id": node_ids[0], "data": {"x": -1},
            }],
        },
    )
    assert repeated.json() == moved.json()

    snapshot = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot?compact=true",
        headers=auth,
    )).json()
    by_id = {node["id"]: node for node in snapshot["nodes"]}
    assert len(by_id) == len(node_ids)
    assert all(by_id[node_id]["x"] == index + 1000 for index, node_id in enumerate(node_ids))
    assert all(by_id[node_id]["y"] == index + 2000 for index, node_id in enumerate(node_ids))


async def test_large_general_operation_batch_has_bounded_database_round_trips(
    client: AsyncClient,
    auth: dict[str, str],
):
    _project, board = await create_project_board(client, auth)
    node_ids = [str(uuid4()) for _ in range(160)]
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [
                {
                    "entity": "node",
                    "action": "create",
                    "id": node_id,
                    "data": {
                        "node_type": "text",
                        "x": index * 20,
                        "y": 20,
                        "width": 120,
                        "height": 40,
                        "style": {},
                        "label": {"text": f"Before {index}"},
                        "payload": {"canvasAnnotation": True},
                    },
                }
                for index, node_id in enumerate(node_ids)
            ],
        },
    )
    assert created.status_code == 200, created.text

    statements: list[str] = []

    def record_statement(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
    try:
        updated = await client.post(
            f"/api/v1/boards/{board['id']}/operations",
            headers=auth,
            json={
                "clientRequestId": str(uuid4()),
                "baseRevision": created.json()["revision"],
                "operations": [
                    {
                        "entity": "node",
                        "action": "update",
                        "id": node_id,
                        "data": {"label": {"text": f"After {index}"}},
                    }
                    for index, node_id in enumerate(node_ids)
                ],
            },
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_statement)

    assert updated.status_code == 200, updated.text
    assert len(updated.json()["nodes"]) == len(node_ids)
    # This includes authentication, authorization, revision claiming, audit
    # sequence, and commit queries as well as the board batch itself.
    assert len(statements) <= 18


def test_paint_edge_keeps_bpmn_identity_and_editing_context_after_reload():
    edge = SimpleNamespace(
        id=uuid4(), model_object_id=None, source_node_id=uuid4(), target_node_id=uuid4(),
        source={"port": "right", "offset": 0.5}, target={"port": "left", "offset": 0.5},
        waypoints=[], routing="smoothstep", label="Draft", directed=True, rewirable=True,
        sort_order=1, revision=1,
        style={"bpmnFlow": True, "bpmn_semantic_key": "Flow_1", "bpmnCondition": "approved",
               "bpmnConditionLanguage": None, "bpmnDefaultFlow": True, "bpmnActivityItemKey": None,
               "manualRoute": True, "hidden": True, "privateLargeField": "omit"},
    )
    assert boards_router.paint_edge_view(edge)["style"] == {k: v for k, v in edge.style.items() if k != "privateLargeField"}
