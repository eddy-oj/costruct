"""BPMN-only read cache; existing checksummed storage remains unchanged."""
from __future__ import annotations
import orjson
from .compressed_types import CompressedJSON, compress_bytes, decompress_bytes
from .immutable_json import JsonSnapshotCache, canonical_json_bytes, owned_json_snapshot, _JsonObject
from .bpmn_json_metadata import compact_snapshot_metadata

_cache = JsonSnapshotCache()


def history_json_fragment(value):
    """Read checked JSON for history without constructing an editable graph.

    Version encoding embeds this fragment in its existing canonical JSON
    artifact. Cold and legacy values still undergo strict JSON decoding
    and canonical encoding; cached immutable values already have those bytes.
    No edit cache is populated and no schema metadata graph is prepared here.
    """
    if value is None:
        return None
    stored = value.encode("utf-8") if isinstance(value, str) else bytes(value)
    cached = _cache.get(stored)
    if cached is not None:
        return orjson.Fragment(canonical_json_bytes(cached))
    raw = decompress_bytes(stored)
    return orjson.Fragment(orjson.dumps(orjson.loads(raw), option=orjson.OPT_SORT_KEYS))


def retire_semantic_snapshot(value):
    """Drop a replaced revision's cache reference, without changing its data.

    Existing readers retain their immutable object. History and a rolled-back
    definition still decode and checksum the original stored bytes normally.
    """
    return _cache.discard(value) if isinstance(value,_JsonObject) else 0


class BpmnSemanticJSON(CompressedJSON):
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, _JsonObject):
            compact_snapshot_metadata(value)
            stored = compress_bytes(canonical_json_bytes(value), level=3)
            _cache.put(stored, value)
            return stored
        return super().process_bind_param(value, dialect)

    def process_result_value(self, value, dialect):
        if value is None or isinstance(value, (dict, list, int, float, bool)):
            return value
        stored = value.encode("utf-8") if isinstance(value, str) else bytes(value)
        cached = _cache.get(stored)
        if cached is not None:
            return cached
        raw = decompress_bytes(stored)
        decoded = orjson.loads(raw)
        if isinstance(decoded, dict) and len(raw) >= 64_000:
            decoded = owned_json_snapshot(decoded)
            compact_snapshot_metadata(decoded)
            _cache.put(stored, decoded)
        return decoded
