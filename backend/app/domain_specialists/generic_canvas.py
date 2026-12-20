from __future__ import annotations

import math
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from ..canvas_relationships import VISUAL_GROUP_CREATION_DISABLED, is_visual_group_payload
from .common import (
    DomainEdgeSpec,
    DomainGraphSpec,
    DomainNodeSpec,
    DomainValidationError,
    MAX_COORDINATE,
    StrictDomainModel,
    canonical_json,
    clean_text,
    validate_bounded_json,
)
from .registry import assert_generic_model_object_type, is_managed_model_object_type


GenericNodeType = Literal["rect", "circle", "icon", "image", "text", "code", "container"]
MAX_GENERIC_NODES = 500
MAX_GENERIC_EDGES = 1_000
MAX_GENERIC_FOLDERS = 100

_DEFAULT_SIZES: dict[str, tuple[float, float]] = {
    "rect": (180.0, 100.0),
    "circle": (100.0, 100.0),
    "icon": (168.0, 92.0),
    "image": (240.0, 160.0),
    "text": (240.0, 80.0),
    "code": (320.0, 180.0),
    "container": (480.0, 320.0),
}
_RESERVED_PAYLOAD_PREFIXES = (
    "dbml", "bpmn", "orgchart", "timelineid", "combinedtimeline", "documentid", "projectdocument",
)


def _reject_reserved_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if is_visual_group_payload(payload):
        raise DomainValidationError(VISUAL_GROUP_CREATION_DISABLED)
    for key, value in payload.items():
        if key.casefold().startswith(_RESERVED_PAYLOAD_PREFIXES):
            raise DomainValidationError(
                f'payload field "{key}" is reserved for a specialised authoring workflow'
            )
        if key.casefold() in {"semantictype", "modelobjecttype"} and is_managed_model_object_type(str(value)):
            raise DomainValidationError(
                f'payload field "{key}" names a specialised semantic type'
            )
    return payload


class GenericCanvasNode(StrictDomainModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    node_type: GenericNodeType = "rect"
    label: str = Field(default="", max_length=500)
    x: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    width: float | None = Field(default=None, ge=16, le=100_000)
    height: float | None = Field(default=None, ge=16, le=100_000)
    parent_key: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    order: int = Field(default=0, ge=0, le=1_000_000)
    style: dict[str, Any] = Field(default_factory=dict, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict, max_length=128)
    model_object_id: UUID | None = None
    object_type: str | None = Field(default=None, min_length=1, max_length=32)
    object_name: str | None = Field(default=None, min_length=1, max_length=300)
    folder_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$",
    )
    locked: bool = False
    hidden: bool = False

    @field_validator("label")
    @classmethod
    def valid_label(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("node label must not contain NUL characters")
        return value.strip()

    @field_validator("object_type")
    @classmethod
    def generic_object_type(cls, value: str | None) -> str | None:
        return None if value is None else assert_generic_model_object_type(value)

    @field_validator("object_name")
    @classmethod
    def clean_object_name(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="object_name", max_length=300)

    @field_validator("style")
    @classmethod
    def bounded_style(cls, value: dict[str, Any]) -> dict[str, Any]:
        return validate_bounded_json(value, label="generic node style", max_bytes=16_000)

    @field_validator("payload")
    @classmethod
    def bounded_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        validate_bounded_json(value, label="generic node payload", max_bytes=48_000)
        return _reject_reserved_payload(value)

    @model_validator(mode="after")
    def valid_semantics(self):
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must either both be supplied or both be omitted")
        if self.object_type is not None and self.model_object_id is not None:
            raise ValueError("use either object_type for a new object or model_object_id for an existing object")
        if self.object_type is not None and self.object_name is None:
            raise ValueError("object_name is required when object_type creates a semantic object")
        if self.object_name is not None and self.object_type is None:
            raise ValueError("object_name requires object_type")
        if self.folder_key is not None and self.model_object_id is None and self.object_type is None:
            raise ValueError("folder_key requires a new or existing semantic model object")
        return self


class GenericCanvasFolder(StrictDomainModel):
    key: str = Field(
        min_length=1,
        max_length=80,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$",
    )
    name: str = Field(min_length=1, max_length=200)
    existing_folder_id: UUID | None = None
    sort_order: int = Field(default=0, ge=0, le=1_000_000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="generic canvas folder name", max_length=200)


class GenericCanvasEdge(StrictDomainModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    source_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    target_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    label: str = Field(default="", max_length=500)
    directed: bool = False
    routing: Literal["straight", "curved", "orthogonal", "smoothstep"] = "smoothstep"
    source_port: str = Field(default="", max_length=64)
    target_port: str = Field(default="", max_length=64)
    order: int = Field(default=0, ge=0, le=1_000_000)
    style: dict[str, Any] = Field(default_factory=dict, max_length=64)
    model_object_id: UUID | None = None

    @field_validator("style")
    @classmethod
    def bounded_style(cls, value: dict[str, Any]) -> dict[str, Any]:
        return validate_bounded_json(value, label="generic edge style", max_bytes=16_000)


def _validate_generic_state(state: "GenericCanvasState") -> None:
    folder_keys = [folder.key.casefold() for folder in state.folders]
    if len(folder_keys) != len(set(folder_keys)):
        raise DomainValidationError("generic canvas folder keys must be unique")
    folder_names = [folder.name.casefold() for folder in state.folders]
    if len(folder_names) != len(set(folder_names)):
        raise DomainValidationError("generic canvas folder names must be unique")
    existing_folder_ids = [
        folder.existing_folder_id
        for folder in state.folders
        if folder.existing_folder_id is not None
    ]
    if len(existing_folder_ids) != len(set(existing_folder_ids)):
        raise DomainValidationError("an existing project folder may use only one generic canvas key")
    known_folders = set(folder_keys)
    node_keys = [node.key.casefold() for node in state.nodes]
    if len(node_keys) != len(set(node_keys)):
        raise DomainValidationError("generic canvas node keys must be unique")
    canonical = {node.key.casefold(): node for node in state.nodes}
    parent_for: dict[str, str] = {}
    for node in state.nodes:
        if node.folder_key and node.folder_key.casefold() not in known_folders:
            raise DomainValidationError(f'node "{node.key}" references a missing project folder')
        if node.parent_key:
            parent = canonical.get(node.parent_key.casefold())
            if parent is None:
                raise DomainValidationError(f'node "{node.key}" references a missing parent')
            if parent.node_type != "container":
                raise DomainValidationError(f'node "{node.key}" parent must be a container')
            parent_for[node.key.casefold()] = node.parent_key.casefold()
    for node_key in canonical:
        seen: set[str] = set()
        cursor: str | None = node_key
        while cursor is not None:
            if cursor in seen:
                raise DomainValidationError("generic canvas parent hierarchy must be acyclic")
            seen.add(cursor)
            cursor = parent_for.get(cursor)
    edge_keys = [edge.key.casefold() for edge in state.edges]
    if len(edge_keys) != len(set(edge_keys)):
        raise DomainValidationError("generic canvas edge keys must be unique")
    for edge in state.edges:
        if edge.source_key.casefold() not in canonical or edge.target_key.casefold() not in canonical:
            raise DomainValidationError(f'edge "{edge.key}" references a missing node')


class GenericCanvasState(StrictDomainModel):
    x: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    # Canvas `parent_key` remains a separate visual hierarchy. Explorer folder
    # nesting is user-managed and is not inferred from canvas containment.
    folders: list[GenericCanvasFolder] = Field(default_factory=list, max_length=MAX_GENERIC_FOLDERS)
    nodes: list[GenericCanvasNode] = Field(min_length=1, max_length=MAX_GENERIC_NODES)
    edges: list[GenericCanvasEdge] = Field(default_factory=list, max_length=MAX_GENERIC_EDGES)

    @model_validator(mode="after")
    def valid_graph(self):
        _validate_generic_state(self)
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="generic canvas semantic payload",
            max_bytes=2_000_000,
        )
        return self


class GenericCanvasCreate(GenericCanvasState):
    board_id: UUID
    base_revision: int = Field(ge=0)


class GenericCanvasPatch(StrictDomainModel):
    board_id: UUID
    expected_revision: int = Field(ge=0)
    x: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    folders: list[GenericCanvasFolder] | None = Field(default=None, max_length=MAX_GENERIC_FOLDERS)
    nodes: list[GenericCanvasNode] | None = Field(default=None, min_length=1, max_length=MAX_GENERIC_NODES)
    edges: list[GenericCanvasEdge] | None = Field(default=None, max_length=MAX_GENERIC_EDGES)

    @model_validator(mode="after")
    def has_change(self):
        if not ({"x", "y", "folders", "nodes", "edges"} & self.model_fields_set):
            raise ValueError("at least one generic canvas field is required")
        if self.folders is not None:
            folder_keys = [folder.key.casefold() for folder in self.folders]
            folder_names = [folder.name.casefold() for folder in self.folders]
            folder_ids = [
                folder.existing_folder_id
                for folder in self.folders
                if folder.existing_folder_id is not None
            ]
            if len(folder_keys) != len(set(folder_keys)):
                raise DomainValidationError("generic canvas patch folder keys must be unique")
            if len(folder_names) != len(set(folder_names)):
                raise DomainValidationError("generic canvas patch folder names must be unique")
            if len(folder_ids) != len(set(folder_ids)):
                raise DomainValidationError("generic canvas patch existing folder IDs must be unique")
        if self.nodes is not None:
            validation_folders = self.folders
            if validation_folders is None:
                validation_folders = [
                    GenericCanvasFolder(key=key, name=f"folder-{index}")
                    for index, key in enumerate(sorted({
                        node.folder_key for node in self.nodes if node.folder_key
                    }, key=str.casefold))
                ]
            GenericCanvasState(
                x=self.x if self.x is not None else 0,
                y=self.y if self.y is not None else 0,
                folders=validation_folders,
                nodes=self.nodes,
                edges=self.edges or [],
            )
        elif self.edges is not None:
            edge_keys = [edge.key.casefold() for edge in self.edges]
            if len(edge_keys) != len(set(edge_keys)):
                raise DomainValidationError("generic canvas patch edge keys must be unique")
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="generic canvas patch payload",
            max_bytes=2_000_000,
        )
        return self


def apply_generic_canvas_patch(current: GenericCanvasState, patch: GenericCanvasPatch) -> GenericCanvasState:
    values = current.model_dump()
    for field_name in ("x", "y", "folders", "nodes", "edges"):
        if field_name in patch.model_fields_set:
            values[field_name] = getattr(patch, field_name)
    return GenericCanvasState.model_validate(values)


def _ordered_state(state: GenericCanvasState | GenericCanvasCreate) -> GenericCanvasState:
    folders = sorted(state.folders, key=lambda folder: (folder.sort_order, folder.key.casefold()))
    nodes = sorted(state.nodes, key=lambda node: (node.order, node.key.casefold()))
    edges = sorted(state.edges, key=lambda edge: (edge.order, edge.key.casefold()))
    return GenericCanvasState(x=state.x, y=state.y, folders=folders, nodes=nodes, edges=edges)


def build_generic_canvas_graph(state: GenericCanvasState | GenericCanvasCreate) -> DomainGraphSpec:
    ordered = _ordered_state(state)
    positions: dict[str, tuple[float, float]] = {}
    automatic = [node for node in ordered.nodes if node.x is None]
    columns = max(1, math.ceil(math.sqrt(max(1, len(automatic)))))
    for index, node in enumerate(automatic):
        positions[node.key.casefold()] = (
            ordered.x + (index % columns) * 360.0,
            ordered.y + (index // columns) * 240.0,
        )

    nodes: list[DomainNodeSpec] = []
    canonical_keys = {node.key.casefold(): node.key for node in ordered.nodes}
    for sort_order, node in enumerate(ordered.nodes):
        x, y = (node.x, node.y) if node.x is not None and node.y is not None else positions[node.key.casefold()]
        default_width, default_height = _DEFAULT_SIZES[node.node_type]
        payload = dict(node.payload)
        if node.model_object_id is not None:
            payload.update({"modelObjectReference": True})
        if node.object_type is not None:
            payload.update({
                "modelObjectReference": True,
                "modelObjectType": node.object_type,
                "modelObjectName": node.object_name,
            })
        if node.folder_key is not None:
            payload["modelObjectFolderKey"] = node.folder_key
        nodes.append(DomainNodeSpec(
            key=node.key,
            node_type=node.node_type,
            x=x,
            y=y,
            width=node.width or default_width,
            height=node.height or default_height,
            label={"text": node.label},
            style=node.style,
            payload=payload,
            parent_key=canonical_keys.get(node.parent_key.casefold()) if node.parent_key else None,
            model_object_id=node.model_object_id,
            sort_order=sort_order,
            lift=1 if node.parent_key else 0,
            locked=node.locked,
            hidden=node.hidden,
        ))
    node_key = {node.key.casefold(): node.key for node in nodes}
    edges = [DomainEdgeSpec(
        key=edge.key,
        source_key=node_key[edge.source_key.casefold()],
        target_key=node_key[edge.target_key.casefold()],
        source={"port": edge.source_port} if edge.source_port else {},
        target={"port": edge.target_port} if edge.target_port else {},
        routing=edge.routing,
        style=edge.style,
        label=edge.label,
        directed=edge.directed,
        rewirable=True,
        model_object_id=edge.model_object_id,
        sort_order=index + len(nodes),
    ) for index, edge in enumerate(ordered.edges)]
    roots = [node.key for node in nodes if node.parent_key is None]
    return DomainGraphSpec(nodes=nodes, edges=edges, root_keys=roots)


def serialize_generic_canvas(state: GenericCanvasState | GenericCanvasCreate) -> str:
    return canonical_json(_ordered_state(state))
