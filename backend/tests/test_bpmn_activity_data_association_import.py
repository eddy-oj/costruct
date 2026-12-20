from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from uuid import UUID

from lxml import etree
import pytest
from sqlalchemy import select

from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.capability_fixture_emitter import emit_exact_schema_fixture
from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.io_service import (
    commit_bpmn_xml_import,
    export_bpmn_definition_xml,
    preview_bpmn_xml_import,
)
from app.bpmn.layout import layout_document
from app.bpmn.normative_codec import normative_graph_equivalent
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.semantic_rules import (
    EXPECTED_SEMANTIC_RULE_REGISTRY_SHA256,
    SEMANTIC_RULE_REGISTRY_SHA256,
    embedded_subprocess_direct_io_rule,
)
from app.bpmn.standard_import import (
    normative_native_projection_equivalent,
    parse_standard_bpmn_document,
    project_bpmn_normative_document,
)
from app.bpmn.validator import (
    validate_document,
    validate_projected_canvas_state,
)
from app.bpmn.xml_codec import BpmnXmlCodecError, serialize_bpmn_document
from app.bpmn.xml_validation import validate_bpmn_xml
from app.database import SessionLocal
from app.models import (
    BpmnDefinition,
    Board,
    CanvasEdge,
    CanvasNode,
    Organization,
    Project,
    ProjectVersion,
    User,
)
from app.project_versions import reconstruct_version_state
from scripts import probe_bpmn_activity_data_association_delta as lane


MODEL = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"
XSI = "http://www.w3.org/2001/XMLSchema-instance"


# Keep the association slice explicit.  The diagnostic lane pins a larger
# 12-by-4 target matrix; this module must not silently skip an input/output
# owner if another target category changes.
ASSOCIATION_EVIDENCE_IDS = (
    "bpmn-2.0.2-capability-15401a9c23a9c5310c3e",
    "bpmn-2.0.2-capability-207fbf665cf5fead6015",
    "bpmn-2.0.2-capability-2462a1b1940db15e6dd2",
    "bpmn-2.0.2-capability-283ba154ef4be9d387d7",
    "bpmn-2.0.2-capability-29165e0a167ab86cb671",
    "bpmn-2.0.2-capability-2efc8af02e8e76bbf251",
    "bpmn-2.0.2-capability-3be68b778f834a2f4189",
    "bpmn-2.0.2-capability-3e219923c0e773131036",
    "bpmn-2.0.2-capability-4c5a22415384cbc874e7",
    "bpmn-2.0.2-capability-4cd4aefc0a87e52c6aed",
    "bpmn-2.0.2-capability-657eb709ec0165781e02",
    "bpmn-2.0.2-capability-797322f0927ef801a9d7",
    "bpmn-2.0.2-capability-87847aa22b614079b2d6",
    "bpmn-2.0.2-capability-96d9b936e66ef140d676",
    "bpmn-2.0.2-capability-afedb594994bb8403659",
    "bpmn-2.0.2-capability-c3f9eda672e55fdd6edb",
    "bpmn-2.0.2-capability-c53666af91b4ec5df21e",
    "bpmn-2.0.2-capability-c54b1f0ece88b919fa1d",
    "bpmn-2.0.2-capability-c697b32cd77a3cf53dba",
    "bpmn-2.0.2-capability-d3c823e8687e9e53194c",
    "bpmn-2.0.2-capability-dc1d0c0b2d3d3cc2e738",
    "bpmn-2.0.2-capability-ddeec8ce86dc9300ade2",
    "bpmn-2.0.2-capability-df1d77158f7aa98d8890",
    "bpmn-2.0.2-capability-f7cc2f6cf0b63a4cabae",
)
EMBEDDED_SUBPROCESS_ASSOCIATION_EVIDENCE_IDS = (
    "bpmn-2.0.2-capability-207fbf665cf5fead6015",
    "bpmn-2.0.2-capability-2462a1b1940db15e6dd2",
    "bpmn-2.0.2-capability-29165e0a167ab86cb671",
    "bpmn-2.0.2-capability-c3f9eda672e55fdd6edb",
    "bpmn-2.0.2-capability-c53666af91b4ec5df21e",
    "bpmn-2.0.2-capability-ddeec8ce86dc9300ade2",
)
SUPPORTED_ASSOCIATION_EVIDENCE_IDS = tuple(
    evidence_id
    for evidence_id in ASSOCIATION_EVIDENCE_IDS
    if evidence_id not in EMBEDDED_SUBPROCESS_ASSOCIATION_EVIDENCE_IDS
)
TASK_INPUT_EVIDENCE_ID = (
    "bpmn-2.0.2-capability-87847aa22b614079b2d6"
)
TASK_OUTPUT_EVIDENCE_ID = (
    "bpmn-2.0.2-capability-3e219923c0e773131036"
)
CALL_ACTIVITY_INPUT_EVIDENCE_ID = (
    "bpmn-2.0.2-capability-d3c823e8687e9e53194c"
)
CALL_ACTIVITY_OUTPUT_EVIDENCE_ID = (
    "bpmn-2.0.2-capability-f7cc2f6cf0b63a4cabae"
)
EVENT_PROJECTION_RESIDUAL_CASES = (
    (
        "bpmn-2.0.2-capability-79fba7a5e8bc53cc52ed",
        "tBoundaryEvent",
        "dataOutputAssociation",
    ),
    (
        "bpmn-2.0.2-capability-52ec5ecbbe64ab8a9b48",
        "tStartEvent",
        "dataOutputAssociation",
    ),
    (
        "bpmn-2.0.2-capability-d821c00845bbaed9b177",
        "tIntermediateCatchEvent",
        "dataOutputAssociation",
    ),
    (
        "bpmn-2.0.2-capability-1ac467cb9cb8c542b428",
        "tEndEvent",
        "dataInputAssociation",
    ),
    (
        "bpmn-2.0.2-capability-e391a3fcc48d86ab269e",
        "tIntermediateThrowEvent",
        "dataInputAssociation",
    ),
    (
        "bpmn-2.0.2-capability-4fa1cba2356b23538d21",
        "tImplicitThrowEvent",
        "dataInputAssociation",
    ),
)
SUPPORTED_EVENT_ASSOCIATION_CASES = EVENT_PROJECTION_RESIDUAL_CASES


@dataclass(frozen=True, slots=True)
class _AssociationFixture:
    evidence_id: str
    owner_type_local_name: str
    association_local_name: str
    direction: str
    emission_state: str
    emitted_source_sha256: str
    emitted_source_xml: str
    source_xml: str
    owner_id: str
    association_id: str
    io_item_id: str
    external_id: str
    source_ref_id: str
    target_ref_id: str
    io_specification_id: str
    input_set_id: str
    output_set_id: str
    io_shape_id: str
    association_edge_id: str
    owner_bounds: tuple[float, float, float, float]
    io_bounds: tuple[float, float, float, float]
    external_bounds: tuple[float, float, float, float]
    waypoints: tuple[tuple[float, float], ...]


def _local_name(value: str) -> str:
    return value.rsplit("}", 1)[-1]


@lru_cache(maxsize=None)
def _emit_exact_row(evidence_id: str) -> tuple[Any, Any]:
    row = next(
        item
        for item in capability_manifest().element_placements
        if item.evidence.evidence_id == evidence_id
    )
    evidence = next(
        item
        for item in capability_evidence_registry().rows
        if item.evidence_id == evidence_id
    )
    plan = lane._exact_delta_plan(row, evidence)
    return row, emit_exact_schema_fixture(plan)


def _one_element(
    root: etree._Element,
    tag: str,
    *,
    attribute: str | None = None,
    value: str | None = None,
) -> etree._Element:
    matches = [
        item
        for item in root.iter(tag)
        if attribute is None or item.attrib.get(attribute) == value
    ]
    assert len(matches) == 1
    return matches[0]


def _bounds(shape: etree._Element) -> tuple[float, float, float, float]:
    element = _one_element(shape, f"{{{DC}}}Bounds")
    return tuple(
        float(element.attrib[name])
        for name in ("x", "y", "width", "height")
    )  # type: ignore[return-value]


def _enrich_owned_io_sets(
    *,
    direction: str,
    io_item_id: str,
    input_set: etree._Element,
    output_set: etree._Element,
) -> None:
    """Complete the emitter's minimal XSD witness as a BPMN semantic set."""

    if direction == "input":
        for local_name in (
            "dataInputRefs",
            "optionalInputRefs",
            "whileExecutingInputRefs",
        ):
            if input_set.find(f"{{{MODEL}}}{local_name}") is None:
                etree.SubElement(
                    input_set,
                    f"{{{MODEL}}}{local_name}",
                ).text = io_item_id
    else:
        for local_name in (
            "dataOutputRefs",
            "optionalOutputRefs",
            "whileExecutingOutputRefs",
        ):
            if output_set.find(f"{{{MODEL}}}{local_name}") is None:
                etree.SubElement(
                    output_set,
                    f"{{{MODEL}}}{local_name}",
                ).text = io_item_id

    etree.SubElement(
        input_set,
        f"{{{MODEL}}}outputSetRefs",
    ).text = output_set.attrib["id"]
    etree.SubElement(
        output_set,
        f"{{{MODEL}}}inputSetRefs",
    ).text = input_set.attrib["id"]


@lru_cache(maxsize=None)
def _association_fixture(evidence_id: str) -> _AssociationFixture:
    row, emission = _emit_exact_row(evidence_id)
    assert len(emission.source_xml_variants) == 1
    raw = emission.source_xml_variants[0]
    emitted_source_xml = raw.decode() if isinstance(raw, bytes) else str(raw)
    root = etree.fromstring(emitted_source_xml.encode())
    association_local_name = _local_name(row.element_qname)
    association = _one_element(
        root,
        f"{{{MODEL}}}{association_local_name}",
    )
    owner = association.getparent()
    assert owner is not None
    direction = (
        "input"
        if association_local_name == "dataInputAssociation"
        else "output"
    )
    source_ref = _one_element(association, f"{{{MODEL}}}sourceRef")
    target_ref = _one_element(association, f"{{{MODEL}}}targetRef")
    source_ref_id = (source_ref.text or "").strip()
    target_ref_id = (target_ref.text or "").strip()
    io_item_id = target_ref_id if direction == "input" else source_ref_id
    external_id = source_ref_id if direction == "input" else target_ref_id
    io_specification = _one_element(
        owner,
        f"{{{MODEL}}}ioSpecification",
    )
    input_set = _one_element(io_specification, f"{{{MODEL}}}inputSet")
    output_set = _one_element(io_specification, f"{{{MODEL}}}outputSet")
    _enrich_owned_io_sets(
        direction=direction,
        io_item_id=io_item_id,
        input_set=input_set,
        output_set=output_set,
    )
    source_xml = etree.tostring(root, encoding="unicode")
    plane = _one_element(root, f"{{{BPMNDI}}}BPMNPlane")
    owner_shape = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNShape",
        attribute="bpmnElement",
        value=owner.attrib["id"],
    )
    io_shape = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNShape",
        attribute="bpmnElement",
        value=io_item_id,
    )
    external_shape = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNShape",
        attribute="bpmnElement",
        value=external_id,
    )
    edge = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNEdge",
        attribute="bpmnElement",
        value=association.attrib["id"],
    )
    waypoints = tuple(
        (float(item.attrib["x"]), float(item.attrib["y"]))
        for item in edge.findall(f"{{{DI}}}waypoint")
    )
    return _AssociationFixture(
        evidence_id=evidence_id,
        owner_type_local_name=_local_name(row.owner_type_qname),
        association_local_name=association_local_name,
        direction=direction,
        emission_state=emission.state,
        emitted_source_sha256=emission.source_sha256_variants[0],
        emitted_source_xml=emitted_source_xml,
        source_xml=source_xml,
        owner_id=owner.attrib["id"],
        association_id=association.attrib["id"],
        io_item_id=io_item_id,
        external_id=external_id,
        source_ref_id=source_ref_id,
        target_ref_id=target_ref_id,
        io_specification_id=io_specification.attrib["id"],
        input_set_id=input_set.attrib["id"],
        output_set_id=output_set.attrib["id"],
        io_shape_id=io_shape.attrib["id"],
        association_edge_id=edge.attrib["id"],
        owner_bounds=_bounds(owner_shape),
        io_bounds=_bounds(io_shape),
        external_bounds=_bounds(external_shape),
        waypoints=waypoints,
    )


@lru_cache(maxsize=None)
def _event_association_source(
    evidence_id: str,
) -> tuple[str, str, str, str, str]:
    row, emission = _emit_exact_row(evidence_id)
    assert len(emission.source_xml_variants) == 1
    raw = emission.source_xml_variants[0]
    root = etree.fromstring(raw if isinstance(raw, bytes) else raw.encode())
    association_local_name = _local_name(row.element_qname)
    association = _one_element(
        root,
        f"{{{MODEL}}}{association_local_name}",
    )
    owner = association.getparent()
    assert owner is not None
    if association_local_name == "dataInputAssociation":
        item_id = (
            _one_element(association, f"{{{MODEL}}}targetRef").text or ""
        ).strip()
        external_id = (
            _one_element(association, f"{{{MODEL}}}sourceRef").text or ""
        ).strip()
        io_set = _one_element(owner, f"{{{MODEL}}}inputSet")
        reference_name = "dataInputRefs"
    else:
        item_id = (
            _one_element(association, f"{{{MODEL}}}sourceRef").text or ""
        ).strip()
        external_id = (
            _one_element(association, f"{{{MODEL}}}targetRef").text or ""
        ).strip()
        io_set = _one_element(owner, f"{{{MODEL}}}outputSet")
        reference_name = "dataOutputRefs"
    reference = io_set.find(f"{{{MODEL}}}{reference_name}")
    if reference is None:
        reference = etree.SubElement(
            io_set,
            f"{{{MODEL}}}{reference_name}",
        )
    reference.text = item_id
    return (
        etree.tostring(root, encoding="unicode"),
        owner.attrib["id"],
        association.attrib["id"],
        item_id,
        external_id,
    )


def _binding_map(document: BpmnProcessDocument) -> dict[tuple[str, str, int], str]:
    identities = [
        (item.native_kind, item.native_key, item.ordinal)
        for item in document.normative_projection_bindings
    ]
    assert len(identities) == len(set(identities))
    return {
        (item.native_kind, item.native_key, item.ordinal): item.occurrence_key
        for item in document.normative_projection_bindings
    }


def _assert_occurrence_binding_contract(
    document: BpmnProcessDocument,
    fixture: _AssociationFixture,
) -> None:
    normative = document.normative_document
    assert normative is not None
    occurrences_by_key = {
        item.key: item for item in normative.occurrences
    }
    occurrences_by_xml_id = {
        item.xml_id: item
        for item in normative.occurrences
        if item.xml_id is not None
    }
    bindings = _binding_map(document)

    io_specification = occurrences_by_xml_id[fixture.io_specification_id]
    io_item = occurrences_by_xml_id[fixture.io_item_id]
    input_set = occurrences_by_xml_id[fixture.input_set_id]
    output_set = occurrences_by_xml_id[fixture.output_set_id]
    association = occurrences_by_xml_id[fixture.association_id]
    io_shape = occurrences_by_xml_id[fixture.io_shape_id]
    association_edge = occurrences_by_xml_id[fixture.association_edge_id]

    assert bindings[("io_specification", fixture.owner_id, 0)] == (
        io_specification.key
    )
    assert bindings[("activity_io", fixture.io_item_id, 0)] == io_item.key
    assert bindings[("node", fixture.io_item_id, 0)] == io_item.key
    assert bindings[("input_set", fixture.owner_id, 0)] == input_set.key
    assert bindings[("output_set", fixture.owner_id, 0)] == output_set.key
    assert bindings[("flow", fixture.association_id, 0)] == association.key

    for native_kind, io_set in (
        ("input_set_ref", input_set),
        ("output_set_ref", output_set),
    ):
        reference_occurrences = [
            occurrences_by_key[key]
            for key in io_set.child_keys
            if occurrences_by_key[key].name.local_name.endswith("Refs")
        ]
        assert reference_occurrences
        assert [
            bindings[(native_kind, fixture.owner_id, ordinal)]
            for ordinal in range(len(reference_occurrences))
        ] == [item.key for item in reference_occurrences]

    association_children = [
        occurrences_by_key[key] for key in association.child_keys
    ]
    source_refs = [
        item for item in association_children
        if item.name.local_name == "sourceRef"
    ]
    target_refs = [
        item for item in association_children
        if item.name.local_name == "targetRef"
    ]
    assert len(source_refs) == len(target_refs) == 1
    assert bindings[
        ("data_association_source_ref", fixture.association_id, 0)
    ] == source_refs[0].key
    assert bindings[
        ("data_association_target_ref", fixture.association_id, 0)
    ] == target_refs[0].key

    shape_children = [
        occurrences_by_key[key] for key in io_shape.child_keys
    ]
    bounds = [
        item for item in shape_children if item.name.local_name == "Bounds"
    ]
    assert len(bounds) == 1
    assert bindings[("shape", fixture.io_item_id, 0)] == io_shape.key
    assert bindings[("bounds", fixture.io_item_id, 0)] == bounds[0].key
    assert bindings[("edge", fixture.association_id, 0)] == (
        association_edge.key
    )

    waypoint_occurrences = [
        occurrences_by_key[key]
        for key in association_edge.child_keys
        if occurrences_by_key[key].name.local_name == "waypoint"
    ]
    assert len(waypoint_occurrences) == len(fixture.waypoints) == 5
    assert [
        bindings[("waypoint", fixture.association_id, ordinal)]
        for ordinal in range(len(waypoint_occurrences))
    ] == [item.key for item in waypoint_occurrences]


def _point_on_bounds(
    point: tuple[float, float],
    bounds: tuple[float, float, float, float],
) -> bool:
    x, y = point
    left, top, width, height = bounds
    right = left + width
    bottom = top + height
    return (
        left <= x <= right
        and top <= y <= bottom
        and (x in {left, right} or y in {top, bottom})
    )


def _remove_io_shape_for_legacy_fallback(
    fixture: _AssociationFixture,
) -> str:
    root = etree.fromstring(fixture.source_xml.encode())
    plane = _one_element(root, f"{{{BPMNDI}}}BPMNPlane")
    io_shape = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNShape",
        attribute="bpmnElement",
        value=fixture.io_item_id,
    )
    plane.remove(io_shape)

    edge = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNEdge",
        attribute="bpmnElement",
        value=fixture.association_id,
    )
    waypoints = edge.findall(f"{{{DI}}}waypoint")
    owner_x, owner_y, owner_width, owner_height = fixture.owner_bounds
    owner_right = owner_x + owner_width
    owner_center_y = owner_y + owner_height / 2
    if fixture.direction == "input":
        # Keep the route orthogonal while terminating on the owner boundary.
        waypoints[-2].attrib["x"] = str(owner_right)
        waypoints[-1].attrib.update({
            "x": str(owner_right),
            "y": str(owner_center_y),
        })
    else:
        waypoints[0].attrib.update({
            "x": str(owner_right),
            "y": str(owner_center_y),
        })
    return etree.tostring(root, encoding="unicode")


def _as_abstract_typed_activity(
    fixture: _AssociationFixture,
) -> str:
    root = etree.fromstring(fixture.source_xml.encode())
    association = _one_element(
        root,
        f"{{{MODEL}}}{fixture.association_local_name}",
        attribute="id",
        value=fixture.association_id,
    )
    owner = association.getparent()
    assert owner is not None
    owner.tag = f"{{{MODEL}}}flowElement"
    owner.attrib[f"{{{XSI}}}type"] = (
        f"bpmn:{fixture.owner_type_local_name}"
    )
    return etree.tostring(root, encoding="unicode")


def _cross_owner_reference_xml(kind: str) -> str:
    fixture = _association_fixture(TASK_INPUT_EVIDENCE_ID)
    root = etree.fromstring(fixture.source_xml.encode())
    core_task = _one_element(
        root,
        f"{{{MODEL}}}task",
        attribute="id",
        value="Task",
    )
    io_specification = etree.SubElement(
        core_task,
        f"{{{MODEL}}}ioSpecification",
        id="CrossIoSpecification",
    )
    etree.SubElement(
        io_specification,
        f"{{{MODEL}}}dataInput",
        id="CrossDataInput",
    )
    cross_input_set = etree.SubElement(
        io_specification,
        f"{{{MODEL}}}inputSet",
        id="CrossInputSet",
    )
    etree.SubElement(
        cross_input_set,
        f"{{{MODEL}}}dataInputRefs",
    ).text = "CrossDataInput"
    etree.SubElement(
        io_specification,
        f"{{{MODEL}}}outputSet",
        id="CrossOutputSet",
    )

    if kind == "set":
        evidence_input_set = _one_element(
            root,
            f"{{{MODEL}}}inputSet",
            attribute="id",
            value=fixture.input_set_id,
        )
        _one_element(
            evidence_input_set,
            f"{{{MODEL}}}dataInputRefs",
        ).text = "CrossDataInput"
    elif kind == "association":
        association = _one_element(
            root,
            f"{{{MODEL}}}dataInputAssociation",
            attribute="id",
            value=fixture.association_id,
        )
        _one_element(
            association,
            f"{{{MODEL}}}targetRef",
        ).text = "CrossDataInput"
    else:  # pragma: no cover - test helper invariant
        raise AssertionError(f"Unknown cross-owner mutation: {kind}")
    return etree.tostring(root, encoding="unicode")


def _io_set_invariant_mutation(
    evidence_id: str,
    mutation: str,
) -> str:
    fixture = _association_fixture(evidence_id)
    root = etree.fromstring(fixture.source_xml.encode())
    io_specification = _one_element(
        root,
        f"{{{MODEL}}}ioSpecification",
        attribute="id",
        value=fixture.io_specification_id,
    )
    input_set = _one_element(
        io_specification,
        f"{{{MODEL}}}inputSet",
        attribute="id",
        value=fixture.input_set_id,
    )
    output_set = _one_element(
        io_specification,
        f"{{{MODEL}}}outputSet",
        attribute="id",
        value=fixture.output_set_id,
    )

    if mutation == "uncovered":
        names = (
            (
                "dataInputRefs",
                "optionalInputRefs",
                "whileExecutingInputRefs",
            )
            if fixture.direction == "input"
            else (
                "dataOutputRefs",
                "optionalOutputRefs",
                "whileExecutingOutputRefs",
            )
        )
        owner_set = input_set if fixture.direction == "input" else output_set
        for local_name in names:
            owner_set.remove(
                _one_element(owner_set, f"{{{MODEL}}}{local_name}")
            )
    elif mutation in {
        "optionalInputRefs",
        "whileExecutingInputRefs",
        "optionalOutputRefs",
        "whileExecutingOutputRefs",
    }:
        item_local_name = (
            "dataInput" if fixture.direction == "input" else "dataOutput"
        )
        second_item_id = f"Uncovered{item_local_name}"
        insertion_index = list(io_specification).index(input_set)
        io_specification.insert(
            insertion_index,
            etree.Element(
                f"{{{MODEL}}}{item_local_name}",
                id=second_item_id,
            ),
        )
        owner_set = input_set if fixture.direction == "input" else output_set
        _one_element(
            owner_set,
            f"{{{MODEL}}}{mutation}",
        ).text = second_item_id
    elif mutation == "missing_output_reciprocal":
        output_set.remove(
            _one_element(output_set, f"{{{MODEL}}}inputSetRefs")
        )
    elif mutation == "missing_input_reciprocal":
        input_set.remove(
            _one_element(input_set, f"{{{MODEL}}}outputSetRefs")
        )
    elif mutation in {"idless_input", "idless_output"}:
        local_name = (
            "dataInput" if mutation == "idless_input" else "dataOutput"
        )
        insertion_index = list(io_specification).index(input_set)
        io_specification.insert(
            insertion_index,
            etree.Element(f"{{{MODEL}}}{local_name}"),
        )
    else:  # pragma: no cover - test helper invariant
        raise AssertionError(f"Unknown IO set mutation: {mutation}")
    return etree.tostring(root, encoding="unicode")


def _multiple_source_transformation_xml() -> str:
    fixture = _association_fixture(TASK_INPUT_EVIDENCE_ID)
    root = etree.fromstring(fixture.source_xml.encode())
    process = _one_element(root, f"{{{MODEL}}}process")
    etree.SubElement(
        process,
        f"{{{MODEL}}}dataObjectReference",
        id="SecondExternalData",
    )
    association = _one_element(
        root,
        f"{{{MODEL}}}dataInputAssociation",
        attribute="id",
        value=fixture.association_id,
    )
    target_ref = _one_element(association, f"{{{MODEL}}}targetRef")
    second_source = etree.Element(f"{{{MODEL}}}sourceRef")
    second_source.text = "SecondExternalData"
    association.insert(list(association).index(target_ref), second_source)
    transformation = etree.Element(
        f"{{{MODEL}}}transformation",
        {"{http://www.w3.org/2001/XMLSchema-instance}type": "bpmn:tFormalExpression"},
        language="urn:feel",
    )
    transformation.text = "first + second"
    target_ref.addnext(transformation)

    plane = _one_element(root, f"{{{BPMNDI}}}BPMNPlane")
    shape = etree.SubElement(
        plane,
        f"{{{BPMNDI}}}BPMNShape",
        id="Shape_SecondExternalData",
        bpmnElement="SecondExternalData",
    )
    etree.SubElement(
        shape,
        f"{{{DC}}}Bounds",
        x="1260",
        y="600",
        width="100",
        height="80",
    )
    edge = _one_element(
        plane,
        f"{{{BPMNDI}}}BPMNEdge",
        attribute="bpmnElement",
        value=fixture.association_id,
    )
    waypoints = edge.findall(f"{{{DI}}}waypoint")
    waypoints[0].attrib.update({"x": "1260", "y": "640"})
    waypoints[1].attrib["y"] = "640"
    return etree.tostring(root, encoding="unicode")


def _item_definition_semantics_xml(
    *,
    matching: bool,
    transformation: bool = False,
    collection_mismatch: bool = False,
) -> str:
    fixture = _association_fixture(TASK_INPUT_EVIDENCE_ID)
    root = etree.fromstring(fixture.source_xml.encode())
    process = _one_element(root, f"{{{MODEL}}}process")
    insertion_index = list(root).index(process)
    source_definition = etree.Element(
        f"{{{MODEL}}}itemDefinition",
        id="SourceItemDefinition",
        isCollection="false",
    )
    target_definition = etree.Element(
        f"{{{MODEL}}}itemDefinition",
        id="TargetItemDefinition",
        isCollection="false",
    )
    root.insert(insertion_index, source_definition)
    root.insert(insertion_index + 1, target_definition)

    external = _one_element(
        root,
        f"{{{MODEL}}}dataObjectReference",
        attribute="id",
        value=fixture.external_id,
    )
    io_item = _one_element(
        root,
        f"{{{MODEL}}}dataInput",
        attribute="id",
        value=fixture.io_item_id,
    )
    external.attrib["itemSubjectRef"] = "SourceItemDefinition"
    io_item.attrib["itemSubjectRef"] = (
        "SourceItemDefinition" if matching else "TargetItemDefinition"
    )
    if collection_mismatch:
        io_item.attrib["isCollection"] = "true"

    if transformation:
        association = _one_element(
            root,
            f"{{{MODEL}}}dataInputAssociation",
            attribute="id",
            value=fixture.association_id,
        )
        target_ref = _one_element(association, f"{{{MODEL}}}targetRef")
        expression = etree.Element(f"{{{MODEL}}}transformation")
        expression.text = "source"
        association.insert(list(association).index(target_ref) + 1, expression)
    return etree.tostring(root, encoding="unicode")


def _idless_io_with_empty_sets_xml(evidence_id: str) -> str:
    fixture = _association_fixture(evidence_id)
    root = etree.fromstring(fixture.emitted_source_xml.encode())
    association = _one_element(
        root,
        f"{{{MODEL}}}{fixture.association_local_name}",
        attribute="id",
        value=fixture.association_id,
    )
    owner = association.getparent()
    assert owner is not None
    owner.remove(association)
    io_item = _one_element(
        owner,
        f"{{{MODEL}}}{'dataInput' if fixture.direction == 'input' else 'dataOutput'}",
        attribute="id",
        value=fixture.io_item_id,
    )
    del io_item.attrib["id"]

    plane = _one_element(root, f"{{{BPMNDI}}}BPMNPlane")
    plane.remove(_one_element(
        plane,
        f"{{{BPMNDI}}}BPMNShape",
        attribute="bpmnElement",
        value=fixture.io_item_id,
    ))
    plane.remove(_one_element(
        plane,
        f"{{{BPMNDI}}}BPMNEdge",
        attribute="bpmnElement",
        value=fixture.association_id,
    ))
    return etree.tostring(root, encoding="unicode")


def test_diagnostic_lane_exposes_exact_12_by_2_association_matrix() -> None:
    rows = [
        item
        for item in lane.exact_target_rows()
        if _local_name(item.element_qname) in {
            "dataInputAssociation",
            "dataOutputAssociation",
        }
    ]

    assert tuple(item.evidence.evidence_id for item in rows) == (
        ASSOCIATION_EVIDENCE_IDS
    )
    assert lane._sha256(ASSOCIATION_EVIDENCE_IDS) == (
        "57bbe50787f99f742539ed2cfefa9254caf53d5413d7f3cd5ca61580cf98cc3e"
    )
    assert len(SUPPORTED_ASSOCIATION_EVIDENCE_IDS) == 18
    assert lane._sha256(SUPPORTED_ASSOCIATION_EVIDENCE_IDS) == (
        "84a93baa5d1d2a970d06a2a3eacffcf857e6756e8f5527003d10b5692320b61a"
    )
    assert len(EMBEDDED_SUBPROCESS_ASSOCIATION_EVIDENCE_IDS) == 6
    assert lane._sha256(EMBEDDED_SUBPROCESS_ASSOCIATION_EVIDENCE_IDS) == (
        "869ad78fca587426215914f1f81ffa62cd1337a13ecf0e4f43a3c24a95e62e03"
    )
    assert Counter(
        (
            _local_name(item.owner_type_qname),
            _local_name(item.element_qname),
        )
        for item in rows
    ) == Counter({
        (owner, association): 1
        for owner in lane.CONCRETE_ACTIVITY_TYPE_LOCAL_NAMES
        for association in (
            "dataInputAssociation",
            "dataOutputAssociation",
        )
    })
    assert {
        evidence_id for evidence_id, *_rest in EVENT_PROJECTION_RESIDUAL_CASES
    }.isdisjoint(lane.EXPECTED_TARGET_EVIDENCE_IDS)
    assert SEMANTIC_RULE_REGISTRY_SHA256 == (
        EXPECTED_SEMANTIC_RULE_REGISTRY_SHA256
    )
    assert embedded_subprocess_direct_io_rule().child_element_qnames == tuple(
        sorted({
            f"{{{MODEL}}}ioSpecification",
            f"{{{MODEL}}}dataInputAssociation",
            f"{{{MODEL}}}dataOutputAssociation",
        })
    )


@pytest.mark.parametrize(
    "evidence_id",
    SUPPORTED_ASSOCIATION_EVIDENCE_IDS,
    ids=lambda value: value.rsplit("-", 1)[-1],
)
def test_all_emitted_activity_associations_with_complete_sets_preview_as_shaped_itemaware_nodes(
    evidence_id: str,
) -> None:
    fixture = _association_fixture(evidence_id)
    assert fixture.emission_state == "xsd_valid_target_bound"
    assert len(fixture.emitted_source_sha256) == 64
    source_root = etree.fromstring(fixture.source_xml.encode())
    input_set = _one_element(
        source_root,
        f"{{{MODEL}}}inputSet",
        attribute="id",
        value=fixture.input_set_id,
    )
    output_set = _one_element(
        source_root,
        f"{{{MODEL}}}outputSet",
        attribute="id",
        value=fixture.output_set_id,
    )
    assert _one_element(
        input_set,
        f"{{{MODEL}}}outputSetRefs",
    ).text == fixture.output_set_id
    assert _one_element(
        output_set,
        f"{{{MODEL}}}inputSetRefs",
    ).text == fixture.input_set_id
    primary_prefix = "Input" if fixture.direction == "input" else "Output"
    primary_set = input_set if fixture.direction == "input" else output_set
    for prefix in ("data", "optional", "whileExecuting"):
        reference = _one_element(
            primary_set,
            f"{{{MODEL}}}{prefix}{primary_prefix}Refs",
        )
        assert (reference.text or "").strip() == fixture.io_item_id

    preview = preview_bpmn_xml_import(fixture.source_xml)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert preview["validation_report"]["parse_error"] is None
    for report_name in (
        "source_xml",
        "semantic",
        "projected_canvas",
        "canonical_xml",
    ):
        assert preview["validation_report"][report_name]["valid"] is True
    assert preview["canonical_xml"] is not None

    semantic = preview["semantic_document"]
    diagram = preview["diagram"]
    assert semantic is not None and diagram is not None
    nodes = {item["key"]: item for item in semantic["nodes"]}
    flows = {item["key"]: item for item in semantic["flows"]}
    shapes = {
        item["key"]: item
        for item in diagram["shapes"]
        if item["shape_kind"] == "element"
    }
    edges = {item["key"]: item for item in diagram["edges"]}

    io_node = nodes[fixture.io_item_id]
    owner_node = nodes[fixture.owner_id]
    external_node = nodes[fixture.external_id]
    assert io_node["node_type"] == (
        "bpmnDataInput"
        if fixture.direction == "input"
        else "bpmnDataOutput"
    )
    assert io_node["io_owner_key"] == fixture.owner_id
    assert external_node["node_type"] == "bpmnDataObject"
    assert external_node["io_owner_key"] is None
    assert owner_node["node_type"] in {"bpmnTask", "bpmnCallActivity"}

    association = flows[fixture.association_id]
    assert association["flow_kind"] == f"data_{fixture.direction}"
    assert association["source_key"] == fixture.source_ref_id
    assert association["target_key"] == fixture.target_ref_id
    assert association["activity_item_key"] == fixture.io_item_id
    assert fixture.io_item_id not in {fixture.owner_id, fixture.external_id}

    io_shape = shapes[fixture.io_item_id]
    owner_shape = shapes[fixture.owner_id]
    external_shape = shapes[fixture.external_id]
    assert (
        io_shape["x"],
        io_shape["y"],
        io_shape["width"],
        io_shape["height"],
    ) == fixture.io_bounds
    assert io_shape["parent_key"] == owner_shape["parent_key"]
    assert io_node["parent_subprocess_key"] == (
        owner_node["parent_subprocess_key"]
    )

    edge = edges[fixture.association_id]
    preview_waypoints = (
        (edge["source_point"]["x"], edge["source_point"]["y"]),
        *tuple((item["x"], item["y"]) for item in edge["waypoints"]),
        (edge["target_point"]["x"], edge["target_point"]["y"]),
    )
    assert preview_waypoints == fixture.waypoints
    expected_source_bounds = (
        fixture.io_bounds
        if fixture.source_ref_id == fixture.io_item_id
        else fixture.external_bounds
    )
    expected_target_bounds = (
        fixture.io_bounds
        if fixture.target_ref_id == fixture.io_item_id
        else fixture.external_bounds
    )
    assert _point_on_bounds(fixture.waypoints[0], expected_source_bounds)
    assert _point_on_bounds(fixture.waypoints[-1], expected_target_bounds)
    assert (
        external_shape["x"],
        external_shape["y"],
        external_shape["width"],
        external_shape["height"],
    ) == fixture.external_bounds

    source_document = parse_standard_bpmn_document(fixture.source_xml)
    canonical_document = parse_standard_bpmn_document(
        preview["canonical_xml"]
    )
    assert source_document.normative_document is not None
    assert canonical_document.normative_document is not None
    _assert_occurrence_binding_contract(source_document, fixture)
    _assert_occurrence_binding_contract(canonical_document, fixture)
    assert normative_graph_equivalent(
        source_document.normative_document,
        canonical_document.normative_document,
    )
    assert normative_native_projection_equivalent(
        source_document,
        canonical_document,
    )
    assert _binding_map(source_document) == _binding_map(canonical_document)
    reprojected = project_bpmn_normative_document(
        canonical_document.normative_document
    )
    assert normative_native_projection_equivalent(
        canonical_document,
        reprojected.document,
    )
    assert _binding_map(canonical_document) == _binding_map(
        reprojected.document
    )


@pytest.mark.parametrize(
    "evidence_id",
    EMBEDDED_SUBPROCESS_ASSOCIATION_EVIDENCE_IDS,
    ids=lambda value: value.rsplit("-", 1)[-1],
)
def test_embedded_subprocess_activity_associations_are_semantically_forbidden(
    evidence_id: str,
) -> None:
    fixture = _association_fixture(evidence_id)
    assert fixture.owner_type_local_name in {
        "tAdHocSubProcess", "tSubProcess", "tTransaction",
    }

    preview = preview_bpmn_xml_import(fixture.source_xml)

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert preview["blocker_codes"] == [
        "xml_embedded_subprocess_direct_io_forbidden"
    ]
    assert preview["validation_report"]["parse_error"] is None
    assert preview["semantic_document"] is None
    assert preview["canonical_xml"] is None
    raw_result = validate_bpmn_xml(fixture.source_xml)
    io_specification_findings = [
        item
        for item in raw_result.report.findings
        if item.code == "xml_embedded_subprocess_direct_io_forbidden"
        and f"xml:{fixture.io_specification_id}" in item.element_refs
    ]
    assert len(io_specification_findings) == 1
    assert f"xml:{fixture.owner_id}" in io_specification_findings[0].element_refs
    association_findings = [
        item
        for item in raw_result.report.findings
        if item.code == "xml_embedded_subprocess_direct_io_forbidden"
        and f"xml:{fixture.association_id}" in item.element_refs
    ]
    assert len(association_findings) == 1
    assert f"xml:{fixture.owner_id}" in association_findings[0].element_refs
    rule_id = embedded_subprocess_direct_io_rule().rule_id
    assert io_specification_findings[0].data["normative_rule_id"] == rule_id
    assert association_findings[0].data["normative_rule_id"] == rule_id
    abstract_result = validate_bpmn_xml(
        _as_abstract_typed_activity(fixture)
    )
    assert "normative_xsd_validation_failed" not in {
        item.code for item in abstract_result.report.findings
    }
    abstract_io_specification_findings = [
        item
        for item in abstract_result.report.findings
        if item.code == "xml_embedded_subprocess_direct_io_forbidden"
        and f"xml:{fixture.io_specification_id}" in item.element_refs
    ]
    assert len(abstract_io_specification_findings) == 1
    assert f"xml:{fixture.owner_id}" in abstract_io_specification_findings[0].element_refs
    assert abstract_io_specification_findings[0].data[
        "normative_rule_id"
    ] == rule_id
    abstract_association_findings = [
        item
        for item in abstract_result.report.findings
        if item.code == "xml_embedded_subprocess_direct_io_forbidden"
        and f"xml:{fixture.association_id}" in item.element_refs
    ]
    assert len(abstract_association_findings) == 1
    assert abstract_association_findings[0].data[
        "normative_rule_id"
    ] == rule_id
    with pytest.raises(
        BpmnXmlCodecError,
        match="Embedded SubProcess, AdHocSubProcess, and Transaction",
    ):
        parse_standard_bpmn_document(fixture.source_xml)


@pytest.mark.parametrize(
    "evidence_id",
    (
        CALL_ACTIVITY_INPUT_EVIDENCE_ID,
        CALL_ACTIVITY_OUTPUT_EVIDENCE_ID,
    ),
    ids=("input", "output"),
)
def test_call_activity_associations_preserve_called_element_omission(
    evidence_id: str,
) -> None:
    fixture = _association_fixture(evidence_id)
    source_root = etree.fromstring(fixture.source_xml.encode())
    source_call = _one_element(
        source_root,
        f"{{{MODEL}}}callActivity",
        attribute="id",
        value=fixture.owner_id,
    )
    assert "calledElement" not in source_call.attrib

    preview = preview_bpmn_xml_import(fixture.source_xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    owner = next(
        item
        for item in preview["semantic_document"]["nodes"]
        if item["key"] == fixture.owner_id
    )
    assert owner["node_type"] == "bpmnCallActivity"
    assert owner["called_element"] is None
    canonical_root = etree.fromstring(preview["canonical_xml"].encode())
    canonical_call = _one_element(
        canonical_root,
        f"{{{MODEL}}}callActivity",
        attribute="id",
        value=fixture.owner_id,
    )
    assert "calledElement" not in canonical_call.attrib


def test_called_call_activity_io_remains_fail_closed_until_callable_parity_is_proven() -> None:
    fixture = _association_fixture(CALL_ACTIVITY_INPUT_EVIDENCE_ID)
    root = etree.fromstring(fixture.source_xml.encode())
    process = _one_element(root, f"{{{MODEL}}}process")
    call_activity = _one_element(
        root,
        f"{{{MODEL}}}callActivity",
        attribute="id",
        value=fixture.owner_id,
    )
    call_activity.attrib["calledElement"] = process.attrib["id"]
    source = etree.tostring(root, encoding="unicode")

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert "xml_call_activity_io_callable_match_unverified" in (
        preview["blocker_codes"]
    )
    assert preview["validation_report"]["parse_error"] is None
    with pytest.raises(
        BpmnXmlCodecError,
        match="exact structural comparison",
    ):
        parse_standard_bpmn_document(source)

    call_activity.tag = f"{{{MODEL}}}flowElement"
    call_activity.attrib[f"{{{XSI}}}type"] = "bpmn:tCallActivity"
    abstract_source = etree.tostring(root, encoding="unicode")
    abstract_result = validate_bpmn_xml(abstract_source)
    assert "normative_xsd_validation_failed" not in {
        item.code for item in abstract_result.report.findings
    }
    assert "xml_call_activity_io_callable_match_unverified" in {
        item.code for item in abstract_result.report.findings
    }


@pytest.mark.parametrize(
    "evidence_id",
    (TASK_INPUT_EVIDENCE_ID, TASK_OUTPUT_EVIDENCE_ID),
    ids=("input", "output"),
)
def test_unshaped_activity_io_uses_legacy_activity_endpoint_fallback(
    evidence_id: str,
) -> None:
    fixture = _association_fixture(evidence_id)
    source = _remove_io_shape_for_legacy_fallback(fixture)

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    semantic = preview["semantic_document"]
    nodes = {item["key"]: item for item in semantic["nodes"]}
    flow = next(
        item for item in semantic["flows"]
        if item["key"] == fixture.association_id
    )
    assert fixture.io_item_id not in nodes
    assert flow["activity_item_key"] == fixture.io_item_id
    if fixture.direction == "input":
        assert (flow["source_key"], flow["target_key"]) == (
            fixture.external_id,
            fixture.owner_id,
        )
    else:
        assert (flow["source_key"], flow["target_key"]) == (
            fixture.owner_id,
            fixture.external_id,
        )

    document = parse_standard_bpmn_document(source)
    bindings = _binding_map(document)
    assert ("activity_io", fixture.io_item_id, 0) in bindings
    assert ("node", fixture.io_item_id, 0) not in bindings
    assert ("shape", fixture.io_item_id, 0) not in bindings
    assert ("bounds", fixture.io_item_id, 0) not in bindings
    canonical_root = etree.fromstring(preview["canonical_xml"].encode())
    item_shapes = [
        item for item in canonical_root.iter(f"{{{BPMNDI}}}BPMNShape")
        if item.attrib.get("bpmnElement") == fixture.io_item_id
    ]
    assert item_shapes == []
    second_preview = preview_bpmn_xml_import(preview["canonical_xml"])
    assert second_preview["supported_for_commit"] is True
    second_document = parse_standard_bpmn_document(
        second_preview["canonical_xml"]
    )
    assert document.normative_document is not None
    assert second_document.normative_document is not None
    assert normative_graph_equivalent(
        document.normative_document,
        second_document.normative_document,
    )
    assert normative_native_projection_equivalent(
        document,
        second_document,
    )


@pytest.mark.parametrize(
    "evidence_id",
    (TASK_INPUT_EVIDENCE_ID, TASK_OUTPUT_EVIDENCE_ID),
    ids=("input", "output"),
)
def test_raw_emitter_primary_set_refs_are_semantic_positives(
    evidence_id: str,
) -> None:
    fixture = _association_fixture(evidence_id)

    preview = preview_bpmn_xml_import(fixture.emitted_source_xml)

    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert preview["validation_report"]["parse_error"] is None


@pytest.mark.parametrize(
    "evidence_id",
    (TASK_INPUT_EVIDENCE_ID, TASK_OUTPUT_EVIDENCE_ID),
    ids=("input", "output"),
)
def test_io_item_not_covered_by_a_primary_set_fails_closed(
    evidence_id: str,
) -> None:
    fixture = _association_fixture(evidence_id)

    preview = preview_bpmn_xml_import(
        _io_set_invariant_mutation(evidence_id, "uncovered")
    )

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    expected_code = (
        "xml_io_data_input_not_in_input_set"
        if fixture.direction == "input"
        else "xml_io_data_output_not_in_output_set"
    )
    assert preview["blocker_codes"] == [expected_code]
    assert preview["validation_report"]["parse_error"] is None


@pytest.mark.parametrize(
    ("evidence_id", "mutation", "expected_code"),
    (
        (
            TASK_INPUT_EVIDENCE_ID,
            "idless_input",
            "xml_io_data_input_not_in_input_set",
        ),
        (
            TASK_OUTPUT_EVIDENCE_ID,
            "idless_output",
            "xml_io_data_output_not_in_output_set",
        ),
    ),
    ids=("input", "output"),
)
def test_idless_io_items_cannot_bypass_primary_set_coverage(
    evidence_id: str,
    mutation: str,
    expected_code: str,
) -> None:
    preview = preview_bpmn_xml_import(
        _io_set_invariant_mutation(evidence_id, mutation)
    )

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert expected_code in preview["blocker_codes"]
    assert preview["validation_report"]["parse_error"] is None


@pytest.mark.parametrize(
    ("evidence_id", "reference_local_name"),
    (
        (TASK_INPUT_EVIDENCE_ID, "optionalInputRefs"),
        (TASK_INPUT_EVIDENCE_ID, "whileExecutingInputRefs"),
        (TASK_OUTPUT_EVIDENCE_ID, "optionalOutputRefs"),
        (TASK_OUTPUT_EVIDENCE_ID, "whileExecutingOutputRefs"),
    ),
    ids=(
        "optional-input",
        "while-input",
        "optional-output",
        "while-output",
    ),
)
def test_optional_and_while_io_refs_must_be_primary_set_members(
    evidence_id: str,
    reference_local_name: str,
) -> None:
    preview = preview_bpmn_xml_import(
        _io_set_invariant_mutation(evidence_id, reference_local_name)
    )

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    expected_code = {
        "optionalInputRefs": "xml_io_optional_input_not_primary",
        "whileExecutingInputRefs": (
            "xml_io_while_executing_input_not_primary"
        ),
        "optionalOutputRefs": "xml_io_optional_output_not_primary",
        "whileExecutingOutputRefs": (
            "xml_io_while_executing_output_not_primary"
        ),
    }[reference_local_name]
    assert expected_code in preview["blocker_codes"]
    assert preview["validation_report"]["parse_error"] is None


@pytest.mark.parametrize(
    "mutation",
    ("missing_output_reciprocal", "missing_input_reciprocal"),
    ids=("input-to-output-only", "output-to-input-only"),
)
def test_input_output_set_cross_references_must_be_reciprocal(
    mutation: str,
) -> None:
    preview = preview_bpmn_xml_import(
        _io_set_invariant_mutation(TASK_INPUT_EVIDENCE_ID, mutation)
    )

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert preview["blocker_codes"] == [
        "xml_io_set_cross_reference_not_reciprocal"
    ]
    assert preview["validation_report"]["parse_error"] is None


def test_multiple_source_transformation_remains_an_explicit_import_boundary() -> None:
    preview = preview_bpmn_xml_import(
        _multiple_source_transformation_xml()
    )

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is False
    assert preview["blocker_codes"] == ["bpmn_import_not_lossless"]
    assert "requires one distinct source endpoint" in (
        preview["validation_report"]["parse_error"] or ""
    )


def test_data_association_matching_item_definitions_validate() -> None:
    result = validate_bpmn_xml(
        _item_definition_semantics_xml(matching=True),
        normative_authority=True,
    )

    assert result.xsd_validation_performed is True
    assert "normative_xsd_validation_failed" not in {
        item.code for item in result.report.findings
    }
    assert result.report.valid is True, [
        item.model_dump(mode="json") for item in result.report.findings
    ]


def test_data_association_item_definition_mismatch_requires_transformation() -> None:
    result = validate_bpmn_xml(
        _item_definition_semantics_xml(matching=False),
        normative_authority=True,
    )

    assert result.xsd_validation_performed is True
    assert "normative_xsd_validation_failed" not in {
        item.code for item in result.report.findings
    }
    assert result.report.valid is False
    assert "xml_data_association_item_definition_mismatch" in {
        item.code for item in result.report.findings
    }


def test_data_association_transformation_allows_item_definition_conversion() -> None:
    result = validate_bpmn_xml(
        _item_definition_semantics_xml(
            matching=False,
            transformation=True,
        ),
        normative_authority=True,
    )

    assert result.xsd_validation_performed is True
    assert "normative_xsd_validation_failed" not in {
        item.code for item in result.report.findings
    }
    assert "xml_data_association_item_definition_mismatch" not in {
        item.code for item in result.report.findings
    }
    assert result.report.valid is True, [
        item.model_dump(mode="json") for item in result.report.findings
    ]


def test_activity_io_collection_matches_referenced_item_definition() -> None:
    result = validate_bpmn_xml(
        _item_definition_semantics_xml(
            matching=True,
            collection_mismatch=True,
        ),
        normative_authority=True,
    )

    assert result.xsd_validation_performed is True
    assert "normative_xsd_validation_failed" not in {
        item.code for item in result.report.findings
    }
    assert result.report.valid is False
    assert "xml_activity_io_item_definition_collection_mismatch" in {
        item.code for item in result.report.findings
    }


@pytest.mark.parametrize(
    (
        "evidence_id",
        "owner_type_local_name",
        "association_local_name",
    ),
    SUPPORTED_EVENT_ASSOCIATION_CASES,
    ids=lambda value: value.rsplit("-", 1)[-1],
)
def test_depicted_event_owned_data_associations_project_to_real_io_nodes(
    evidence_id: str,
    owner_type_local_name: str,
    association_local_name: str,
) -> None:
    row, _emission = _emit_exact_row(evidence_id)
    assert _local_name(row.owner_type_qname) == owner_type_local_name
    assert _local_name(row.element_qname) == association_local_name
    source, owner_id, association_id, item_id, external_id = (
        _event_association_source(evidence_id)
    )
    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview[
        "validation_report"
    ]
    assert preview["blocker_codes"] == []
    semantic = preview["semantic_document"]
    assert semantic is not None
    nodes = {item["key"]: item for item in semantic["nodes"]}
    flow = next(
        item for item in semantic["flows"]
        if item["key"] == association_id
    )
    assert nodes[item_id]["io_owner_key"] == owner_id
    assert flow["activity_item_key"] == item_id
    if association_local_name == "dataInputAssociation":
        assert nodes[item_id]["node_type"] == "bpmnDataInput"
        assert (flow["source_key"], flow["target_key"]) == (
            external_id,
            item_id,
        )
    else:
        assert nodes[item_id]["node_type"] == "bpmnDataOutput"
        assert (flow["source_key"], flow["target_key"]) == (
            item_id,
            external_id,
        )
    parsed = parse_standard_bpmn_document(source)
    canonical = parse_standard_bpmn_document(preview["canonical_xml"])
    assert normative_native_projection_equivalent(parsed, canonical)
    assert _binding_map(parsed) == _binding_map(canonical)


@pytest.mark.parametrize(
    ("owner_mutation", "expected_codes"),
    (
        ("missing_metadata", {"data_input_association_endpoints"}),
        (
            "missing_owner",
            {
                "activity_io_owner_invalid",
                "data_input_association_endpoints",
            },
        ),
        (
            "wrong_owner_kind",
            {
                "activity_io_owner_invalid",
                "data_input_association_endpoints",
            },
        ),
    ),
)
def test_invalid_io_owner_metadata_returns_findings_without_crashing(
    owner_mutation: str,
    expected_codes: set[str],
) -> None:
    fixture = _association_fixture(TASK_INPUT_EVIDENCE_ID)
    document = parse_standard_bpmn_document(fixture.source_xml)
    io_node = next(
        item for item in document.nodes if item.key == fixture.io_item_id
    )
    if owner_mutation == "missing_metadata":
        io_owner_key = None
    elif owner_mutation == "missing_owner":
        io_owner_key = "missing-activity-owner"
    else:
        io_owner_key = fixture.external_id
    mutated_nodes = [
        item.model_copy(update={"io_owner_key": io_owner_key})
        if item.key == io_node.key
        else item
        for item in document.nodes
    ]
    mutated = document.model_copy(
        update={"nodes": mutated_nodes},
        deep=True,
    )

    report = validate_document(mutated)

    assert report.valid is False
    error_codes = {
        item.code for item in report.findings if item.severity == "error"
    }
    assert expected_codes <= error_codes


@pytest.mark.parametrize(
    ("mutation", "expected_blocker"),
    (
        (
            "set",
            "xml_io_set_reference_owner_mismatch",
        ),
        (
            "association",
            "xml_data_association_itemaware_invalid",
        ),
    ),
)
def test_cross_owner_set_and_association_references_fail_closed(
    mutation: str,
    expected_blocker: str,
) -> None:
    preview = preview_bpmn_xml_import(_cross_owner_reference_xml(mutation))

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert expected_blocker in preview["blocker_codes"]
    assert preview["validation_report"]["parse_error"] is None


def _geometry_contains(outer: Any, inner: Any) -> bool:
    return (
        inner.x >= outer.x
        and inner.y >= outer.y
        and inner.x + inner.width <= outer.x + outer.width
        and inner.y + inner.height <= outer.y + outer.height
    )


def _geometry_overlaps(first: Any, second: Any) -> bool:
    return (
        max(first.x, second.x) < min(
            first.x + first.width,
            second.x + second.width,
        )
        and max(first.y, second.y) < min(
            first.y + first.height,
            second.y + second.height,
        )
    )


@pytest.mark.parametrize(
    ("owner_node_type", "containing_subprocess_key"),
    (
        ("bpmnTask", None),
        ("bpmnCallActivity", None),
        ("bpmnTask", "container"),
    ),
    ids=("task", "call-activity", "task-in-expanded-subprocess"),
)
def test_typed_author_activity_io_mixed_height_geometry_is_non_overlapping(
    owner_node_type: str,
    containing_subprocess_key: str | None,
) -> None:
    document = BpmnProcessDocument.model_validate({
        "process": {
            "key": "process",
            "name": "Typed Activity IO",
            "process_element_id": "Process_TypedActivityIo",
            "primary_participant_id": "Participant_TypedActivityIo",
            "primary_participant_name": "Typed Activity IO participant",
            "minimum_width": 900,
            "minimum_height": 400,
        },
        "nodes": ([{
            "key": "container",
            "node_type": "bpmnSubProcess",
            "name": "Containing subprocess",
            "rank": 0,
        }] if containing_subprocess_key else []) + [
            {
                "key": "activity",
                "node_type": owner_node_type,
                "name": "Activity owner",
                "parent_subprocess_key": containing_subprocess_key,
                "rank": 0,
            },
            {
                "key": "external",
                "node_type": "bpmnDataObject",
                "name": "External data",
                "parent_subprocess_key": containing_subprocess_key,
                "rank": 0,
            },
            {
                "key": "owned-input",
                "node_type": "bpmnDataInput",
                "name": "Owned input",
                "io_owner_key": "activity",
                "parent_subprocess_key": containing_subprocess_key,
                "rank": 0,
            },
            {
                "key": "owned-output",
                "node_type": "bpmnDataOutput",
                "name": "Owned output",
                "io_owner_key": "activity",
                "parent_subprocess_key": containing_subprocess_key,
                "rank": 0,
            },
        ],
        "flows": [
            {
                "key": "input-association",
                "source_key": "external",
                "target_key": "owned-input",
                "flow_kind": "data_input",
                "activity_item_key": "owned-input",
            },
            {
                "key": "output-association",
                "source_key": "owned-output",
                "target_key": "external",
                "flow_kind": "data_output",
                "activity_item_key": "owned-output",
            },
        ],
        "lane_inference": {"enabled": False},
    })
    semantic_report = validate_document(document)
    assert semantic_report.valid is True, [
        item.model_dump(mode="json")
        for item in semantic_report.findings
        if item.severity == "error"
    ]

    layout = layout_document(document)
    content_keys = {
        "activity",
        "external",
        "owned-input",
        "owned-output",
    }
    assert {
        layout.nodes[key].height for key in content_keys
    } >= {90.0, 120.0}
    by_parent: dict[str, list[Any]] = {}
    for key in sorted(content_keys):
        geometry = layout.nodes[key]
        assert geometry.parent_key is not None
        by_parent.setdefault(geometry.parent_key, []).append(geometry)
    for siblings in by_parent.values():
        for index, first in enumerate(siblings):
            for second in siblings[index + 1:]:
                assert not _geometry_overlaps(first, second)

    process_geometry = layout.nodes[document.process.key]
    participant_geometry = layout.participants[document.process.key]
    assert _geometry_contains(process_geometry, participant_geometry)
    for key in content_keys:
        assert _geometry_contains(process_geometry, layout.nodes[key])
        assert _geometry_contains(participant_geometry, layout.nodes[key])
    if containing_subprocess_key:
        for key in content_keys:
            assert layout.nodes[key].parent_key == containing_subprocess_key
            assert _geometry_contains(
                layout.nodes[containing_subprocess_key],
                layout.nodes[key],
            )

    projected_report = validate_projected_canvas_state(document)
    assert projected_report.valid is True, [
        item.model_dump(mode="json")
        for item in projected_report.findings
        if item.severity == "error"
    ]
    canonical = serialize_bpmn_document(document, layout)
    xml_result = validate_bpmn_xml(canonical.xml)
    assert xml_result.report.valid is True, [
        item.model_dump(mode="json")
        for item in xml_result.report.findings
        if item.severity == "error"
    ]


@pytest.mark.parametrize(
    ("is_ad_hoc", "is_transaction"),
    ((False, False), (True, False), (False, True)),
    ids=("subprocess", "ad-hoc-subprocess", "transaction"),
)
def test_typed_embedded_subprocess_direct_io_is_semantically_forbidden(
    is_ad_hoc: bool,
    is_transaction: bool,
) -> None:
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "process", "name": "Forbidden IO"},
        "nodes": [
            {
                "key": "owner",
                "node_type": "bpmnSubProcess",
                "name": "Embedded subprocess",
                "is_ad_hoc": is_ad_hoc,
                "is_transaction": is_transaction,
            },
            {
                "key": "external",
                "node_type": "bpmnDataObject",
                "name": "External data",
            },
            {
                "key": "owned-input",
                "node_type": "bpmnDataInput",
                "name": "Forbidden input",
                "io_owner_key": "owner",
            },
        ],
        "flows": [{
            "key": "input-association",
            "source_key": "external",
            "target_key": "owned-input",
            "flow_kind": "data_input",
            "activity_item_key": "owned-input",
        }],
        "lane_inference": {"enabled": False},
    })

    report = validate_document(document)

    assert report.valid is False
    assert "activity_io_embedded_subprocess_forbidden" in {
        item.code for item in report.findings if item.severity == "error"
    }
    rule_findings = [
        item for item in report.findings
        if item.code == "activity_io_embedded_subprocess_forbidden"
    ]
    assert all(
        item.data.get("normative_rule_id")
        == embedded_subprocess_direct_io_rule().rule_id
        for item in rule_findings
    )


def test_lane_and_unlaned_activity_io_use_separate_primary_and_pool_bands() -> None:
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "process", "name": "Mixed participant bands"},
        "pools": [{"key": "vendor", "name": "Vendor"}],
        "lanes": [
            {"key": "primary-lane", "name": "Primary lane"},
            {
                "key": "vendor-lane",
                "name": "Vendor lane",
                "pool_key": "vendor",
            },
        ],
        "nodes": [
            {
                "key": "primary-lane-task",
                "node_type": "bpmnTask",
                "name": "Primary lane work",
                "lane_key": "primary-lane",
            },
            {
                "key": "primary-owner",
                "node_type": "bpmnTask",
                "name": "Primary IO owner",
            },
            {
                "key": "primary-data",
                "node_type": "bpmnDataObject",
                "name": "Primary external data",
            },
            {
                "key": "primary-input",
                "node_type": "bpmnDataInput",
                "name": "Primary input",
                "io_owner_key": "primary-owner",
            },
            {
                "key": "primary-output",
                "node_type": "bpmnDataOutput",
                "name": "Primary output",
                "io_owner_key": "primary-owner",
            },
            {
                "key": "vendor-lane-task",
                "node_type": "bpmnTask",
                "name": "Vendor lane work",
                "lane_key": "vendor-lane",
                "pool_key": "vendor",
            },
            {
                "key": "vendor-owner",
                "node_type": "bpmnTask",
                "name": "Vendor IO owner",
                "pool_key": "vendor",
            },
            {
                "key": "vendor-data",
                "node_type": "bpmnDataObject",
                "name": "Vendor external data",
                "pool_key": "vendor",
            },
            {
                "key": "vendor-input",
                "node_type": "bpmnDataInput",
                "name": "Vendor input",
                "pool_key": "vendor",
                "io_owner_key": "vendor-owner",
            },
            {
                "key": "vendor-output",
                "node_type": "bpmnDataOutput",
                "name": "Vendor output",
                "pool_key": "vendor",
                "io_owner_key": "vendor-owner",
            },
        ],
        "flows": [
            {
                "key": "primary-in",
                "source_key": "primary-data",
                "target_key": "primary-input",
                "flow_kind": "data_input",
                "activity_item_key": "primary-input",
            },
            {
                "key": "primary-out",
                "source_key": "primary-output",
                "target_key": "primary-data",
                "flow_kind": "data_output",
                "activity_item_key": "primary-output",
            },
            {
                "key": "vendor-in",
                "source_key": "vendor-data",
                "target_key": "vendor-input",
                "flow_kind": "data_input",
                "activity_item_key": "vendor-input",
            },
            {
                "key": "vendor-out",
                "source_key": "vendor-output",
                "target_key": "vendor-data",
                "flow_kind": "data_output",
                "activity_item_key": "vendor-output",
            },
        ],
        "lane_inference": {"enabled": False},
    })

    assert validate_document(document).valid is True
    layout = layout_document(document)
    process_geometry = layout.nodes[document.process.key]
    participant_cases = (
        (
            "process",
            "primary-lane",
            {
                "primary-owner", "primary-data",
                "primary-input", "primary-output",
            },
        ),
        (
            "vendor",
            "vendor-lane",
            {
                "vendor-owner", "vendor-data",
                "vendor-input", "vendor-output",
            },
        ),
    )
    for participant_key, lane_key, unlaned_keys in participant_cases:
        participant = layout.participants[participant_key]
        lane = layout.nodes[lane_key]
        assert lane.y + lane.height <= min(
            layout.nodes[key].y for key in unlaned_keys
        )
        assert _geometry_contains(process_geometry, participant)
        for key in unlaned_keys:
            assert _geometry_contains(participant, layout.nodes[key])
        ordered = [layout.nodes[key] for key in sorted(unlaned_keys)]
        for index, first in enumerate(ordered):
            for second in ordered[index + 1:]:
                assert not _geometry_overlaps(first, second)

    projected = validate_projected_canvas_state(document)
    assert projected.valid is True, [
        item.model_dump(mode="json")
        for item in projected.findings
        if item.severity == "error"
    ]
    canonical = serialize_bpmn_document(document, layout)
    xml_result = validate_bpmn_xml(canonical.xml)
    assert xml_result.report.valid is True, [
        item.model_dump(mode="json")
        for item in xml_result.report.findings
        if item.severity == "error"
    ]


async def test_activity_io_commit_reload_and_current_version_exports_keep_canvas_endpoints() -> None:
    fixture = _association_fixture(CALL_ACTIVITY_INPUT_EVIDENCE_ID)
    preview = preview_bpmn_xml_import(fixture.source_xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]

    async with SessionLocal() as session:
        user = User(
            email="activity-io-import@example.com",
            display_name="Activity IO importer",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Activity IO import workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Activity IO import project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Activity IO import board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()
        project_id = project.id
        user_id = user.id
        board_id = board.id

        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": fixture.source_xml,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])

    # Reopen the transaction to prove reconstruction from persisted rows, not
    # from the objects used during commit.
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, definition_id)
        version = await session.get(ProjectVersion, version_id)
        assert definition is not None and version is not None
        stored = BpmnProcessDocument.model_validate(
            definition.semantic_document
        )
        assert stored.normative_document is not None
        authoritative = project_bpmn_normative_document(
            stored.normative_document
        )
        assert normative_native_projection_equivalent(
            stored,
            authoritative.document,
        )
        assert _binding_map(stored) == _binding_map(authoritative.document)

        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        assert len(nodes) == 7
        assert len(edges) == 3
        nodes_by_key = {
            str((item.payload or {}).get("bpmn_semantic_key")): item
            for item in nodes
        }
        edges_by_key = {
            str((item.style or {}).get("bpmn_semantic_key")): item
            for item in edges
        }
        io_node = nodes_by_key[fixture.io_item_id]
        owner_node = nodes_by_key[fixture.owner_id]
        external_node = nodes_by_key[fixture.external_id]
        association_edge = edges_by_key[fixture.association_id]
        assert io_node.node_type == "bpmnDataInput"
        assert io_node.payload["bpmn_io_owner_key"] == fixture.owner_id
        assert owner_node.node_type == "bpmnCallActivity"
        assert "bpmn_called_element" not in owner_node.payload
        assert io_node.parent_node_id == owner_node.parent_node_id
        assert io_node.parent_node_id != owner_node.id
        assert association_edge.source_node_id == external_node.id
        assert association_edge.target_node_id == io_node.id
        assert association_edge.style["bpmnFlowKind"] == "data_input"
        assert association_edge.style["bpmnActivityItemKey"] == (
            fixture.io_item_id
        )

        expected_shape = next(
            item for item in stored.diagram.shapes
            if item.shape_kind == "element"
            and item.key == fixture.io_item_id
        )
        assert (
            io_node.x,
            io_node.y,
            io_node.width,
            io_node.height,
        ) == (
            expected_shape.x,
            expected_shape.y,
            expected_shape.width,
            expected_shape.height,
        )
        expected_edge = next(
            item for item in stored.diagram.edges
            if item.key == fixture.association_id
        )
        assert association_edge.source == {
            "port": expected_edge.source_port,
            "offset": expected_edge.source_offset,
            "x": expected_edge.source_point.x,
            "y": expected_edge.source_point.y,
        }
        assert association_edge.target == {
            "port": expected_edge.target_port,
            "offset": expected_edge.target_offset,
            "x": expected_edge.target_point.x,
            "y": expected_edge.target_point.y,
        }
        assert association_edge.waypoints == [
            item.model_dump(mode="json")
            for item in expected_edge.waypoints
        ]

        state = await reconstruct_version_state(session, version)
        snapshot = state["sections"]["bpmn_definitions"][str(definition_id)]
        snapshot_document = BpmnProcessDocument.model_validate(
            snapshot["semantic_document"]
        )
        assert snapshot_document == stored
        assert snapshot["canonical_xml"] == definition.canonical_xml

        current_export = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
        )
        version_export = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current_export["xml"] == version_export["xml"]
        assert current_export["xml"] == preview["canonical_xml"]
        assert current_export["semantic_sha256"] == (
            version_export["semantic_sha256"]
        )
        assert current_export["diagram_sha256"] == (
            version_export["diagram_sha256"]
        )

        reimport = preview_bpmn_xml_import(current_export["xml"])
        assert reimport["supported_for_commit"] is True, reimport[
            "validation_report"
        ]
        reimported = parse_standard_bpmn_document(reimport["canonical_xml"])
        assert reimported.normative_document is not None
        assert normative_graph_equivalent(
            stored.normative_document,
            reimported.normative_document,
        )
        assert normative_native_projection_equivalent(stored, reimported)


@pytest.mark.parametrize(
    "evidence_id",
    (
        "bpmn-2.0.2-capability-52ec5ecbbe64ab8a9b48",
        "bpmn-2.0.2-capability-1ac467cb9cb8c542b428",
        "bpmn-2.0.2-capability-4fa1cba2356b23538d21",
    ),
    ids=("catch-output", "throw-input", "implicit-throw-input"),
)
async def test_event_io_commit_reload_and_version_exports_keep_real_endpoints(
    evidence_id: str,
) -> None:
    source, owner_id, association_id, item_id, external_id = (
        _event_association_source(evidence_id)
    )
    preview = preview_bpmn_xml_import(source)
    assert preview["supported_for_commit"] is True, preview[
        "validation_report"
    ]

    suffix = evidence_id.rsplit("-", 1)[-1]
    async with SessionLocal() as session:
        user = User(
            email=f"event-io-{suffix}@example.com",
            display_name="Event IO importer",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name=f"Event IO workspace {suffix}")
        session.add(organization)
        await session.flush()
        project = Project(
            name=f"Event IO project {suffix}",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name=f"Event IO board {suffix}",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()
        project_id = project.id
        board_id = board.id

        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user.id,
            command={
                "xml": source,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])

    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, definition_id)
        version = await session.get(ProjectVersion, version_id)
        assert definition is not None and version is not None
        stored = BpmnProcessDocument.model_validate(
            definition.semantic_document
        )
        assert stored.normative_document is not None
        authoritative = project_bpmn_normative_document(
            stored.normative_document
        ).document
        assert normative_native_projection_equivalent(stored, authoritative)
        assert _binding_map(stored) == _binding_map(authoritative)

        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        nodes_by_key = {
            str((item.payload or {}).get("bpmn_semantic_key")): item
            for item in nodes
        }
        edges_by_key = {
            str((item.style or {}).get("bpmn_semantic_key")): item
            for item in edges
        }
        owner = nodes_by_key.get(owner_id)
        io_item = nodes_by_key[item_id]
        external = nodes_by_key[external_id]
        association = edges_by_key[association_id]
        assert io_item.payload["bpmn_io_owner_key"] == owner_id
        if owner is not None:
            assert io_item.parent_node_id == owner.parent_node_id
            assert io_item.parent_node_id != owner.id
        else:
            assert any(
                binding.native_kind == "event_io_owner"
                and binding.native_key == owner_id
                for binding in stored.normative_projection_bindings
            )
        if association.style["bpmnFlowKind"] == "data_input":
            assert association.source_node_id == external.id
            assert association.target_node_id == io_item.id
        else:
            assert association.source_node_id == io_item.id
            assert association.target_node_id == external.id

        state = await reconstruct_version_state(session, version)
        snapshot = state["sections"]["bpmn_definitions"][
            str(definition_id)
        ]
        assert BpmnProcessDocument.model_validate(
            snapshot["semantic_document"]
        ) == stored
        current_export = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
        )
        version_export = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current_export["xml"] == version_export["xml"]
        assert current_export["xml"] == preview["canonical_xml"]
        reimport = preview_bpmn_xml_import(current_export["xml"])
        assert reimport["supported_for_commit"] is True, reimport[
            "validation_report"
        ]
        reimported = parse_standard_bpmn_document(
            reimport["canonical_xml"]
        )
        assert reimported.normative_document is not None
        assert normative_graph_equivalent(
            stored.normative_document,
            reimported.normative_document,
        )
        assert normative_native_projection_equivalent(stored, reimported)
