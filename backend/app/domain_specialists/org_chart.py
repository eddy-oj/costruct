from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import Field, field_validator, model_validator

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


ORG_CHART_ROOT_KEY = "org-chart"
ORG_CHART_ROLE_WIDTH = 168.0
ORG_CHART_ROLE_HEIGHT = 92.0
ORG_CHART_COLUMN_GAP = 56.0
ORG_CHART_ROW_GAP = 72.0
ORG_CHART_HEADER_HEIGHT = 72.0
ORG_CHART_PADDING = 48.0
MAX_ORG_CHART_ROLES = 500
MAX_ORG_CHART_REPORTING_LINES = 999


class OrgChartRole(StrictDomainModel):
    key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    name: str = Field(min_length=1, max_length=300)
    model_object_id: UUID | None = None
    description: str = Field(default="", max_length=10_000)
    icon: str = Field(default="◆", min_length=1, max_length=12)
    order: int = Field(default=0, ge=0, le=1_000_000)
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="role name", max_length=300)

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("role description must not contain NUL characters")
        return value.strip()

    @field_validator("icon")
    @classmethod
    def clean_icon(cls, value: str) -> str:
        return clean_text(value, label="role icon", max_length=12)

    @field_validator("metadata")
    @classmethod
    def bounded_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return validate_bounded_json(value, label="role metadata", max_bytes=24_000)


class OrgChartReportingLine(StrictDomainModel):
    manager_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    report_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


def _validate_structure(
    roles: list[OrgChartRole],
    reporting_lines: list[OrgChartReportingLine],
) -> None:
    role_keys = [role.key.casefold() for role in roles]
    if len(role_keys) != len(set(role_keys)):
        raise DomainValidationError("organisation chart role keys must be unique")
    names = [role.name.casefold() for role in roles]
    if len(names) != len(set(names)):
        raise DomainValidationError("organisation chart role names must be unique")
    model_object_ids = [role.model_object_id for role in roles if role.model_object_id is not None]
    if len(model_object_ids) != len(set(model_object_ids)):
        raise DomainValidationError("a reusable role may appear only once in an organisation chart")

    canonical = {role.key.casefold(): role.key for role in roles}
    _validate_reporting_shape(reporting_lines)
    for line in reporting_lines:
        if line.manager_key.casefold() not in canonical or line.report_key.casefold() not in canonical:
            raise DomainValidationError("every reporting line must reference two roles in this chart")


def _validate_reporting_shape(reporting_lines: list[OrgChartReportingLine]) -> None:
    parent_by_report: dict[str, str] = {}
    seen_lines: set[tuple[str, str]] = set()
    for line in reporting_lines:
        manager = line.manager_key.casefold()
        report = line.report_key.casefold()
        if manager == report:
            raise DomainValidationError("a role cannot report to itself")
        pair = (manager, report)
        if pair in seen_lines:
            raise DomainValidationError("duplicate reporting lines are not allowed")
        seen_lines.add(pair)
        if report in parent_by_report and parent_by_report[report] != manager:
            raise DomainValidationError("a role may have only one direct manager")
        parent_by_report[report] = manager

    for role_key in set(parent_by_report) | set(parent_by_report.values()):
        seen: set[str] = set()
        cursor: str | None = role_key
        while cursor is not None:
            if cursor in seen:
                raise DomainValidationError("organisation chart reporting lines must be acyclic")
            seen.add(cursor)
            cursor = parent_by_report.get(cursor)


class OrgChartState(StrictDomainModel):
    name: str = Field(min_length=1, max_length=200)
    x: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    roles: list[OrgChartRole] = Field(min_length=1, max_length=MAX_ORG_CHART_ROLES)
    reporting_lines: list[OrgChartReportingLine] = Field(
        default_factory=list,
        max_length=MAX_ORG_CHART_REPORTING_LINES,
    )

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="organisation chart name", max_length=200)

    @model_validator(mode="after")
    def valid_structure(self):
        _validate_structure(self.roles, self.reporting_lines)
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="organisation chart semantic payload",
            max_bytes=1_000_000,
        )
        return self


class OrgChartCreate(OrgChartState):
    board_id: UUID
    base_revision: int = Field(ge=0)


class OrgChartPatch(StrictDomainModel):
    chart_node_id: UUID
    base_revision: int = Field(ge=0)
    expected_revision: int = Field(ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    x: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    roles: list[OrgChartRole] | None = Field(default=None, min_length=1, max_length=MAX_ORG_CHART_ROLES)
    reporting_lines: list[OrgChartReportingLine] | None = Field(
        default=None,
        max_length=MAX_ORG_CHART_REPORTING_LINES,
    )

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="organisation chart name", max_length=200)

    @model_validator(mode="after")
    def has_change(self):
        if not ({"name", "x", "y", "roles", "reporting_lines"} & self.model_fields_set):
            raise ValueError("at least one organisation chart field is required")
        if self.roles is not None and self.reporting_lines is not None:
            _validate_structure(self.roles, self.reporting_lines)
        elif self.roles is not None:
            _validate_structure(self.roles, [])
        elif self.reporting_lines is not None:
            _validate_reporting_shape(self.reporting_lines)
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="organisation chart patch payload",
            max_bytes=1_000_000,
        )
        return self


def apply_org_chart_patch(current: OrgChartState, patch: OrgChartPatch) -> OrgChartState:
    values = current.model_dump()
    for field_name in ("name", "x", "y", "roles", "reporting_lines"):
        if field_name in patch.model_fields_set:
            values[field_name] = getattr(patch, field_name)
    return OrgChartState.model_validate(values)


def _ordered_roles(state: OrgChartState) -> list[OrgChartRole]:
    return sorted(state.roles, key=lambda role: (role.order, role.key.casefold(), role.key))


def build_org_chart_graph(state: OrgChartState | OrgChartCreate) -> DomainGraphSpec:
    roles = _ordered_roles(state)
    canonical = {role.key.casefold(): role for role in roles}
    parent_by_report = {
        line.report_key.casefold(): line.manager_key.casefold()
        for line in state.reporting_lines
    }

    rank_by_key: dict[str, int] = {}
    for role_key in canonical:
        depth = 0
        cursor = role_key
        while cursor in parent_by_report:
            depth += 1
            cursor = parent_by_report[cursor]
        rank_by_key[role_key] = depth

    rows: dict[int, list[OrgChartRole]] = {}
    for role in roles:
        rows.setdefault(rank_by_key[role.key.casefold()], []).append(role)
    widest_count = max(len(row) for row in rows.values())
    rank_count = max(rows) + 1
    width = max(
        760.0,
        ORG_CHART_PADDING * 2
        + widest_count * ORG_CHART_ROLE_WIDTH
        + max(0, widest_count - 1) * ORG_CHART_COLUMN_GAP,
    )
    height = max(
        360.0,
        ORG_CHART_HEADER_HEIGHT
        + ORG_CHART_PADDING * 2
        + rank_count * ORG_CHART_ROLE_HEIGHT
        + max(0, rank_count - 1) * ORG_CHART_ROW_GAP,
    )

    nodes: list[DomainNodeSpec] = [DomainNodeSpec(
        key=ORG_CHART_ROOT_KEY,
        node_type="container",
        x=state.x,
        y=state.y,
        width=width,
        height=height,
        label={"text": state.name, "anchor": "header", "fontSize": 18, "textAlign": "left"},
        style={"fill": "#101c2d", "fillOpacity": 0.18, "stroke": "#67e8f9", "textColor": "#e2e8f0"},
        payload={"orgChart": True, "semanticType": "organisation_chart"},
        payload_references={"orgChartId": ORG_CHART_ROOT_KEY},
        sort_order=0,
    )]

    role_node_keys: dict[str, str] = {}
    sort_order = 1
    for row_rank in sorted(rows):
        row = rows[row_rank]
        row_width = (
            len(row) * ORG_CHART_ROLE_WIDTH
            + max(0, len(row) - 1) * ORG_CHART_COLUMN_GAP
        )
        start_x = state.x + (width - row_width) / 2
        for index, role in enumerate(row):
            node_key = f"role:{role.key}"
            role_node_keys[role.key.casefold()] = node_key
            nodes.append(DomainNodeSpec(
                key=node_key,
                node_type="icon",
                x=start_x + index * (ORG_CHART_ROLE_WIDTH + ORG_CHART_COLUMN_GAP),
                y=(
                    state.y
                    + ORG_CHART_HEADER_HEIGHT
                    + ORG_CHART_PADDING
                    + row_rank * (ORG_CHART_ROLE_HEIGHT + ORG_CHART_ROW_GAP)
                ),
                width=ORG_CHART_ROLE_WIDTH,
                height=ORG_CHART_ROLE_HEIGHT,
                label={"text": role.name, "fontSize": 13},
                style={"fill": "#172033", "stroke": "#64748b", "textColor": "#f8fafc"},
                payload={
                    "orgChartRole": True,
                    "roleKey": role.key,
                    "modelObjectReference": role.model_object_id is not None,
                    "modelObjectType": "role",
                    "modelObjectName": role.name,
                    "description": role.description,
                    "icon": role.icon,
                    "metadata": role.metadata,
                },
                payload_references={"orgChartId": ORG_CHART_ROOT_KEY},
                parent_key=ORG_CHART_ROOT_KEY,
                model_object_id=role.model_object_id,
                sort_order=sort_order,
                lift=1,
            ))
            sort_order += 1

    edges: list[DomainEdgeSpec] = []
    for line in sorted(
        state.reporting_lines,
        key=lambda item: (item.manager_key.casefold(), item.report_key.casefold()),
    ):
        manager_key = role_node_keys[line.manager_key.casefold()]
        report_key = role_node_keys[line.report_key.casefold()]
        edges.append(DomainEdgeSpec(
            key=f"reports:{line.manager_key}:{line.report_key}",
            source_key=manager_key,
            target_key=report_key,
            source={"port": "bottom"},
            target={"port": "top"},
            routing="smoothstep",
            style={"orgChartReporting": True, "stroke": "#64748b"},
            directed=True,
            rewirable=True,
            sort_order=sort_order,
        ))
        sort_order += 1

    return DomainGraphSpec(nodes=nodes, edges=edges, root_keys=[ORG_CHART_ROOT_KEY])


def serialize_org_chart(state: OrgChartState | OrgChartCreate) -> str:
    ordered = OrgChartState(
        name=state.name,
        x=state.x,
        y=state.y,
        roles=_ordered_roles(state),
        reporting_lines=sorted(
            state.reporting_lines,
            key=lambda line: (line.manager_key.casefold(), line.report_key.casefold()),
        ),
    )
    return canonical_json(ordered)
