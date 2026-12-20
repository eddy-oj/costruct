from __future__ import annotations

from collections import OrderedDict
import weakref
from threading import RLock
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from .schemas import BpmnProcessDocument


# These entries contain JSON only and do not keep a document alive. They avoid
# rebuilding every native row after a verified edit changes only a few objects.
NORMALIZED_OCCURRENCE_JSON = "bpmn.normative-json.normalized.v1"

_NATIVE_PAYLOADS = OrderedDict()
_NATIVE_PAYLOAD_LOCK = RLock()


def _forget_native_payload(key, reference):
    with _NATIVE_PAYLOAD_LOCK:
        entry = _NATIVE_PAYLOADS.get(key)
        if entry is not None and entry[0] is reference:
            _NATIVE_PAYLOADS.pop(key, None)


def remember_native_payload(document, payload=None):
    native = (
        {key: payload[key] for key in payload if key != "normative_document"}
        if payload is not None else document.model_dump(mode="json", exclude={"normative_document"})
    )
    key = id(document)
    reference = weakref.ref(document, lambda ref: _forget_native_payload(key, ref))
    with _NATIVE_PAYLOAD_LOCK:
        _NATIVE_PAYLOADS[key] = (reference, native)
        _NATIVE_PAYLOADS.move_to_end(key)
        while len(_NATIVE_PAYLOADS) > 8:
            _NATIVE_PAYLOADS.popitem(last=False)
    return native


def _previous_native_payload(document):
    with _NATIVE_PAYLOAD_LOCK:
        cached = _NATIVE_PAYLOADS.get(id(document))
        if cached is not None and cached[0]() is document:
            _NATIVE_PAYLOADS.move_to_end(id(document))
            return cached[1]
    return remember_native_payload(document)


def _native_model_payload(current, previous, previous_json, *, exclude=()):
    """Use Pydantic's serializers for changed rows, including nested metadata."""
    list_fields = {
        key for key, field in type(current).model_fields.items()
        if key not in exclude and field.exclude is not True and isinstance(getattr(current, key), list)
    }
    result = current.model_dump(mode="json", exclude=list_fields | set(exclude))
    for key in list_fields:
        items = getattr(current, key)
        old_items = getattr(previous, key, None)
        old_json = previous_json.get(key)
        if not isinstance(old_items, list) or not isinstance(old_json, list) or len(old_items) != len(old_json):
            result[key] = current.model_dump(mode="json", include={key})[key]
            continue
        if len(items) == len(old_items) and all(item is old for item, old in zip(items, old_items)):
            result[key] = old_json
            continue
        by_identity = {id(item): (item, raw) for item, raw in zip(old_items, old_json)}
        rows = []
        changed = set()
        for index, item in enumerate(items):
            found = by_identity.get(id(item))
            if found is not None and found[0] is item:
                rows.append(found[1])
            else:
                changed.add(index)
                rows.append(None)
        if changed:
            # A dense index filter becomes quadratic inside Pydantic. Serialize
            # the whole field when most rows changed, and use sparse indices
            # only when they save work.
            if len(changed) * 2 >= len(items):
                rows = current.model_dump(mode="json", include={key})[key]
            else:
                serialized = current.model_dump(mode="json", include={key: changed})[key]
                for index, raw in zip(sorted(changed), serialized):
                    rows[index] = raw
        result[key] = rows
    return result


def _verified_native_payload(document, previous_document):
    # Start from canonical JSON made from the validated previous DTO, rather
    # than assuming older database JSON already contained every default field.
    previous = _previous_native_payload(previous_document)
    result = _native_model_payload(document, previous_document, previous, exclude={"normative_document", "diagram"})
    if document.diagram is previous_document.diagram:
        result["diagram"] = previous.get("diagram")
    elif document.diagram is not None and previous_document.diagram is not None and isinstance(previous.get("diagram"), dict):
        result["diagram"] = _native_model_payload(document.diagram, previous_document.diagram, previous["diagram"])
    else:
        result["diagram"] = document.model_dump(mode="json", include={"diagram"})["diagram"]
    return result


def verified_process_document_payload(
    document: BpmnProcessDocument,
    *,
    previous_document: BpmnProcessDocument,
    previous_payload: dict[str, Any],
    _normalized_previous: bool | None = None,
) -> dict[str, Any]:
    """Serialize a verified revision while sharing unchanged JSON records.

    The locked authoring transaction has already checked that previous_payload
    describes previous_document. Both remain read-only here. Full serialization
    is the fallback; no public request can supply these persistence arguments.
    The result is ordinary JSON with the exact existing storage contract.
    Only verified normalized storage may reuse equal freshly parsed rows.
    False forces normalization; None retains the older identity-only helper.
    """
    normative = document.normative_document
    previous = previous_document.normative_document
    raw = previous_payload.get("normative_document")
    raw_records = raw.get("occurrences") if isinstance(raw, dict) else None
    if normative is None or previous is None or not isinstance(raw_records, list):
        return document.model_dump(mode="json")
    if len(raw_records) != len(previous.occurrences) or any(
        not isinstance(record, dict) or record.get("key") != occurrence.key
        for record, occurrence in zip(raw_records, previous.occurrences)
    ):
        return document.model_dump(mode="json")
    old = {
        occurrence.key: (occurrence, record)
        for occurrence, record in zip(previous.occurrences, raw_records)
    }
    records = []
    for occurrence in normative.occurrences:
        existing = old.get(occurrence.key)
        # A normalized encoding is established by our own canonical writer
        # and bound by the locked definition's version evidence. Legacy rows
        # are fully normalized once before receiving that encoding marker.
        reuse = existing is not None and (
            (_normalized_previous is None and occurrence is existing[0])
            or (_normalized_previous is True
                and (occurrence is existing[0] or occurrence == existing[0]))
        )
        records.append(existing[1] if reuse else occurrence.model_dump(mode="json"))
    result = _verified_native_payload(document, previous_document)
    result["normative_document"] = {
        **normative.model_dump(mode="json", exclude={"occurrences"}),
        "occurrences": records,
    }
    return result
