from __future__ import annotations

"""Registry-owned build evidence for a small, exact native BPMN batch.

This module is deliberately not wired to an HTTP route or the runtime
conformance gate.  Callers cannot submit observations to the evidence
registry.  The only report-producing entrypoint below executes the public
author/import/export contracts against a real database, reopens independent
sessions, validates the resulting artifacts, and derives row IDs by tracing
the actual XML tokens back to their exact XSD contexts.
"""

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
from math import isfinite
from typing import Mapping
from uuid import UUID, uuid4

from lxml import etree
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..models import (
    BpmnDefinition,
    Board,
    CanvasEdge,
    CanvasNode,
    Organization,
    Project,
    ProjectVersion,
    User,
)
from ..project_versions import create_project_version, reconstruct_version_state
from .capability_evidence_registry import STAGES, capability_evidence_registry
from .capability_manifest import capability_manifest
from .capability_occurrence_trace import trace_bpmn_capability_occurrences
from .io_service import (
    commit_bpmn_xml_import,
    export_bpmn_definition_xml,
    preview_bpmn_xml_import,
)
from .service import apply_bpmn_operation
from .xml_validation import validate_bpmn_xml
from .xsd_registry import BPMN_DI_NS, BPMN_MODEL_NS, OMG_DC_NS, OMG_DI_NS, clark


CORE_NATIVE_RUNNER_ID = "costruct.bpmn.core-native-executable-evidence.v2"
CORE_SEMANTIC_METADATA_RUNNER_ID = (
    "costruct.bpmn.core-semantic-metadata-executable-evidence.v1"
)
ASCII_XML_ID_LEXICAL_LIMITATION = (
    "typed authoring exercised ASCII XML IDs up to 160 characters only; "
    "Unicode and longer legal NCName values remain unproven"
)
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

_CORE_ELEMENT_NAMES = ("startEvent", "task", "endEvent", "sequenceFlow")
_CORE_OWNER_TYPES = {
    "startEvent": "tStartEvent",
    "task": "tTask",
    "endEvent": "tEndEvent",
    "sequenceFlow": "tSequenceFlow",
}
_CORE_ATTRIBUTE_NAMES = frozenset({"id", "name", "sourceRef", "targetRef"})
_EXACT_FACET = {
    "global_element": "exact_global_declaration_exercised",
    "element_placement": "exact_owner_particle_context_exercised",
    "attribute_placement": "exact_owner_attribute_context_exercised",
    "compositor": "exact_owner_compositor_context_exercised",
}


# These identities are deliberately non-generated and nontrivial.  The public
# author fixture binds them through the typed document/diagram contracts so an
# ``@id`` observation proves caller-supplied identity, rather than merely
# observing the serializer's deterministic fallback IDs.
_AUTHOR_XML_IDS = {
    "definitions": "Defs_PublicAuthor_91",
    "process": "Process_PublicAuthor_61",
    "diagram": "Diagram_PublicAuthor_73",
    "plane": "Plane_PublicAuthor_88",
    "start": "Start_PublicAuthor_91",
    "task": "Task_PublicAuthor_42",
    "end": "End_PublicAuthor_73",
    "flow-start-task": "Flow_PublicAuthor_StartTask_17",
    "flow-task-end": "Flow_PublicAuthor_TaskEnd_29",
    "shape:start": "Shape_PublicAuthor_Start_31",
    "shape:task": "Shape_PublicAuthor_Task_47",
    "shape:end": "Shape_PublicAuthor_End_59",
    "edge:flow-start-task": "Edge_PublicAuthor_StartTask_71",
    "edge:flow-task-end": "Edge_PublicAuthor_TaskEnd_83",
}


def _unicode_long_xml_id(label: str) -> str:
    # Each value begins with legal non-ASCII NCName characters and exceeds the
    # former 160-character application restriction without approaching the
    # document-level resource boundary.
    return f"Δοκιμή_{'κ' * 170}_{label}"


_UNICODE_LONG_XML_IDS = {
    key: _unicode_long_xml_id(key.replace(":", "_"))
    for key in _AUTHOR_XML_IDS
}


EXTENSION_FREE_CORE_NATIVE_XML = '''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
 targetNamespace="urn:costruct:capability-evidence:core-native">
 <bpmn:process id="Process" name="Core native process" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/>
  <bpmn:task id="Task" name="Perform work"/>
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="Flow1" name="Begin work" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="Flow2" name="Finish work" sourceRef="Task" targetRef="End">
   <bpmn:conditionExpression xsi:type="bpmn:tFormalExpression" language="urn:feel">approved</bpmn:conditionExpression>
  </bpmn:sequenceFlow>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="Process">
  <bpmndi:BPMNShape id="ShapeStart" bpmnElement="Start"><dc:Bounds x="100" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="ShapeTask" bpmnElement="Task"><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="ShapeEnd" bpmnElement="End"><dc:Bounds x="400" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="Edge1" bpmnElement="Flow1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="Edge2" bpmnElement="Flow2"><di:waypoint x="320" y="138"/><di:waypoint x="400" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


@dataclass(frozen=True, slots=True)
class ArtifactDigest:
    label: str
    sha256: str


@dataclass(frozen=True, slots=True)
class ExecutedStageObservation:
    evidence_id: str
    stage: str
    proven_facets: tuple[str, ...]
    artifacts: tuple[ArtifactDigest, ...]
    assertion_codes: tuple[str, ...]
    observation_sha256: str


@dataclass(frozen=True, slots=True)
class ExactCapabilityEvidenceExecution:
    runner_id: str
    capability_manifest_sha256: str
    evidence_registry_sha256: str
    target_evidence_ids: tuple[str, ...]
    observations: tuple[ExecutedStageObservation, ...]
    closed_evidence_ids: tuple[str, ...]
    incomplete_evidence_facets: Mapping[str, Mapping[str, tuple[str, ...]]]
    bounded_evidence_limitations: Mapping[str, tuple[str, ...]]
    residual_gap_rows_before: int
    verified_residual_gap_rows_after: int
    transcript_sha256: str


def _sha256(value: object) -> str:
    if isinstance(value, bytes):
        raw = value
    elif isinstance(value, str):
        raw = value.encode()
    else:
        raw = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode()
    return hashlib.sha256(raw).hexdigest()


def core_native_target_evidence_ids() -> tuple[str, ...]:
    """Resolve the exact 19-row batch from manifest identities, never labels."""

    manifest = capability_manifest()
    target_qnames = {clark(BPMN_MODEL_NS, name) for name in _CORE_ELEMENT_NAMES}
    process_type = clark(BPMN_MODEL_NS, "tProcess")
    owner_types = {
        clark(BPMN_MODEL_NS, owner) for owner in _CORE_OWNER_TYPES.values()
    }
    values = {
        item.evidence.evidence_id
        for item in manifest.global_elements
        if item.element_qname in target_qnames
    }
    values.update(
        item.evidence.evidence_id
        for item in manifest.element_placements
        if item.owner_type_qname == process_type and item.element_qname in target_qnames
    )
    values.update(
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.owner_type_qname in owner_types
        and item.attribute_qname in _CORE_ATTRIBUTE_NAMES
    )
    values.update(
        item.evidence.evidence_id
        for item in manifest.compositors
        if item.owner_type_qname == clark(BPMN_MODEL_NS, "tSequenceFlow")
        and item.compositor_path == ("sequence[1]",)
    )
    if len(values) != 19:
        raise RuntimeError(f"Core native evidence target drifted from 19 rows to {len(values)}")
    return tuple(sorted(values))


def core_semantic_metadata_target_evidence_ids() -> tuple[str, ...]:
    """Exact metadata/XML rows already exercised by the same core fixture."""

    manifest = capability_manifest()
    values = {
        item.evidence.evidence_id
        for item in manifest.element_placements
        if item.owner_type_qname == clark(BPMN_MODEL_NS, "tSequenceFlow")
        and item.element_qname == clark(BPMN_MODEL_NS, "conditionExpression")
    }
    values.update(
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if (
            item.owner_type_qname == clark(BPMN_MODEL_NS, "tFormalExpression")
            and item.attribute_qname == "language"
        ) or (
            item.owner_type_qname == clark(BPMN_MODEL_NS, "tProcess")
            and item.attribute_qname == "isExecutable"
        )
    )
    if len(values) != 3:
        raise RuntimeError(
            f"Core semantic metadata target drifted from 3 rows to {len(values)}"
        )
    return tuple(sorted(values))


def _author_document_for_ids(xml_ids: Mapping[str, str]) -> dict[str, object]:
    return {
        "definitions_id": xml_ids["definitions"],
        "definitions_target_namespace": "urn:costruct:capability-evidence:core-native",
        "process": {
            "key": "core-native-process",
            "name": "Core native process",
            "process_element_id": xml_ids["process"],
            "is_executable": False,
        },
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Start"},
            {"key": "task", "node_type": "bpmnTask", "name": "Perform work"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End"},
        ],
        "flows": [
            {
                "key": "flow-start-task", "name": "Begin work",
                "source_key": "start", "target_key": "task",
            },
            {
                "key": "flow-task-end", "name": "Finish work",
                "source_key": "task", "target_key": "end",
                "condition": "approved", "condition_language": "urn:feel",
            },
        ],
        "xml_id_bindings": [
            {
                "category": "node", "key": key,
                "xml_id": xml_ids[key],
            }
            for key in ("start", "task", "end")
        ] + [
            {
                "category": "flow", "key": key,
                "xml_id": xml_ids[key],
            }
            for key in ("flow-start-task", "flow-task-end")
        ],
        "diagram": {
            "diagram_element_id": xml_ids["diagram"],
            "plane_element_id": xml_ids["plane"],
            "xml_id_bindings": [
                {
                    "category": "shape", "key": key,
                    "xml_id": xml_ids[f"shape:{key}"],
                }
                for key in ("start", "task", "end")
            ] + [
                {
                    "category": "edge", "key": key,
                    "xml_id": xml_ids[f"edge:{key}"],
                }
                for key in ("flow-start-task", "flow-task-end")
            ],
            "shapes": [
                {
                    "key": "core-native-process", "shape_kind": "canvas_root",
                    "x": 120, "y": 120, "width": 900, "height": 480,
                },
                {
                    "key": "start", "shape_kind": "element",
                    "x": 244, "y": 216, "width": 64, "height": 64,
                    "parent_key": "core-native-process",
                },
                {
                    "key": "task", "shape_kind": "element",
                    "x": 358, "y": 216, "width": 160, "height": 90,
                    "parent_key": "core-native-process",
                },
                {
                    "key": "end", "shape_kind": "element",
                    "x": 568, "y": 216, "width": 64, "height": 64,
                    "parent_key": "core-native-process",
                },
            ],
            "edges": [
                {
                    "key": "flow-start-task", "edge_kind": "flow",
                    "source_port": "right", "target_port": "left",
                    "waypoints": [{"x": 308, "y": 261}],
                    "routing": "smoothstep",
                },
                {
                    "key": "flow-task-end", "edge_kind": "flow",
                    "source_port": "right", "target_port": "left",
                    "waypoints": [{"x": 518, "y": 248}],
                    "routing": "smoothstep",
                },
            ],
        },
        "lane_inference": {"enabled": False},
    }


def _author_document() -> dict[str, object]:
    return _author_document_for_ids(_AUTHOR_XML_IDS)


def _unicode_long_author_document() -> dict[str, object]:
    return _author_document_for_ids(_UNICODE_LONG_XML_IDS)


def _unicode_long_extension_free_xml() -> str:
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(EXTENSION_FREE_CORE_NATIVE_XML.encode(), parser)
    root.set("id", _UNICODE_LONG_XML_IDS["definitions"])
    replacements = {
        "Process": _UNICODE_LONG_XML_IDS["process"],
        "Start": _UNICODE_LONG_XML_IDS["start"],
        "Task": _UNICODE_LONG_XML_IDS["task"],
        "End": _UNICODE_LONG_XML_IDS["end"],
        "Flow1": _UNICODE_LONG_XML_IDS["flow-start-task"],
        "Flow2": _UNICODE_LONG_XML_IDS["flow-task-end"],
        "Diagram": _UNICODE_LONG_XML_IDS["diagram"],
        "Plane": _UNICODE_LONG_XML_IDS["plane"],
        "ShapeStart": _UNICODE_LONG_XML_IDS["shape:start"],
        "ShapeTask": _UNICODE_LONG_XML_IDS["shape:task"],
        "ShapeEnd": _UNICODE_LONG_XML_IDS["shape:end"],
        "Edge1": _UNICODE_LONG_XML_IDS["edge:flow-start-task"],
        "Edge2": _UNICODE_LONG_XML_IDS["edge:flow-task-end"],
    }
    for element in root.iter():
        for attribute_name in ("id", "bpmnElement", "sourceRef", "targetRef"):
            value = element.get(attribute_name)
            if value in replacements:
                element.set(attribute_name, replacements[value])
    result = etree.tostring(root, encoding="unicode")
    if "costruct.app" in result:
        raise AssertionError("Unicode/long import fixture is not extension-free")
    if not all(len(value) > 160 and not value.isascii() for value in replacements.values()):
        raise AssertionError("Unicode/long fixture IDs no longer cover the lexical boundary")
    return result


UNICODE_LONG_EXTENSION_FREE_CORE_NATIVE_XML = _unicode_long_extension_free_xml()


def _assert_public_author_xml_identity(
    xml: str,
    *,
    label: str,
    expected_xml_ids: Mapping[str, str] = _AUTHOR_XML_IDS,
) -> ArtifactDigest:
    """Verify every explicitly authored semantic/DI identity and exact ref."""

    root = etree.fromstring(xml.encode())
    process = root.find(clark(BPMN_MODEL_NS, "process"))
    diagram = root.find(clark(BPMN_DI_NS, "BPMNDiagram"))
    plane = (
        diagram.find(clark(BPMN_DI_NS, "BPMNPlane"))
        if diagram is not None else None
    )
    if process is None or diagram is None or plane is None:
        raise AssertionError(f"{label} omitted the authored Process or BPMN DI roots")
    observed_roots = {
        "definitions": root.get("id"),
        "process": process.get("id"),
        "diagram": diagram.get("id"),
        "plane": plane.get("id"),
    }
    expected_roots = {
        key: expected_xml_ids[key]
        for key in ("definitions", "process", "diagram", "plane")
    }
    if observed_roots != expected_roots:
        raise AssertionError(
            f"{label} changed explicit root XML identities: {observed_roots!r}"
        )
    if plane.get("bpmnElement") != expected_xml_ids["process"]:
        raise AssertionError(f"{label} did not retarget BPMNPlane to the bound Process")

    semantic_by_key: dict[str, etree._Element] = {}
    for key, local_name in (
        ("start", "startEvent"),
        ("task", "task"),
        ("end", "endEvent"),
        ("flow-start-task", "sequenceFlow"),
        ("flow-task-end", "sequenceFlow"),
    ):
        matches = [
            item for item in process.findall(clark(BPMN_MODEL_NS, local_name))
            if item.get("id") == expected_xml_ids[key]
        ]
        if len(matches) != 1:
            raise AssertionError(
                f"{label} has {len(matches)} exact {local_name} bindings for {key}"
            )
        semantic_by_key[key] = matches[0]

    expected_refs = {
        "flow-start-task": (
            expected_xml_ids["start"], expected_xml_ids["task"],
        ),
        "flow-task-end": (
            expected_xml_ids["task"], expected_xml_ids["end"],
        ),
    }
    for key, (source_ref, target_ref) in expected_refs.items():
        flow = semantic_by_key[key]
        if (flow.get("sourceRef"), flow.get("targetRef")) != (
            source_ref, target_ref,
        ):
            raise AssertionError(
                f"{label} changed exact sourceRef/targetRef values for {key}"
            )

    shapes = {
        item.get("bpmnElement"): item
        for item in plane.findall(clark(BPMN_DI_NS, "BPMNShape"))
    }
    edges = {
        item.get("bpmnElement"): item
        for item in plane.findall(clark(BPMN_DI_NS, "BPMNEdge"))
    }
    for key in ("start", "task", "end"):
        semantic_id = expected_xml_ids[key]
        shape = shapes.get(semantic_id)
        if shape is None or shape.get("id") != expected_xml_ids[f"shape:{key}"]:
            raise AssertionError(
                f"{label} changed the exact BPMNShape binding for {key}"
            )
    for key in ("flow-start-task", "flow-task-end"):
        semantic_id = expected_xml_ids[key]
        edge = edges.get(semantic_id)
        if edge is None or edge.get("id") != expected_xml_ids[f"edge:{key}"]:
            raise AssertionError(
                f"{label} changed the exact BPMNEdge binding for {key}"
            )

    signature = {
        "roots": observed_roots,
        "semantic": {
            key: {
                "id": element.get("id"),
                "sourceRef": element.get("sourceRef"),
                "targetRef": element.get("targetRef"),
            }
            for key, element in sorted(semantic_by_key.items())
        },
        "shapes": sorted(
            (reference, item.get("id")) for reference, item in shapes.items()
        ),
        "edges": sorted(
            (reference, item.get("id")) for reference, item in edges.items()
        ),
    }
    return ArtifactDigest(f"author:identity:{label}", _sha256(signature))


def _assert_public_author_binding_payload(
    document: Mapping[str, object],
    *,
    expected_xml_ids: Mapping[str, str] = _AUTHOR_XML_IDS,
) -> ArtifactDigest:
    """Fail if the fixture stops using both typed XML-ID binding surfaces."""

    document_bindings = {
        (str(item["category"]), str(item["key"])): str(item["xml_id"])
        for item in document.get("xml_id_bindings", [])  # type: ignore[union-attr]
    }
    expected_document_bindings = {
        ("node", key): expected_xml_ids[key]
        for key in ("start", "task", "end")
    } | {
        ("flow", key): expected_xml_ids[key]
        for key in ("flow-start-task", "flow-task-end")
    }
    diagram = document.get("diagram")
    if not isinstance(diagram, Mapping):
        raise AssertionError("Public author fixture omitted the typed diagram")
    diagram_bindings = {
        (str(item["category"]), str(item["key"])): str(item["xml_id"])
        for item in diagram.get("xml_id_bindings", [])  # type: ignore[union-attr]
    }
    expected_diagram_bindings = {
        ("shape", key): expected_xml_ids[f"shape:{key}"]
        for key in ("start", "task", "end")
    } | {
        ("edge", key): expected_xml_ids[f"edge:{key}"]
        for key in ("flow-start-task", "flow-task-end")
    }
    if document_bindings != expected_document_bindings:
        raise AssertionError(
            "Public author fixture no longer supplies the exact document.xml_id_bindings"
        )
    if diagram_bindings != expected_diagram_bindings:
        raise AssertionError(
            "Public author fixture no longer supplies the exact diagram.xml_id_bindings"
        )
    process = document.get("process")
    if not isinstance(process, Mapping):
        raise AssertionError("Public author fixture omitted its typed Process")
    root_values = {
        "definitions": document.get("definitions_id"),
        "process": process.get("process_element_id"),
        "diagram": diagram.get("diagram_element_id"),
        "plane": diagram.get("plane_element_id"),
    }
    if root_values != {
        key: expected_xml_ids[key]
        for key in ("definitions", "process", "diagram", "plane")
    }:
        raise AssertionError("Public author fixture changed its explicit root XML identities")
    return ArtifactDigest("author:identity:typed-input-bindings", _sha256({
        "document": sorted(
            (category, key, xml_id)
            for (category, key), xml_id in document_bindings.items()
        ),
        "diagram": sorted(
            (category, key, xml_id)
            for (category, key), xml_id in diagram_bindings.items()
        ),
        "roots": root_values,
    }))


def _xsd_rejected(xml: bytes) -> tuple[Mapping[str, object], ...]:
    result = validate_bpmn_xml(xml)
    diagnostics = tuple(sorted(
        (
            {
                "code": item.code,
                "message": item.message,
                "element_refs": list(item.element_refs),
                "data": dict(item.data),
            }
            for item in result.report.findings if item.severity == "error"
        ),
        key=lambda item: (
            str(item["code"]), str(item["message"]),
            json.dumps(item["element_refs"]), json.dumps(item["data"], sort_keys=True),
        ),
    ))
    if result.report.valid or not result.xsd_validation_performed:
        raise AssertionError("Negative fixture was not rejected by the pinned XSD pass")
    if not any(
        item["code"] == "normative_xsd_validation_failed" for item in diagnostics
    ):
        raise AssertionError(
            f"Negative fixture did not fail normatively: {diagnostics!r}"
        )
    return diagnostics


def _negative_validation_facets(target_ids: set[str]) -> tuple[
    Mapping[str, frozenset[str]], Mapping[str, tuple[ArtifactDigest, ...]]
]:
    """Execute row-specific wrong-context/cardinality/required negatives."""

    manifest = capability_manifest()
    facets: dict[str, set[str]] = defaultdict(set)
    artifacts: dict[str, set[ArtifactDigest]] = defaultdict(set)
    parser = etree.XMLParser(resolve_entities=False, no_network=True)

    def reject(label: str, root: etree._Element) -> tuple[ArtifactDigest, ...]:
        raw = etree.tostring(root, xml_declaration=True, encoding="utf-8")
        diagnostics = _xsd_rejected(raw)
        return (
            ArtifactDigest(f"negative:{label}:xml", _sha256(raw)),
            ArtifactDigest(f"negative:{label}:diagnostics", _sha256(diagnostics)),
        )

    # A concrete FlowElement is valid under tProcess but not as a definitions
    # rootElement.  The same exact mutation proves each global declaration and
    # its tProcess substitution placement has an enforced context boundary.
    for local_name in _CORE_ELEMENT_NAMES:
        root = etree.fromstring(EXTENSION_FREE_CORE_NATIVE_XML.encode(), parser)
        process = root.find(clark(BPMN_MODEL_NS, "process"))
        assert process is not None
        source = process.find(clark(BPMN_MODEL_NS, local_name))
        assert source is not None
        invalid = etree.fromstring(etree.tostring(source), parser)
        invalid.set("id", f"WrongContext{local_name}")
        root.insert(0, invalid)
        mutation_artifacts = reject(f"{local_name}:definitions-context", root)
        qname = clark(BPMN_MODEL_NS, local_name)
        for item in manifest.global_elements:
            if item.element_qname == qname and item.evidence.evidence_id in target_ids:
                facets[item.evidence.evidence_id].add("invalid_context_rejected")
                artifacts[item.evidence.evidence_id].update(mutation_artifacts)
        for item in manifest.element_placements:
            if (
                item.element_qname == qname
                and item.owner_type_qname == clark(BPMN_MODEL_NS, "tProcess")
                and item.evidence.evidence_id in target_ids
            ):
                facets[item.evidence.evidence_id].update({
                    "invalid_context_rejected", "substitution_member_resolved",
                })
                artifacts[item.evidence.evidence_id].update(mutation_artifacts)

    # Each effective attribute row is exercised on its exact owner in the
    # positive fixture.  A valid tImport declaration lacks all of these
    # attributes, providing an independently XSD-rejected context.
    for item in manifest.attribute_placements:
        evidence_id = item.evidence.evidence_id
        if evidence_id not in target_ids:
            continue
        root = etree.fromstring(EXTENSION_FREE_CORE_NATIVE_XML.encode(), parser)
        invalid_import = etree.Element(clark(BPMN_MODEL_NS, "import"), {
            "namespace": "urn:negative",
            "location": "urn:negative",
            "importType": "http://www.w3.org/2001/XMLSchema",
            item.attribute_qname: "WrongContext",
        })
        root.insert(0, invalid_import)
        artifacts[evidence_id].update(
            reject(f"{evidence_id}:attribute-context", root)
        )
        facets[evidence_id].add("invalid_context_rejected")
        if item.attribute_qname in {"sourceRef", "targetRef"}:
            root = etree.fromstring(EXTENSION_FREE_CORE_NATIVE_XML.encode(), parser)
            flow = root.find(
                f"{clark(BPMN_MODEL_NS, 'process')}/{clark(BPMN_MODEL_NS, 'sequenceFlow')}"
            )
            assert flow is not None
            flow.attrib.pop(item.attribute_qname)
            artifacts[evidence_id].update(
                reject(f"{evidence_id}:required-omission", root)
            )
            facets[evidence_id].add("required_attribute_omission_rejected")

    condition_rows = [
        item for item in manifest.element_placements
        if item.evidence.evidence_id in target_ids
        and item.owner_type_qname == clark(BPMN_MODEL_NS, "tSequenceFlow")
        and item.element_qname == clark(BPMN_MODEL_NS, "conditionExpression")
    ]
    compositor_rows = [
        item for item in manifest.compositors
        if item.evidence.evidence_id in target_ids
        and item.owner_type_qname == clark(BPMN_MODEL_NS, "tSequenceFlow")
        and item.compositor_path == ("sequence[1]",)
    ]
    if condition_rows or compositor_rows:
        root = etree.fromstring(EXTENSION_FREE_CORE_NATIVE_XML.encode(), parser)
        conditional_flow = root.xpath(
            ".//bpmn:sequenceFlow[bpmn:conditionExpression]",
            namespaces={"bpmn": BPMN_MODEL_NS},
        )[0]
        condition = conditional_flow.find(clark(BPMN_MODEL_NS, "conditionExpression"))
        assert condition is not None
        conditional_flow.append(etree.fromstring(etree.tostring(condition), parser))
        cardinality_artifacts = reject("sequenceFlow:condition-cardinality", root)
        for item in condition_rows:
            facets[item.evidence.evidence_id].add("maximum_cardinality_enforced")
            artifacts[item.evidence.evidence_id].update(cardinality_artifacts)
        for item in compositor_rows:
            facets[item.evidence.evidence_id].add("compositor_cardinality_enforced")
            artifacts[item.evidence.evidence_id].update(cardinality_artifacts)

        root = etree.fromstring(EXTENSION_FREE_CORE_NATIVE_XML.encode(), parser)
        task = root.find(
            f"{clark(BPMN_MODEL_NS, 'process')}/{clark(BPMN_MODEL_NS, 'task')}"
        )
        assert task is not None
        condition = root.xpath(
            ".//bpmn:conditionExpression", namespaces={"bpmn": BPMN_MODEL_NS},
        )[0]
        task.append(etree.fromstring(etree.tostring(condition), parser))
        context_artifacts = reject("sequenceFlow:condition-wrong-context", root)
        for item in (*condition_rows, *compositor_rows):
            facets[item.evidence.evidence_id].add("invalid_context_rejected")
            artifacts[item.evidence.evidence_id].update(context_artifacts)
    return (
        {key: frozenset(value) for key, value in facets.items()},
        {
            key: tuple(sorted(value, key=lambda item: item.label))
            for key, value in artifacts.items()
        },
    )


def _di_target_ids(xml: str, target_ids: set[str]) -> tuple[frozenset[str], str]:
    """Independently inspect exact semantic-to-DI references and geometry."""

    result = validate_bpmn_xml(xml)
    if not result.report.valid or not result.xsd_validation_performed:
        raise AssertionError("DI evidence source is not positively XSD/product validated")
    root = etree.fromstring(xml.encode())
    elements_by_id = {
        item.get("id"): item for item in root.iter() if item.get("id")
    }
    shapes_by_ref: dict[str, list[etree._Element]] = defaultdict(list)
    edges_by_ref: dict[str, list[etree._Element]] = defaultdict(list)
    for item in root.iter(clark(BPMN_DI_NS, "BPMNShape")):
        shapes_by_ref[item.get("bpmnElement", "")].append(item)
    for item in root.iter(clark(BPMN_DI_NS, "BPMNEdge")):
        edges_by_ref[item.get("bpmnElement", "")].append(item)

    manifest = capability_manifest()
    proven: set[str] = set()
    signature_rows: list[object] = []
    for local_name in _CORE_ELEMENT_NAMES:
        qname = clark(BPMN_MODEL_NS, local_name)
        semantic_elements = [item for item in root.iter(qname)]
        if not semantic_elements:
            raise AssertionError(f"DI source omitted {local_name}")
        for element in semantic_elements:
            xml_id = element.get("id")
            if not xml_id or elements_by_id.get(xml_id) is not element:
                raise AssertionError(f"{local_name} lacks a unique XML identity")
            if local_name == "sequenceFlow":
                records = edges_by_ref.get(xml_id, [])
                if len(records) != 1:
                    raise AssertionError(f"{xml_id} has {len(records)} BPMNEdge records")
                points = [
                    (float(point.get("x", "nan")), float(point.get("y", "nan")))
                    for point in records[0].iter(clark(OMG_DI_NS, "waypoint"))
                ]
                if len(points) < 2 or not all(isfinite(value) for point in points for value in point):
                    raise AssertionError(f"{xml_id} has invalid BPMNEdge routing")
                signature_rows.append((
                    local_name, xml_id, element.get("name", ""),
                    records[0].get("id", ""),
                    records[0].get("bpmnElement", ""),
                    element.get("sourceRef", ""), element.get("targetRef", ""),
                    elements_by_id[element.get("sourceRef")].tag,
                    elements_by_id[element.get("sourceRef")].get("name", ""),
                    elements_by_id[element.get("targetRef")].tag,
                    elements_by_id[element.get("targetRef")].get("name", ""),
                    points,
                ))
            else:
                records = shapes_by_ref.get(xml_id, [])
                if len(records) != 1:
                    raise AssertionError(f"{xml_id} has {len(records)} BPMNShape records")
                bounds = records[0].find(clark(OMG_DC_NS, "Bounds"))
                if bounds is None:
                    raise AssertionError(f"{xml_id} has no dc:Bounds")
                geometry = tuple(float(bounds.get(name, "nan")) for name in ("x", "y", "width", "height"))
                if not all(isfinite(value) for value in geometry) or geometry[2] <= 0 or geometry[3] <= 0:
                    raise AssertionError(f"{xml_id} has invalid shape geometry")
                signature_rows.append((
                    local_name, xml_id, element.get("name", ""),
                    records[0].get("id", ""),
                    records[0].get("bpmnElement", ""), geometry,
                ))
        for item in manifest.global_elements:
            if item.element_qname == qname and item.evidence.evidence_id in target_ids:
                proven.add(item.evidence.evidence_id)
        for item in manifest.element_placements:
            if (
                item.element_qname == qname
                and item.owner_type_qname == clark(BPMN_MODEL_NS, "tProcess")
                and item.evidence.evidence_id in target_ids
            ):
                proven.add(item.evidence.evidence_id)
    return frozenset(proven), _sha256(sorted(signature_rows, key=repr))


def _trace_exact_ids(xml: str, target_ids: set[str]) -> frozenset[str]:
    trace = trace_bpmn_capability_occurrences(xml)
    if trace.unresolved_paths:
        raise AssertionError(f"Exact occurrence trace was unresolved: {trace.unresolved_paths!r}")
    return frozenset(target_ids & set(trace.evidence_ids))


def _cross_export_token_equality(
    source_xml: str,
    first_export_xml: str,
    second_export_xml: str,
    target_ids: set[str],
) -> tuple[frozenset[str], Mapping[str, tuple[ArtifactDigest, ...]]]:
    """Compare exact per-row token/value multisets through two imports."""

    traces = (
        ("source", trace_bpmn_capability_occurrences(source_xml)),
        ("first-export", trace_bpmn_capability_occurrences(first_export_xml)),
        ("second-export", trace_bpmn_capability_occurrences(second_export_xml)),
    )
    for label, trace in traces:
        if trace.unresolved_paths:
            raise AssertionError(
                f"{label} token trace was unresolved: {trace.unresolved_paths!r}"
            )
    equal: set[str] = set()
    artifacts: dict[str, tuple[ArtifactDigest, ...]] = {}
    for evidence_id in sorted(target_ids):
        values = tuple(
            (label, trace.tokens(evidence_id)) for label, trace in traces
        )
        artifacts[evidence_id] = tuple(
            ArtifactDigest(f"tokens:{label}", _sha256(tokens))
            for label, tokens in values
        )
        if values[0][1] == values[1][1] == values[2][1] and values[0][1]:
            equal.add(evidence_id)
    return frozenset(equal), artifacts


def _add_stage(
    observed: dict[tuple[str, str], set[str]],
    artifacts: dict[tuple[str, str], set[ArtifactDigest]],
    assertions: dict[tuple[str, str], set[str]],
    *,
    evidence_ids: frozenset[str],
    stage: str,
    universal_facets: set[str],
    artifact_values: tuple[ArtifactDigest, ...],
    assertion_codes: set[str],
) -> None:
    registry_rows = {item.evidence_id: item for item in capability_evidence_registry().rows}
    for evidence_id in evidence_ids:
        row = registry_rows[evidence_id]
        key = (evidence_id, stage)
        observed[key].update({
            _EXACT_FACET[row.row_kind], *universal_facets,
        })
        artifacts[key].update(artifact_values)
        assertions[key].update(assertion_codes)


async def run_core_native_capability_evidence(
    session_factory: async_sessionmaker[AsyncSession],
) -> ExactCapabilityEvidenceExecution:
    """Execute and independently revalidate the exact 19-row core batch."""

    target_ids = set(core_native_target_evidence_ids())
    ascii_execution = await _run_core_fixture_capability_evidence(
        session_factory,
        target_ids=target_ids,
        runner_id=f"{CORE_NATIVE_RUNNER_ID}:ascii-baseline",
    )
    unicode_long_execution = await _run_core_fixture_capability_evidence(
        session_factory,
        target_ids=target_ids,
        runner_id=f"{CORE_NATIVE_RUNNER_ID}:unicode-long-ncname",
        author_document=_unicode_long_author_document(),
        source_xml=UNICODE_LONG_EXTENSION_FREE_CORE_NATIVE_XML,
        expected_xml_ids=_UNICODE_LONG_XML_IDS,
        full_xml_id_lexical_variant=True,
    )
    return _merge_core_fixture_executions(
        ascii_execution,
        unicode_long_execution,
        runner_id=CORE_NATIVE_RUNNER_ID,
    )


async def run_core_semantic_metadata_capability_evidence(
    session_factory: async_sessionmaker[AsyncSession],
) -> ExactCapabilityEvidenceExecution:
    """Execute the exact three-row Process/condition metadata batch."""

    return await _run_core_fixture_capability_evidence(
        session_factory,
        target_ids=set(core_semantic_metadata_target_evidence_ids()),
        runner_id=CORE_SEMANTIC_METADATA_RUNNER_ID,
    )


async def _run_core_fixture_capability_evidence(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    target_ids: set[str],
    runner_id: str,
    author_document: Mapping[str, object] | None = None,
    source_xml: str = EXTENSION_FREE_CORE_NATIVE_XML,
    expected_xml_ids: Mapping[str, str] = _AUTHOR_XML_IDS,
    full_xml_id_lexical_variant: bool = False,
) -> ExactCapabilityEvidenceExecution:
    """Run the immutable core fixture pipeline for one exact target set."""

    baseline = capability_evidence_registry()
    manifest = capability_manifest()
    registry_rows = {item.evidence_id: item for item in baseline.rows}
    if not target_ids <= set(baseline.gap_evidence_ids):
        raise AssertionError("Core runner target must begin entirely inside the fail-closed gap set")

    observed: dict[tuple[str, str], set[str]] = defaultdict(set)
    artifacts: dict[tuple[str, str], set[ArtifactDigest]] = defaultdict(set)
    assertions: dict[tuple[str, str], set[str]] = defaultdict(set)

    unique = uuid4().hex
    async with session_factory() as session:
        actor = User(
            email=f"bpmn-evidence-{unique}@example.invalid",
            display_name="BPMN evidence runner",
            password_hash="unused",
        )
        session.add(actor)
        await session.flush()
        organization = Organization(name=f"BPMN evidence {unique}")
        session.add(organization)
        await session.flush()
        project = Project(
            name="BPMN evidence project", owner_id=actor.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        author_board = Board(project_id=project.id, name="Public author", camera={}, layers=[])
        import_board = Board(project_id=project.id, name="Standard import", camera={}, layers=[])
        reimport_board = Board(project_id=project.id, name="Canonical reimport", camera={}, layers=[])
        session.add_all((author_board, import_board, reimport_board))
        await session.commit()
        actor_id, project_id = actor.id, project.id
        author_board_id, import_board_id = author_board.id, import_board.id
        reimport_board_id = reimport_board.id

    author_payload = {
        "board_id": str(author_board_id),
        "expected_board_revision": 0,
        "document": deepcopy(author_document or _author_document()),
    }
    author_binding_input_artifact = _assert_public_author_binding_payload(
        author_payload["document"],
        expected_xml_ids=expected_xml_ids,
    )
    async with session_factory() as session:
        authored = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=actor_id,
            operation="create_bpmn_process_v2",
            payload=author_payload,
        )
        actor = await session.get(User, actor_id)
        definition = await session.get(BpmnDefinition, UUID(authored["definition_id"]))
        assert actor is not None and definition is not None
        author_version = await create_project_version(
            session, project_id, actor, "Core native evidence", commit=False,
        )
        definition.validated_version_id = author_version.id
        await session.commit()
        author_definition_id = definition.id
        author_version_id = author_version.id

    async with session_factory() as session:
        definition = await session.get(BpmnDefinition, author_definition_id)
        version = await session.get(ProjectVersion, author_version_id)
        assert definition is not None and version is not None
        state = await reconstruct_version_state(session, version)
        stored = state["sections"]["bpmn_definitions"][str(definition.id)]
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == author_board_id, CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == author_board_id, CanvasEdge.deleted_at.is_(None),
        )))
        if len(nodes) != 4 or len(edges) != 2:
            raise AssertionError(f"Public author persisted {len(nodes)} nodes/{len(edges)} edges")
        if stored["canonical_xml"] != definition.canonical_xml:
            raise AssertionError("Version snapshot differs from the independently reloaded definition")
        semantic_sha = str((definition.validation_report or {}).get("semantic_sha256") or "")
        if semantic_sha != authored["semantic_sha256"]:
            raise AssertionError("Public author semantic hash changed after database reload")
        current_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition.id,
        )
        version_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition.id,
            version_id=version.id,
        )
        if not (
            current_export["xml"] == version_export["xml"] == definition.canonical_xml
        ):
            raise AssertionError("Current/version canonical export diverged")
        author_xml = definition.canonical_xml
        author_identity_artifacts = (
            author_binding_input_artifact,
            _assert_public_author_xml_identity(
                definition.canonical_xml,
                label="database-reload",
                expected_xml_ids=expected_xml_ids,
            ),
            _assert_public_author_xml_identity(
                stored["canonical_xml"],
                label="version-snapshot",
                expected_xml_ids=expected_xml_ids,
            ),
            _assert_public_author_xml_identity(
                current_export["xml"],
                label="current-export",
                expected_xml_ids=expected_xml_ids,
            ),
            _assert_public_author_xml_identity(
                version_export["xml"],
                label="version-export",
                expected_xml_ids=expected_xml_ids,
            ),
        )

    author_trace_ids = _trace_exact_ids(author_xml, target_ids)
    if author_trace_ids != target_ids:
        raise AssertionError(f"Author fixture missed exact targets: {sorted(target_ids - author_trace_ids)}")
    author_artifacts = (
        ArtifactDigest("author:payload", _sha256(author_payload)),
        ArtifactDigest("author:canonical-xml", _sha256(author_xml)),
        ArtifactDigest("author:semantic", semantic_sha),
        ArtifactDigest("author:version-state", _sha256(stored)),
        *author_identity_artifacts,
    )
    _add_stage(
        observed, artifacts, assertions,
        evidence_ids=author_trace_ids, stage="author",
        universal_facets={"valid_fixture_authored_through_public_contract"},
        artifact_values=author_artifacts,
        assertion_codes={
            "public_apply_succeeded",
            "exact_occurrence_trace_resolved",
            "explicit_document_and_diagram_xml_id_bindings_applied",
            "exact_source_target_refs_bound_to_authored_ids",
        },
    )
    _add_stage(
        observed, artifacts, assertions,
        evidence_ids=author_trace_ids, stage="persist",
        universal_facets={"atomic_store_reload", "semantic_hash_equal"},
        artifact_values=author_artifacts,
        assertion_codes={
            "independent_session_reload_equal",
            "version_snapshot_equal",
            "explicit_xml_ids_equal_after_database_and_version_reload",
            "exact_source_target_refs_equal_after_database_and_version_reload",
        },
    )
    _add_stage(
        observed, artifacts, assertions,
        evidence_ids=author_trace_ids, stage="export",
        universal_facets={"canonical_standard_xml_emitted", "semantic_hash_equal"},
        artifact_values=author_artifacts,
        assertion_codes={
            "current_and_version_export_equal",
            "export_xsd_valid",
            "explicit_xml_ids_equal_in_current_and_version_exports",
            "exact_source_target_refs_equal_in_current_and_version_exports",
        },
    )

    positive = validate_bpmn_xml(source_xml)
    if not positive.report.valid or not positive.xsd_validation_performed:
        raise AssertionError("Extension-free core positive fixture failed validation")
    if "costruct.app" in source_xml:
        raise AssertionError("Import fixture is not extension-free")
    preview = preview_bpmn_xml_import(source_xml)
    if not preview["supported_for_commit"] or not preview["semantic_sha256"]:
        raise AssertionError(f"Extension-free preview failed: {preview['blocker_codes']!r}")
    standard_trace_ids = _trace_exact_ids(source_xml, target_ids)
    if standard_trace_ids != target_ids:
        raise AssertionError(f"Import fixture missed exact targets: {sorted(target_ids - standard_trace_ids)}")

    async with session_factory() as session:
        imported = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=actor_id,
            command={
                "xml": source_xml,
                "destination": {
                    "kind": "current_board",
                    "board_id": str(import_board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        import_definition_id = UUID(imported["definition_id"])
        import_version_id = UUID(imported["current_version_id"])

    async with session_factory() as session:
        definition = await session.get(BpmnDefinition, import_definition_id)
        version = await session.get(ProjectVersion, import_version_id)
        assert definition is not None and version is not None
        imported_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == import_board_id, CanvasNode.deleted_at.is_(None),
        )))
        imported_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == import_board_id, CanvasEdge.deleted_at.is_(None),
        )))
        if len(imported_nodes) != 4 or len(imported_edges) != 2:
            raise AssertionError(
                f"Standard import persisted {len(imported_nodes)} nodes/"
                f"{len(imported_edges)} edges"
            )
        state = await reconstruct_version_state(session, version)
        stored_import = state["sections"]["bpmn_definitions"][str(definition.id)]
        imported_semantic_sha = str((definition.validation_report or {}).get("semantic_sha256") or "")
        if not (
            preview["semantic_sha256"]
            == imported["semantic_sha256"]
            == imported_semantic_sha
        ):
            raise AssertionError("Preview/import/reloaded semantic hashes differ")
        if stored_import["canonical_xml"] != definition.canonical_xml:
            raise AssertionError("Imported version snapshot differs after reload")
        current_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition.id,
        )
        version_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition.id,
            version_id=version.id,
        )
        if not (
            current_export["xml"] == version_export["xml"] == definition.canonical_xml
        ):
            raise AssertionError("Imported current/version export diverged")
        import_export_xml = definition.canonical_xml

    reimport_preview = preview_bpmn_xml_import(import_export_xml)
    if not reimport_preview["supported_for_commit"]:
        raise AssertionError(
            f"First canonical export cannot be reimported: "
            f"{reimport_preview['blocker_codes']!r}"
        )
    async with session_factory() as session:
        reimported = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=actor_id,
            command={
                "xml": import_export_xml,
                "destination": {
                    "kind": "current_board",
                    "board_id": str(reimport_board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        reimport_definition_id = UUID(reimported["definition_id"])
        reimport_version_id = UUID(reimported["current_version_id"])

    async with session_factory() as session:
        definition = await session.get(BpmnDefinition, reimport_definition_id)
        version = await session.get(ProjectVersion, reimport_version_id)
        assert definition is not None and version is not None
        reimport_semantic_sha = str(
            (definition.validation_report or {}).get("semantic_sha256") or ""
        )
        if not (
            reimport_preview["semantic_sha256"]
            == reimported["semantic_sha256"]
            == reimport_semantic_sha
            == imported_semantic_sha
        ):
            raise AssertionError("Canonical reimport changed the semantic hash")
        state = await reconstruct_version_state(session, version)
        stored_reimport = state["sections"]["bpmn_definitions"][str(definition.id)]
        if stored_reimport["canonical_xml"] != definition.canonical_xml:
            raise AssertionError("Reimport version snapshot differs after reload")
        reimport_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == reimport_board_id, CanvasNode.deleted_at.is_(None),
        )))
        reimport_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == reimport_board_id, CanvasEdge.deleted_at.is_(None),
        )))
        if len(reimport_nodes) != 4 or len(reimport_edges) != 2:
            raise AssertionError(
                f"Canonical reimport persisted {len(reimport_nodes)} nodes/"
                f"{len(reimport_edges)} edges"
            )
        current_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition.id,
        )
        version_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition.id,
            version_id=version.id,
        )
        if not (
            current_export["xml"] == version_export["xml"] == definition.canonical_xml
        ):
            raise AssertionError("Reimport current/version export diverged")
        second_export_xml = definition.canonical_xml

    import_export_trace_ids = _trace_exact_ids(import_export_xml, target_ids)
    if import_export_trace_ids != target_ids:
        raise AssertionError(
            f"Imported export lost exact targets: {sorted(target_ids - import_export_trace_ids)}"
        )
    second_export_trace_ids = _trace_exact_ids(second_export_xml, target_ids)
    if second_export_trace_ids != target_ids:
        raise AssertionError(
            f"Second export lost exact targets: {sorted(target_ids - second_export_trace_ids)}"
        )
    import_artifacts = (
        ArtifactDigest("import:extension-free-source", _sha256(source_xml)),
        ArtifactDigest("import:preview-semantic", str(preview["semantic_sha256"])),
        ArtifactDigest("import:reloaded-canonical-xml", _sha256(import_export_xml)),
        ArtifactDigest("import:version-state", _sha256(stored_import)),
        ArtifactDigest("reimport:reloaded-canonical-xml", _sha256(second_export_xml)),
        ArtifactDigest("reimport:version-state", _sha256(stored_reimport)),
    )
    stable_token_ids, token_artifacts = _cross_export_token_equality(
        source_xml,
        import_export_xml,
        second_export_xml,
        target_ids,
    )
    _add_stage(
        observed, artifacts, assertions,
        evidence_ids=(
            standard_trace_ids & import_export_trace_ids & second_export_trace_ids
        ),
        stage="import",
        universal_facets={"extension_free_standard_xml_accepted"},
        artifact_values=import_artifacts,
        assertion_codes={
            "extension_free_preview_commit_succeeded",
            "independent_import_reload_equal",
            "import_version_export_equal",
            "canonical_reimport_version_export_equal",
        },
    )
    for evidence_id in target_ids:
        key = (evidence_id, "import")
        artifacts[key].update(token_artifacts[evidence_id])
        if evidence_id in stable_token_ids:
            observed[key].add("semantic_hash_equal")
            assertions[key].add("source_first_second_token_values_equal")
        else:
            assertions[key].add("source_token_value_changed_fail_closed")

    negative_facets, negative_artifacts = _negative_validation_facets(target_ids)
    for evidence_id in standard_trace_ids:
        key = (evidence_id, "validate")
        row = registry_rows[evidence_id]
        observed[key].update({
            _EXACT_FACET[row.row_kind],
            "positive_fixture_accepted",
            *negative_facets.get(evidence_id, ()),
        })
        if row.row_kind == "compositor":
            compositor = next(
                item for item in manifest.compositors
                if item.evidence.evidence_id == evidence_id
            )
            observed[key].update(
                f"branch_exercised:{branch.branch_id}" for branch in compositor.branches
            )
        artifacts[key].update((
            ArtifactDigest("validate:positive", _sha256(source_xml)),
            *negative_artifacts.get(evidence_id, ()),
        ))
        assertions[key].update({"positive_xsd_accepted", "row_specific_negative_xsd_rejected"})

    author_di_ids, author_di_sha = _di_target_ids(author_xml, target_ids)
    standard_di_ids, standard_di_sha = _di_target_ids(
        source_xml, target_ids,
    )
    imported_di_ids, imported_di_sha = _di_target_ids(import_export_xml, target_ids)
    second_di_ids, second_di_sha = _di_target_ids(second_export_xml, target_ids)
    di_identity_preserved = standard_di_sha == imported_di_sha == second_di_sha
    di_ids = (
        frozenset(target_ids)
        & author_di_ids & standard_di_ids & imported_di_ids & second_di_ids
        if di_identity_preserved else frozenset()
    )
    di_artifacts = (
        ArtifactDigest("di:public-author", author_di_sha),
        ArtifactDigest("di:extension-free-source", standard_di_sha),
        ArtifactDigest("di:imported-export", imported_di_sha),
        ArtifactDigest("di:second-export", second_di_sha),
    )
    _add_stage(
        observed, artifacts, assertions,
        evidence_ids=di_ids, stage="di",
        universal_facets={"semantic_di_reference_exact", "geometry_and_routing_valid"},
        artifact_values=di_artifacts,
        assertion_codes={"positive_di_validation", "import_di_signature_equal"},
    )
    if not di_identity_preserved:
        for evidence_id in (
            frozenset(target_ids)
            & author_di_ids & standard_di_ids & imported_di_ids & second_di_ids
        ):
            key = (evidence_id, "di")
            artifacts[key].update(di_artifacts)
            assertions[key].add("di_identity_changed_fail_closed")

    id_attribute_target_ids = {
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.evidence.evidence_id in target_ids and item.attribute_qname == "id"
    }
    reference_attribute_target_ids = {
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.evidence.evidence_id in target_ids
        and item.attribute_qname in {"sourceRef", "targetRef"}
    }
    bounded_evidence_limitations = (
        {}
        if full_xml_id_lexical_variant
        else {
            evidence_id: (ASCII_XML_ID_LEXICAL_LIMITATION,)
            for evidence_id in sorted(id_attribute_target_ids)
        }
    )
    for evidence_id in id_attribute_target_ids | reference_attribute_target_ids:
        row = registry_rows[evidence_id]
        for requirement in row.stages:
            if requirement.state == "not_applicable":
                continue
            key = (evidence_id, requirement.stage)
            if full_xml_id_lexical_variant:
                if evidence_id in id_attribute_target_ids:
                    observed[key].add(
                        "lexical_domain_exercised:unicode_xml_ncname_over_160"
                    )
                    assertions[key].add(
                        "non_ascii_and_over_160_xml_id_preserved_exactly"
                    )
                else:
                    observed[key].add(
                        "reference_domain_exercised:unicode_xml_ncname_over_160"
                    )
                    assertions[key].add(
                        "non_ascii_and_over_160_source_target_refs_preserved_exactly"
                    )
            else:
                if evidence_id in id_attribute_target_ids:
                    observed[key].add("lexical_domain_exercised:ascii_xml_id_le_160")
                    assertions[key].add(
                        "unicode_or_longer_xml_id_lexical_space_not_claimed"
                    )
    if full_xml_id_lexical_variant:
        for evidence_id in di_ids:
            key = (evidence_id, "di")
            observed[key].add(
                "di_identity_domain_exercised:unicode_xml_ncname_over_160"
            )
            assertions[key].add(
                "non_ascii_and_over_160_semantic_shape_edge_ids_preserved_exactly"
            )

    observations: list[ExecutedStageObservation] = []
    for evidence_id in sorted(target_ids):
        row = registry_rows[evidence_id]
        requirements = {item.stage: item for item in row.stages}
        for stage in STAGES:
            requirement = requirements[stage]
            if requirement.state == "not_applicable":
                continue
            key = (evidence_id, stage)
            payload = {
                "runner_id": runner_id,
                "manifest_sha256": manifest.manifest_sha256,
                "registry_sha256": baseline.registry_sha256,
                "evidence_id": evidence_id,
                "stage": stage,
                "proven_facets": sorted(observed[key]),
                "artifacts": [
                    asdict(item) for item in sorted(
                        artifacts[key], key=lambda item: (item.label, item.sha256),
                    )
                ],
                "assertion_codes": sorted(assertions[key]),
            }
            observations.append(ExecutedStageObservation(
                evidence_id=evidence_id,
                stage=stage,
                proven_facets=tuple(payload["proven_facets"]),
                artifacts=tuple(
                    ArtifactDigest(**item) for item in payload["artifacts"]
                ),
                assertion_codes=tuple(payload["assertion_codes"]),
                observation_sha256=_sha256(payload),
            ))

    by_key = {(item.evidence_id, item.stage): item for item in observations}
    closed: list[str] = []
    incomplete: dict[str, dict[str, tuple[str, ...]]] = {}
    for evidence_id in sorted(target_ids):
        row = registry_rows[evidence_id]
        missing_by_stage: dict[str, tuple[str, ...]] = {}
        for requirement in row.stages:
            if requirement.state == "not_applicable":
                continue
            observation = by_key[(evidence_id, requirement.stage)]
            missing = tuple(sorted(
                set(requirement.required_facets) - set(observation.proven_facets)
            ))
            if missing:
                missing_by_stage[requirement.stage] = missing
        if missing_by_stage:
            incomplete[evidence_id] = missing_by_stage
        else:
            closed.append(evidence_id)

    transcript_payload = {
        "runner_id": runner_id,
        "manifest_sha256": manifest.manifest_sha256,
        "registry_sha256": baseline.registry_sha256,
        "target_evidence_ids": sorted(target_ids),
        "observations": [asdict(item) for item in observations],
        "closed_evidence_ids": closed,
        "incomplete_evidence_facets": incomplete,
        "bounded_evidence_limitations": bounded_evidence_limitations,
    }
    return ExactCapabilityEvidenceExecution(
        runner_id=runner_id,
        capability_manifest_sha256=manifest.manifest_sha256,
        evidence_registry_sha256=baseline.registry_sha256,
        target_evidence_ids=tuple(sorted(target_ids)),
        observations=tuple(observations),
        closed_evidence_ids=tuple(closed),
        incomplete_evidence_facets=incomplete,
        bounded_evidence_limitations=bounded_evidence_limitations,
        residual_gap_rows_before=len(baseline.gap_evidence_ids),
        verified_residual_gap_rows_after=len(baseline.gap_evidence_ids) - len(closed),
        transcript_sha256=_sha256(transcript_payload),
    )


def _merge_core_fixture_executions(
    ascii_execution: ExactCapabilityEvidenceExecution,
    unicode_long_execution: ExactCapabilityEvidenceExecution,
    *,
    runner_id: str,
) -> ExactCapabilityEvidenceExecution:
    """Require both exact fixtures and bind their artifacts into one report."""

    if ascii_execution.target_evidence_ids != unicode_long_execution.target_evidence_ids:
        raise AssertionError("Core lexical fixture executions targeted different exact rows")
    if (
        ascii_execution.capability_manifest_sha256
        != unicode_long_execution.capability_manifest_sha256
    ):
        raise AssertionError("Core lexical fixture executions used different manifests")
    if (
        ascii_execution.evidence_registry_sha256
        != unicode_long_execution.evidence_registry_sha256
    ):
        raise AssertionError("Core lexical fixture executions used different registries")

    baseline = capability_evidence_registry()
    registry_rows = {item.evidence_id: item for item in baseline.rows}
    target_ids = set(ascii_execution.target_evidence_ids)
    manifest = capability_manifest()
    id_rows = {
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.evidence.evidence_id in target_ids and item.attribute_qname == "id"
    }
    ref_rows = {
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.evidence.evidence_id in target_ids
        and item.attribute_qname in {"sourceRef", "targetRef"}
    }
    ascii_by_key = {
        (item.evidence_id, item.stage): item
        for item in ascii_execution.observations
    }
    unicode_by_key = {
        (item.evidence_id, item.stage): item
        for item in unicode_long_execution.observations
    }
    observations: list[ExecutedStageObservation] = []
    incomplete: dict[str, dict[str, tuple[str, ...]]] = {}
    closed: list[str] = []
    remaining_limitations: dict[str, tuple[str, ...]] = {}

    for evidence_id in sorted(target_ids):
        row = registry_rows[evidence_id]
        missing_by_stage: dict[str, tuple[str, ...]] = {}
        for requirement in row.stages:
            if requirement.state == "not_applicable":
                continue
            key = (evidence_id, requirement.stage)
            ascii_observation = ascii_by_key[key]
            unicode_observation = unicode_by_key[key]
            proven_facets = set(ascii_observation.proven_facets) | set(
                unicode_observation.proven_facets
            )
            required_facets = set(requirement.required_facets)
            if evidence_id in id_rows:
                required_facets.add(
                    "lexical_domain_exercised:unicode_xml_ncname_over_160"
                )
            if evidence_id in ref_rows:
                required_facets.add(
                    "reference_domain_exercised:unicode_xml_ncname_over_160"
                )
            if requirement.stage == "di":
                required_facets.add(
                    "di_identity_domain_exercised:unicode_xml_ncname_over_160"
                )

            artifacts = tuple(sorted(
                (
                    *(
                        ArtifactDigest(
                            f"fixture:ascii:{item.label}", item.sha256,
                        )
                        for item in ascii_observation.artifacts
                    ),
                    *(
                        ArtifactDigest(
                            f"fixture:unicode-long:{item.label}", item.sha256,
                        )
                        for item in unicode_observation.artifacts
                    ),
                ),
                key=lambda item: (item.label, item.sha256),
            ))
            assertion_codes = tuple(sorted({
                *ascii_observation.assertion_codes,
                *unicode_observation.assertion_codes,
                "ascii_fixture_execution_bound",
                "unicode_long_ncname_fixture_execution_bound",
            }))
            payload = {
                "runner_id": runner_id,
                "manifest_sha256": ascii_execution.capability_manifest_sha256,
                "registry_sha256": ascii_execution.evidence_registry_sha256,
                "evidence_id": evidence_id,
                "stage": requirement.stage,
                "proven_facets": sorted(proven_facets),
                "artifacts": [asdict(item) for item in artifacts],
                "assertion_codes": list(assertion_codes),
                "source_observations": {
                    "ascii": ascii_observation.observation_sha256,
                    "unicode_long": unicode_observation.observation_sha256,
                },
            }
            observations.append(ExecutedStageObservation(
                evidence_id=evidence_id,
                stage=requirement.stage,
                proven_facets=tuple(payload["proven_facets"]),
                artifacts=artifacts,
                assertion_codes=assertion_codes,
                observation_sha256=_sha256(payload),
            ))
            missing = tuple(sorted(required_facets - proven_facets))
            if missing:
                missing_by_stage[requirement.stage] = missing
        if missing_by_stage:
            incomplete[evidence_id] = missing_by_stage
            if evidence_id in id_rows:
                remaining_limitations[evidence_id] = (
                    ASCII_XML_ID_LEXICAL_LIMITATION,
                )
        else:
            closed.append(evidence_id)

    transcript_payload = {
        "runner_id": runner_id,
        "manifest_sha256": ascii_execution.capability_manifest_sha256,
        "registry_sha256": ascii_execution.evidence_registry_sha256,
        "target_evidence_ids": sorted(target_ids),
        "observations": [asdict(item) for item in observations],
        "closed_evidence_ids": closed,
        "incomplete_evidence_facets": incomplete,
        "bounded_evidence_limitations": remaining_limitations,
        "source_transcripts": {
            "ascii": ascii_execution.transcript_sha256,
            "unicode_long": unicode_long_execution.transcript_sha256,
        },
    }
    return ExactCapabilityEvidenceExecution(
        runner_id=runner_id,
        capability_manifest_sha256=ascii_execution.capability_manifest_sha256,
        evidence_registry_sha256=ascii_execution.evidence_registry_sha256,
        target_evidence_ids=tuple(sorted(target_ids)),
        observations=tuple(observations),
        closed_evidence_ids=tuple(closed),
        incomplete_evidence_facets=incomplete,
        bounded_evidence_limitations=remaining_limitations,
        residual_gap_rows_before=len(baseline.gap_evidence_ids),
        verified_residual_gap_rows_after=(
            len(baseline.gap_evidence_ids) - len(closed)
        ),
        transcript_sha256=_sha256(transcript_payload),
    )
