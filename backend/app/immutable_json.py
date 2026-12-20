"""Read-only JSON snapshots with reusable, canonical bytes.

Large BPMN revisions are shared only after decoding or after ownership has
passed to persistence. A normal deep copy remains available to callers that
need an editable document. No value is cached by a mutable object's identity.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import hashlib
from typing import Any

import orjson


def _immutable(*args, **kwargs):
    raise TypeError("Persisted JSON snapshots are read-only; copy before editing")


def _readonly(value):
    if isinstance(value, (_JsonObject, _JsonArray)):
        return value
    if isinstance(value, dict):
        return _JsonObject(value)
    if isinstance(value, list):
        return _EMPTY_JSON_ARRAY if not value else _JsonArray(value)
    return value


class _JsonObject(dict):
    _encoded: bytes | None = None
    _digest: str | None = None

    def __getitem__(self, key):
        original = dict.__getitem__(self, key)
        value = _readonly(original)
        if value is not original:
            dict.__setitem__(self, key, value)
        return value

    def __iter__(self):
        # Opt out of dict's raw subclass-copy shortcut. Normal dict copies and
        # unpacking must obtain protected children through __getitem__ too.
        return (key for key in dict.__iter__(self))

    def get(self, key, default=None):
        return self[key] if key in self else default

    def items(self):
        return ((key, self[key]) for key in dict.__iter__(self))

    def values(self):
        return (self[key] for key in dict.__iter__(self))

    def __deepcopy__(self, memo):
        return _mutable_json_copy(self, memo, {})

    def __copy__(self):
        return deepcopy(self)

    def copy(self):
        return deepcopy(self)

    @property
    def canonical_bytes(self):
        if self._encoded is None:
            # A large authority child has already been encoded for its exact
            # size and digest. Embed those same canonical bytes in its parent
            # instead of serializing the full graph again for SQL/history.
            values = {
                key: orjson.Fragment(value._encoded)
                if isinstance(value, _JsonObject) and value._encoded is not None
                else value
                for key, value in dict.items(self)
            }
            self._encoded = orjson.dumps(values, option=orjson.OPT_SORT_KEYS)
        return self._encoded

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _immutable


class _JsonArray(list):
    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        original = list.__getitem__(self, index)
        value = _readonly(original)
        if value is not original:
            list.__setitem__(self, index, value)
        return value

    def __iter__(self):
        return (self[i] for i in range(len(self)))

    def __deepcopy__(self, memo):
        return _mutable_json_copy(self, memo, {})

    def __copy__(self):
        return deepcopy(self)

    def copy(self):
        return deepcopy(self)

    __setitem__ = __delitem__ = append = clear = extend = insert = pop = remove = reverse = sort = __iadd__ = __imul__ = _immutable



_EMPTY_JSON_ARRAY = _JsonArray()


def _mutable_json_copy(value, memo, active):
    # Sharing is an internal memory optimization, absent from the JSON wire
    # contract. Expand it in editable copies so changing one field cannot also
    # change an unrelated field that shared the same immutable empty array or
    # schema object. Keep only active-path references for cycle protection.
    if not isinstance(value, (_JsonObject, _JsonArray)):
        return deepcopy(value, memo)
    if id(value) in active:
        return active[id(value)]
    result = {} if isinstance(value, _JsonObject) else []
    active[id(value)] = result
    try:
        if isinstance(value, _JsonObject):
            result.update((key, _mutable_json_copy(item, memo, active)) for key, item in value.items())
        else:
            result.extend(_mutable_json_copy(item, memo, active) for item in value)
    finally:
        active.pop(id(value))
    return result


def owned_json_snapshot(value: dict[str, Any]) -> dict[str, Any]:
    """Take ownership of a freshly decoded/built document, without copying it."""
    return value if isinstance(value, _JsonObject) else _JsonObject(value)


def canonical_json_bytes(value: Any) -> bytes:
    if isinstance(value, _JsonObject):
        return value.canonical_bytes
    return orjson.dumps(value, option=orjson.OPT_SORT_KEYS)


def json_fragment(value: Any) -> Any:
    return orjson.Fragment(value.canonical_bytes) if isinstance(value, _JsonObject) else value


def document_json_sha256(value: Any) -> str:
    if isinstance(value, _JsonObject):
        if value._digest is None:
            value._digest = hashlib.sha256(value.canonical_bytes).hexdigest()
        return value._digest
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


class JsonSnapshotCache:
    """Bounded by expanded byte size and keyed by the exact stored content."""
    def __init__(self, max_bytes=40_000_000, max_entries=4):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.entries = OrderedDict()
        self.byte_count = 0

    def get(self, stored: bytes):
        key = hashlib.sha256(stored).digest()
        found = self.entries.get(key)
        if found is not None:
            self.entries.move_to_end(key)
            return found[0]
        return None

    def discard(self, value: Any):
        """Release only this exact cached immutable value; readers keep theirs."""
        removed=0
        for key,(cached,size) in tuple(self.entries.items()):
            if cached is value:
                self.entries.pop(key);self.byte_count-=size;removed+=1
        return removed

    def put(self, stored: bytes, value: Any):
        if not isinstance(value, _JsonObject):
            return
        size = len(value.canonical_bytes)
        if size < 64_000 or size > self.max_bytes:
            return
        key = hashlib.sha256(stored).digest()
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.byte_count -= previous[1]
        self.entries[key] = (value, size)
        self.byte_count += size
        while self.byte_count > self.max_bytes or len(self.entries) > self.max_entries:
            _, (_, removed) = self.entries.popitem(last=False)
            self.byte_count -= removed
