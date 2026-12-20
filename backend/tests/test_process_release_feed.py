from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.security import HTTPAuthorizationCredentials

from app.main import app
from app.process_release_feed import process_release_entries
from app.routers import process_release_feeds


def test_feed_projects_only_valid_bpmn_from_an_immutable_release() -> None:
    project_id = uuid4()
    version_id = uuid4()
    definition_id = uuid4()
    object_id = uuid4()
    version = SimpleNamespace(
        id=version_id,
        project_id=project_id,
        sequence=7,
        release_notes="Reviewed for client consumption",
        released_at=datetime(2026, 9, 4, tzinfo=timezone.utc),
    )
    state = {
        "sections": {
            "model_objects": {
                str(object_id): {
                    "name": "Order to cash",
                    "metadata_values": {
                        "_costruct_mcp_bpmn": {
                            "externalKey": "FIN-017",
                            "processXmlId": "Process_FIN_017",
                        }
                    },
                }
            },
            "bpmn_definitions": {
                str(definition_id): {
                    "process_model_object_id": str(object_id),
                    "revision": 3,
                    "standard_version": "2.0.2",
                    "conformance_class": "process_modeling",
                    "canonical_xml": "<definitions>exact DI</definitions>",
                    "semantic_document": {"nodes": []},
                    "validation_report": {
                        "valid": True,
                        "validator_version": "1.0.0",
                        "findings": [],
                    },
                },
                str(uuid4()): {
                    "canonical_xml": "<definitions>invalid</definitions>",
                    "semantic_document": {"nodes": []},
                    "validation_report": {"valid": False, "findings": [{"code": "overlap"}]},
                },
            },
        }
    }

    review_id = uuid4()
    entries = process_release_entries(  # type: ignore[arg-type]
        version,
        state,
        review_ids=[str(review_id)],
    )

    assert len(entries) == 1
    assert entries[0]["costruct2_definition_id"] == str(definition_id)
    assert entries[0]["external_key"] == "FIN-017"
    assert entries[0]["review_ids"] == [str(review_id)]
    assert entries[0]["canonical_xml"] == "<definitions>exact DI</definitions>"
    assert entries[0]["definition_revision_pins"] == [{
        "source_system": "costruct",
        "definition_kind": "bpmn-process",
        "stable_id": str(definition_id),
        "revision_id": str(version_id),
        "version": "7",
        "semantic_digest": entries[0]["bpmn_digest"],
        "digest_contract_version": 1,
        "lifecycle": "active",
        "compatibility_decision": None,
    }]
    assert entries[0]["content_sha256"].startswith("sha256:")


@pytest.mark.asyncio
async def test_release_feed_route_requires_capabilities_and_advances_cursor(monkeypatch) -> None:
    project_id = uuid4()
    version = SimpleNamespace(
        id=uuid4(),
        project_id=project_id,
        sequence=9,
        release_notes="Released",
        released_at=datetime(2026, 9, 4, tzinfo=timezone.utc),
    )
    definition_id = uuid4()
    object_id = uuid4()
    state = {
        "sections": {
            "model_objects": {
                str(object_id): {
                    "name": "Accounting successor",
                    "metadata_values": {
                        "_costruct_mcp_bpmn": {
                            "externalKey": "FIN-017",
                            "processXmlId": "Process_FIN_017",
                        }
                    },
                }
            },
            "bpmn_definitions": {
                str(definition_id): {
                    "process_model_object_id": str(object_id),
                    "revision": 4,
                    "canonical_xml": "<definitions>exact released DI</definitions>",
                    "semantic_document": {"nodes": []},
                    "validation_report": {
                        "valid": True,
                        "validator_version": "costruct2-bpmn/1.0.0",
                        "findings": [],
                    },
                }
            },
        }
    }
    review_id = uuid4()

    async def valid_token(_raw_token: str):
        return SimpleNamespace(
            project_id=project_id,
            capabilities=frozenset({"bpmn.read", "versions.read"}),
        )

    async def released_state(_session, supplied_version):
        assert supplied_version is version
        return state

    class FeedSession:
        calls = 0

        async def scalars(self, _statement):
            self.calls += 1
            if self.calls == 1:
                return []
            return [version] if self.calls == 2 else [review_id]

    monkeypatch.setattr(process_release_feeds, "validate_bearer_token", valid_token)
    monkeypatch.setattr(process_release_feeds, "reconstruct_version_state", released_state)

    response = await process_release_feeds.read_process_release_feed(
        project_id=project_id,
        after=0,
        limit=50,
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="token"),
        session=FeedSession(),  # type: ignore[arg-type]
    )

    assert response["next_cursor"] == 9_000_001
    assert response["has_more"] is False
    assert response["items"][0]["source_cursor"] == 9_000_001
    assert response["items"][0]["review_ids"] == [str(review_id)]


@pytest.mark.asyncio
async def test_withdrawal_is_a_later_append_only_feed_event(monkeypatch) -> None:
    project_id = uuid4()
    version_id = uuid4()
    released = SimpleNamespace(
        version_id=version_id,
        project_sequence=12,
        ordinal=1,
        payload={"event_type": "released", "release_status": "released"},
    )
    withdrawn = SimpleNamespace(
        version_id=version_id,
        project_sequence=28,
        ordinal=1,
        payload={"event_type": "withdrawn", "release_status": "withdrawn"},
    )

    async def valid_token(_raw_token: str):
        return SimpleNamespace(
            project_id=project_id,
            capabilities=frozenset({"bpmn.read", "versions.read"}),
        )

    class FeedSession:
        calls = 0

        async def scalars(self, _statement):
            self.calls += 1
            return [released, withdrawn] if self.calls == 1 else []

    monkeypatch.setattr(process_release_feeds, "validate_bearer_token", valid_token)
    response = await process_release_feeds.read_process_release_feed(
        project_id=project_id,
        after=12_000_001,
        limit=50,
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="token"),
        session=FeedSession(),  # type: ignore[arg-type]
    )

    assert response["next_cursor"] == 28_000_001
    assert response["items"] == [{
        "event_type": "withdrawn",
        "release_status": "withdrawn",
        "source_cursor": 28_000_001,
    }]


def test_release_feed_is_registered_in_the_public_api() -> None:
    assert "/api/v1/process-release-feeds/{project_id}" in app.openapi()["paths"]
