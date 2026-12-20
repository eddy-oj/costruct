from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from httpx import AsyncClient
from httpx import ASGITransport
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest_asyncio
import pytest
from sse_starlette.sse import AppStatus
from app.main import app
from app.routers.table_contracts import _replace_table_source
from app.database import SessionLocal
from app.models import CanvasNode
from app.ai_orchestration.context_broker import ContextBroker
from app.domain_specialists.common import DomainValidationError
from uuid import UUID


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def _database(client: AsyncClient, auth: dict[str, str], project_id: str, name: str, columns: list[dict]):
    board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project_id, "name": name})).json()
    root_id, table_id = str(uuid4()), str(uuid4())
    dbml_columns = "\n".join(f"  {column['name']} {column['dataType']}" for column in columns)
    source = f'// @costruct-dbml-tab {{"id":"main","name":"Main"}}\nTable reference.party {{\n{dbml_columns}\n}}\n'
    result = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": root_id, "data": {
                "node_type": "dbmlDatabase", "x": 10, "y": 10, "width": 500, "height": 400,
                "style": {}, "label": {"text": name},
                "payload": {"dbmlDatabase": True, "dbmlContent": source, "dbmlAppliedContent": source},
            }},
            {"entity": "node", "action": "create", "id": table_id, "data": {
                "node_type": "dbmlTable", "parent_node_id": root_id,
                "x": 20, "y": 80, "width": 250, "height": 110,
                "style": {}, "label": {"text": "reference.party"},
                "payload": {
                    "specialistDomain": "dbml", "dbmlDatabaseId": root_id,
                    "dbmlQualifiedName": "reference.party", "dbmlSchemaName": "reference",
                    "dbmlTableName": "party", "dbmlColumns": columns,
                },
            }},
        ],
    })
    assert result.status_code == 200, result.text
    nodes = {node["id"]: node for node in result.json()["nodes"]}
    return board, nodes[root_id], nodes[table_id], source


def _reviewed(request: dict, review: dict) -> dict:
    return {**request,
            "checked_source": {"board_revision": review["source"]["boardRevision"], "database_revision": review["source"]["databaseRevision"]},
            "checked_members": {member["tableId"]: {"board_revision": member["boardRevision"], "database_revision": member["databaseRevision"]} for member in review["members"]}}


async def test_shared_structure_audit_and_atomic_alignment(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Tiered database", "description": ""})).json()
    source_board, source_root, source_table, _ = await _database(client, auth, project["id"], "Platform", [
        {"name": "id", "dataType": "uuid", "primaryKey": True},
        {"name": "label", "dataType": "varchar"},
    ])
    target_board, target_root, target_table, original_target_source = await _database(client, auth, project["id"], "Client cell", [
        {"name": "id", "dataType": "uuid", "primaryKey": True},
        {"name": "label", "dataType": "text"},
    ])
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    created = await client.post(base, headers=auth, json={"source_table_id": source_table["model_object_id"], "source_data_role": "authoritative"})
    assert created.status_code == 201, created.text
    contract_id = created.json()["contractId"]
    catalogue = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert contract_id not in {item["id"] for item in catalogue}
    joined = await client.put(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth, json={"mode": "independent", "data_role": "read_only_copy"})
    assert joined.status_code == 200, joined.text
    audit = (await client.get(base, headers=auth)).json()
    member = audit["contracts"][0]["members"][0]
    assert member["status"] == "drift"
    assert member["differences"][0]["path"] == "columns.label"
    assert member["dataRole"] == "read_only_copy"
    assert member["boardRevision"] == 1
    cannot_enforce = await client.put(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth, json={"mode": "enforced", "data_role": "read_only_copy"})
    assert cannot_enforce.status_code == 409
    request = {"expected_contract_revision": joined.json()["revision"], "align_member_ids": [target_table["model_object_id"]]}
    preview = await client.post(f"{base}/{contract_id}/preview", headers=auth, json=request)
    assert preview.status_code == 200, preview.text
    assert preview.json()["members"][0]["willChange"] is True
    applied = await client.post(f"{base}/{contract_id}/apply", headers=auth, json=_reviewed(request, preview.json()))
    assert applied.status_code == 200, applied.text
    assert applied.json()["changedDatabases"] == [target_root["model_object_id"]]
    after = (await client.get(base, headers=auth)).json()["contracts"][0]["members"][0]
    assert after["status"] == "aligned"
    assert after["mode"] == "independent"
    target_snapshot = (await client.get(f"/api/v1/boards/{target_board['id']}/snapshot", headers=auth)).json()
    target_payload = next(node["payload"] for node in target_snapshot["nodes"] if node["id"] == target_root["id"])
    assert "@costruct-dbml-tab" in target_payload["dbmlAppliedContent"]
    assert target_payload["dbmlAppliedContent"].split("Table reference.party", 1)[0] == original_target_source.split("Table reference.party", 1)[0]
    versions = (await client.get(f"/api/v1/projects/{project['id']}/dbml-databases/{target_root['model_object_id']}/versions", headers=auth)).json()
    assert len(versions) == 1
    enforced = await client.put(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth, json={"mode": "enforced", "data_role": "read_only_copy"})
    assert enforced.status_code == 200, enforced.text
    rejected = await client.post(f"/api/v1/boards/{target_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": target_snapshot["board"]["revision"],
        "operations": [{"entity": "node", "action": "update", "id": target_table["id"], "data": {
            "payload": {**next(node["payload"] for node in target_snapshot["nodes"] if node["id"] == target_table["id"]),
                        "dbmlColumns": [{"name": "id", "dataType": "uuid", "primaryKey": True}]},
        }}],
    })
    assert rejected.status_code == 409, rejected.text
    conflict_request = {"expected_contract_revision": enforced.json()["revision"]}
    conflict_preview = await client.post(f"{base}/{contract_id}/preview", headers=auth, json=conflict_request)
    assert conflict_preview.status_code == 200, conflict_preview.text
    current_snapshot = (await client.get(f"/api/v1/boards/{target_board['id']}/snapshot", headers=auth)).json()
    current_table = next(node for node in current_snapshot["nodes"] if node["id"] == target_table["id"])
    note_edit = await client.post(f"/api/v1/boards/{target_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": current_snapshot["board"]["revision"],
        "operations": [{"entity": "node", "action": "update", "id": target_table["id"],
                        "data": {"payload": {**current_table["payload"], "dbmlNote": "Tier note"}}}],
    })
    assert note_edit.status_code == 200, note_edit.text
    stale_target = await client.post(f"{base}/{contract_id}/apply", headers=auth, json=_reviewed(conflict_request, conflict_preview.json()))
    assert stale_target.status_code == 409
    direct_patch = await client.post(f"/api/v1/projects/{project['id']}/dbml-databases/{target_root['model_object_id']}/schema-patch", headers=auth, json={
        "database_node_id": target_root["id"], "base_revision": note_edit.json()["revision"],
        "expected_revision": after["databaseRevision"],
        "tables": [{"schema_name": "reference", "name": "party", "model_object_id": target_table["model_object_id"],
                    "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]}],
    })
    assert direct_patch.status_code == 409, direct_patch.text
    blocked_delete = await client.delete(f"/api/v1/projects/{project['id']}/model-objects/{target_table['model_object_id']}", headers=auth)
    assert blocked_delete.status_code == 409
    detached = await client.delete(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth)
    assert detached.status_code == 200, detached.text
    assert (await client.get(base, headers=auth)).json()["contracts"][0]["members"] == []


async def test_batch_setup_reviews_multiple_tiers_and_rejects_stale_apply(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Shared tiers", "description": ""})).json()
    _, source_root, source, _ = await _database(client, auth, project["id"], "Platform", [{"name": "id", "dataType": "uuid", "primaryKey": True}, {"name": "label", "dataType": "varchar"}])
    _, msp_root, msp, _ = await _database(client, auth, project["id"], "MSP", [{"name": "id", "dataType": "uuid", "primaryKey": True}, {"name": "label", "dataType": "text"}])
    _, cell_root, cell, _ = await _database(client, auth, project["id"], "Cell", [{"name": "id", "dataType": "uuid", "primaryKey": True}, {"name": "label", "dataType": "varchar"}])
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    request = {"source_table_id": source["model_object_id"], "source_data_role": "authoritative", "targets": [
        {"table_id": msp["model_object_id"], "mode": "enforced", "data_role": "read_only_copy"},
        {"table_id": cell["model_object_id"], "mode": "independent", "data_role": "unspecified"},
    ]}
    preview = await client.post(f"{base}/setup-preview", headers=auth, json=request)
    assert preview.status_code == 200, preview.text
    review = preview.json()
    assert len(review["targets"]) == 2
    assert review["targets"][0]["willChange"] is True
    assert review["targets"][1]["willChange"] is False
    assert review["affectedDatabases"] == [msp_root["model_object_id"]]
    assert (await client.get(base, headers=auth)).json()["contracts"] == []
    checked = {**request, "checked_source": {"board_revision": review["source"]["boardRevision"], "database_revision": review["source"]["databaseRevision"]}, "checked_databases": review["checkedDatabases"]}
    applied = await client.post(f"{base}/setup-apply", headers=auth, json=checked)
    assert applied.status_code == 200, applied.text
    audit = (await client.get(base, headers=auth)).json()["contracts"][0]
    assert audit["source"]["tableId"] == source["model_object_id"]
    assert {(item["tableId"], item["mode"], item["status"]) for item in audit["members"]} == {
        (msp["model_object_id"], "enforced", "aligned"), (cell["model_object_id"], "independent", "aligned")}
    assert len((await client.get(f"/api/v1/projects/{project['id']}/dbml-databases/{msp_root['model_object_id']}/versions", headers=auth)).json()) == 1
    assert (await client.get(f"/api/v1/projects/{project['id']}/dbml-databases/{cell_root['model_object_id']}/versions", headers=auth)).json() == []
    stale = await client.post(f"{base}/setup-apply", headers=auth, json=checked)
    assert stale.status_code == 409


async def test_batch_setup_copy_and_invalid_target_are_atomic(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Copy tiers", "description": ""})).json()
    _, _, source, _ = await _database(client, auth, project["id"], "Platform", [{"name": "id", "dataType": "uuid", "primaryKey": True}])
    _, target_root, _, _ = await _database(client, auth, project["id"], "MSP", [{"name": "id", "dataType": "uuid", "primaryKey": True}])
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    request = {"source_table_id": source["model_object_id"], "targets": [
        {"database_model_object_id": target_root["model_object_id"], "schema_name": "reference", "name": "party_copy"},
    ]}
    preview = (await client.post(f"{base}/setup-preview", headers=auth, json=request)).json()
    checked = {**request, "checked_source": {"board_revision": preview["source"]["boardRevision"], "database_revision": preview["source"]["databaseRevision"]}, "checked_databases": preview["checkedDatabases"]}
    invalid = {**checked, "targets": [*request["targets"], {"table_id": str(uuid4())}]}
    rejected = await client.post(f"{base}/setup-apply", headers=auth, json=invalid)
    assert rejected.status_code == 409
    assert (await client.get(base, headers=auth)).json()["contracts"] == []
    applied = await client.post(f"{base}/setup-apply", headers=auth, json=checked)
    assert applied.status_code == 200, applied.text
    member = (await client.get(base, headers=auth)).json()["contracts"][0]["members"][0]
    assert member["name"] == "reference.party_copy"
    assert member["mode"] == "enforced"


async def test_batch_setup_can_align_a_compare_only_member_without_changing_mode(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Compare and align", "description": ""})).json()
    _, _, source, _ = await _database(client, auth, project["id"], "Platform", [{"name": "id", "dataType": "uuid", "primaryKey": True}, {"name": "label", "dataType": "varchar"}])
    _, _, target, _ = await _database(client, auth, project["id"], "Cell", [{"name": "id", "dataType": "uuid", "primaryKey": True}, {"name": "label", "dataType": "text"}])
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    request = {"source_table_id": source["model_object_id"], "targets": [{"table_id": target["model_object_id"], "mode": "independent", "align": True}]}
    preview = (await client.post(f"{base}/setup-preview", headers=auth, json=request)).json()
    assert preview["targets"][0]["willChange"] is True
    checked = {**request, "checked_source": {"board_revision": preview["source"]["boardRevision"], "database_revision": preview["source"]["databaseRevision"]}, "checked_databases": preview["checkedDatabases"]}
    applied = await client.post(f"{base}/setup-apply", headers=auth, json=checked)
    assert applied.status_code == 200, applied.text
    member = (await client.get(base, headers=auth)).json()["contracts"][0]["members"][0]
    assert member["status"] == "aligned"
    assert member["mode"] == "independent"


async def test_source_change_propagates_only_to_enforced_targets(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Three tiers", "description": ""})).json()
    columns = [{"name": "id", "dataType": "uuid", "primaryKey": True}]
    source_board, source_root, source_table, _ = await _database(client, auth, project["id"], "Platform", columns)
    _, enforced_root, enforced_table, _ = await _database(client, auth, project["id"], "MSP", columns)
    _, independent_root, independent_table, _ = await _database(client, auth, project["id"], "Client cell", columns)
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    contract_id = (await client.post(base, headers=auth, json={"source_table_id": source_table["model_object_id"]})).json()["contractId"]
    for target, mode in ((enforced_table, "enforced"), (independent_table, "independent")):
        response = await client.put(f"{base}/{contract_id}/members/{target['model_object_id']}", headers=auth, json={"mode": mode, "data_role": "unspecified"})
        assert response.status_code == 200, response.text
    audit = (await client.get(base, headers=auth)).json()["contracts"][0]
    raw = '// @costruct-dbml-tab {"id":"main","name":"Main"}\nTable reference.party {\n  id uuid [pk]\n  label varchar\n}\n'
    patch = {
        "database_node_id": source_root["id"], "base_revision": 1,
        "expected_revision": 0, "source_content": raw,
        "tables": [{"schema_name": "reference", "name": "party", "model_object_id": source_table["model_object_id"],
                    "columns": [{"name": "id", "data_type": "uuid", "primary_key": True},
                                {"name": "label", "data_type": "varchar"}]}],
    }
    request = {"expected_contract_revision": audit["revision"], "source_patch": patch}
    preview = await client.post(f"{base}/{contract_id}/preview", headers=auth, json=request)
    assert preview.status_code == 200, preview.text
    assert len(preview.json()["members"]) == 1
    assert preview.json()["members"][0]["tableId"] == enforced_table["model_object_id"]
    reviewed = _reviewed(request, preview.json())
    applied = await client.post(f"{base}/{contract_id}/apply", headers=auth, json=reviewed)
    assert applied.status_code == 200, applied.text
    assert set(applied.json()["changedDatabases"]) == {source_root["model_object_id"], enforced_root["model_object_id"]}
    after = (await client.get(base, headers=auth)).json()["contracts"][0]
    by_id = {member["tableId"]: member for member in after["members"]}
    assert by_id[enforced_table["model_object_id"]]["status"] == "aligned"
    assert by_id[independent_table["model_object_id"]]["status"] == "drift"
    assert by_id[independent_table["model_object_id"]]["databaseRevision"] == 0
    stale = await client.post(f"{base}/{contract_id}/apply", headers=auth, json=reviewed)
    assert stale.status_code == 409
    assert (await client.get(f"/api/v1/projects/{project['id']}/dbml-databases/{independent_root['model_object_id']}/versions", headers=auth)).json() == []


async def test_copy_target_and_governance_only_edit(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Copy structure", "description": ""})).json()
    _, _, source_table, _ = await _database(client, auth, project["id"], "Platform", [{"name": "id", "dataType": "uuid", "primaryKey": True}])
    target_board, target_root, _, _ = await _database(client, auth, project["id"], "Cell", [{"name": "id", "dataType": "uuid", "primaryKey": True}])
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    created = await client.post(base, headers=auth, json={"source_table_id": source_table["model_object_id"]})
    contract_id = created.json()["contractId"]
    copied = await client.post(f"{base}/{contract_id}/copy", headers=auth, json={
        "database_model_object_id": target_root["model_object_id"],
        "schema_name": "client", "name": "parties_copy",
        "mode": "enforced", "data_role": "read_only_copy",
    })
    assert copied.status_code == 201, copied.text
    table_id = copied.json()["tableId"]
    audit = (await client.get(base, headers=auth)).json()["contracts"][0]
    assert audit["members"][0]["tableId"] == table_id
    assert audit["members"][0]["status"] == "aligned"
    snapshot = (await client.get(f"/api/v1/boards/{target_board['id']}/snapshot", headers=auth)).json()
    table = next(node for node in snapshot["nodes"] if node["model_object_id"] == table_id)
    edited_payload = {**table["payload"], "dbmlNote": "This tier owns its labels."}
    edited = await client.post(f"/api/v1/boards/{target_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": snapshot["board"]["revision"],
        "operations": [{"entity": "node", "action": "update", "id": table["id"], "data": {"payload": edited_payload}}],
    })
    assert edited.status_code == 200, edited.text
    assert (await client.get(base, headers=auth)).json()["contracts"][0]["members"][0]["status"] == "aligned"


def test_target_table_replacement_keeps_inline_foreign_keys_and_other_tabs():
    original = '// @costruct-dbml-tab {"id":"one"}\n/*\nTable client.party { ignored text }\n*/\nTable client.party {\n  // a brace in a note { must not consume another table\n  id uuid [pk]\n  owner_id uuid [ref: > client.owner.id]\n}\n// @costruct-dbml-tab {"id":"two"}\nTable client.owner { id uuid [pk] }\n'
    canonical = 'Table client.party {\n  id uuid [pk]\n  owner_id uuid [not null]\n  label varchar\n}\n'
    updated = _replace_table_source(original, 'client.party', 'client.party', canonical)
    assert 'owner_id uuid [not null, ref: > client.owner.id]' in updated
    assert '/*\nTable client.party { ignored text }\n*/' in updated
    assert '// @costruct-dbml-tab {"id":"two"}\nTable client.owner { id uuid [pk] }' in updated
    with pytest.raises(DomainValidationError, match="inline foreign keys"):
        _replace_table_source(original, 'client.party', 'client.party', 'Table client.party {\n  id uuid [pk]\n}\n')


async def test_project_api_and_read_only_mcp_return_identical_audit(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Audit parity", "description": ""})).json()
    _, _, source_table, _ = await _database(client, auth, project["id"], "Platform", [{"name": "id", "dataType": "uuid", "primaryKey": True}])
    created = await client.post(f"/api/v1/projects/{project['id']}/table-contracts", headers=auth, json={"source_table_id": source_table["model_object_id"]})
    assert created.status_code == 201, created.text
    expected = (await client.get(f"/api/v1/projects/{project['id']}/table-contracts", headers=auth)).json()
    background = (await client.get(
        f"/api/v1/projects/{project['id']}/table-contracts/background-audit",
        headers=auth,
    )).json()
    assert background == expected
    token = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Structure auditor", "access_level": "read", "expires_in_days": 30,
        "capabilities": ["dbml.read"],
    })
    assert token.status_code == 201, token.text
    http_client = AsyncClient(transport=ASGITransport(app=app), headers={"Authorization": f"Bearer {token.json()['raw_token']}"})
    async with http_client:
        async with streamable_http_client(f"http://localhost:8000/mcp/{project['id']}/mcp", http_client=http_client) as (read, write, _):
            async with ClientSession(read, write) as mcp:
                await mcp.initialize()
                actual = await mcp.call_tool("audit_shared_table_structures", {})
                assert actual.structuredContent == expected


async def test_invalid_enforced_target_blocks_all_source_writes(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Atomic failure", "description": ""})).json()
    columns = [{"name": "id", "dataType": "uuid", "primaryKey": True}]
    source_board, source_root, source_table, _ = await _database(client, auth, project["id"], "Platform", columns)
    _, _, target_table, _ = await _database(client, auth, project["id"], "MSP", columns)
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    contract_id = (await client.post(base, headers=auth, json={"source_table_id": source_table["model_object_id"]})).json()["contractId"]
    joined = await client.put(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth, json={"mode": "enforced", "data_role": "unspecified"})
    assert joined.status_code == 200, joined.text
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, UUID(target_table["id"]))
        node.payload = {**node.payload, "dbmlColumns": []}
        await session.commit()
    request = {"expected_contract_revision": joined.json()["revision"], "source_patch": {
        "database_node_id": source_root["id"], "base_revision": 1, "expected_revision": 0,
        "tables": [{"schema_name": "reference", "name": "party", "model_object_id": source_table["model_object_id"],
                    "columns": [{"name": "id", "data_type": "uuid", "primary_key": True},
                                {"name": "new_field", "data_type": "text"}]}],
    }}
    reviewed = {**request, "checked_source": {"board_revision": 1, "database_revision": 0},
                "checked_members": {target_table["model_object_id"]: {"board_revision": 1, "database_revision": 0}}}
    rejected = await client.post(f"{base}/{contract_id}/apply", headers=auth, json=reviewed)
    assert rejected.status_code == 409, rejected.text
    snapshot = (await client.get(f"/api/v1/boards/{source_board['id']}/snapshot", headers=auth)).json()
    assert next(node for node in snapshot["nodes"] if node["id"] == source_root["id"])["revision"] == 0
    assert (await client.get(f"/api/v1/projects/{project['id']}/dbml-databases/{source_root['model_object_id']}/versions", headers=auth)).json() == []


def test_data_architecture_context_uses_recorded_contract_audit():
    evidence = {"projectId": "project", "contracts": [{"contractId": "contract", "source": {"tableId": "source"}, "members": [{"tableId": "target", "status": "drift"}]}]}
    context = ContextBroker({"sharedTableAudit": evidence}).build("dbml")
    assert context.data["shared_table_audit"] == evidence


async def test_project_restore_recovers_contract_membership(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Contract restore", "description": ""})).json()
    columns = [{"name": "id", "dataType": "uuid", "primaryKey": True}]
    _, _, source_table, _ = await _database(client, auth, project["id"], "Platform", columns)
    _, _, target_table, _ = await _database(client, auth, project["id"], "Cell", columns)
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    created = await client.post(base, headers=auth, json={"source_table_id": source_table["model_object_id"]})
    contract_id = created.json()["contractId"]
    joined = await client.put(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth, json={"mode": "enforced", "data_role": "read_only_copy"})
    assert joined.status_code == 200, joined.text
    saved = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={"label": "Shared structure baseline"})
    assert saved.status_code == 201, saved.text
    detached = await client.delete(f"{base}/{contract_id}", headers=auth)
    assert detached.status_code == 200, detached.text
    assert (await client.get(base, headers=auth)).json()["contracts"] == []
    restored = await client.post(f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/restore", headers=auth, json={"confirmation": "RESTORE"})
    assert restored.status_code == 200, restored.text
    audit = (await client.get(base, headers=auth)).json()["contracts"]
    assert len(audit) == 1
    assert audit[0]["members"][0]["mode"] == "enforced"
    assert audit[0]["members"][0]["status"] == "aligned"


async def test_locked_target_blocks_alignment_but_can_be_detached(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Locked target", "description": ""})).json()
    columns = [{"name": "id", "dataType": "uuid", "primaryKey": True}]
    _, source_root, source_table, _ = await _database(client, auth, project["id"], "Platform", columns)
    target_board, _, target_table, _ = await _database(client, auth, project["id"], "MSP", columns)
    base = f"/api/v1/projects/{project['id']}/table-contracts"
    contract_id = (await client.post(base, headers=auth, json={"source_table_id": source_table["model_object_id"]})).json()["contractId"]
    joined = await client.put(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth, json={"mode": "enforced", "data_role": "unspecified"})
    assert joined.status_code == 200, joined.text
    locked = await client.post(f"/api/v1/boards/{target_board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 1,
        "operations": [{"entity": "node", "action": "update", "id": target_table["id"], "data": {"locked": True}}],
    })
    assert locked.status_code == 200, locked.text
    request = {"expected_contract_revision": joined.json()["revision"], "source_patch": {
        "database_node_id": source_root["id"], "base_revision": 1, "expected_revision": 0,
        "tables": [{"schema_name": "reference", "name": "party", "model_object_id": source_table["model_object_id"],
                    "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}, {"name": "new_field", "data_type": "text"}]}],
    }}
    blocked = await client.post(f"{base}/{contract_id}/preview", headers=auth, json=request)
    assert blocked.status_code == 409, blocked.text
    detached = await client.delete(f"{base}/{contract_id}/members/{target_table['model_object_id']}", headers=auth)
    assert detached.status_code == 200, detached.text
