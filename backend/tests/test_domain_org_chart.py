from __future__ import annotations

import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domain_specialists.org_chart import (
    OrgChartCreate,
    OrgChartPatch,
    OrgChartReportingLine,
    OrgChartRole,
    OrgChartState,
    apply_org_chart_patch,
    build_org_chart_graph,
    serialize_org_chart,
)
from app.domain_specialists.registry import validate_org_chart_operation


def organisation_state(*, reversed_roles: bool = False) -> OrgChartState:
    roles = [
        OrgChartRole(key="ceo", name="Chief executive", order=0),
        OrgChartRole(key="finance", name="Finance lead", order=1),
        OrgChartRole(key="technology", name="Technology lead", order=2),
    ]
    if reversed_roles:
        roles.reverse()
    return OrgChartState(
        name="Leadership",
        x=100,
        y=200,
        roles=roles,
        reporting_lines=[
            OrgChartReportingLine(manager_key="ceo", report_key="technology"),
            OrgChartReportingLine(manager_key="ceo", report_key="finance"),
        ],
    )


def test_org_chart_layout_and_serialization_are_deterministic() -> None:
    first = organisation_state()
    second = organisation_state(reversed_roles=True)

    first_graph = build_org_chart_graph(first)
    second_graph = build_org_chart_graph(second)

    assert first_graph.model_dump(mode="json") == second_graph.model_dump(mode="json")
    assert serialize_org_chart(first) == serialize_org_chart(second)
    assert json.loads(serialize_org_chart(first))["name"] == "Leadership"
    root = first_graph.nodes[0]
    chief = next(node for node in first_graph.nodes if node.key == "role:ceo")
    reports = [node for node in first_graph.nodes if node.key in {"role:finance", "role:technology"}]
    assert chief.x == pytest.approx(root.x + (root.width - chief.width) / 2)
    assert len({node.y for node in reports}) == 1
    assert all(node.parent_key == root.key for node in reports)
    assert all(edge.directed and edge.routing == "smoothstep" for edge in first_graph.edges)


@pytest.mark.parametrize(
    "lines, message",
    [
        ([{"manager_key": "ceo", "report_key": "missing"}], "must reference"),
        ([
            {"manager_key": "ceo", "report_key": "finance"},
            {"manager_key": "technology", "report_key": "finance"},
        ], "only one direct manager"),
        ([
            {"manager_key": "ceo", "report_key": "finance"},
            {"manager_key": "finance", "report_key": "technology"},
            {"manager_key": "technology", "report_key": "ceo"},
        ], "acyclic"),
    ],
)
def test_org_chart_rejects_invalid_reporting_structures(lines: list[dict[str, str]], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        OrgChartState(
            name="Invalid",
            roles=organisation_state().roles,
            reporting_lines=lines,
        )


def test_org_chart_patch_revalidates_combined_state() -> None:
    current = organisation_state()
    patch = OrgChartPatch(
        chart_node_id=uuid4(),
        base_revision=4,
        expected_revision=3,
        reporting_lines=[],
    )
    updated = apply_org_chart_patch(current, patch)
    assert updated.roles == current.roles
    assert updated.reporting_lines == []


def test_org_chart_validator_returns_structured_errors() -> None:
    payload = OrgChartCreate(
        board_id=uuid4(),
        base_revision=0,
        **organisation_state().model_dump(),
    ).model_dump(mode="json")
    payload["reporting_lines"].append({"manager_key": "finance", "report_key": "ceo"})
    issues = validate_org_chart_operation("create", payload)
    assert issues
    assert issues[0].path
    assert "acyclic" in issues[0].message
