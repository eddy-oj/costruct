from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


LOCAL_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$"
MAX_COORDINATE = 1_000_000.0
MAX_JSON_BYTES = 64_000
MAX_JSON_DEPTH = 8


class DomainValidationError(ValueError):
    """A semantic state is internally inconsistent, not merely malformed JSON."""


class StrictDomainModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        validate_assignment=True,
        allow_inf_nan=False,
    )


class DomainValidationIssue(StrictDomainModel):
    path: str = ""
    code: str = Field(min_length=1, max_length=120)
    message: str = Field(min_length=1, max_length=2_000)


def clean_text(value: str, *, label: str, max_length: int, allow_empty: bool = False) -> str:
    if "\x00" in value:
        raise ValueError(f"{label} must not contain NUL characters")
    result = value.strip()
    if not allow_empty and not result:
        raise ValueError(f"{label} must not be empty")
    if len(result) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters")
    return result


def normalize_multiline(value: str, *, label: str, max_length: int) -> str:
    if "\x00" in value:
        raise ValueError(f"{label} must not contain NUL characters")
    result = value.replace("\r\n", "\n").replace("\r", "\n")
    if len(result) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters")
    return result


def _validate_json_shape(value: Any, *, label: str, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise ValueError(f"{label} must be at most {MAX_JSON_DEPTH} levels deep")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label} contains a non-finite number")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{label} object keys must be strings")
            _validate_json_shape(item, label=label, depth=depth + 1)
        return
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            _validate_json_shape(item, label=label, depth=depth + 1)
        return
    raise ValueError(f"{label} contains a value that cannot be stored as JSON")


def validate_bounded_json(value: Any, *, label: str, max_bytes: int = MAX_JSON_BYTES) -> Any:
    _validate_json_shape(value, label=label)
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be valid JSON") from exc
    if len(encoded.encode("utf-8")) > max_bytes:
        raise ValueError(f"{label} must be at most {max_bytes} encoded bytes")
    return value


class DomainNodeSpec(StrictDomainModel):
    """A canvas node using local keys; the transaction layer resolves them to UUIDs."""

    key: str = Field(min_length=1, max_length=160, pattern=LOCAL_KEY_PATTERN)
    node_type: str = Field(min_length=1, max_length=32)
    x: float = Field(ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float = Field(ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    width: float = Field(ge=1, le=100_000)
    height: float = Field(ge=1, le=100_000)
    label: dict[str, Any] = Field(default_factory=dict, max_length=32)
    style: dict[str, Any] = Field(default_factory=dict, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict, max_length=128)
    payload_references: dict[str, str] = Field(default_factory=dict, max_length=16)
    parent_key: str | None = Field(default=None, max_length=160, pattern=LOCAL_KEY_PATTERN)
    model_object_id: UUID | None = None
    sort_order: int = Field(default=0, ge=0, le=1_000_000)
    lift: int = Field(default=0, ge=0, le=10_000)
    locked: bool = False
    hidden: bool = False

    @model_validator(mode="after")
    def bounded_json_fields(self):
        validate_bounded_json(self.label, label="node label", max_bytes=8_000)
        validate_bounded_json(self.style, label="node style", max_bytes=16_000)
        validate_bounded_json(self.payload, label="node payload", max_bytes=5_000_000)
        return self


class DomainEdgeSpec(StrictDomainModel):
    key: str = Field(min_length=1, max_length=160, pattern=LOCAL_KEY_PATTERN)
    source_key: str = Field(min_length=1, max_length=160, pattern=LOCAL_KEY_PATTERN)
    target_key: str = Field(min_length=1, max_length=160, pattern=LOCAL_KEY_PATTERN)
    source: dict[str, Any] = Field(default_factory=dict, max_length=16)
    target: dict[str, Any] = Field(default_factory=dict, max_length=16)
    waypoints: list[dict[str, float]] = Field(default_factory=list, max_length=200)
    routing: str = Field(default="smoothstep", min_length=1, max_length=24)
    style: dict[str, Any] = Field(default_factory=dict, max_length=64)
    style_references: dict[str, str] = Field(default_factory=dict, max_length=16)
    label: str = Field(default="", max_length=500)
    directed: bool = False
    rewirable: bool = True
    model_object_id: UUID | None = None
    sort_order: int = Field(default=0, ge=0, le=1_000_000)

    @model_validator(mode="after")
    def bounded_json_fields(self):
        validate_bounded_json(self.source, label="edge source", max_bytes=4_000)
        validate_bounded_json(self.target, label="edge target", max_bytes=4_000)
        validate_bounded_json(self.waypoints, label="edge waypoints", max_bytes=32_000)
        validate_bounded_json(self.style, label="edge style", max_bytes=16_000)
        return self


class DomainGraphSpec(StrictDomainModel):
    """Validated symbolic graph ready for a single board mutation transaction."""

    nodes: list[DomainNodeSpec] = Field(min_length=1, max_length=2_000)
    edges: list[DomainEdgeSpec] = Field(default_factory=list, max_length=4_000)
    root_keys: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def valid_references(self):
        node_keys = [node.key for node in self.nodes]
        if len(node_keys) != len(set(node_keys)):
            raise DomainValidationError("graph node keys must be unique")
        edge_keys = [edge.key for edge in self.edges]
        if len(edge_keys) != len(set(edge_keys)):
            raise DomainValidationError("graph edge keys must be unique")
        known = set(node_keys)
        if any(key not in known for key in self.root_keys):
            raise DomainValidationError("graph root_keys must reference graph nodes")
        for node in self.nodes:
            if node.parent_key is not None and node.parent_key not in known:
                raise DomainValidationError(f'node "{node.key}" references a missing parent')
            if node.parent_key == node.key:
                raise DomainValidationError(f'node "{node.key}" cannot parent itself')
            for field_name, target_key in node.payload_references.items():
                if not field_name or target_key not in known:
                    raise DomainValidationError(f'node "{node.key}" has an invalid payload reference')
        for edge in self.edges:
            if edge.source_key not in known or edge.target_key not in known:
                raise DomainValidationError(f'edge "{edge.key}" references a missing node')
            for field_name, target_key in edge.style_references.items():
                if not field_name or target_key not in known:
                    raise DomainValidationError(f'edge "{edge.key}" has an invalid style reference')

        parent_for = {node.key: node.parent_key for node in self.nodes}
        for key in node_keys:
            seen: set[str] = set()
            cursor: str | None = key
            while cursor is not None:
                if cursor in seen:
                    raise DomainValidationError("graph parent hierarchy must be acyclic")
                seen.add(cursor)
                cursor = parent_for.get(cursor)
        return self


def canonical_data(value: BaseModel | Mapping[str, Any] | Sequence[Any] | Any) -> Any:
    if isinstance(value, BaseModel):
        return canonical_data(value.model_dump(mode="json", by_alias=True, exclude_none=True))
    if isinstance(value, Mapping):
        return {key: canonical_data(value[key]) for key in sorted(value)}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [canonical_data(item) for item in value]
    return value


def canonical_json(value: BaseModel | Mapping[str, Any] | Sequence[Any] | Any) -> str:
    data = canonical_data(value)
    validate_bounded_json(data, label="serialized domain payload", max_bytes=5_000_000)
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
