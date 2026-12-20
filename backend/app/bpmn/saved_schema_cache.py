"""Bounded validation reuse for immutable metadata in saved BPMN JSON."""
from collections import OrderedDict
import json
import threading

import orjson

from .schema_payload import _SchemaPayload

_CONTEXT_KEY = "_bpmn_saved_schema_cache"


def _metadata_key(value, *, expanded_name=False):
    if type(value) is _SchemaPayload:
        return value._strict_schema_key
    if type(value) is not dict:
        return None
    if expanded_name:
        # This closed two-string shape cannot contain a nonfinite number or
        # any other JSON coercion. Other inputs still run normal validation.
        if (value.keys() - {"namespace", "local_name"}
                or type(value.get("local_name")) is not str
                or ("namespace" in value and type(value["namespace"]) is not str)):
            return None
        try:
            return orjson.dumps(value, option=orjson.OPT_SORT_KEYS)
        except (TypeError, ValueError):
            return None
    try:
        # The strict C encoder rejects nonfinite values instead of collapsing
        # NaN/Infinity into a valid null entry. Avoid another Python tree walk.
        return json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return None


class SavedSchemaCache:
    def __init__(self, *, max_bytes=2_000_000, max_entries=2_048, max_value_bytes=32_000):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.max_value_bytes = max_value_bytes
        self.byte_count = 0
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def validate(self, model, value, handler, *, expanded_name=False):
        if not model.model_config.get("frozen"):
            return handler(value)
        encoded = _metadata_key(value, expanded_name=expanded_name)
        if encoded is None or len(encoded) > min(self.max_bytes, self.max_value_bytes):
            return handler(value)
        key = (model, encoded)
        with self.lock:
            cached = self.entries.get(key)
            if cached is not None:
                self.entries.move_to_end(key)
                return cached
        # Store the outer wrap validator's result only after every field and
        # model validator succeeds. Failures never seed a cache entry.
        validated = handler(value)
        with self.lock:
            if key not in self.entries:
                self.entries[key] = validated
                self.byte_count += len(encoded)
            self.entries.move_to_end(key)
            while self.byte_count > self.max_bytes or len(self.entries) > self.max_entries:
                (_, removed), _ = self.entries.popitem(last=False)
                self.byte_count -= len(removed)
        return validated


_SAVED_SCHEMA_CACHE = SavedSchemaCache()


def saved_schema_validation_context(cache=None):
    return {_CONTEXT_KEY: _SAVED_SCHEMA_CACHE if cache is None else cache}


def validate_saved_schema(model, value, handler, info, *, expanded_name=False):
    context = info.context
    cache = context.get(_CONTEXT_KEY) if isinstance(context, dict) else None
    if not isinstance(cache, SavedSchemaCache):
        return handler(value)
    return cache.validate(model, value, handler, expanded_name=expanded_name)

