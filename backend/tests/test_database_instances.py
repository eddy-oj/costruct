import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from httpx import AsyncClient

from app.websocket_manager import connections


class LinkedRecordRealtimeProbe:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def accept(self, *, subprotocol=None) -> None:
        pass

    async def send_json(self, event: dict) -> None:
        self.events.append(event)


async def database_model(client: AsyncClient, auth: dict[str, str]) -> tuple[dict, str]:
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Connected data", "description": ""})).json()
    board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Database"})).json()
    database_id, table_id = str(uuid4()), str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()),
        "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": database_id, "data": {
                "node_type": "dbmlDatabase", "x": 20, "y": 20, "width": 780, "height": 480,
                "style": {}, "label": {"text": "Orders"}, "payload": {"dbmlDatabase": True},
            }},
            {"entity": "node", "action": "create", "id": table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": database_id, "x": 50, "y": 90,
                "width": 286, "height": 112, "style": {}, "label": {"text": "public.users"},
                "payload": {"dbmlDatabaseId": database_id, "dbmlQualifiedName": "public.users", "dbmlColumns": [
                    {"name": "id", "dataType": "integer", "primaryKey": True, "notNull": False},
                    {"name": "email", "dataType": "text", "primaryKey": False, "notNull": True},
                    {"name": "name", "dataType": "text", "primaryKey": False, "notNull": False},
                ]},
            }},
        ],
    })
    assert created.status_code == 200, created.text
    model_object_id = next(node["model_object_id"] for node in created.json()["nodes"] if node["id"] == database_id)
    return project, model_object_id


async def test_live_database_can_be_inspected_into_dbml_before_a_model_or_instance_exists(client: AsyncClient, auth: dict[str, str], tmp_path: Path):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Import first", "description": ""})).json()
    source = tmp_path / "import-first.sqlite"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE)")
        connection.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, FOREIGN KEY(customer_id) REFERENCES customers(id))")

    preview = await client.post(
        f"/api/v1/projects/{project['id']}/database-instances/import-preview",
        headers=auth,
        json={"engine": "sqlite", "config": {"file_path": str(source)}, "model_name": "Imported orders"},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["table_count"] == 2
    assert "Table main.customers" in body["content"]
    assert "Table main.orders" in body["content"]
    assert "Ref:" in body["content"]
    assert body["source"] == {"name": "Imported orders", "engine": "sqlite"}
    assert body["available_tables"] == ["customers", "orders"]
    assert body["selected_tables"] == ["customers", "orders"]

    selected_preview = await client.post(
        f"/api/v1/projects/{project['id']}/database-instances/import-preview",
        headers=auth,
        json={
            "engine": "sqlite", "config": {"file_path": str(source)},
            "model_name": "Imported orders", "selected_tables": ["orders"],
        },
    )
    assert selected_preview.status_code == 200, selected_preview.text
    selected_body = selected_preview.json()
    assert selected_body["table_count"] == 1
    assert selected_body["selected_tables"] == ["orders"]
    assert "Table main.orders" in selected_body["content"]
    assert "Table main.customers" not in selected_body["content"]
    assert "Ref:" not in selected_body["content"]

    instances = await client.get(f"/api/v1/projects/{project['id']}/database-instances", headers=auth)
    assert instances.status_code == 200
    assert instances.json() == []


async def test_sqlite_instance_discovery_record_linking_and_missing_source_health(client: AsyncClient, auth: dict[str, str], tmp_path: Path):
    project, database_model_object_id = await database_model(client, auth)
    source = tmp_path / "orders.sqlite"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT)")
        connection.execute("INSERT INTO users (email, name) VALUES (?, ?)", ("ada@example.com", "Ada"))

    created = await client.post(f"/api/v1/projects/{project['id']}/database-instances", headers=auth, json={
        "database_model_object_id": database_model_object_id,
        "name": "Local development",
        "environment": "local",
        "engine": "sqlite",
        "config": {"file_path": str(source)},
        "record_browsing_enabled": True,
        "record_browsing_policy": {"users": ["id", "email", "name"]},
    })
    assert created.status_code == 201, created.text
    instance = created.json()
    assert instance["status"] == "connected"
    assert "encrypted_config" not in instance

    editable = await client.get(
        f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/config",
        headers=auth,
    )
    assert editable.status_code == 200, editable.text
    assert editable.json() == {
        "engine": "sqlite",
        "config": {
            "host": "localhost", "port": None, "database": "", "username": "", "password": "",
            "ssl": False, "file_path": str(source), "driver": "ODBC Driver 18 for SQL Server",
            "trust_server_certificate": False,
        },
        "record_browsing_enabled": True,
        "record_browsing_policy": {"users": ["id", "email", "name"]},
        "role_table_mappings": [],
    }
    updated = await client.patch(
        f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}",
        headers=auth,
        json={"name": "Renamed local", "config": {"file_path": str(source), "password": ""}},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["id"] == instance["id"]
    assert updated.json()["name"] == "Renamed local"

    tables = await client.get(f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/tables", headers=auth)
    assert tables.status_code == 200, tables.text
    assert [table["qualified_name"] for table in tables.json()["tables"]] == ["users"]
    assert tables.json()["schema_summary"] == {
        "model_table_count": 1,
        "instance_table_count": 1,
        "matching_table_count": 1,
        "changed_table_count": 0,
        "missing_table_count": 0,
        "additional_table_count": 0,
        "drift": False,
        "differences": {"changed_tables": [], "missing_tables": [], "additional_tables": [], "table_details": {}},
    }

    imported = await client.get(f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/dbml", headers=auth)
    assert imported.status_code == 200, imported.text
    assert imported.json()["table_count"] == 1
    assert "primary_keys" in imported.json()["capabilities"]
    assert "Table main.users" in imported.json()["content"]
    assert "id INTEGER [pk" in imported.json()["content"]
    assert imported.json()["limitations"]

    records = await client.get(
        f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/records",
        headers=auth,
        params={"schema_name": "main", "table_name": "users", "query": "ada"},
    )
    assert records.status_code == 200, records.text
    assert records.json()["primary_key"] == ["id"]
    row = records.json()["rows"][0]

    viewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "database-viewer@example.com",
        "password": "strong-test-password",
        "display_name": "Database Viewer",
    })
    viewer_auth = {"Authorization": f"Bearer {viewer_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": "database-viewer@example.com", "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text
    viewer_records = await client.get(
        f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/records",
        headers=viewer_auth,
        params={"schema_name": "main", "table_name": "users"},
    )
    assert viewer_records.status_code == 403, viewer_records.text

    user_id = UUID((await client.get("/api/v1/auth/me", headers=auth)).json()["id"])
    realtime_probe = LinkedRecordRealtimeProbe()
    await connections.connect(
        UUID(project["id"]), realtime_probe, user_id=user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    linked = await client.post(f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/linked-records", headers=auth, json={
        "schema_name": "main", "table_name": "users", "primary_key": {"id": row["id"]},
        "snapshot": row, "display_name": "Ada", "model_table_model_object_id": None,
    })
    assert linked.status_code == 201, linked.text
    linked_item = linked.json()
    assert linked_item["object_type"] == "linkedRecord"
    assert linked_item["metadata_values"]["linked_record"]["snapshot"]["email"] == "ada@example.com"
    reused = await client.post(f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/linked-records", headers=auth, json={
        "schema_name": "main", "table_name": "users", "primary_key": {"id": row["id"]},
        "snapshot": row, "display_name": "Ada duplicate", "model_table_model_object_id": None,
    })
    assert reused.status_code == 201, reused.text
    assert reused.json()["id"] == linked_item["id"]

    verified = await client.post(f"/api/v1/projects/{project['id']}/linked-records/{linked_item['id']}/verify", headers=auth)
    assert verified.status_code == 200, verified.text
    assert verified.json()["metadata_values"]["linked_record"]["status"] == "linked"

    with sqlite3.connect(source) as connection:
        connection.execute("DELETE FROM users WHERE id = ?", (row["id"],))
    missing = await client.post(f"/api/v1/projects/{project['id']}/linked-records/{linked_item['id']}/verify", headers=auth)
    assert missing.status_code == 200, missing.text
    assert missing.json()["metadata_values"]["linked_record"]["status"] == "source_missing"
    assert missing.json()["metadata_values"]["linked_record"]["snapshot"]["name"] == "Ada"
    connections.disconnect(UUID(project["id"]), realtime_probe)
    linked_events = [event for event in realtime_probe.events if event["type"].startswith("linked_record.")]
    assert [event["type"] for event in linked_events] == [
        "linked_record.created", "linked_record.reused", "linked_record.verified", "linked_record.verified",
    ]
    assert all(event["source"] == "user" for event in linked_events)


async def test_role_tables_create_reusable_typed_linked_records(client: AsyncClient, auth: dict[str, str], tmp_path: Path):
    project, database_model_object_id = await database_model(client, auth)
    source = tmp_path / "roles.sqlite"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE business_roles (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
        connection.execute("CREATE TABLE application_roles (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
        connection.execute("INSERT INTO business_roles (title) VALUES ('Invoice Approver')")
        connection.execute("INSERT INTO application_roles (title) VALUES ('AP Reviewer')")

    created = await client.post(f"/api/v1/projects/{project['id']}/database-instances", headers=auth, json={
        "database_model_object_id": database_model_object_id,
        "name": "Role source", "environment": "local", "engine": "sqlite",
        "config": {"file_path": str(source)},
        "role_table_mappings": [
            {"schema_name": "main", "table_name": "business_roles", "role_kind": "business_role", "display_name_column": "title"},
            {"schema_name": "main", "table_name": "application_roles", "role_kind": "application_role", "display_name_column": "title"},
        ],
    })
    assert created.status_code == 201, created.text
    instance = created.json()
    assert instance["record_browsing_enabled"] is True
    assert instance["record_browsing_policy"] == {
        "business_roles": ["title", "id"],
        "application_roles": ["title", "id"],
    }

    async def save_role(table_name: str, role_kind: str) -> dict:
        records = await client.get(
            f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/records",
            headers=auth, params={"schema_name": "main", "table_name": table_name},
        )
        assert records.status_code == 200, records.text
        row = records.json()["rows"][0]
        response = await client.post(
            f"/api/v1/projects/{project['id']}/database-instances/{instance['id']}/linked-records",
            headers=auth,
            json={
                "schema_name": "main", "table_name": table_name, "primary_key": {"id": row["id"]},
                "snapshot": row, "display_name": "ignored", "model_table_model_object_id": None,
                "role_kind": role_kind,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    business_role = await save_role("business_roles", "business_role")
    application_role = await save_role("application_roles", "application_role")
    business_link = business_role["metadata_values"]["linked_record"]
    application_link = application_role["metadata_values"]["linked_record"]
    assert business_role["name"] == "Invoice Approver"
    assert business_link["role_kind"] == "business_role"
    assert business_link["snapshot_digest"].startswith("sha256:")
    assert business_link["role_key"]
    assert application_role["name"] == "AP Reviewer"
    assert application_link["role_kind"] == "application_role"
    assert application_link["application_key"]

    reused = await save_role("business_roles", "business_role")
    assert reused["id"] == business_role["id"]
    role_catalogue = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects",
        headers=auth, params={"linked_roles": "true"},
    )
    assert role_catalogue.status_code == 200, role_catalogue.text
    assert {item["id"] for item in role_catalogue.json()} == {business_role["id"], application_role["id"]}


async def test_instance_drift_reports_column_level_semantic_changes(client: AsyncClient, auth: dict[str, str], tmp_path: Path):
    project, database_model_object_id = await database_model(client, auth)
    source = tmp_path / "drift.sqlite"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE users (id TEXT, email TEXT, legacy_code INTEGER)")

    created = await client.post(f"/api/v1/projects/{project['id']}/database-instances", headers=auth, json={
        "database_model_object_id": database_model_object_id,
        "name": "Drifted development", "environment": "local", "engine": "sqlite",
        "config": {"file_path": str(source)},
    })
    assert created.status_code == 201, created.text
    tables = await client.get(
        f"/api/v1/projects/{project['id']}/database-instances/{created.json()['id']}/tables",
        headers=auth,
    )
    assert tables.status_code == 200, tables.text
    body = tables.json()
    assert body["status"] == "drift"
    assert body["schema_summary"]["differences"]["changed_tables"] == ["users"]
    details = body["schema_summary"]["differences"]["table_details"]["users"]
    assert details["missing_columns"] == ["name"]
    assert details["additional_columns"] == ["legacy_code"]
    assert details["changed_columns"] == [
        {"column": "email", "changes": [{"field": "nullable", "model": False, "instance": True}]},
        {"column": "id", "changes": [
            {"field": "data_type", "model": "int", "instance": "text"},
            {"field": "primary_key", "model": True, "instance": False},
        ]},
    ]


async def test_sql_server_is_a_supported_connection_type_with_actionable_driver_errors(client: AsyncClient, auth: dict[str, str]):
    project, _ = await database_model(client, auth)
    response = await client.post(f"/api/v1/projects/{project['id']}/database-instances/test", headers=auth, json={
        "engine": "sqlserver",
        "config": {
            "host": "localhost", "port": 1433, "database": "master", "username": "reader",
            "password": "not-a-real-password", "ssl": True,
            "driver": "ODBC Driver 18 for SQL Server", "trust_server_certificate": True,
        },
    })
    assert response.status_code == 422, response.text
    assert "SQL Server" in response.json()["detail"]["message"]


async def test_database_capabilities_hide_sqlite_when_deployment_policy_disables_it(
    client: AsyncClient, auth: dict[str, str], monkeypatch, tmp_path: Path,
):
    from app.config import settings

    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Policy", "description": ""})).json()
    monkeypatch.setattr(settings, "allow_sqlite_connections", False)
    response = await client.get(f"/api/v1/projects/{project['id']}/database-instances/capabilities", headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()["allowed_engines"] == ["postgresql", "mysql", "sqlserver"]
    source = tmp_path / "blocked.sqlite"
    source.touch()
    introspection = await client.post(
        f"/api/v1/projects/{project['id']}/database-instances/import-preview",
        headers=auth,
        json={"engine": "sqlite", "config": {"file_path": str(source)}, "model_name": "Blocked"},
    )
    assert introspection.status_code == 422
    assert "disabled by deployment policy" in introspection.json()["detail"]["message"]
