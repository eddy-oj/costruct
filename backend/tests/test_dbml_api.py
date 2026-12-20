from uuid import UUID, uuid4

from httpx import AsyncClient

from app.database import SessionLocal
from app.domain_specialists.operations import _dbml_current


async def create_project_board(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "DBML project", "description": ""})).json()
    board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Data model"})).json()
    return project, board


async def test_dbml_canvas_nodes_are_grouped_in_the_project_catalogue_and_cascade_on_delete(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    database_id, table_id, relationship_id = str(uuid4()), str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": database_id, "data": {
                "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 780, "height": 480,
                "style": {}, "label": {"text": "Orders"},
                "payload": {"dbmlDatabase": True, "dbmlDialect": "postgres", "dbmlContent": "Table users { id int [pk] }"},
            }},
            {"entity": "node", "action": "create", "id": table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": database_id,
                "x": 50, "y": 90, "width": 286, "height": 112,
                "style": {}, "label": {"text": "public.users"},
                "payload": {"dbmlDatabaseId": database_id, "dbmlQualifiedName": "public.users"},
            }},
            {"entity": "edge", "action": "create", "id": relationship_id, "data": {
                "source_node_id": table_id, "target_node_id": table_id, "source": {}, "target": {},
                "waypoints": [], "routing": "smoothstep", "style": {"dbmlDatabaseId": database_id},
                "label": "manager_id → id", "directed": True, "rewirable": False,
            }},
        ],
    })
    assert created.status_code == 200, created.text
    assert next(node["style"]["dbmlViewLayouts"] for node in created.json()["nodes"] if node["id"] == database_id) == {"version": 1, "views": {}}
    database_object_id = next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == database_id)
    table_object_id = next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == table_id)

    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    database_item = next(item for item in catalogue if item["id"] == database_object_id)
    table_item = next(item for item in catalogue if item["id"] == table_object_id)
    assert database_item["dbml_database_model_object_id"] == database_object_id
    assert table_item["dbml_database_model_object_id"] == database_object_id

    deleted = await client.delete(f"/api/v1/projects/{project['id']}/model-objects/{database_object_id}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert snapshot["nodes"] == []
    assert snapshot["edges"] == []
    assert (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json() == []


async def test_dbml_table_names_are_scoped_to_their_database_container(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    first_database_id, second_database_id = str(uuid4()), str(uuid4())
    first_table_id, second_table_id = str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": first_database_id, "data": {
                "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 780, "height": 480,
                "style": {}, "label": {"text": "Orders"}, "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": first_table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": first_database_id,
                "x": 50, "y": 90, "width": 286, "height": 112,
                "style": {}, "label": {"text": "public.users"}, "payload": {"dbmlDatabaseId": first_database_id},
            }},
            {"entity": "node", "action": "create", "id": second_database_id, "data": {
                "node_type": "dbmlDatabase", "x": 900, "y": 20, "width": 780, "height": 480,
                "style": {}, "label": {"text": "Identity"}, "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": second_table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": second_database_id,
                "x": 930, "y": 90, "width": 286, "height": 112,
                "style": {}, "label": {"text": "public.users"}, "payload": {"dbmlDatabaseId": second_database_id},
            }},
        ],
    })
    assert created.status_code == 200, created.text
    table_nodes = [node for node in created.json()["nodes"] if node["node_type"] == "dbmlTable"]
    assert [node["label"]["text"] for node in table_nodes] == ["public.users", "public.users"]

    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    table_items = [item for item in catalogue if item["object_type"] == "dbmlTable"]
    assert [item["name"] for item in table_items] == ["public.users", "public.users"]
    assert {item["dbml_database_model_object_id"] for item in table_items} == {
        next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == first_database_id),
        next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == second_database_id),
    }


async def test_dbml_specialist_patch_reads_only_its_own_database(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    first_database_id, second_database_id = str(uuid4()), str(uuid4())
    first_table_id, second_table_id = str(uuid4()), str(uuid4())
    operations = []
    for database_id, table_id, name, x in (
        (first_database_id, first_table_id, "platform_users", 20),
        (second_database_id, second_table_id, "cell_users", 900),
    ):
        operations.extend([
            {"entity": "node", "action": "create", "id": database_id, "data": {
                "node_type": "dbmlDatabase", "x": x, "y": 20, "width": 780, "height": 480,
                "style": {}, "label": {"text": name}, "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": database_id,
                "x": x + 30, "y": 90, "width": 286, "height": 112,
                "style": {}, "label": {"text": f"public.{name}"},
                "payload": {
                    "specialistDomain": "dbml", "dbmlDatabaseId": database_id,
                    "dbmlSchemaName": "public", "dbmlTableName": name,
                    "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True}],
                },
            }},
        ])
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0, "operations": operations,
    })
    assert created.status_code == 200, created.text

    async with SessionLocal() as session:
        state, _, _, _, _, managed_nodes, _ = await _dbml_current(
            session,
            project_id=UUID(project["id"]),
            database_node_id=UUID(first_database_id),
            expected_revision=0,
        )
    assert [table.name for table in state.tables] == ["platform_users"]
    assert {str(node.id) for node in managed_nodes} == {first_database_id, first_table_id}


async def test_atomic_dbml_http_patch_saves_a_version_and_preserves_table_identity(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    database_node_id, table_node_id, entity_node_id, edge_id, second_edge_id = (str(uuid4()) for _ in range(5))
    party_uuid = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": database_node_id, "data": {
                "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 780, "height": 480,
                "style": {}, "label": {"text": "Parties"}, "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": table_node_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": database_node_id,
                "x": 50, "y": 90, "width": 286, "height": 112,
                "style": {}, "label": {"text": "party.parties"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlSchemaName": "party", "dbmlTableName": "parties",
                            "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True},
                                            {"name": "boundary_id", "dataType": "uuid"}],
                            "dbmlExampleRows": [{"id": "synthetic-party-1", "values": {"id": party_uuid}}]},
            }},
            {"entity": "node", "action": "create", "id": entity_node_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": database_node_id,
                "x": 390, "y": 100, "width": 286, "height": 112,
                "style": {"fill": "#345678"}, "label": {"text": "public.business_entities"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlSchemaName": "public", "dbmlTableName": "business_entities",
                            "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True},
                                            {"name": "boundary_id", "dataType": "uuid"}],
                            "dbmlExampleRows": [{"id": "synthetic-entity-1", "values": {"id": party_uuid}}]},
            }},
            {"entity": "edge", "action": "create", "id": edge_id, "data": {
                "source_node_id": table_node_id, "target_node_id": entity_node_id,
                "source": {"port": "bottom"}, "target": {"port": "top"},
                "waypoints": [{"x": 260, "y": 300}], "routing": "smoothstep",
                "style": {"dbmlDatabaseId": database_node_id, "dbmlRelationship": True,
                          "dbmlFromColumns": ["id"], "dbmlToColumns": ["id"],
                          "manualRoute": True, "dbmlRelationshipKey": "legacy-shared"},
                "label": "id to id", "directed": True, "rewirable": True,
            }},
            {"entity": "edge", "action": "create", "id": second_edge_id, "data": {
                "source_node_id": table_node_id, "target_node_id": entity_node_id,
                "source": {"port": "bottom"}, "target": {"port": "top"},
                "routing": "smoothstep",
                "style": {"dbmlDatabaseId": database_node_id, "dbmlRelationship": True,
                          "dbmlFromColumns": ["boundary_id"], "dbmlToColumns": ["boundary_id"],
                          "dbmlRelationshipKey": "legacy-shared"},
                "label": "boundary to boundary", "directed": True, "rewirable": True,
            }},
        ],
    })
    assert created.status_code == 200, created.text
    assert any(edge["id"] == edge_id for edge in created.json()["edges"])
    async with SessionLocal() as session:
        _, _, _, _, prior_edges, _, managed_edges = await _dbml_current(
            session, project_id=UUID(project["id"]), database_node_id=UUID(database_node_id),
            expected_revision=0,
        )
    assert any(edge.id == UUID(edge_id) for edge in managed_edges)
    database_object_id = next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == database_node_id)
    table_object_id = next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == table_node_id)
    governance = {
        "data_category": "master", "system_of_record": "client_cell",
        "cell_placement": "client_cells_only", "synchronization_to_others": "none",
        "synchronization_method": "none", "cell_write_policy": "authoritative_local",
        "local_extensions_allowed": False, "upward_policy": "none", "classification": "pii",
        "retention_policy_key": "client-master-policy",
    }
    patch_url = f"/api/v1/projects/{project['id']}/dbml-databases/{database_object_id}/schema-patch"
    payload = {
            "database_node_id": database_node_id, "base_revision": 1, "expected_revision": 0,
            "tables": [{"schema_name": "public", "name": "parties", "rename_from": "party.parties",
                        "governance": governance,
                            "columns": [{"name": "id", "data_type": "uuid", "primary_key": True},
                                        {"name": "boundary_id", "data_type": "uuid"},
                                        {"name": "party_kind", "data_type": "varchar", "not_null": True}]},
                       {"schema_name": "public", "name": "business_entities",
                            "columns": [{"name": "id", "data_type": "uuid", "primary_key": True},
                                        {"name": "boundary_id", "data_type": "uuid"}]}],
            "relationships": [{"from_table": "public.parties", "from_columns": ["id"],
                               "to_table": "public.business_entities", "to_columns": ["id"]},
                              {"from_table": "public.parties", "from_columns": ["boundary_id"],
                               "to_table": "public.business_entities", "to_columns": ["boundary_id"]}],
            "example_overrides": {
                "public.parties": [{"key": "synthetic-party-1", "values": {
                    "id": party_uuid, "party_kind": "organization",
                }}],
            },
            "version": {"title": "Party physical name", "change_reason": "Match PostgreSQL table name"},
    }
    stale_examples = await client.post(
        patch_url, headers=auth, json={key: value for key, value in payload.items() if key != "example_overrides"},
    )
    assert stale_examples.status_code == 409
    patched = await client.post(patch_url, headers=auth, json=payload)
    assert patched.status_code == 200, patched.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    renamed = next(node for node in snapshot["nodes"] if node["id"] == table_node_id)
    assert renamed["model_object_id"] == table_object_id
    assert renamed["payload"]["dbmlQualifiedName"] == "public.parties"
    assert renamed["payload"]["dbmlExampleRows"][0]["id"] == "synthetic-party-1"
    assert renamed["payload"]["dbmlExampleRows"][0]["values"]["party_kind"] == "organization"
    entity = next(node for node in snapshot["nodes"] if node["id"] == entity_node_id)
    assert entity["payload"]["dbmlExampleRows"][0]["id"] == "synthetic-entity-1"
    assert all(renamed["payload"]["dbmlGovernance"][key] == value for key, value in governance.items())
    routed_edge = next(edge for edge in snapshot["edges"] if edge["id"] == edge_id)
    assert routed_edge["waypoints"] == [{"x": 260, "y": 300}]
    assert routed_edge["style"]["manualRoute"] is True
    assert any(edge["id"] == second_edge_id for edge in snapshot["edges"])
    versions = (await client.get(
        f"/api/v1/projects/{project['id']}/dbml-databases/{database_object_id}/versions", headers=auth,
    )).json()
    assert versions[0]["tableCount"] == 2
    version = (await client.get(
        f"/api/v1/projects/{project['id']}/dbml-databases/{database_object_id}/versions/{versions[0]['id']}",
        headers=auth,
    )).json()
    assert "public.parties" in version["content"]
    assert version["examples"]["public.business_entities"][0]["id"] == "synthetic-entity-1"


async def test_atomic_dbml_http_patch_accepts_a_schema_larger_than_canvas_operation_limit(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    database_node_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{"entity": "node", "action": "create", "id": database_node_id, "data": {
            "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 780, "height": 480,
            "style": {}, "label": {"text": "Large model"}, "payload": {"dbmlDatabase": True},
        }}],
    })
    assert created.status_code == 200, created.text
    database_object_id = created.json()["nodes"][0]["model_object_id"]
    detail = "A local record used to complete a business process. " * 80
    payload = {
        "database_node_id": database_node_id, "base_revision": 1, "expected_revision": 0,
        "tables": [
            {"schema_name": "public", "name": f"record_{index}", "note": detail,
             "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]}
            for index in range(125)
        ],
        "version": {"title": "Large schema", "change_reason": "Atomic import"},
    }
    import json
    assert len(json.dumps(payload).encode()) > 512 * 1024
    response = await client.post(
        f"/api/v1/projects/{project['id']}/dbml-databases/{database_object_id}/schema-patch",
        headers=auth, json=payload,
    )
    assert response.status_code == 200, response.text[:1000]
    versions = (await client.get(
        f"/api/v1/projects/{project['id']}/dbml-databases/{database_object_id}/versions", headers=auth,
    )).json()
    assert versions[0]["tableCount"] == 125


async def test_atomic_dbml_http_patch_preserves_group_identity_on_rename(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    database_node_id, group_node_id, table_node_id = (str(uuid4()) for _ in range(3))
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": database_node_id, "data": {
                "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 780, "height": 480,
                "style": {"fill": "#123456", "dbmlLayoutMode": "centrality"}, "label": {"text": "Cell"}, "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": group_node_id, "data": {
                "node_type": "dbmlTableGroup", "parent_node_id": database_node_id,
                "x": 40, "y": 80, "width": 330, "height": 180,
                "style": {"fill": "#234567"}, "label": {"text": "Identity"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlQualifiedName": "public.identity", "dbmlSchemaName": "public",
                            "dbmlGroupName": "identity", "dbmlTableNames": ["public.parties"]},
            }},
            {"entity": "node", "action": "create", "id": table_node_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": group_node_id,
                "x": 50, "y": 100, "width": 286, "height": 112,
                "style": {"fill": "#345678"}, "label": {"text": "public.parties"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlSchemaName": "public", "dbmlTableName": "parties",
                            "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True}]},
            }},
        ],
    })
    assert created.status_code == 200, created.text
    objects = {node["id"]: node["model_object_id"] for node in created.json()["nodes"]}
    patched = await client.post(
        f"/api/v1/projects/{project['id']}/dbml-databases/{objects[database_node_id]}/schema-patch",
        headers=auth,
        json={
            "database_node_id": database_node_id, "base_revision": 1, "expected_revision": 0,
            "tables": [{"schema_name": "public", "name": "parties",
                        "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]}],
            "table_groups": [{"schema_name": "public", "name": "business_identity",
                              "model_object_id": objects[group_node_id], "table_names": ["public.parties"]}],
        },
    )
    assert patched.status_code == 200, patched.text[:1000]
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    group = next(node for node in snapshot["nodes"] if node["node_type"] == "dbmlTableGroup")
    assert group["id"] == group_node_id
    assert group["model_object_id"] == objects[group_node_id]
    assert group["payload"]["dbmlQualifiedName"] == "public.business_identity"
    assert (group["x"], group["y"]) == (40, 80)
    assert group["style"]["fill"] == "#234567"
    table = next(node for node in snapshot["nodes"] if node["node_type"] == "dbmlTable")
    assert (table["x"], table["y"]) == (50, 100)
    assert table["style"]["fill"] == "#345678"
    root = next(node for node in snapshot["nodes"] if node["node_type"] == "dbmlDatabase")
    assert root["style"]["fill"] == "#123456"
    assert root["style"]["dbmlLayoutMode"] == "centrality"
    assert root["style"]["dbmlViewLayouts"] == {"version": 1, "views": {}}


async def test_atomic_dbml_http_patch_preserves_layout_when_table_changes_group(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    database_node_id, first_group_id, second_group_id, moved_table_id, stable_table_id = (str(uuid4()) for _ in range(5))
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": database_node_id, "data": {
                "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 1200, "height": 760,
                "style": {"dbmlLayoutMode": "centrality"}, "label": {"text": "Platform"},
                "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": first_group_id, "data": {
                "node_type": "dbmlTableGroup", "parent_node_id": database_node_id,
                "x": 80, "y": 110, "width": 380, "height": 300,
                "style": {}, "label": {"text": "First"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlQualifiedName": "public.first", "dbmlSchemaName": "public",
                            "dbmlGroupName": "first", "dbmlTableNames": ["public.moved"]},
            }},
            {"entity": "node", "action": "create", "id": second_group_id, "data": {
                "node_type": "dbmlTableGroup", "parent_node_id": database_node_id,
                "x": 650, "y": 260, "width": 380, "height": 300,
                "style": {}, "label": {"text": "Second"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlQualifiedName": "public.second", "dbmlSchemaName": "public",
                            "dbmlGroupName": "second", "dbmlTableNames": ["public.stable"]},
            }},
            {"entity": "node", "action": "create", "id": moved_table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": first_group_id,
                "x": 130, "y": 180, "width": 286, "height": 112,
                "style": {}, "label": {"text": "public.moved"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlSchemaName": "public", "dbmlTableName": "moved",
                            "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True}]},
            }},
            {"entity": "node", "action": "create", "id": stable_table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": second_group_id,
                "x": 700, "y": 340, "width": 286, "height": 112,
                "style": {}, "label": {"text": "public.stable"},
                "payload": {"specialistDomain": "dbml", "dbmlDatabaseId": database_node_id,
                            "dbmlSchemaName": "public", "dbmlTableName": "stable",
                            "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True}]},
            }},
        ],
    })
    assert created.status_code == 200, created.text
    objects = {node["id"]: node["model_object_id"] for node in created.json()["nodes"]}

    patched = await client.post(
        f"/api/v1/projects/{project['id']}/dbml-databases/{objects[database_node_id]}/schema-patch",
        headers=auth,
        json={
            "database_node_id": database_node_id, "base_revision": 1, "expected_revision": 0,
            "tables": [
                {"schema_name": "public", "name": "moved", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
                {"schema_name": "public", "name": "stable", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
            ],
            "table_groups": [
                {"schema_name": "public", "name": "second", "model_object_id": objects[second_group_id], "table_names": ["public.moved", "public.stable"]},
            ],
        },
    )
    assert patched.status_code == 200, patched.text
    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    nodes = {node["id"]: node for node in snapshot["nodes"]}

    assert (nodes[moved_table_id]["x"], nodes[moved_table_id]["y"]) == (130, 180)
    assert (nodes[stable_table_id]["x"], nodes[stable_table_id]["y"]) == (700, 340)
    assert nodes[moved_table_id]["parent_node_id"] == second_group_id
    target_group = nodes[second_group_id]
    assert target_group["x"] <= nodes[moved_table_id]["x"]
    assert target_group["y"] <= nodes[moved_table_id]["y"]
    assert target_group["x"] + target_group["width"] >= nodes[stable_table_id]["x"] + nodes[stable_table_id]["width"]
    assert target_group["y"] + target_group["height"] >= nodes[stable_table_id]["y"] + nodes[stable_table_id]["height"]
    assert nodes[database_node_id]["style"]["dbmlLayoutMode"] == "centrality"
