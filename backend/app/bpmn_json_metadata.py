"""Share equal, read-only schema JSON without changing saved document bytes."""
from collections import OrderedDict

from .immutable_json import _JsonObject, _EMPTY_JSON_ARRAY, owned_json_snapshot


class SchemaJsonPool:
    def __init__(self, *, max_bytes=2_000_000, max_entries=2_048, max_value_bytes=32_000):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.max_value_bytes = max_value_bytes
        self.byte_count = 0
        self.entries = OrderedDict()

    def intern(self, value):
        if not isinstance(value, _JsonObject):
            return value
        snapshot = value
        key = snapshot.canonical_bytes
        if len(key) > min(self.max_bytes, self.max_value_bytes):
            return snapshot
        existing = self.entries.get(key)
        if existing is not None:
            self.entries.move_to_end(key)
            return existing
        self.entries[key] = snapshot
        self.byte_count += len(key)
        while self.byte_count > self.max_bytes or len(self.entries) > self.max_entries:
            encoded, _ = self.entries.popitem(last=False)
            self.byte_count -= len(encoded)
        return snapshot


_SCHEMA_JSON = SchemaJsonPool()


def compact_snapshot_metadata(snapshot, *, pool=None):
    """Intern only schema metadata in an owned immutable BPMN snapshot.

    Canonical bytes are the cache key, including every authority field. Equal
    metadata is replaced only by an equal read-only value. Empty arrays also
    share immutable storage; nonempty values, references, geometry and IDs
    remain separate and their JSON values are unchanged.
    """
    if not isinstance(snapshot, _JsonObject):
        return
    # This internal walk owns the snapshot. Read its raw children so looking
    # for shareable metadata does not eagerly wrap every occurrence, attribute
    # and lexical value. Normal snapshot access still protects children lazily.
    normative = dict.get(snapshot, "normative_document")
    if not isinstance(normative, dict) or getattr(normative, "_schema_json_shared", False):
        return
    normative = owned_json_snapshot(normative)
    dict.__setitem__(snapshot, "normative_document", normative)
    occurrences = dict.get(normative, "occurrences")
    if not isinstance(occurrences, list):
        return
    pool = _SCHEMA_JSON if pool is None else pool

    def fields(row, keys):
        for key in keys:
            value = dict.get(row, key)
            if isinstance(value, dict):
                # The surrounding snapshot is already owned/read-only. This
                # internal replacement preserves exactly the same JSON value,
                # including any cached bytes, digests and previous revisions.
                dict.__setitem__(row, key, pool.intern(owned_json_snapshot(value)))

    def empty_arrays(row, keys):
        if not isinstance(row, dict):
            return
        for key in keys:
            value = dict.get(row, key)
            if isinstance(value, list) and not value:
                dict.__setitem__(row, key, _EMPTY_JSON_ARRAY)

    def value_arrays(value):
        empty_arrays(value, ("resolved_qnames", "resolved_idrefs", "resolved_occurrence_keys", "external_targets"))

    for occurrence in list.__iter__(occurrences):
        if not isinstance(occurrence, dict) or getattr(occurrence, "_schema_json_shared", False):
            continue
        fields(occurrence, ("name", "declared_type", "effective_type", "compositor"))
        empty_arrays(occurrence, ("child_keys", "namespace_declarations"))
        value_arrays(dict.get(occurrence, "text"))
        attributes = dict.get(occurrence, "attributes")
        if isinstance(attributes, list):
            for attribute in list.__iter__(attributes):
                if isinstance(attribute, dict):
                    fields(attribute, ("name", "declared_type", "binding"))
                    value_arrays(dict.get(attribute, "value"))
        if isinstance(occurrence, _JsonObject):
            occurrence._schema_json_shared = True
    normative._schema_json_shared = True
