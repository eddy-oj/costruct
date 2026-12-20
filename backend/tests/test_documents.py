from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from httpx import AsyncClient

from app.websocket_manager import connections


class DocumentRealtimeProbe:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def accept(self, *, subprotocol=None) -> None:
        pass

    async def send_json(self, event: dict) -> None:
        self.events.append(event)


async def create_project(client: AsyncClient, auth: dict[str, str], name: str = "Documented project") -> dict:
    response = await client.post(
        "/api/v1/projects", headers=auth, json={"name": name, "description": ""},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_model_object(client: AsyncClient, auth: dict[str, str], project_id: str) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/model-objects", headers=auth,
        json={
            "name": "Payments service", "icon": "◆", "node_shape": "rounded_rectangle",
            "fill_color": "#101c2d", "border_color": "#67e8f9", "text_color": "#e2e8f0",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_project_and_element_documents_are_searchable_and_audited(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    item = await create_model_object(client, auth, project["id"])

    project_document = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Architecture principles", "content": "Prefer asynchronous boundaries."},
    )
    assert project_document.status_code == 201, project_document.text
    assert project_document.json()["model_object_id"] is None

    linked_document = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={
            "title": "Payments runbook", "content": "Escalate settlement failures to Treasury.",
            "model_object_id": item["id"],
        },
    )
    assert linked_document.status_code == 201, linked_document.text
    linked = linked_document.json()
    assert linked["linked_object_name"] == "Payments service"

    search = await client.get(
        f"/api/v1/projects/{project['id']}/documents?query=treasury", headers=auth,
    )
    assert search.status_code == 200
    assert [document["title"] for document in search.json()] == ["Payments runbook"]
    assert "content" not in search.json()[0]
    assert search.json()[0]["content_preview"].startswith("Escalate")

    item_documents = await client.get(
        f"/api/v1/projects/{project['id']}/documents?model_object_id={item['id']}", headers=auth,
    )
    assert [document["id"] for document in item_documents.json()] == [linked["id"]]

    unlinked = await client.patch(
        f"/api/v1/projects/{project['id']}/documents/{linked['id']}", headers=auth,
        json={"model_object_id": None, "content": "Escalate settlement failures to Finance."},
    )
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["model_object_id"] is None

    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    event_types = [event["event_type"] for event in audit.json()]
    assert event_types.count("document.created") == 2
    assert "document.updated" in event_types
    assert all("content" not in event["data"] for event in audit.json())


async def test_documents_use_project_versions_instead_of_a_parallel_history(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Versioned documentation")
    created = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Decision record", "content": "Use event-driven integration."},
    )
    document = created.json()
    baseline = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth,
        json={"label": "Document baseline"},
    )
    assert baseline.status_code == 201, baseline.text

    changed = await client.patch(
        f"/api/v1/projects/{project['id']}/documents/{document['id']}", headers=auth,
        json={"content": "Use synchronous integration."},
    )
    assert changed.status_code == 200
    changed_version = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth,
        json={"label": "Changed document"},
    )
    assert changed_version.status_code == 201
    detail = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{changed_version.json()['id']}", headers=auth,
    )
    document_section = next(section for section in detail.json()["sections"] if section["section"] == "project_documents")
    assert document_section["updated"][0]["label"] == "Decision record"
    assert "content" in document_section["updated"][0]["fields"]

    restored = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{baseline.json()['id']}/restore", headers=auth,
        json={"confirmation": "RESTORE"},
    )
    assert restored.status_code == 200, restored.text
    loaded = await client.get(
        f"/api/v1/projects/{project['id']}/documents/{document['id']}", headers=auth,
    )
    assert loaded.json()["content"] == "Use event-driven integration."

    deleted = await client.delete(
        f"/api/v1/projects/{project['id']}/documents/{document['id']}", headers=auth,
    )
    assert deleted.status_code == 204
    assert (await client.get(f"/api/v1/projects/{project['id']}/documents", headers=auth)).json() == []


async def test_document_mutation_boundary_broadcasts_committed_sequences(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Realtime documentation")
    project_id = UUID(project["id"])
    user_id = UUID((await client.get("/api/v1/auth/me", headers=auth)).json()["id"])
    probe = DocumentRealtimeProbe()
    await connections.connect(
        project_id, probe, user_id=user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    created = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Live document", "content": "First"},
    )
    assert created.status_code == 201, created.text
    updated = await client.patch(
        f"/api/v1/projects/{project['id']}/documents/{created.json()['id']}", headers=auth,
        json={"content": "Second"},
    )
    assert updated.status_code == 200, updated.text
    deleted = await client.delete(
        f"/api/v1/projects/{project['id']}/documents/{created.json()['id']}", headers=auth,
    )
    assert deleted.status_code == 204, deleted.text
    connections.disconnect(project_id, probe)

    document_events = [event for event in probe.events if event["type"].startswith("document.")]
    assert [event["type"] for event in document_events] == [
        "document.created", "document.updated", "document.deleted",
    ]
    assert all(event["source"] == "user" for event in document_events)
    assert [event["projectSequence"] for event in document_events] == sorted(
        event["projectSequence"] for event in document_events
    )
