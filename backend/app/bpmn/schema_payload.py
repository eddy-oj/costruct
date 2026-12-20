"""Request-owned, read-only schema JSON for a fully validated graph copy."""
import json

from ..immutable_json import _JsonObject, _immutable


class _SchemaPayload(_JsonObject):
    """Keep the exact strict encoding beside an independent immutable copy."""
    __slots__ = ("_strict_schema_key",)

    def __init__(self, value):
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > 32_000:
            raise ValueError("Schema payload is too large to share")
        super().__init__(json.loads(encoded))
        object.__setattr__(self, "_strict_schema_key", encoded)

    @property
    def canonical_bytes(self):
        return self._strict_schema_key

    __setattr__ = __delattr__ = _immutable


def share_graph_schema_payload(document, payload):
    """Share only equal snapshots of frozen fields in this private payload.

    This never trusts a model instance instead of its serialized values.
    Matching identity only locates a candidate: exact value equality must
    still hold, so damaged/copied metadata follows normal validation.
    """
    seen = {}

    def field(model, row, name):
        if not isinstance(row, dict):
            return
        original = getattr(model, name, None)
        value = row.get(name)
        if not isinstance(value, dict) or not getattr(type(original), "model_config", {}).get("frozen"):
            return
        previous = seen.get(id(original))
        if previous is not None and previous[0] is original and value == previous[1]:
            row[name] = previous[1]
            return
        try:
            owned = _SchemaPayload(value)
        except (TypeError, ValueError, RecursionError, OverflowError):
            # Invalid/nonfinite/oversized metadata remains untouched for the
            # normal validators; it must never hit a coerced null cache key.
            return
        seen[id(original)] = (original, owned)
        row[name] = owned

    occurrences = payload.get("occurrences")
    if not isinstance(document.occurrences, list) or not isinstance(occurrences, list) or len(document.occurrences) != len(occurrences):
        return
    for occurrence, row in zip(document.occurrences, occurrences, strict=True):
        if not isinstance(row, dict):
            continue
        for name in ("name", "declared_type", "effective_type", "compositor"):
            field(occurrence, row, name)
        attributes, raw_attributes = getattr(occurrence, "attributes", None), row.get("attributes")
        if not isinstance(attributes, list) or not isinstance(raw_attributes, list) or len(attributes) != len(raw_attributes):
            continue
        for attribute, raw in zip(attributes, raw_attributes, strict=True):
            for name in ("name", "declared_type", "binding"):
                field(attribute, raw, name)
