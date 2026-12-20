"""History reads must retain JSON values without preparing editable graphs."""
import zlib

import orjson
import pytest
from sqlalchemy.dialects import sqlite

from app import bpmn_json
from app.immutable_json import owned_json_snapshot


@pytest.mark.parametrize("warm", [False, True])
def test_history_fragment_matches_normal_codec_without_metadata_work(monkeypatch, warm):
    value = {"process": {"name": "Révision 日本語 👩‍💻"}, "normative_document": {
        "occurrences": [], "large": ["same schema" * 100] * 150,
    }, "numbers": [-0.0, 1e-20, 1e20], "missing": None}
    codec = bpmn_json.BpmnSemanticJSON()
    stored = codec.process_bind_param(owned_json_snapshot(value) if warm else value, sqlite.dialect())
    def preparation_forbidden(*args, **kwargs):
        raise AssertionError("History must not prepare an editable metadata graph")
    monkeypatch.setattr(bpmn_json, "compact_snapshot_metadata", preparation_forbidden)
    fragment = bpmn_json.history_json_fragment(stored)
    assert orjson.dumps(fragment) == orjson.dumps(value, option=orjson.OPT_SORT_KEYS)
    assert orjson.loads(orjson.dumps({"semantic_document": fragment})) == {"semantic_document": value}


@pytest.mark.parametrize("stored", [None, '{"z":2,"a":{"b":1}}', b'{"z":2,"a":{"b":1}}'])
def test_history_fragment_handles_legacy_text_and_null(stored):
    fragment = bpmn_json.history_json_fragment(stored)
    assert orjson.dumps(fragment) == (b'null' if stored is None else b'{"a":{"b":1},"z":2}')


def test_history_fragment_rejects_invalid_json_and_damaged_storage():
    with pytest.raises(ValueError):
        bpmn_json.history_json_fragment(b'{"incomplete":')
    codec = bpmn_json.BpmnSemanticJSON()
    stored = codec.process_bind_param({"large": "uncompressible?" * 10000}, sqlite.dialect())
    if isinstance(stored, str):
        stored = stored.encode()
    assert isinstance(stored, bytes)
    damaged = stored[:-8] + bytes([stored[-8] ^ 1]) + stored[-7:]
    with pytest.raises((ValueError, zlib.error)):
        bpmn_json.history_json_fragment(damaged)


async def test_history_snapshot_uses_checked_json_and_restores_exact_project_scope(client, auth, monkeypatch):
    from uuid import UUID
    from app.database import SessionLocal
    from app.models import BpmnDefinition, ModelObject, Project, User
    from app.project_versions import create_project_version, reconstruct_version_state

    response = await client.post("/api/v1/projects", headers=auth, json={"name": "Snapshot JSON project"})
    assert response.status_code == 201, response.text
    project_ids = [UUID(response.json()["id"])]
    value = {"process": {"name": "Order 日本語"}, "normative_document": {
        "occurrences": [], "authority": "same schema metadata" * 10000,
    }, "custom": {"z": [-0.0, None], "a": "Keep me"}}
    async with SessionLocal() as session:
        project = await session.get(Project, project_ids[0])
        other_values = {"organization_id": project.organization_id} if hasattr(project, "organization_id") else {}
        unrelated = Project(name="Unrelated fixture", owner_id=project.owner_id, **other_values)
        session.add(unrelated)
        await session.flush()
        project_ids.append(unrelated.id)
        definitions = []
        for project_id in project_ids:
            process = ModelObject(project_id=project_id, object_type="bpmnContainer", name="Process", metadata_values={})
            session.add(process)
            await session.flush()
            definition = BpmnDefinition(project_id=project_id, process_model_object_id=process.id,
                semantic_document=value, canonical_xml="<definitions />", validation_report={"valid": True})
            session.add(definition)
            definitions.append(definition)
        await session.flush()
        project = await session.get(Project, project_ids[0])
        actor = await session.get(User, project.owner_id)
        # Force a cold read: a snapshot must not need the editing JSON cache.
        bpmn_json._cache.entries.clear()
        bpmn_json._cache.byte_count = 0
        def preparation_forbidden(*args, **kwargs):
            raise AssertionError("Snapshot must not prepare editable BPMN metadata")
        with monkeypatch.context() as patch:
            patch.setattr(bpmn_json, "compact_snapshot_metadata", preparation_forbidden)
            version = await create_project_version(session, project.id, actor, "Checked JSON snapshot")
        await session.commit()
        state = await reconstruct_version_state(session, version)
        rows = state["sections"]["bpmn_definitions"]
        assert set(rows) == {str(definitions[0].id)}
        assert rows[str(definitions[0].id)]["semantic_document"] == value
        assert rows[str(definitions[0].id)]["canonical_xml"] == "<definitions />"
        assert rows[str(definitions[0].id)]["validation_report"] == {"valid": True}
