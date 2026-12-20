from copy import deepcopy
import hashlib

import orjson
import pytest
from sqlalchemy.dialects import sqlite

from app.bpmn.normative_codec import parse_bpmn_normative_document, serialize_bpmn_normative_document
from app.bpmn.normative_document import BpmnNormativeDocumentV1
from app.bpmn_json import BpmnSemanticJSON
from app.bpmn_json_metadata import SchemaJsonPool, compact_snapshot_metadata
from app.immutable_json import JsonSnapshotCache, canonical_json_bytes, document_json_sha256, owned_json_snapshot


def document(count=30):
    tasks = ''.join(f'<task id="T_{i}" name="Review {i}"/>' for i in range(count))
    xml = f'<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="D" targetNamespace="urn:pool"><process id="P">{tasks}</process></definitions>'
    return {"normative_document": parse_bpmn_normative_document(xml).model_dump(mode="json")}


def containers(value):
    seen = set()
    pending = [value]
    while pending:
        item = pending.pop()
        if not isinstance(item, (dict, list)) or id(item) in seen:
            continue
        seen.add(id(item))
        pending.extend(dict.values(item) if isinstance(item, dict) else list.__iter__(item))
    return len(seen)


def task_rows(snapshot):
    return [row for row in snapshot["normative_document"]["occurrences"] if row.get("xml_id", "").startswith("T_")]


def binding(row):
    return next(attribute["binding"] for attribute in row["attributes"] if attribute["name"]["local_name"] == "name")


def test_compaction_reduces_metadata_objects_without_changing_any_json_bytes():
    raw = document()
    expected = orjson.dumps(raw, option=orjson.OPT_SORT_KEYS)
    snapshot = owned_json_snapshot(raw)
    before = containers(snapshot)
    # Cache bytes and the digest before sharing. Check the actual data too, so
    # stale cached bytes could never conceal an accidental metadata rewrite.
    assert canonical_json_bytes(snapshot) == expected
    original_digest = document_json_sha256(snapshot)
    compact_snapshot_metadata(snapshot, pool=SchemaJsonPool())
    assert orjson.dumps(snapshot, option=orjson.OPT_SORT_KEYS) == expected
    assert canonical_json_bytes(snapshot) == expected
    assert document_json_sha256(snapshot) == original_digest == hashlib.sha256(expected).hexdigest()
    assert containers(snapshot) < before * .6
    rows = task_rows(snapshot)
    assert binding(rows[0]) is binding(rows[1])
    assert rows[0]["name"] is rows[1]["name"]
    assert rows[0]["attributes"] is not rows[1]["attributes"]
    assert rows[0]["xml_id"] != rows[1]["xml_id"]


def test_cross_document_shared_metadata_and_normal_copies_cannot_poison_other_revisions():
    raw = document(3)
    pool = SchemaJsonPool()
    first, second = [owned_json_snapshot(deepcopy(raw)) for _ in range(2)]
    for snapshot in (first, second):
        compact_snapshot_metadata(snapshot, pool=pool)
    left, right = binding(task_rows(first)[0]), binding(task_rows(second)[0])
    assert left is right
    with pytest.raises(TypeError): left["schema_fixed"] = "forged"
    with pytest.raises(TypeError): dict(right)["enum_values"].append("forged")
    copy = deepcopy(second)
    copy_binding = binding(task_rows(copy)[0])
    copy_binding["schema_fixed"] = "forged"
    assert binding(task_rows(copy)[1])["schema_fixed"] is None
    assert binding(task_rows(first)[0])["schema_fixed"] is None
    assert binding(task_rows(second)[0])["schema_fixed"] is None
    assert orjson.dumps(first, option=orjson.OPT_SORT_KEYS) == orjson.dumps(raw, option=orjson.OPT_SORT_KEYS)


def test_changed_authority_metadata_is_never_hidden_by_the_pool():
    pool = SchemaJsonPool()
    original = owned_json_snapshot(document(2))
    compact_snapshot_metadata(original, pool=pool)
    raw = deepcopy(original)
    binding(task_rows(raw)[0])["schema_fixed"] = "forged"
    changed = owned_json_snapshot(raw)
    compact_snapshot_metadata(changed, pool=pool)
    assert binding(task_rows(changed)[0]) is not binding(task_rows(original)[0])
    assert binding(task_rows(changed)[0])["schema_fixed"] == "forged"
    with pytest.raises(ValueError):
        serialize_bpmn_normative_document(BpmnNormativeDocumentV1.model_validate(changed["normative_document"]))


def test_pool_bounds_count_bytes_and_refuses_mutable_input():
    pool = SchemaJsonPool(max_bytes=150, max_entries=3, max_value_bytes=100)
    mutable = {"value": ["mutable"]}
    assert pool.intern(mutable) is mutable
    assert not pool.entries
    for index in range(20):
        pool.intern(owned_json_snapshot({"schema": str(index), "items": ["fixed"]}))
    assert len(pool.entries) <= 3
    assert pool.byte_count <= 150
    before = len(pool.entries)
    large = owned_json_snapshot({"schema": "x" * 1000})
    assert pool.intern(large) is large
    assert len(pool.entries) == before


def test_database_read_and_write_preserve_the_exact_document_contract(monkeypatch):
    import app.bpmn_json as storage
    raw = document()
    expected = orjson.dumps(raw, option=orjson.OPT_SORT_KEYS)
    snapshot = owned_json_snapshot(raw)
    column, dialect = BpmnSemanticJSON(), sqlite.dialect()
    encoded = column.process_bind_param(snapshot, dialect)
    # Exercise decoding rather than the writer-seeded cache hit.
    monkeypatch.setattr(storage, "_cache", JsonSnapshotCache())
    decoded = column.process_result_value(encoded, dialect)
    assert orjson.dumps(decoded, option=orjson.OPT_SORT_KEYS) == expected
    assert binding(task_rows(decoded)[0]) is binding(task_rows(decoded)[1])
    assert column.process_result_value(encoded, dialect) is decoded


@pytest.mark.parametrize("access_before_compaction", [False, True])
def test_late_access_and_editable_copies_keep_lexical_values_independent(access_before_compaction):
    raw = document(3)
    snapshot = owned_json_snapshot(raw)
    if access_before_compaction:
        task_rows(snapshot)[0]["attributes"][0]["value"]
    expected = orjson.dumps(snapshot, option=orjson.OPT_SORT_KEYS)
    compact_snapshot_metadata(snapshot, pool=SchemaJsonPool())

    rows = task_rows(snapshot)
    values = [row["attributes"][0]["value"] for row in rows]
    with pytest.raises(TypeError):
        values[0]["lexical"] = "forged"
    with pytest.raises(TypeError):
        dict(values[0])["resolved_idrefs"].append("forged")

    editable = deepcopy(snapshot)
    copied_values = [row["attributes"][0]["value"] for row in task_rows(editable)]
    copied_values[0]["lexical"] = "changed"
    copied_values[0]["resolved_idrefs"].append("changed")
    assert copied_values[1]["resolved_idrefs"] == []
    assert copied_values[1]["lexical"] == values[1]["lexical"]
    assert orjson.dumps(snapshot, option=orjson.OPT_SORT_KEYS) == expected
