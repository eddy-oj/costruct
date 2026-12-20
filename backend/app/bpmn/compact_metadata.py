"""Share identical, immutable schema metadata in a private saved-document cache."""
from __future__ import annotations
from collections import OrderedDict
import weakref
from threading import RLock
from ..immutable_json import owned_json_snapshot
from .normative_document import BpmnNormativeDocumentV1


_SCHEMA_PROJECTIONS = OrderedDict()
_SCHEMA_PROJECTION_LOCK = RLock()


def _expire_schema_projection(key, reference):
    with _SCHEMA_PROJECTION_LOCK:
        cached = _SCHEMA_PROJECTIONS.get(key)
        if cached is not None and cached[0] is reference:
            _SCHEMA_PROJECTIONS.pop(key, None)


def _register_shared_schema(binding):
    with _SCHEMA_PROJECTION_LOCK:
        key = id(binding)
        entry = _SCHEMA_PROJECTIONS.get(key)
        if entry is not None and entry[0]() is binding:
            return
        reference = weakref.ref(binding, lambda ref: _expire_schema_projection(key, ref))
        _SCHEMA_PROJECTIONS[key] = (reference, {})
        while len(_SCHEMA_PROJECTIONS) > 2_048:
            _SCHEMA_PROJECTIONS.popitem(last=False)


def shared_schema_projection(binding, kind, build):
    """Memoize only immutable metadata registered by private cache compaction."""
    with _SCHEMA_PROJECTION_LOCK:
        entry = _SCHEMA_PROJECTIONS.get(id(binding))
        if entry is None or entry[0]() is not binding:
            return build(binding)
        _SCHEMA_PROJECTIONS.move_to_end(id(binding))
        if kind not in entry[1]:
            entry[1][kind] = owned_json_snapshot(build(binding))
        return entry[1][kind]


def compact_normative_metadata(document: BpmnNormativeDocumentV1 | None) -> None:
    if document is None:
        return
    names = {}
    bindings = {}
    original_bindings = {}

    def name(value):
        if value is None:
            return None
        return names.setdefault((value.namespace, value.local_name), value)

    def binding(value):
        if value is None:
            return None
        previous = original_bindings.get(id(value))
        if previous is not None and previous[0] is value:
            return previous[1]
        # Model type and exact JSON include every pinned authority field.
        key = (type(value), value.model_dump_json())
        shared = bindings.setdefault(key, value)
        _register_shared_schema(shared)
        original_bindings[id(value)] = (value, shared)
        return shared

    for occurrence in document.occurrences:
        occurrence.name = name(occurrence.name)
        occurrence.declared_type = name(occurrence.declared_type)
        occurrence.effective_type = name(occurrence.effective_type)
        occurrence.compositor = binding(occurrence.compositor)
        for attribute in occurrence.attributes:
            attribute.name = name(attribute.name)
            attribute.declared_type = name(attribute.declared_type)
            attribute.binding = binding(attribute.binding)
