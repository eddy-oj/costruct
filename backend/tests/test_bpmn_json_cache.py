from copy import deepcopy
import json

import orjson
import pytest
from pydantic import BaseModel
from sqlalchemy.dialects import sqlite

from app.bpmn_json import BpmnSemanticJSON
from app.immutable_json import (
    JsonSnapshotCache, canonical_json_bytes, document_json_sha256,
    json_fragment, owned_json_snapshot,
)


def payload(name="Review"):
    return {"name": name, "records": [{"items": [1, {"label": "日本語"}]}], "large": "x" * 70_000}


def test_snapshot_serialization_is_exact_and_editable_copies_are_independent():
    original = payload()
    before = orjson.dumps(original, option=orjson.OPT_SORT_KEYS)
    snapshot = owned_json_snapshot(original)
    assert canonical_json_bytes(snapshot) == before
    assert json.loads(json.dumps(snapshot, ensure_ascii=False)) == original
    assert orjson.loads(orjson.dumps({"document": json_fragment(snapshot)}))["document"] == original
    class View(BaseModel):
        document: dict
    assert View(document=snapshot).model_dump(mode="json")["document"] == original
    with pytest.raises(TypeError): snapshot["name"] = "Changed"
    with pytest.raises(TypeError): snapshot["records"][0]["items"].append("Changed")
    with pytest.raises(TypeError): snapshot["records"].reverse()
    copy = deepcopy(snapshot)
    copy["records"][0]["items"][1]["label"] = "Changed"
    assert snapshot["records"][0]["items"][1]["label"] == "日本語"
    assert canonical_json_bytes(snapshot) == before
    assert document_json_sha256(snapshot) == document_json_sha256(original)


def test_database_cache_checks_exact_stored_content_and_never_reuses_a_tampered_value():
    column = BpmnSemanticJSON()
    dialect = sqlite.dialect()
    first = column.process_bind_param(owned_json_snapshot(payload()), dialect)
    loaded = column.process_result_value(first, dialect)
    assert loaded["name"] == "Review"
    assert column.process_result_value(first, dialect) is loaded
    changed = column.process_bind_param(payload("Changed"), dialect)
    next_loaded = column.process_result_value(changed, dialect)
    assert next_loaded["name"] == "Changed"
    assert next_loaded is not loaded
    assert column.process_result_value(first, dialect)["name"] == "Review"
    assert column.process_result_value(None, dialect) is None


def test_cache_is_bounded_and_releases_old_revisions():
    cache = JsonSnapshotCache(max_bytes=160_000, max_entries=2)
    first = owned_json_snapshot(payload("First"))
    second = owned_json_snapshot(payload("Second"))
    third = owned_json_snapshot(payload("Third"))
    for key, value in [(b"first", first), (b"second", second), (b"third", third)]:
        cache.put(key, value)
    assert cache.get(b"first") is None
    assert cache.get(b"second") is second
    assert cache.get(b"third") is third
    assert cache.byte_count <= cache.max_bytes
    assert cache.get(b"third-tampered") is None


def test_version_evidence_cache_is_checked_and_cannot_be_modified_by_a_caller():
    from types import SimpleNamespace
    from app.project_versions import artifact_integrity_evidence, encode_payload
    encoded = encode_payload({"integrity_evidence": {"kind": "bpmn_normative_binding.v2", "definition_sha256": "a" * 64}, "document": "x" * 70_000})
    artifact = SimpleNamespace(**encoded)
    evidence = artifact_integrity_evidence(artifact)
    evidence["definition_sha256"] = "forged"
    assert artifact_integrity_evidence(artifact)["definition_sha256"] == "a" * 64
    # A changed declared checksum must miss the memoized checked decode.
    artifact.checksum = "0" * 64
    with pytest.raises(ValueError, match="checksum"):
        artifact_integrity_evidence(artifact)


def test_sqlite_document_checksum_is_not_hidden_by_the_read_cache():
    column = BpmnSemanticJSON()
    dialect = sqlite.dialect()
    stored = column.process_bind_param(owned_json_snapshot(payload()), dialect)
    assert stored.startswith(b"CSTZ1")
    damaged = stored[:5] + bytes([stored[5] ^ 1]) + stored[6:]
    with pytest.raises(ValueError, match="checksum"):
        column.process_result_value(damaged, dialect)
    assert column.process_result_value(stored, dialect)["name"] == "Review"


def test_standard_shallow_copies_cannot_expose_mutable_cached_children():
    from copy import copy
    snapshot = owned_json_snapshot(payload())
    encoded = canonical_json_bytes(snapshot)
    for shallow in (dict(snapshot), {**snapshot}):
        with pytest.raises(TypeError): shallow["records"][0]["items"].append("Changed")
    editable = copy(snapshot)
    editable["records"][0]["items"].append("Independent")
    assert canonical_json_bytes(snapshot) == encoded


def test_parent_embeds_existing_child_canonical_bytes_without_changing_json():
    import hashlib
    import orjson
    from app.immutable_json import owned_json_snapshot, canonical_json_bytes, document_json_sha256
    raw = {"z": [3, {"title": "日本語 & <quoted>"}], "authority": {"z": 1, "a": [False, None, "Révision\n"]}}
    expected = orjson.dumps(raw, option=orjson.OPT_SORT_KEYS)
    snapshot = owned_json_snapshot(raw)
    child = snapshot["authority"]
    canonical_json_bytes(child)
    assert canonical_json_bytes(snapshot) == expected
    assert document_json_sha256(snapshot) == hashlib.sha256(expected).hexdigest()


def test_editable_copies_expand_internal_sharing_into_independent_fields():
    shared = owned_json_snapshot({"items": []})
    snapshot = owned_json_snapshot({"first": shared, "second": shared, "a": [], "b": [], "nested": [[], []]})
    assert snapshot["first"] is snapshot["second"]
    assert snapshot["a"] is snapshot["b"]
    copied = deepcopy(snapshot)
    copied["first"]["items"].append("first only")
    copied["a"].append("a only")
    copied["nested"][0].append("nested first only")
    assert copied["second"]["items"] == []
    assert copied["b"] == []
    assert copied["nested"][1] == []
    assert snapshot["first"]["items"] == []
    assert snapshot["a"] == []
