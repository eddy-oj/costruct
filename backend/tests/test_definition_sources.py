from __future__ import annotations

import base64
import hashlib
import json
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Board, CanvasNode, DefinitionIdentity, DefinitionPlacementBinding, DefinitionSource, ModelObject, Project
from app.mcp_architecture import apply_managed_architecture_board_in_session
from app.mcp_content import place_semantic_object
from app.routers import definition_sources
from app.definition_sync import DefinitionSyncError, validate_source_endpoint


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _feed(
    private_key: Ed25519PrivateKey,
    *,
    name: str | None,
    successor_semantic_key: str | None = None,
    include_successor: bool = False,
    snapshot_sequence: int = 1,
    previous_snapshot_digest: str | None = None,
) -> dict:
    coverage = {
        "source_boundary": "platform",
        "definition_kinds": ["catalogue_item", "business_role", "application_role"],
        "catalogue_keys": ["standard-services"],
        "role_release_keys": ["standard-roles"],
        "lifecycle_states": ["active"],
        "audience": "costruct-definition-projection",
        "complete": True,
    }
    items = [] if name is None else [{
        "definition_kind": "business_role",
        "semantic_key": "standard-roles:invoice-approver",
        "display_name": name,
        "aliases": [],
        "successor_semantic_key": successor_semantic_key,
        "tombstone": False,
        "revisions": [{
            "source_revision_id": "role-row-1",
            "source_release_id": "release-1",
            "source_version": "1",
            "lifecycle": "active",
            "authoritative": True,
            "observed_at": None,
            "semantic_digest": "sha256:" + "1" * 64,
            "digest_contract_version": 2,
            "display_name": name,
            "description": "",
            "payload": {
                "release_key": "standard-roles",
                "role_key": "invoice-approver",
                "role_version": 1,
                "application_roles": [],
                "role_release_digest": "sha256:" + "2" * 64,
            },
        }],
    }]
    if include_successor:
        successor = json.loads(json.dumps(items[0]))
        successor["semantic_key"] = "standard-roles:invoice-approval-owner"
        successor["display_name"] = "Invoice Approval Owner"
        successor["successor_semantic_key"] = None
        successor["revisions"][0]["source_revision_id"] = "role-row-2"
        successor["revisions"][0]["display_name"] = "Invoice Approval Owner"
        successor["revisions"][0]["payload"]["role_key"] = "invoice-approval-owner"
        successor["revisions"][0]["semantic_digest"] = "sha256:" + "3" * 64
        items.append(successor)
    unsigned = {
        "schema_version": 1,
        "source_instance": "platform:test",
        "snapshot_sequence": snapshot_sequence,
        "previous_snapshot_digest": previous_snapshot_digest,
        "coverage": coverage,
        "items": items,
    }
    digest = "sha256:" + hashlib.sha256(_canonical(unsigned)).hexdigest()
    signature = base64.urlsafe_b64encode(private_key.sign(digest.encode("ascii"))).decode().rstrip("=")
    return {
        **unsigned,
        "snapshot_revision": digest.removeprefix("sha256:"),
        "snapshot_digest": digest,
        "signature": {"algorithm": "Ed25519", "key_id": "test-key", "value": signature},
    }


def test_production_definition_source_blocks_unlisted_private_addresses() -> None:
    with pytest.raises(DefinitionSyncError) as error:
        validate_source_endpoint(
            "https://127.0.0.1/api/v1/integrations/costruct/definition-library",
            production=True,
        )
    assert error.value.code == "source_address_blocked"


@pytest.mark.asyncio
@pytest.mark.parametrize("removed", [False, True])
async def test_same_signed_head_recovers_only_covered_identities(client, auth, monkeypatch, removed):
    project = (await client.post(
        "/api/v1/projects", headers=auth, json={"name": "Recovery", "description": ""},
    )).json()
    key = Ed25519PrivateKey.generate()
    public = base64.urlsafe_b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )).decode().rstrip("=")
    created = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources", headers=auth,
        json={"name": "Source", "endpoint_url": "http://library.test/api/v1/integrations/costruct/definition-library",
              "trusted_key_id": "test-key", "trusted_public_key": public, "auto_sync": False},
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    path = f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync"
    head = _feed(key, name="Invoice Approver")
    outage = False
    revalidations = []

    async def fetch(_source, *, revalidate=False):
        revalidations.append(revalidate)
        if outage:
            raise DefinitionSyncError("source_unavailable", "Synthetic outage")
        return head, False

    monkeypatch.setattr(definition_sources, "fetch_definition_snapshot", fetch)
    assert (await client.post(path, headers=auth)).status_code == 200
    async with SessionLocal() as session:
        row = await session.scalar(select(DefinitionIdentity).where(
            DefinitionIdentity.source_id == UUID(source_id),
        ))
        identity_id, revision_id, object_id = row.id, row.current_revision_id, row.model_object_id
    if removed:
        head = _feed(key, name=None, snapshot_sequence=2,
                     previous_snapshot_digest=head["snapshot_digest"])
        assert (await client.post(path, headers=auth)).status_code == 200
    outage = True
    assert (await client.post(path, headers=auth)).status_code == 502
    # Reproduce the partial recovery left by the former 304 path.
    async with SessionLocal() as session:
        source = await session.get(DefinitionSource, UUID(source_id))
        source.verification_state = "verified"
        await session.commit()
    outage = False
    recovered = await client.post(path, headers=auth)
    assert recovered.status_code == 200, recovered.text
    assert revalidations[-1] is True
    assert recovered.json()["status"] == "not_modified"
    assert recovered.json()["counts"]["revisions_created"] == 0
    async with SessionLocal() as session:
        row = await session.get(DefinitionIdentity, identity_id)
        model = await session.get(ModelObject, object_id)
        expected = "source_missing" if removed else "verified"
        assert row.current_revision_id == revision_id
        assert row.verification_state == expected
        assert model.metadata_values["definition_projection"]["verification_state"] == expected


@pytest.mark.asyncio
async def test_actual_mcp_placement_pins_projection_and_blocks_unavailable_item(
    client, auth, monkeypatch
) -> None:
    project = (await client.post(
        "/api/v1/projects", headers=auth, json={"name": "MCP definition pin", "description": ""}
    )).json()
    private_key = Ed25519PrivateKey.generate()
    public_key = base64.urlsafe_b64encode(private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )).decode().rstrip("=")
    created = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources",
        headers=auth,
        json={
            "name": "Definition library",
            "endpoint_url": "http://library.test/api/v1/integrations/costruct/definition-library",
            "trusted_key_id": "test-key",
            "trusted_public_key": public_key,
            "bearer_token": "token",
            "auto_sync": False,
        },
    )
    source_id = created.json()["id"]

    async def fetch(_source, **_kwargs):
        return _feed(private_key, name="Invoice Approver", snapshot_sequence=7), False

    monkeypatch.setattr(definition_sources, "fetch_definition_snapshot", fetch)
    synced = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth
    )
    assert synced.status_code == 200, synced.text
    projected_items = await client.get(
        f"/api/v1/projects/{project['id']}/model-objects?definition_projection=true",
        headers=auth,
    )
    assert projected_items.status_code == 200, projected_items.text
    assert [item["name"] for item in projected_items.json()] == ["Invoice Approver"]
    assert projected_items.json()[0]["metadata_values"]["definition_projection"]["definition_kind"] == "business_role"
    async with SessionLocal() as session:
        identity = await session.scalar(select(DefinitionIdentity).where(
            DefinitionIdentity.project_id == UUID(project["id"])
        ))
        project_row = await session.get(Project, UUID(project["id"]))
        board = Board(project_id=UUID(project["id"]), name="MCP board", camera={}, layers=[])
        session.add(board)
        await session.commit()
        assert identity is not None and project_row is not None
        identity_model_object_id = identity.model_object_id
        board_id = board.id
        owner_id = project_row.owner_id

    placed = await place_semantic_object(
        UUID(project["id"]),
        owner_id,
        uuid4(),
        board_id=str(board_id),
        model_object_id=str(identity_model_object_id),
        x=20,
        y=30,
        width=160,
        height=90,
        label=None,
        style=None,
        idempotency_key="mcp-definition-pin-1",
    )
    node_id = UUID(placed["node"]["id"])
    async with SessionLocal() as session:
        binding = await session.scalar(select(DefinitionPlacementBinding).where(
            DefinitionPlacementBinding.canvas_node_id == node_id
        ))
        assert binding is not None

    retired = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/retire", headers=auth
    )
    assert retired.status_code == 200
    with pytest.raises(ValueError, match="not available for a new placement"):
        await place_semantic_object(
            UUID(project["id"]), owner_id, uuid4(),
            board_id=str(board_id), model_object_id=str(identity_model_object_id),
            x=200, y=30, width=160, height=90, label=None, style=None,
            idempotency_key="mcp-definition-pin-2",
        )

    activated = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/activate",
        headers=auth,
        json={
            "endpoint_url": "http://library.test/api/v1/integrations/costruct/definition-library",
            "trusted_key_id": "test-key",
            "trusted_public_key": public_key,
            "bearer_token": "replacement-token",
            "auto_sync": True,
        },
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["state"] == "active"
    assert activated.json()["verification_state"] == "cannot_verify"
    async with SessionLocal() as session:
        assert await session.scalar(select(DefinitionPlacementBinding).where(
            DefinitionPlacementBinding.canvas_node_id == node_id
        )) is not None


@pytest.mark.asyncio
async def test_managed_architecture_pins_verified_definition_and_rejects_new_unavailable_placement(
    client, auth, monkeypatch
) -> None:
    project = (await client.post(
        "/api/v1/projects", headers=auth,
        json={"name": "Managed definition pin", "description": ""},
    )).json()
    private_key = Ed25519PrivateKey.generate()
    public_key = base64.urlsafe_b64encode(private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )).decode().rstrip("=")
    created = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources",
        headers=auth,
        json={
            "name": "Definition library",
            "endpoint_url": "http://library.test/api/v1/integrations/costruct/definition-library",
            "trusted_key_id": "test-key",
            "trusted_public_key": public_key,
            "bearer_token": "token",
            "auto_sync": False,
        },
    )
    source_id = created.json()["id"]

    async def fetch(_source, **_kwargs):
        return _feed(private_key, name="Invoice Approver", snapshot_sequence=9), False

    monkeypatch.setattr(definition_sources, "fetch_definition_snapshot", fetch)
    synced = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync",
        headers=auth,
    )
    assert synced.status_code == 200, synced.text

    async with SessionLocal() as session:
        identity = await session.scalar(select(DefinitionIdentity).where(
            DefinitionIdentity.project_id == UUID(project["id"]),
        ))
        project_row = await session.get(Project, UUID(project["id"]))
        assert identity is not None and identity.current_revision_id is not None
        assert project_row is not None
        model_object_id = identity.model_object_id
        revision_id = identity.current_revision_id
        result = await apply_managed_architecture_board_in_session(
            session,
            project_id=project_row.id,
            user_id=project_row.owner_id,
            request_id="managed-definition-pin-1",
            payload={
                "architecture_key": "managed.definition.pin",
                "board_name": "Managed definition pin",
                "expected_board_revision": None,
                "expected_spec_sha256": None,
                "document_title": "Managed definition pin",
                "document_markdown": "Verified source placement.",
                "nodes": [{
                    "external_key": "invoice-approver",
                    "semantic_intent": "model_object_placement",
                    "model_object_id": str(model_object_id),
                    "node_type": "rect",
                    "label": "Invoice Approver",
                    "label_config": {"anchor": "inside", "fontSize": 14},
                    "x": 20,
                    "y": 20,
                    "width": 220,
                    "height": 90,
                    "style": {"fill": "#ffffff", "stroke": "#334155"},
                    "payload": {"definitionRevisionId": str(revision_id)},
                    "layer_index": 0,
                    "lift": 0,
                    "locked": False,
                    "hidden": False,
                    "sort_order": 1,
                }],
                "edges": [],
            },
        )
        node_id = UUID(result["managedIds"]["nodes"]["invoice-approver"])
        await session.commit()

    async with SessionLocal() as session:
        binding = await session.scalar(select(DefinitionPlacementBinding).where(
            DefinitionPlacementBinding.canvas_node_id == node_id,
        ))
        assert binding is not None
        assert binding.revision_id == revision_id

    retired = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/retire",
        headers=auth,
    )
    assert retired.status_code == 200, retired.text

    async with SessionLocal() as session:
        project_row = await session.get(Project, UUID(project["id"]))
        assert project_row is not None
        with pytest.raises(ValueError, match="not available for a new placement"):
            await apply_managed_architecture_board_in_session(
                session,
                project_id=project_row.id,
                user_id=project_row.owner_id,
                request_id="managed-definition-pin-2",
                payload={
                    "architecture_key": "managed.definition.pin.second",
                    "board_name": "Managed definition pin second",
                    "expected_board_revision": None,
                    "expected_spec_sha256": None,
                    "document_title": "Managed definition pin second",
                    "document_markdown": "Unavailable source placement.",
                    "nodes": [{
                        "external_key": "invoice-approver",
                        "semantic_intent": "model_object_placement",
                        "model_object_id": str(model_object_id),
                        "node_type": "rect",
                        "label": "Invoice Approver",
                        "label_config": {"anchor": "inside", "fontSize": 14},
                        "x": 20,
                        "y": 20,
                        "width": 220,
                        "height": 90,
                        "style": {"fill": "#ffffff", "stroke": "#334155"},
                        "payload": {"definitionRevisionId": str(revision_id)},
                        "layer_index": 0,
                        "lift": 0,
                        "locked": False,
                        "hidden": False,
                        "sort_order": 1,
                    }],
                    "edges": [],
                },
            )


@pytest.mark.asyncio
async def test_rename_updates_current_node_without_changing_pin_and_missing_retains_it(client, auth, monkeypatch) -> None:
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Definition projection", "description": ""})).json()
    private_key = Ed25519PrivateKey.generate()
    public_key = base64.urlsafe_b64encode(private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )).decode().rstrip("=")
    created = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources",
        headers=auth,
        json={
            "name": "Definition library",
            "endpoint_url": "http://library.test/api/v1/integrations/costruct/definition-library",
            "trusted_key_id": "test-key",
            "trusted_public_key": public_key,
            "bearer_token": "token",
            "auto_sync": False,
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    first_feed = _feed(private_key, name="Invoice Approver")
    second_feed = _feed(
        private_key,
        name="Invoice Approval Owner",
        snapshot_sequence=2,
        previous_snapshot_digest=first_feed["snapshot_digest"],
    )
    third_feed = _feed(
        private_key,
        name=None,
        snapshot_sequence=3,
        previous_snapshot_digest=second_feed["snapshot_digest"],
    )
    feeds = [first_feed, second_feed, third_feed]

    async def fetch(_source, **_kwargs):
        return feeds.pop(0), False

    monkeypatch.setattr(definition_sources, "fetch_definition_snapshot", fetch)
    first = await client.post(f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth)
    assert first.status_code == 200, first.text

    async with SessionLocal() as session:
        identity = await session.scalar(select(DefinitionIdentity).where(DefinitionIdentity.project_id == UUID(project["id"])))
        assert identity is not None
        board = Board(project_id=UUID(project["id"]), name="Process", camera={}, layers=[])
        session.add(board)
        await session.flush()
        node = CanvasNode(
            board_id=board.id,
            model_object_id=identity.model_object_id,
            node_type="icon",
            label={"text": "Invoice Approver"},
            payload={"modelObjectReference": True},
        )
        session.add(node)
        await session.commit()
        node_id = node.id

    renamed = await client.post(f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["counts"]["renamed_placements"] == 1

    async with SessionLocal() as session:
        node = await session.get(CanvasNode, node_id)
        binding = await session.scalar(select(DefinitionPlacementBinding).where(DefinitionPlacementBinding.canvas_node_id == node_id))
        identity = await session.scalar(select(DefinitionIdentity).where(DefinitionIdentity.project_id == UUID(project["id"])))
        item = await session.get(ModelObject, identity.model_object_id)
        assert node is not None and node.label["text"] == "Invoice Approval Owner"
        assert item is not None and item.name == "Invoice Approval Owner"
        assert binding is not None and binding.canonical_name_at_pin == "Invoice Approver"
        assert binding.local_caption is None
        pinned_revision_id = binding.revision_id

    missing = await client.post(f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth)
    assert missing.status_code == 200, missing.text
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, node_id)
        binding = await session.scalar(select(DefinitionPlacementBinding).where(DefinitionPlacementBinding.canvas_node_id == node_id))
        identity = await session.scalar(select(DefinitionIdentity).where(DefinitionIdentity.project_id == UUID(project["id"])))
        assert node is not None and node.deleted_at is None
        assert binding is not None and binding.revision_id == pinned_revision_id
        assert identity is not None and identity.verification_state == "source_missing"

    statuses = await client.get(f"/api/v1/projects/{project['id']}/definition-placement-statuses", headers=auth)
    assert statuses.status_code == 200, statuses.text
    assert statuses.json()[0]["canvas_node_id"] == str(node_id)
    assert statuses.json()[0]["status"] == "source_missing"

    retired = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/retire",
        headers=auth,
    )
    assert retired.status_code == 200, retired.text
    assert retired.json()["state"] == "retired"
    statuses = await client.get(f"/api/v1/projects/{project['id']}/definition-placement-statuses", headers=auth)
    assert statuses.json()[0]["status"] == "cannot_verify"


@pytest.mark.asyncio
async def test_declared_successor_must_exist_and_can_be_removed(client, auth, monkeypatch) -> None:
    project = (await client.post(
        "/api/v1/projects", headers=auth, json={"name": "Successor projection", "description": ""}
    )).json()
    private_key = Ed25519PrivateKey.generate()
    public_key = base64.urlsafe_b64encode(private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )).decode().rstrip("=")
    created = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources",
        headers=auth,
        json={
            "name": "Definition library",
            "endpoint_url": "http://library.test/api/v1/integrations/costruct/definition-library",
            "trusted_key_id": "test-key",
            "trusted_public_key": public_key,
            "bearer_token": "token",
            "auto_sync": False,
        },
    )
    source_id = created.json()["id"]
    first_feed = _feed(
        private_key,
        name="Invoice Approver",
        successor_semantic_key="standard-roles:invoice-approval-owner",
        include_successor=True,
    )
    second_feed = _feed(
        private_key,
        name="Invoice Approver",
        include_successor=True,
        snapshot_sequence=2,
        previous_snapshot_digest=first_feed["snapshot_digest"],
    )
    third_feed = _feed(
        private_key,
        name="Invoice Approver",
        successor_semantic_key="standard-roles:missing-role",
        snapshot_sequence=3,
        previous_snapshot_digest=second_feed["snapshot_digest"],
    )
    feeds = [first_feed, second_feed, third_feed, first_feed]

    async def fetch(_source, **_kwargs):
        return feeds.pop(0), False

    monkeypatch.setattr(definition_sources, "fetch_definition_snapshot", fetch)
    established = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth
    )
    assert established.status_code == 200, established.text
    async with SessionLocal() as session:
        identity = await session.scalar(select(DefinitionIdentity).where(
            DefinitionIdentity.project_id == UUID(project["id"]),
            DefinitionIdentity.semantic_key == "standard-roles:invoice-approver",
        ))
        assert identity is not None and identity.successor_identity_id is not None

    removed = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth
    )
    assert removed.status_code == 200, removed.text
    async with SessionLocal() as session:
        identity = await session.scalar(select(DefinitionIdentity).where(
            DefinitionIdentity.project_id == UUID(project["id"]),
            DefinitionIdentity.semantic_key == "standard-roles:invoice-approver",
        ))
        assert identity is not None and identity.successor_identity_id is None

    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth
    )
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["detail"]["code"] == "successor_missing"

    replay = await client.post(
        f"/api/v1/projects/{project['id']}/definition-sources/{source_id}/sync", headers=auth
    )
    assert replay.status_code == 422, replay.text
    assert replay.json()["detail"]["code"] == "snapshot_replay"


async def test_definition_platform_key_requires_sign_in(client, auth):
    assert (await client.get("/api/v1/auth/definition-platform")).status_code == 401
    response = await client.get("/api/v1/auth/definition-platform", headers=auth)
    assert response.status_code == 200
    assert response.json() == {"key": "platform"}
    assert (await client.get("/api/v1/public/definition-platform")).status_code == 404
