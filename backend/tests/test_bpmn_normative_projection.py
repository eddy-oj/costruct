from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter
from typing import Any
from uuid import UUID
from xml.etree import ElementTree

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.bpmn.completion import evaluate_bpmn_goal_completion_gate
from app.bpmn.io_service import (
    commit_bpmn_xml_import,
    export_bpmn_definition_xml,
    preview_bpmn_xml_import,
)
from app.bpmn.normative_codec import (
    parse_bpmn_normative_document,
    serialize_bpmn_normative_document,
)
from app.bpmn.normative_document import (
    BpmnNormativeDocumentV1,
    BpmnNormativeOccurrenceV1,
)
from app.bpmn.schemas import (
    BpmnDomainError,
    BpmnNormativeProjectionBinding,
    BpmnNormativeProjectionSelection,
    BpmnProcessDocument,
)
from app.bpmn.standard_import import (
    MAX_IMPLICIT_PROJECTION_ATTEMPTS,
    MAX_NORMATIVE_PROJECTION_VIEWS,
    BpmnNormativeProjectionResult,
    BpmnProjectionViewBudgetError,
    normative_native_projection_equivalent,
    normative_projection_views,
    parse_standard_bpmn_document,
    project_bpmn_normative_document,
)
from app.bpmn.xml_codec import BpmnXmlCodecError
from app.database import SessionLocal
from app.models import BpmnDefinition, Board, CanvasNode, Organization, Project, ProjectVersion, User
from app.project_versions import reconstruct_version_state


MODEL = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"


RICH_PROJECTION_XML = f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Projection"
 targetNamespace="urn:costruct:test:normative-projection">
 <bpmn:collaboration id="Collaboration_Main" name="Order collaboration">
  <bpmn:participant id="Participant_Primary" name="Buyer" processRef="Process_Main"/>
  <bpmn:participant id="Participant_Seller" name="Seller"/>
 </bpmn:collaboration>
 <bpmn:process id="Process_Main" name="Order approval" isExecutable="false">
  <bpmn:laneSet id="LaneSet_Main">
   <bpmn:lane id="Lane_Review" name="Review">
    <bpmn:flowNodeRef>Start</bpmn:flowNodeRef>
    <bpmn:flowNodeRef>Task</bpmn:flowNodeRef>
   </bpmn:lane>
   <bpmn:lane id="Lane_Approval" name="Approval">
    <bpmn:flowNodeRef>End</bpmn:flowNodeRef>
   </bpmn:lane>
  </bpmn:laneSet>
  <bpmn:startEvent id="Start" name="Received"/>
  <bpmn:userTask id="Task" name="Review order"/>
  <bpmn:endEvent id="End" name="Approved"/>
  <bpmn:sequenceFlow id="Flow_1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="Flow_2" sourceRef="Task" targetRef="End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram_Main">
  <bpmndi:BPMNPlane id="Plane_Main" bpmnElement="Collaboration_Main">
   <bpmndi:BPMNShape id="Shape_Primary" bpmnElement="Participant_Primary" isHorizontal="true">
    <dc:Bounds x="100" y="80" width="800" height="300"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Seller" bpmnElement="Participant_Seller" isHorizontal="true">
    <dc:Bounds x="100" y="420" width="800" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Review" bpmnElement="Lane_Review" isHorizontal="true">
    <dc:Bounds x="100" y="176" width="800" height="100"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Approval" bpmnElement="Lane_Approval" isHorizontal="true">
    <dc:Bounds x="100" y="276" width="800" height="88"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start">
    <dc:Bounds x="180" y="205" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Task" bpmnElement="Task">
    <dc:Bounds x="360" y="185" width="100" height="80"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End" bpmnElement="End">
    <dc:Bounds x="700" y="302" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_1" bpmnElement="Flow_1">
    <di:waypoint x="216" y="223"/>
    <di:waypoint x="300" y="223"/>
    <di:waypoint x="300" y="225"/>
    <di:waypoint x="360" y="225"/>
   </bpmndi:BPMNEdge>
   <bpmndi:BPMNEdge id="Edge_2" bpmnElement="Flow_2">
    <di:waypoint x="460" y="223"/>
    <di:waypoint x="580" y="223"/>
    <di:waypoint x="580" y="320"/>
    <di:waypoint x="700" y="320"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


OPTIONAL_DI_ID_XML = f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Optional_DI_Ids"
 targetNamespace="urn:costruct:test:optional-di-ids">
 <bpmn:process id="Process_No_DI_Ids" name="Optional DI identities">
  <bpmn:startEvent id="Start_No_DI_Id" name="Start"/>
  <bpmn:endEvent id="End_No_DI_Id" name="End"/>
  <bpmn:sequenceFlow id="Flow_No_DI_Id" sourceRef="Start_No_DI_Id" targetRef="End_No_DI_Id"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram>
  <bpmndi:BPMNPlane bpmnElement="Process_No_DI_Ids">
   <bpmndi:BPMNShape bpmnElement="Start_No_DI_Id">
    <dc:Bounds x="100" y="120" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape bpmnElement="End_No_DI_Id">
    <dc:Bounds x="340" y="120" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge bpmnElement="Flow_No_DI_Id">
    <di:waypoint x="136" y="138"/><di:waypoint x="340" y="138"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _optional_di_id_multi_view_xml(
    *,
    process_name: str = "Anonymous DI views",
) -> str:
    def diagram(*, start_x: int, end_x: int, y: int) -> str:
        return f'''
 <bpmndi:BPMNDiagram>
  <bpmndi:BPMNPlane bpmnElement="Process_Anonymous_Views">
   <bpmndi:BPMNShape bpmnElement="Start_Anonymous_Views">
    <dc:Bounds x="{start_x}" y="{y}" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape bpmnElement="End_Anonymous_Views">
    <dc:Bounds x="{end_x}" y="{y}" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge bpmnElement="Flow_Anonymous_Views">
    <di:waypoint x="{start_x + 36}" y="{y + 18}"/>
    <di:waypoint x="{end_x}" y="{y + 18}"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>'''

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Anonymous_Views"
 targetNamespace="urn:costruct:test:anonymous-di-views">
 <bpmn:process id="Process_Anonymous_Views" name="{process_name}">
  <bpmn:startEvent id="Start_Anonymous_Views" name="Start"/>
  <bpmn:endEvent id="End_Anonymous_Views" name="End"/>
  <bpmn:sequenceFlow id="Flow_Anonymous_Views"
   sourceRef="Start_Anonymous_Views" targetRef="End_Anonymous_Views"/>
 </bpmn:process>
{diagram(start_x=100, end_x=340, y=120)}
{diagram(start_x=620, end_x=940, y=420)}
</bpmn:definitions>'''


def _selection_fixture_xml() -> str:
    def diagram(number: int) -> str:
        return f'''
 <bpmndi:BPMNDiagram id="Diagram_{number}">
  <bpmndi:BPMNPlane id="Plane_{number}" bpmnElement="Process_1">
   <bpmndi:BPMNShape id="Shape_Start_{number}" bpmnElement="Start_1">
    <dc:Bounds x="100" y="100" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_{number}" bpmnElement="End_1">
    <dc:Bounds x="300" y="100" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_{number}" bpmnElement="Flow_1">
    <di:waypoint x="136" y="118"/><di:waypoint x="300" y="118"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>'''

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Selection"
 targetNamespace="urn:costruct:test:normative-selection">
 <bpmn:process id="Process_1" name="Process 1">
  <bpmn:startEvent id="Start_1" name="Start 1"/>
  <bpmn:endEvent id="End_1" name="End 1"/>
  <bpmn:sequenceFlow id="Flow_1" sourceRef="Start_1" targetRef="End_1"/>
 </bpmn:process>
{diagram(1)}
{diagram(2)}
</bpmn:definitions>'''


def _many_projection_views_xml(
    count: int,
    *,
    projectable_index: int | None = None,
) -> str:
    diagrams = []
    for index in range(count):
        name = (
            ""
            if index == projectable_index
            else f' name="Graph-only view {index}"'
        )
        diagrams.append(f'''
 <bpmndi:BPMNDiagram id="Diagram_Budget_{index}"{name}>
  <bpmndi:BPMNPlane id="Plane_Budget_{index}" bpmnElement="Process_Budget">
   <bpmndi:BPMNShape id="Shape_Start_Budget_{index}" bpmnElement="Start_Budget">
    <dc:Bounds x="100" y="100" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_Budget_{index}" bpmnElement="End_Budget">
    <dc:Bounds x="300" y="100" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_Budget_{index}" bpmnElement="Flow_Budget">
    <di:waypoint x="136" y="118"/><di:waypoint x="300" y="118"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>''')
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_View_Budget"
 targetNamespace="urn:costruct:test:view-budget">
 <bpmn:process id="Process_Budget" name="Budget process">
  <bpmn:startEvent id="Start_Budget" name="Start"/>
  <bpmn:endEvent id="End_Budget" name="End"/>
  <bpmn:sequenceFlow id="Flow_Budget" sourceRef="Start_Budget" targetRef="End_Budget"/>
 </bpmn:process>
{''.join(diagrams)}
</bpmn:definitions>'''


def _reordered_process_plane_fixture_xml() -> str:
    def diagram(name: str, y: int) -> str:
        return f'''
 <bpmndi:BPMNDiagram id="Diagram_{name}">
  <bpmndi:BPMNPlane id="Plane_{name}" bpmnElement="Process_{name}">
   <bpmndi:BPMNShape id="Shape_Start_{name}" bpmnElement="Start_{name}">
    <dc:Bounds x="100" y="{y}" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_{name}" bpmnElement="End_{name}">
    <dc:Bounds x="300" y="{y}" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_{name}" bpmnElement="Flow_{name}">
    <di:waypoint x="136" y="{y + 18}"/><di:waypoint x="300" y="{y + 18}"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>'''

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Reordered_Process_Planes"
 targetNamespace="urn:costruct:test:reordered-process-planes">
 <bpmn:process id="Process_A" name="Process A">
  <bpmn:startEvent id="Start_A" name="Start A"/>
  <bpmn:endEvent id="End_A" name="End A"/>
  <bpmn:sequenceFlow id="Flow_A" sourceRef="Start_A" targetRef="End_A"/>
 </bpmn:process>
 <bpmn:process id="Process_B" name="Process B">
  <bpmn:startEvent id="Start_B" name="Start B"/>
  <bpmn:endEvent id="End_B" name="End B"/>
  <bpmn:sequenceFlow id="Flow_B" sourceRef="Start_B" targetRef="End_B"/>
 </bpmn:process>
{diagram("B", 100)}
{diagram("A", 300)}
</bpmn:definitions>'''


def _multiple_process_fixture_xml() -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Multiple"
 targetNamespace="urn:costruct:test:normative-multiple-processes">
 <bpmn:collaboration id="Collaboration_Multiple" name="Two processes">
  <bpmn:participant id="Participant_2" name="Participant two" processRef="Process_2"/>
  <bpmn:participant id="Participant_1" name="Participant one" processRef="Process_1"/>
 </bpmn:collaboration>
 <bpmn:process id="Process_1" name="Process 1">
  <bpmn:startEvent id="Start_1" name="Start 1"/>
  <bpmn:endEvent id="End_1" name="End 1"/>
  <bpmn:sequenceFlow id="Flow_1" sourceRef="Start_1" targetRef="End_1"/>
 </bpmn:process>
 <bpmn:process id="Process_2" name="Process 2">
  <bpmn:startEvent id="Start_2" name="Start 2"/>
  <bpmn:endEvent id="End_2" name="End 2"/>
  <bpmn:sequenceFlow id="Flow_2" sourceRef="Start_2" targetRef="End_2"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram_1">
  <bpmndi:BPMNPlane id="Plane_1" bpmnElement="Collaboration_Multiple">
   <bpmndi:BPMNShape id="Shape_Participant_1_D1" bpmnElement="Participant_1" isHorizontal="true">
    <dc:Bounds x="80" y="80" width="520" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Participant_2_D1" bpmnElement="Participant_2" isHorizontal="true">
    <dc:Bounds x="80" y="300" width="520" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Start_1" bpmnElement="Start_1">
    <dc:Bounds x="180" y="140" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_1" bpmnElement="End_1">
    <dc:Bounds x="440" y="140" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_1" bpmnElement="Flow_1">
    <di:waypoint x="216" y="158"/><di:waypoint x="440" y="158"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
 <bpmndi:BPMNDiagram id="Diagram_2">
  <bpmndi:BPMNPlane id="Plane_2" bpmnElement="Collaboration_Multiple">
   <bpmndi:BPMNShape id="Shape_Participant_1_D2" bpmnElement="Participant_1" isHorizontal="true">
    <dc:Bounds x="80" y="80" width="520" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Participant_2_D2" bpmnElement="Participant_2" isHorizontal="true">
    <dc:Bounds x="80" y="300" width="520" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Start_2" bpmnElement="Start_2">
    <dc:Bounds x="180" y="360" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_2" bpmnElement="End_2">
    <dc:Bounds x="440" y="360" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_2" bpmnElement="Flow_2">
    <di:waypoint x="216" y="378"/><di:waypoint x="440" y="378"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _reordered_multi_collaboration_fixture_xml() -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:dc="{DC}" xmlns:di="{DI}" id="Definitions_Reordered"
 targetNamespace="urn:costruct:test:normative-reordered-selection">
 <bpmn:collaboration id="Collaboration_Unrelated" name="Unrelated collaboration">
  <bpmn:participant id="Participant_Unrelated" name="Unrelated black box"/>
 </bpmn:collaboration>
 <bpmn:collaboration id="Collaboration_A" name="Collaboration A">
  <bpmn:participant id="Participant_A" name="Participant A" processRef="Process_A"/>
 </bpmn:collaboration>
 <bpmn:collaboration id="Collaboration_B" name="Collaboration B">
  <bpmn:participant id="Participant_B" name="Participant B" processRef="Process_B"/>
 </bpmn:collaboration>
 <bpmn:process id="Process_A" name="Process A">
  <bpmn:startEvent id="Start_A" name="Start A"/>
  <bpmn:endEvent id="End_A" name="End A"/>
  <bpmn:sequenceFlow id="Flow_A" sourceRef="Start_A" targetRef="End_A"/>
 </bpmn:process>
 <bpmn:process id="Process_B" name="Process B">
  <bpmn:startEvent id="Start_B" name="Start B"/>
  <bpmn:endEvent id="End_B" name="End B"/>
  <bpmn:sequenceFlow id="Flow_B" sourceRef="Start_B" targetRef="End_B"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram_B">
  <bpmndi:BPMNPlane id="Plane_B" bpmnElement="Collaboration_B">
   <bpmndi:BPMNShape id="Shape_Participant_B" bpmnElement="Participant_B" isHorizontal="true">
    <dc:Bounds x="80" y="80" width="520" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Start_B" bpmnElement="Start_B">
    <dc:Bounds x="180" y="140" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_B" bpmnElement="End_B">
    <dc:Bounds x="440" y="140" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_B" bpmnElement="Flow_B">
    <di:waypoint x="216" y="158"/><di:waypoint x="440" y="158"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
 <bpmndi:BPMNDiagram id="Diagram_A">
  <bpmndi:BPMNPlane id="Plane_A" bpmnElement="Collaboration_A">
   <bpmndi:BPMNShape id="Shape_Participant_A" bpmnElement="Participant_A" isHorizontal="true">
    <dc:Bounds x="80" y="300" width="520" height="160"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Start_A" bpmnElement="Start_A">
    <dc:Bounds x="180" y="360" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End_A" bpmnElement="End_A">
    <dc:Bounds x="440" y="360" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_A" bpmnElement="Flow_A">
    <di:waypoint x="216" y="378"/><di:waypoint x="440" y="378"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
 <bpmndi:BPMNDiagram id="Diagram_Unrelated">
  <bpmndi:BPMNPlane id="Plane_Unrelated" bpmnElement="Collaboration_Unrelated">
   <bpmndi:BPMNShape id="Shape_Participant_Unrelated" bpmnElement="Participant_Unrelated" isHorizontal="true">
    <dc:Bounds x="680" y="80" width="360" height="160"/>
   </bpmndi:BPMNShape>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _occurrence(
    document: BpmnNormativeDocumentV1,
    xml_id: str,
) -> BpmnNormativeOccurrenceV1:
    matches = [item for item in document.occurrences if item.xml_id == xml_id]
    assert len(matches) == 1, xml_id
    return matches[0]


def _child_occurrences(
    document: BpmnNormativeDocumentV1,
    parent_xml_id: str,
    local_name: str,
) -> list[BpmnNormativeOccurrenceV1]:
    by_key = {item.key: item for item in document.occurrences}
    parent = _occurrence(document, parent_xml_id)
    return [
        by_key[key]
        for key in parent.child_keys
        if by_key[key].name.local_name == local_name
    ]


def _binding_map(
    bindings: tuple[BpmnNormativeProjectionBinding, ...] | list[BpmnNormativeProjectionBinding],
) -> dict[tuple[str, str, int], str]:
    identities = [
        (item.native_kind, item.native_key, item.ordinal)
        for item in bindings
    ]
    assert len(identities) == len(set(identities))
    return {
        (item.native_kind, item.native_key, item.ordinal): item.occurrence_key
        for item in bindings
    }


def _assert_binding(
    bindings: dict[tuple[str, str, int], str],
    *,
    native_kind: str,
    native_key: str,
    occurrence: BpmnNormativeOccurrenceV1,
    ordinal: int = 0,
) -> None:
    assert bindings[(native_kind, native_key, ordinal)] == occurrence.key


def test_projection_is_deterministic_and_binds_every_visible_semantic_and_di_occurrence() -> None:
    normative = parse_bpmn_normative_document(RICH_PROJECTION_XML)

    first = project_bpmn_normative_document(normative)
    second = project_bpmn_normative_document(normative)

    assert isinstance(first, BpmnNormativeProjectionResult)
    assert first == second
    assert isinstance(first.selection, BpmnNormativeProjectionSelection)
    assert all(
        isinstance(item, BpmnNormativeProjectionBinding)
        for item in first.occurrence_bindings
    )
    assert first.document.normative_document == normative
    assert first.document.normative_projection_selection == first.selection
    assert first.document.normative_projection_bindings == list(first.occurrence_bindings)

    assert first.selection == BpmnNormativeProjectionSelection(
        process_occurrence_key=_occurrence(normative, "Process_Main").key,
        collaboration_occurrence_key=_occurrence(
            normative,
            "Collaboration_Main",
        ).key,
        diagram_occurrence_key=_occurrence(normative, "Diagram_Main").key,
        plane_occurrence_key=_occurrence(normative, "Plane_Main").key,
        primary_participant_occurrence_key=_occurrence(
            normative,
            "Participant_Primary",
        ).key,
    )

    bindings = _binding_map(first.occurrence_bindings)
    expected_top_level = {
        ("definitions", "Participant_Primary", 0): normative.definitions_key,
        ("process", "Participant_Primary", 0): _occurrence(normative, "Process_Main").key,
        ("collaboration", "Participant_Primary", 0): _occurrence(
            normative,
            "Collaboration_Main",
        ).key,
        ("participant", "Participant_Primary", 0): _occurrence(
            normative,
            "Participant_Primary",
        ).key,
        ("pool", "Participant_Seller", 0): _occurrence(
            normative,
            "Participant_Seller",
        ).key,
        ("lane_set", "Participant_Primary:process", 0): _occurrence(
            normative,
            "LaneSet_Main",
        ).key,
        ("diagram", "Participant_Primary", 0): _occurrence(normative, "Diagram_Main").key,
        ("plane", "Participant_Primary", 0): _occurrence(normative, "Plane_Main").key,
    }
    for identity, occurrence_key in expected_top_level.items():
        assert bindings[identity] == occurrence_key

    for native_kind, xml_ids in {
        "lane": ("Lane_Review", "Lane_Approval"),
        "node": ("Start", "Task", "End"),
        "flow": ("Flow_1", "Flow_2"),
    }.items():
        for xml_id in xml_ids:
            _assert_binding(
                bindings,
                native_kind=native_kind,
                native_key=xml_id,
                occurrence=_occurrence(normative, xml_id),
            )

    for owner_key, shape_xml_id in {
        "Participant_Primary": "Shape_Primary",
        "Participant_Seller": "Shape_Seller",
        "Lane_Review": "Shape_Review",
        "Lane_Approval": "Shape_Approval",
        "Start": "Shape_Start",
        "Task": "Shape_Task",
        "End": "Shape_End",
    }.items():
        shape = _occurrence(normative, shape_xml_id)
        bounds = _child_occurrences(normative, shape_xml_id, "Bounds")
        assert len(bounds) == 1
        _assert_binding(
            bindings,
            native_kind="shape",
            native_key=owner_key,
            occurrence=shape,
        )
        _assert_binding(
            bindings,
            native_kind="bounds",
            native_key=owner_key,
            occurrence=bounds[0],
        )

    for owner_key, edge_xml_id, waypoint_count in (
        ("Flow_1", "Edge_1", 4),
        ("Flow_2", "Edge_2", 4),
    ):
        edge = _occurrence(normative, edge_xml_id)
        waypoints = _child_occurrences(normative, edge_xml_id, "waypoint")
        assert len(waypoints) == waypoint_count
        _assert_binding(
            bindings,
            native_kind="edge",
            native_key=owner_key,
            occurrence=edge,
        )
        for ordinal, waypoint in enumerate(waypoints):
            _assert_binding(
                bindings,
                native_kind="waypoint",
                native_key=owner_key,
                occurrence=waypoint,
                ordinal=ordinal,
            )

    # Projection metadata is ordinary schema data, not an in-memory side
    # table: a JSON persistence round trip must retain every occurrence key.
    reloaded = BpmnProcessDocument.model_validate(
        first.document.model_dump(mode="json")
    )
    assert reloaded == first.document
    assert reloaded.normative_projection_selection == first.selection
    assert reloaded.normative_projection_bindings == list(first.occurrence_bindings)


def test_optional_horizontal_di_appearance_is_preserved_without_becoming_a_projection_gate() -> None:
    omitted = RICH_PROJECTION_XML.replace(' isHorizontal="true"', "")

    preview = preview_bpmn_xml_import(omitted)

    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert 'isHorizontal=' not in preview["canonical_xml"]
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    assert projected.normative_document is not None
    assert normative_native_projection_equivalent(
        projected,
        parse_standard_bpmn_document(omitted),
    )

    explicit_vertical_participant = RICH_PROJECTION_XML.replace(
        'bpmnElement="Participant_Primary" isHorizontal="true"',
        'bpmnElement="Participant_Primary" isHorizontal="false"',
        1,
    )
    accepted = preview_bpmn_xml_import(explicit_vertical_participant)
    assert accepted["valid"] is True
    assert accepted["supported_for_commit"] is True
    assert accepted["blocker_codes"] == []
    assert 'bpmnElement="Participant_Primary" isHorizontal="false"' in accepted["canonical_xml"]


@pytest.mark.parametrize("lexical", ["false", "0"])
def test_explicit_false_parallel_multiple_remains_graph_authority(
    lexical: str,
) -> None:
    source = RICH_PROJECTION_XML.replace(
        '<bpmn:startEvent id="Start" name="Received"/>',
        f'<bpmn:startEvent id="Start" name="Received" parallelMultiple="{lexical}"/>',
        1,
    )

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert f'parallelMultiple="{lexical}"' in preview["canonical_xml"]
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    start = next(node for node in projected.nodes if node.key == "Start")
    assert start.event_definition == "none"
    assert normative_native_projection_equivalent(
        projected,
        parse_standard_bpmn_document(source),
    )

    invalid = source.replace(
        f'parallelMultiple="{lexical}"',
        'parallelMultiple="true"',
        1,
    )
    rejected = preview_bpmn_xml_import(invalid)
    assert rejected["valid"] is True, rejected["validation_report"]
    assert rejected["supported_for_commit"] is False
    assert rejected["blocker_codes"] == ["bpmn_import_not_lossless"]


def test_qualified_wildcard_attribute_remains_graph_authority_without_a_legacy_binding() -> None:
    source = RICH_PROJECTION_XML.replace(
        f'xmlns:di="{DI}"',
        f'xmlns:di="{DI}" xmlns:evidence="urn:costruct:test:evidence"',
        1,
    ).replace(
        '<bpmn:userTask id="Task" name="Review order"/>',
        '<bpmn:userTask id="Task" name="Review order" evidence:probe="literal"/>',
        1,
    )

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert 'probe="literal"' in preview["canonical_xml"]
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    assert projected.native_attribute_bindings == []
    assert projected.normative_document is not None


def test_identity_aware_reference_attribute_remains_normative_graph_authority() -> None:
    source = RICH_PROJECTION_XML.replace(
        ' <bpmn:collaboration id="Collaboration_Main"',
        ' <bpmn:message id="Message_Review" name="Review message"/>\n'
        ' <bpmn:collaboration id="Collaboration_Main"',
        1,
    ).replace(
        '<bpmn:userTask id="Task" name="Review order"/>',
        '<bpmn:receiveTask id="Task" name="Review order" messageRef="Message_Review"/>',
        1,
    )

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert 'messageRef="Message_Review"' in preview["canonical_xml"]
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    assert projected.native_attribute_bindings == []
    assert projected.normative_document is not None
    assert normative_native_projection_equivalent(
        projected,
        parse_standard_bpmn_document(source),
    )


def test_collaboration_scoped_artifact_and_association_are_real_native_canvas_elements() -> None:
    source = RICH_PROJECTION_XML.replace(
        ' </bpmn:collaboration>',
        '  <bpmn:textAnnotation id="Review_Note"><bpmn:text>Review evidence</bpmn:text></bpmn:textAnnotation>\n'
        '  <bpmn:association id="Note_Association" sourceRef="Review_Note" targetRef="Task" associationDirection="One"/>\n'
        ' </bpmn:collaboration>',
        1,
    ).replace(
        '  </bpmndi:BPMNPlane>',
        '   <bpmndi:BPMNShape id="Shape_Review_Note" bpmnElement="Review_Note">\n'
        '    <dc:Bounds x="500" y="90" width="140" height="54"/>\n'
        '   </bpmndi:BPMNShape>\n'
        '   <bpmndi:BPMNEdge id="Edge_Note_Association" bpmnElement="Note_Association">\n'
        '    <di:waypoint x="570" y="144"/><di:waypoint x="570" y="170"/>'
        '<di:waypoint x="410" y="170"/><di:waypoint x="410" y="185"/>\n'
        '   </bpmndi:BPMNEdge>\n'
        '  </bpmndi:BPMNPlane>',
        1,
    )

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    note = next(node for node in projected.nodes if node.key == "Review_Note")
    association = next(flow for flow in projected.flows if flow.key == "Note_Association")
    assert note.node_type == "bpmnAnnotation"
    assert note.name == "Review evidence"
    assert (association.source_key, association.target_key) == (
        "Review_Note",
        "Task",
    )
    assert association.flow_kind == "association"
    assert normative_native_projection_equivalent(
        projected,
        parse_standard_bpmn_document(source),
    )


def _nested_conversation_xml() -> str:
    return RICH_PROJECTION_XML.replace(
        " </bpmn:collaboration>",
        '  <bpmn:subConversation id="Outer_Conversation" name="Outer discussion">\n'
        '   <bpmn:participantRef>Participant_Primary</bpmn:participantRef>\n'
        '   <bpmn:participantRef>Participant_Seller</bpmn:participantRef>\n'
        '   <bpmn:conversation id="Inner_Conversation" name="Inner discussion">\n'
        '    <bpmn:participantRef>Participant_Primary</bpmn:participantRef>\n'
        '    <bpmn:participantRef>Participant_Seller</bpmn:participantRef>\n'
        "   </bpmn:conversation>\n"
        "  </bpmn:subConversation>\n"
        " </bpmn:collaboration>",
        1,
    ).replace(
        "  </bpmndi:BPMNPlane>",
        '   <bpmndi:BPMNShape id="Shape_Outer_Conversation" bpmnElement="Outer_Conversation">\n'
        '    <dc:Bounds x="960" y="100" width="150" height="90"/>\n'
        "   </bpmndi:BPMNShape>\n"
        '   <bpmndi:BPMNShape id="Shape_Inner_Conversation" bpmnElement="Inner_Conversation">\n'
        '    <dc:Bounds x="1160" y="230" width="150" height="90"/>\n'
        "   </bpmndi:BPMNShape>\n"
        "  </bpmndi:BPMNPlane>",
        1,
    )


def test_nested_conversation_nodes_preserve_semantic_parent_without_inventing_canvas_containment() -> None:
    source = _nested_conversation_xml()

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    conversations = {item.key: item for item in projected.conversations}
    assert conversations["Outer_Conversation"].parent_subconversation_key is None
    assert (
        conversations["Inner_Conversation"].parent_subconversation_key
        == "Outer_Conversation"
    )
    assert projected.diagram is not None
    shapes = {
        item.key: item for item in projected.diagram.shapes
        if item.shape_kind == "element"
    }
    assert shapes["Outer_Conversation"].parent_key == projected.process.key
    assert shapes["Inner_Conversation"].parent_key == projected.process.key
    canonical_root = ElementTree.fromstring(preview["canonical_xml"])
    outer = canonical_root.find(f".//{{{MODEL}}}subConversation")
    assert outer is not None
    inner = outer.find(f"{{{MODEL}}}conversation")
    assert inner is not None and inner.attrib["id"] == "Inner_Conversation"
    assert normative_native_projection_equivalent(
        projected,
        parse_standard_bpmn_document(source),
    )


async def test_nested_conversation_semantics_persist_with_root_scoped_canvas_shapes() -> None:
    source = _nested_conversation_xml()
    preview = preview_bpmn_xml_import(source)
    assert preview["supported_for_commit"] is True, preview["validation_report"]

    async with SessionLocal() as session:
        user = User(
            email="nested-conversation@example.com",
            display_name="Nested conversation tester",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Nested conversation workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Nested conversation project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Nested conversation board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()

        result = await commit_bpmn_xml_import(
            session,
            project_id=project.id,
            user_id=user.id,
            command={
                "xml": source,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board.id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()

        process_id = UUID(result["process_id"])
        conversation_rows = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.node_type.in_({"bpmnSubConversation", "bpmnConversation"}),
            CanvasNode.deleted_at.is_(None),
        )))
        assert len(conversation_rows) == 2
        by_key = {
            str(row.payload["bpmn_semantic_key"]): row
            for row in conversation_rows
        }
        assert by_key["Outer_Conversation"].parent_node_id == process_id
        assert by_key["Inner_Conversation"].parent_node_id == process_id
        assert (
            by_key["Inner_Conversation"].payload[
                "bpmn_parent_subconversation_key"
            ]
            == "Outer_Conversation"
        )

        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])
        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None
        stored = BpmnProcessDocument.model_validate(definition.semantic_document)
        inner = next(
            item for item in stored.conversations
            if item.key == "Inner_Conversation"
        )
        assert inner.parent_subconversation_key == "Outer_Conversation"
        current = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
        )
        historical = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current["xml"] == historical["xml"] == preview["canonical_xml"]
        reimport = preview_bpmn_xml_import(current["xml"])
        assert reimport["supported_for_commit"] is True, reimport["validation_report"]


def _empty_annotation_xml(annotation_content: str = "") -> str:
    return RICH_PROJECTION_XML.replace(
        " </bpmn:collaboration>",
        f'  <bpmn:textAnnotation id="Empty_Note">{annotation_content}</bpmn:textAnnotation>\n'
        " </bpmn:collaboration>",
        1,
    ).replace(
        "  </bpmndi:BPMNPlane>",
        '   <bpmndi:BPMNShape id="Shape_Empty_Note" bpmnElement="Empty_Note">\n'
        '    <dc:Bounds x="500" y="90" width="140" height="54"/>\n'
        "   </bpmndi:BPMNShape>\n"
        "  </bpmndi:BPMNPlane>",
        1,
    )


@pytest.mark.parametrize(
    "annotation_content",
    ["", "<bpmn:text/>", "<bpmn:text>   </bpmn:text>"],
)
def test_empty_text_annotation_remains_blank_native_canvas_content(
    annotation_content: str,
) -> None:
    source = _empty_annotation_xml(annotation_content)

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    annotation = next(node for node in projected.nodes if node.key == "Empty_Note")
    assert annotation.node_type == "bpmnAnnotation"
    assert annotation.name == ""
    assert normative_native_projection_equivalent(
        projected,
        parse_standard_bpmn_document(source),
    )


async def test_empty_text_annotation_persists_blank_through_canvas_and_exports() -> None:
    source = _empty_annotation_xml()
    preview = preview_bpmn_xml_import(source)
    assert preview["supported_for_commit"] is True, preview["validation_report"]

    async with SessionLocal() as session:
        user = User(
            email="empty-annotation@example.com",
            display_name="Empty annotation tester",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Empty annotation workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Empty annotation project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Empty annotation board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()

        result = await commit_bpmn_xml_import(
            session,
            project_id=project.id,
            user_id=user.id,
            command={
                "xml": source,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board.id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()

        annotation = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.node_type == "bpmnAnnotation",
            CanvasNode.deleted_at.is_(None),
        ))
        assert annotation is not None
        assert annotation.label["text"] == ""

        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])
        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None
        stored = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert next(node for node in stored.nodes if node.key == "Empty_Note").name == ""

        current = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
        )
        historical = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current["xml"] == historical["xml"] == preview["canonical_xml"]
        reimport = preview_bpmn_xml_import(current["xml"])
        assert reimport["supported_for_commit"] is True, reimport["validation_report"]
        reimported = parse_standard_bpmn_document(reimport["canonical_xml"])
        assert next(
            node for node in reimported.nodes if node.key == "Empty_Note"
        ).name == ""


def test_empty_lane_set_remains_graph_authority_without_inventing_a_native_lane() -> None:
    root = ElementTree.fromstring(RICH_PROJECTION_XML)
    lane_set = root.find(f".//{{{MODEL}}}laneSet")
    assert lane_set is not None
    for child in list(lane_set):
        lane_set.remove(child)
    plane = root.find(f".//{{{BPMNDI}}}BPMNPlane")
    assert plane is not None
    for shape in list(plane):
        if (
            shape.tag == f"{{{BPMNDI}}}BPMNShape"
            and shape.attrib.get("bpmnElement") in {"Lane_Review", "Lane_Approval"}
        ):
            plane.remove(shape)
    source = ElementTree.tostring(root, encoding="unicode")

    preview = preview_bpmn_xml_import(source)

    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert 'laneSet id="LaneSet_Main"' in preview["canonical_xml"]
    projected = parse_standard_bpmn_document(preview["canonical_xml"])
    assert projected.lanes == []
    assert projected.normative_document is not None


def test_projection_uses_occurrence_identity_when_all_optional_di_ids_are_omitted() -> None:
    normative = parse_bpmn_normative_document(OPTIONAL_DI_ID_XML)
    diagram_occurrences = [
        item
        for item in normative.occurrences
        if item.name.namespace == BPMNDI and item.name.local_name == "BPMNDiagram"
    ]
    plane_occurrences = [
        item
        for item in normative.occurrences
        if item.name.namespace == BPMNDI and item.name.local_name == "BPMNPlane"
    ]
    shape_occurrences = [
        item
        for item in normative.occurrences
        if item.name.namespace == BPMNDI and item.name.local_name == "BPMNShape"
    ]
    edge_occurrences = [
        item
        for item in normative.occurrences
        if item.name.namespace == BPMNDI and item.name.local_name == "BPMNEdge"
    ]
    assert len(diagram_occurrences) == len(plane_occurrences) == len(edge_occurrences) == 1
    assert len(shape_occurrences) == 2
    assert all(
        item.xml_id is None
        for item in (
            *diagram_occurrences,
            *plane_occurrences,
            *shape_occurrences,
            *edge_occurrences,
        )
    )

    result = project_bpmn_normative_document(normative)
    assert result.selection.diagram_occurrence_key == diagram_occurrences[0].key
    assert result.selection.plane_occurrence_key == plane_occurrences[0].key
    assert result.document.diagram is not None
    assert result.document.diagram.diagram_element_id is None
    assert result.document.diagram.plane_element_id is None
    assert result.document.diagram.xml_id_bindings == []

    bindings = _binding_map(result.occurrence_bindings)
    _assert_binding(
        bindings,
        native_kind="diagram",
        native_key="Process_No_DI_Ids",
        occurrence=diagram_occurrences[0],
    )
    _assert_binding(
        bindings,
        native_kind="plane",
        native_key="Process_No_DI_Ids",
        occurrence=plane_occurrences[0],
    )
    by_key = {item.key: item for item in normative.occurrences}
    for native_key, shape in zip(
        ("Start_No_DI_Id", "End_No_DI_Id"),
        shape_occurrences,
        strict=True,
    ):
        bounds = [
            by_key[key]
            for key in shape.child_keys
            if by_key[key].name.namespace == DC
            and by_key[key].name.local_name == "Bounds"
        ]
        assert len(bounds) == 1 and bounds[0].xml_id is None
        _assert_binding(
            bindings,
            native_kind="shape",
            native_key=native_key,
            occurrence=shape,
        )
        _assert_binding(
            bindings,
            native_kind="bounds",
            native_key=native_key,
            occurrence=bounds[0],
        )

    edge = edge_occurrences[0]
    waypoints = [
        by_key[key]
        for key in edge.child_keys
        if by_key[key].name.namespace == DI
        and by_key[key].name.local_name == "waypoint"
    ]
    assert len(waypoints) == 2
    _assert_binding(
        bindings,
        native_kind="edge",
        native_key="Flow_No_DI_Id",
        occurrence=edge,
    )
    for ordinal, waypoint in enumerate(waypoints):
        _assert_binding(
            bindings,
            native_kind="waypoint",
            native_key="Flow_No_DI_Id",
            occurrence=waypoint,
            ordinal=ordinal,
        )

    serialized = serialize_bpmn_normative_document(normative)
    serialized_root = ElementTree.fromstring(serialized)
    for namespace, local_name in (
        (BPMNDI, "BPMNDiagram"),
        (BPMNDI, "BPMNPlane"),
        (BPMNDI, "BPMNShape"),
        (BPMNDI, "BPMNEdge"),
    ):
        elements = list(serialized_root.iter(f"{{{namespace}}}{local_name}"))
        assert elements
        assert all("id" not in item.attrib for item in elements)

    reparsed = parse_bpmn_normative_document(serialized)
    reprojected = project_bpmn_normative_document(reparsed)
    assert normative_native_projection_equivalent(
        result.document,
        reprojected.document,
    )


def test_view_token_selects_an_alternate_fully_anonymous_di_root_and_is_graph_bound() -> None:
    xml = _optional_di_id_multi_view_xml()
    normative = parse_bpmn_normative_document(xml)
    views = normative_projection_views(normative)
    assert len(views) == 2
    assert [view.diagram_xml_id for view in views] == [None, None]
    assert [view.plane_xml_id for view in views] == [None, None]
    assert len({view.view_token for view in views}) == 2
    assert all(view.view_token.startswith("bpmn-view-v1:") for view in views)

    selected = parse_standard_bpmn_document(
        xml,
        selected_view_token=views[1].view_token,
    )
    assert selected.normative_projection_selection is not None
    assert selected.normative_projection_selection.diagram_occurrence_key == (
        views[1].diagram_occurrence_key
    )
    assert selected.normative_projection_selection.plane_occurrence_key == (
        views[1].plane_occurrence_key
    )
    assert selected.diagram is not None
    assert selected.diagram.diagram_element_id is None
    assert selected.diagram.plane_element_id is None
    selected_shapes = {
        item.key: item
        for item in selected.diagram.shapes
        if item.shape_kind == "element"
    }
    assert selected_shapes["Start_Anonymous_Views"].x == 620
    assert selected_shapes["End_Anonymous_Views"].x == 940

    with pytest.raises(BpmnXmlCodecError):
        parse_standard_bpmn_document(
            xml,
            selected_view_token="bpmn-view-v1:" + "0" * 64,
        )

    changed_xml = _optional_di_id_multi_view_xml(process_name="Changed authority")
    changed_views = normative_projection_views(
        parse_bpmn_normative_document(changed_xml)
    )
    assert views[1].view_token not in {
        view.view_token for view in changed_views
    }
    with pytest.raises(BpmnXmlCodecError):
        parse_standard_bpmn_document(
            changed_xml,
            selected_view_token=views[1].view_token,
        )


@pytest.mark.parametrize(
    "selected_view_token",
    (
        "bpmn-view-v1:" + "0" * 64,
        "stale",
    ),
    ids=("wrong", "stale"),
)
def test_preview_fails_closed_for_wrong_or_stale_view_tokens(
    selected_view_token: str,
) -> None:
    xml = _optional_di_id_multi_view_xml()
    if selected_view_token == "stale":
        original_views = normative_projection_views(
            parse_bpmn_normative_document(xml)
        )
        selected_view_token = original_views[1].view_token
        xml = _optional_di_id_multi_view_xml(process_name="Changed authority")

    preview = preview_bpmn_xml_import(
        xml,
        selected_view_token=selected_view_token,
    )

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is False
    assert preview["blocker_codes"] == ["bpmn_import_not_lossless"]
    assert preview["selected_view"] is None
    assert "No coherent BPMN projection view matches" in (
        preview["validation_report"]["parse_error"] or ""
    )


async def test_optional_di_id_omissions_survive_preview_commit_and_current_version_exports() -> None:
    preview = preview_bpmn_xml_import(OPTIONAL_DI_ID_XML)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["process_count"] == 1
    assert preview["canonical_xml"] is not None

    preview_root = ElementTree.fromstring(preview["canonical_xml"])
    for namespace, local_name in (
        (BPMNDI, "BPMNDiagram"),
        (BPMNDI, "BPMNPlane"),
        (BPMNDI, "BPMNShape"),
        (BPMNDI, "BPMNEdge"),
    ):
        elements = list(preview_root.iter(f"{{{namespace}}}{local_name}"))
        assert elements
        assert all("id" not in item.attrib for item in elements)

    async with SessionLocal() as session:
        user = User(
            email="optional-di-identities@example.com",
            display_name="Optional DI identity tester",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Optional DI identity workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Optional DI identity project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Optional DI identity board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()

        result = await commit_bpmn_xml_import(
            session,
            project_id=project.id,
            user_id=user.id,
            command={
                "xml": OPTIONAL_DI_ID_XML,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board.id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()

        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])
        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None
        stored = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert stored.normative_document is not None
        assert stored.normative_projection_selection is not None
        assert stored.diagram is not None
        assert stored.diagram.diagram_element_id is None
        assert stored.diagram.plane_element_id is None
        assert stored.diagram.xml_id_bindings == []

        authoritative = project_bpmn_normative_document(stored.normative_document)
        assert normative_native_projection_equivalent(stored, authoritative.document)
        assert _binding_map(stored.normative_projection_bindings) == _binding_map(
            authoritative.occurrence_bindings
        )

        current_export = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
        )
        version_export = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current_export["xml"] == version_export["xml"]
        assert current_export["xml"] == preview["canonical_xml"]

        exported_graph = parse_bpmn_normative_document(current_export["xml"])
        for occurrence in exported_graph.occurrences:
            if (
                occurrence.name.namespace == BPMNDI
                and occurrence.name.local_name
                in {"BPMNDiagram", "BPMNPlane", "BPMNShape", "BPMNEdge"}
            ):
                assert occurrence.xml_id is None


async def test_alternate_anonymous_di_view_token_survives_preview_and_commit() -> None:
    xml = _optional_di_id_multi_view_xml()
    normative = parse_bpmn_normative_document(xml)
    views = normative_projection_views(normative)
    assert len(views) == 2
    alternate_view = views[1]

    preview = preview_bpmn_xml_import(
        xml,
        selected_view_token=alternate_view.view_token,
    )
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert [item["view_token"] for item in preview["available_views"]] == [
        view.view_token for view in views
    ]
    assert preview["selected_view"] == preview["available_views"][1]
    assert preview["selected_view"]["diagram_xml_id"] is None
    assert preview["selected_view"]["plane_xml_id"] is None
    assert (
        preview["semantic_document"]["normative_projection_selection"]
        ["diagram_occurrence_key"]
        == alternate_view.diagram_occurrence_key
    )

    async with SessionLocal() as session:
        user = User(
            email="anonymous-view-token@example.com",
            display_name="Anonymous view token tester",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Anonymous view token workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Anonymous view token project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Anonymous view token board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()

        with pytest.raises(BpmnDomainError) as rejected:
            await commit_bpmn_xml_import(
                session,
                project_id=project.id,
                user_id=user.id,
                command={
                    "xml": xml,
                    "selection": {
                        "view_token": "bpmn-view-v1:" + "0" * 64,
                    },
                    "destination": {
                        "kind": "existing_board",
                        "board_id": str(board.id),
                        "expected_board_revision": 0,
                    },
                    "target": {"kind": "new_process"},
                },
            )
        assert rejected.value.code == "bpmn_import_validation_failed"

        result = await commit_bpmn_xml_import(
            session,
            project_id=project.id,
            user_id=user.id,
            command={
                "xml": xml,
                "selection": {"view_token": alternate_view.view_token},
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board.id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()

        assert result["selected_view"] == preview["selected_view"]
        definition = await session.get(
            BpmnDefinition,
            UUID(result["definition_id"]),
        )
        assert definition is not None
        stored = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert stored.normative_document is not None
        assert stored.normative_projection_selection is not None
        assert stored.normative_projection_selection.diagram_occurrence_key == (
            alternate_view.diagram_occurrence_key
        )
        assert stored.normative_projection_selection.plane_occurrence_key == (
            alternate_view.plane_occurrence_key
        )
        assert stored.diagram is not None
        stored_shapes = {
            item.key: item
            for item in stored.diagram.shapes
            if item.shape_kind == "element"
        }
        assert stored_shapes["Start_Anonymous_Views"].x == 620
        assert stored_shapes["End_Anonymous_Views"].x == 940


def test_projection_defaults_to_first_diagram_and_honors_an_explicit_diagram_selection() -> None:
    normative = parse_bpmn_normative_document(_selection_fixture_xml())

    process_one = _occurrence(normative, "Process_1")
    diagram_one = _occurrence(normative, "Diagram_1")
    default_projection = project_bpmn_normative_document(normative)
    assert default_projection.selection.process_occurrence_key == process_one.key
    assert default_projection.selection.diagram_occurrence_key == diagram_one.key
    assert default_projection.document.diagram is not None
    assert default_projection.document.diagram.diagram_element_id == "Diagram_1"

    diagram_two = _occurrence(normative, "Diagram_2")
    projected = project_bpmn_normative_document(
        normative,
        selected_process_occurrence_key=process_one.key,
        selected_diagram_occurrence_key=diagram_two.key,
    )
    assert projected.document.process.process_element_id == "Process_1"
    assert projected.document.diagram is not None
    assert projected.document.diagram.diagram_element_id == "Diagram_2"
    assert projected.selection.process_occurrence_key == process_one.key
    assert projected.selection.diagram_occurrence_key == diagram_two.key


def test_preview_accepts_named_diagram_and_exposes_all_views() -> None:
    xml = _selection_fixture_xml().replace(
        '<bpmndi:BPMNDiagram id="Diagram_1">',
        '<bpmndi:BPMNDiagram id="Diagram_1" name="Named graph-only view">',
    )

    preview = preview_bpmn_xml_import(xml)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert [item["diagram_xml_id"] for item in preview["available_views"]] == [
        "Diagram_1",
        "Diagram_2",
    ]
    assert preview["available_views"][0]["diagram_name"] == "Named graph-only view"
    assert preview["selected_view"]["diagram_xml_id"] == "Diagram_1"
    assert 'name="Named graph-only view"' in preview["canonical_xml"]

    first_view_token = preview["available_views"][0]["view_token"]
    explicit_first = preview_bpmn_xml_import(
        xml,
        selected_view_token=first_view_token,
    )
    assert explicit_first["supported_for_commit"] is True
    assert explicit_first["selected_view"]["diagram_xml_id"] == "Diagram_1"
    assert 'name="Named graph-only view"' in explicit_first["canonical_xml"]


def test_preview_accepts_multiple_named_diagram_views() -> None:
    xml = (
        _selection_fixture_xml()
        .replace(
            '<bpmndi:BPMNDiagram id="Diagram_1">',
            '<bpmndi:BPMNDiagram id="Diagram_1" name="Graph-only view one">',
        )
        .replace(
            '<bpmndi:BPMNDiagram id="Diagram_2">',
            '<bpmndi:BPMNDiagram id="Diagram_2" name="Graph-only view two">',
        )
    )

    preview = preview_bpmn_xml_import(xml)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert preview["selected_view"]["diagram_xml_id"] == "Diagram_1"
    assert [item["diagram_xml_id"] for item in preview["available_views"]] == [
        "Diagram_1",
        "Diagram_2",
    ]
    assert [item["diagram_name"] for item in preview["available_views"]] == [
        "Graph-only view one",
        "Graph-only view two",
    ]


def test_projection_view_enumeration_and_implicit_search_are_bounded() -> None:
    many_xml = _many_projection_views_xml(160)
    started = perf_counter()
    many_preview = preview_bpmn_xml_import(many_xml)
    elapsed = perf_counter() - started

    assert many_preview["valid"] is True, many_preview["validation_report"]
    assert many_preview["supported_for_commit"] is False
    assert many_preview["blocker_codes"] == [
        BpmnProjectionViewBudgetError.code,
    ]
    assert len(many_preview["available_views"]) == MAX_NORMATIVE_PROJECTION_VIEWS
    assert elapsed < 5.0

    late_index = MAX_IMPLICIT_PROJECTION_ATTEMPTS
    late_xml = _many_projection_views_xml(
        late_index + 1,
        projectable_index=late_index,
    )
    implicit = preview_bpmn_xml_import(late_xml)
    assert implicit["supported_for_commit"] is True, implicit["validation_report"]
    assert implicit["blocker_codes"] == []
    assert implicit["selected_view"]["diagram_xml_id"] == "Diagram_Budget_0"
    assert len(implicit["available_views"]) == late_index + 1

    explicit = preview_bpmn_xml_import(
        late_xml,
        selected_view_token=implicit["available_views"][late_index]["view_token"],
    )
    assert explicit["supported_for_commit"] is True, explicit["validation_report"]
    assert explicit["selected_view"]["diagram_xml_id"] == (
        f"Diagram_Budget_{late_index}"
    )


def test_idless_participants_keep_distinct_occurrence_identity_in_views() -> None:
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 id="Definitions_Idless_Participants"
 targetNamespace="urn:costruct:test:idless-participants">
 <bpmn:collaboration id="Collaboration_Idless">
  <bpmn:participant name="First" processRef="Process_First"/>
  <bpmn:participant name="Second" processRef="Process_Second"/>
 </bpmn:collaboration>
 <bpmn:process id="Process_First"/>
 <bpmn:process id="Process_Second"/>
 <bpmndi:BPMNDiagram>
  <bpmndi:BPMNPlane bpmnElement="Collaboration_Idless"/>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''

    views = normative_projection_views(parse_bpmn_normative_document(xml))

    assert len(views) == 2
    assert [view.primary_participant_xml_id for view in views] == [None, None]
    assert len({view.primary_participant_occurrence_key for view in views}) == 2
    assert len({view.view_token for view in views}) == 2
    assert [view.primary_participant_name for view in views] == ["First", "Second"]


def test_process_plane_target_overrides_reordered_process_root_default() -> None:
    normative = parse_bpmn_normative_document(
        _reordered_process_plane_fixture_xml()
    )
    process_a = _occurrence(normative, "Process_A")
    process_b = _occurrence(normative, "Process_B")
    diagram_a = _occurrence(normative, "Diagram_A")
    diagram_b = _occurrence(normative, "Diagram_B")

    default_projection = project_bpmn_normative_document(normative)
    assert default_projection.selection.process_occurrence_key == process_b.key
    assert default_projection.selection.diagram_occurrence_key == diagram_b.key
    assert default_projection.selection.collaboration_occurrence_key is None
    assert default_projection.selection.primary_participant_occurrence_key is None
    assert default_projection.document.process.process_element_id == "Process_B"

    diagram_selected = project_bpmn_normative_document(
        normative,
        selected_diagram_occurrence_key=diagram_a.key,
    )
    assert diagram_selected.selection.process_occurrence_key == process_a.key
    assert diagram_selected.selection.diagram_occurrence_key == diagram_a.key
    assert diagram_selected.document.process.process_element_id == "Process_A"

    process_selected = project_bpmn_normative_document(
        normative,
        selected_process_occurrence_key=process_a.key,
    )
    assert process_selected.selection == diagram_selected.selection

    for process, incompatible_diagram in (
        (process_a, diagram_b),
        (process_b, diagram_a),
    ):
        with pytest.raises(BpmnXmlCodecError):
            project_bpmn_normative_document(
                normative,
                selected_process_occurrence_key=process.key,
                selected_diagram_occurrence_key=incompatible_diagram.key,
            )


def test_projection_defaults_to_first_process_and_explicitly_selects_the_other_white_box_view() -> None:
    normative = parse_bpmn_normative_document(_multiple_process_fixture_xml())
    process_one = _occurrence(normative, "Process_1")
    process_two = _occurrence(normative, "Process_2")
    diagram_one = _occurrence(normative, "Diagram_1")
    diagram_two = _occurrence(normative, "Diagram_2")
    assert [
        item.xml_id
        for item in _child_occurrences(
            normative,
            "Collaboration_Multiple",
            "participant",
        )
    ] == ["Participant_2", "Participant_1"]

    default_projection = project_bpmn_normative_document(normative)
    # Participant 2 occurs first, but Diagram 1 visibly depicts Process 1.
    # Compatibility with the selected DI view, not Participant order, owns
    # the default white-box Process selection.
    assert default_projection.document.process.key == "Participant_1"
    assert default_projection.document.process.process_element_id == "Process_1"
    assert default_projection.document.process.primary_participant_id == "Participant_1"
    assert default_projection.selection.process_occurrence_key == process_one.key
    assert default_projection.selection.diagram_occurrence_key == diagram_one.key
    assert default_projection.selection.primary_participant_occurrence_key == (
        _occurrence(normative, "Participant_1").key
    )
    assert default_projection.document.diagram is not None
    assert default_projection.document.diagram.diagram_element_id == "Diagram_1"
    assert default_projection.document.diagram.plane_element_id == "Plane_1"
    assert [(item.key, item.black_box) for item in default_projection.document.pools] == [
        ("Participant_2", False),
    ]
    assert default_projection.document.normative_document == normative

    alternate_projection = project_bpmn_normative_document(
        normative,
        selected_process_occurrence_key=process_two.key,
        selected_diagram_occurrence_key=diagram_two.key,
    )
    assert alternate_projection.document.process.key == "Participant_2"
    assert alternate_projection.document.process.process_element_id == "Process_2"
    assert alternate_projection.document.process.primary_participant_id == "Participant_2"
    assert alternate_projection.selection.process_occurrence_key == process_two.key
    assert alternate_projection.selection.diagram_occurrence_key == diagram_two.key
    assert alternate_projection.selection.primary_participant_occurrence_key == (
        _occurrence(normative, "Participant_2").key
    )
    assert alternate_projection.document.diagram is not None
    assert alternate_projection.document.diagram.diagram_element_id == "Diagram_2"
    assert alternate_projection.document.diagram.plane_element_id == "Plane_2"
    assert [(item.key, item.black_box) for item in alternate_projection.document.pools] == [
        ("Participant_1", False),
    ]
    assert alternate_projection.document.normative_document == normative

    # Both native views remain projections of the same complete occurrence
    # graph; selecting one must never prune the other Process or DI root.
    assert {
        item.xml_id for item in alternate_projection.document.normative_document.occurrences
    }.issuperset({
        "Process_1",
        "Process_2",
        "Participant_1",
        "Participant_2",
        "Diagram_1",
        "Diagram_2",
        "Plane_1",
        "Plane_2",
    })

    with pytest.raises(BpmnXmlCodecError):
        project_bpmn_normative_document(
            normative,
            selected_process_occurrence_key=process_two.key,
            selected_diagram_occurrence_key=diagram_one.key,
        )


def test_plane_target_pairs_reordered_process_diagram_and_multiple_collaboration_roots() -> None:
    normative = parse_bpmn_normative_document(
        _reordered_multi_collaboration_fixture_xml()
    )
    process_a = _occurrence(normative, "Process_A")
    process_b = _occurrence(normative, "Process_B")
    diagram_a = _occurrence(normative, "Diagram_A")
    diagram_b = _occurrence(normative, "Diagram_B")
    diagram_unrelated = _occurrence(normative, "Diagram_Unrelated")

    # Process A occurs first, but the first DI root depicts Collaboration B.
    # Defaulting must select one coherent view instead of pairing first roots
    # from the two independent collections.
    default_projection = project_bpmn_normative_document(normative)
    assert default_projection.selection.process_occurrence_key == process_b.key
    assert default_projection.selection.diagram_occurrence_key == diagram_b.key
    assert default_projection.selection.collaboration_occurrence_key == _occurrence(
        normative,
        "Collaboration_B",
    ).key
    assert default_projection.selection.primary_participant_occurrence_key == _occurrence(
        normative,
        "Participant_B",
    ).key
    assert default_projection.document.process.process_element_id == "Process_B"

    diagram_selected = project_bpmn_normative_document(
        normative,
        selected_diagram_occurrence_key=diagram_a.key,
    )
    assert diagram_selected.selection.process_occurrence_key == process_a.key
    assert diagram_selected.selection.diagram_occurrence_key == diagram_a.key
    assert diagram_selected.selection.collaboration_occurrence_key == _occurrence(
        normative,
        "Collaboration_A",
    ).key
    assert diagram_selected.document.process.process_element_id == "Process_A"

    explicitly_paired = project_bpmn_normative_document(
        normative,
        selected_process_occurrence_key=process_a.key,
        selected_diagram_occurrence_key=diagram_a.key,
    )
    assert explicitly_paired.selection == diagram_selected.selection

    for process, incompatible_diagram in (
        (process_a, diagram_b),
        (process_b, diagram_a),
    ):
        with pytest.raises(BpmnXmlCodecError):
            project_bpmn_normative_document(
                normative,
                selected_process_occurrence_key=process.key,
                selected_diagram_occurrence_key=incompatible_diagram.key,
            )

    process_selected = project_bpmn_normative_document(
        normative,
        selected_process_occurrence_key=process_a.key,
    )
    assert process_selected.selection.process_occurrence_key == process_a.key
    assert process_selected.selection.diagram_occurrence_key == diagram_a.key
    assert process_selected.selection == diagram_selected.selection
    with pytest.raises(BpmnXmlCodecError):
        project_bpmn_normative_document(
            normative,
            selected_diagram_occurrence_key=diagram_unrelated.key,
        )

    # The unrelated Collaboration is graph authority but contributes no
    # participants or pools to either selected native view.
    assert "Participant_Unrelated" not in {
        default_projection.document.process.key,
        *(item.key for item in default_projection.document.pools),
    }
    assert _occurrence(
        default_projection.document.normative_document,
        "Collaboration_Unrelated",
    )


async def test_multiple_process_graph_persists_and_exports_every_selected_and_unselected_root() -> None:
    xml = _multiple_process_fixture_xml()
    preview = preview_bpmn_xml_import(xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["process_count"] == 2

    async with SessionLocal() as session:
        user = User(
            email="multiple-process-projection@example.com",
            display_name="Multiple process projection tester",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Multiple process projection workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Multiple process projection project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Multiple process projection board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()

        result = await commit_bpmn_xml_import(
            session,
            project_id=project.id,
            user_id=user.id,
            command={
                "xml": xml,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board.id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()

        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])
        current_export = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
        )
        version_export = await export_bpmn_definition_xml(
            session,
            project_id=project.id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current_export["xml"] == version_export["xml"]
        assert current_export["xml"] == preview["canonical_xml"]

        exported_ids = {
            item
            for item in (
                "Process_1",
                "Process_2",
                "Participant_1",
                "Participant_2",
                "Diagram_1",
                "Diagram_2",
                "Plane_1",
                "Plane_2",
            )
            if f'id="{item}"' in current_export["xml"]
        }
        assert exported_ids == {
            "Process_1",
            "Process_2",
            "Participant_1",
            "Participant_2",
            "Diagram_1",
            "Diagram_2",
            "Plane_1",
            "Plane_2",
        }

        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None
        stored = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert stored.normative_document is not None
        assert stored.normative_projection_selection is not None
        assert (
            stored.normative_projection_selection.process_occurrence_key
            == _occurrence(stored.normative_document, "Process_1").key
        )
        alternate = project_bpmn_normative_document(
            stored.normative_document,
            selected_process_occurrence_key=_occurrence(
                stored.normative_document,
                "Process_2",
            ).key,
            selected_diagram_occurrence_key=_occurrence(
                stored.normative_document,
                "Diagram_2",
            ).key,
        )
        assert alternate.document.process.process_element_id == "Process_2"
        assert alternate.document.diagram is not None
        assert alternate.document.diagram.diagram_element_id == "Diagram_2"


@pytest.mark.parametrize(
    ("selection_field", "selected_key"),
    (
        ("process", "occ_99999999"),
        ("process", "Diagram_Main"),
        ("diagram", "occ_99999999"),
        ("diagram", "Process_Main"),
    ),
)
def test_projection_rejects_missing_or_wrong_kind_selection_keys(
    selection_field: str,
    selected_key: str,
) -> None:
    normative = parse_bpmn_normative_document(RICH_PROJECTION_XML)
    if not selected_key.startswith("occ_"):
        selected_key = _occurrence(normative, selected_key).key
    kwargs = {
        f"selected_{selection_field}_occurrence_key": selected_key,
    }

    with pytest.raises(BpmnXmlCodecError):
        project_bpmn_normative_document(normative, **kwargs)


@pytest_asyncio.fixture
async def persisted_projection_project() -> tuple[UUID, UUID, UUID, UUID]:
    async with SessionLocal() as session:
        user = User(
            email="normative-projection@example.com",
            display_name="Normative projection tester",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Normative projection workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Normative projection project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Normative projection board",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.flush()

        result = await commit_bpmn_xml_import(
            session,
            project_id=project.id,
            user_id=user.id,
            command={
                "xml": RICH_PROJECTION_XML,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board.id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        return (
            project.id,
            UUID(result["definition_id"]),
            UUID(result["current_version_id"]),
            board.id,
        )


async def test_projection_selection_and_occurrence_bindings_persist_in_current_and_version_state(
    persisted_projection_project: tuple[UUID, UUID, UUID, UUID],
) -> None:
    project_id, definition_id, version_id, _board_id = persisted_projection_project
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, definition_id)
        version = await session.get(ProjectVersion, version_id)
        assert definition is not None and version is not None
        current = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert current.normative_document is not None
        assert current.normative_projection_selection is not None
        assert current.normative_projection_bindings

        expected = project_bpmn_normative_document(current.normative_document)
        assert normative_native_projection_equivalent(current, expected.document)
        assert current.normative_projection_selection == expected.selection
        assert _binding_map(current.normative_projection_bindings) == _binding_map(
            expected.occurrence_bindings
        )

        state = await reconstruct_version_state(session, version)
        stored_payload = state["sections"]["bpmn_definitions"][str(definition_id)][
            "semantic_document"
        ]
        stored = BpmnProcessDocument.model_validate(stored_payload)
        assert stored.normative_projection_selection == expected.selection
        assert _binding_map(stored.normative_projection_bindings) == _binding_map(
            expected.occurrence_bindings
        )
        assert stored == current
        assert definition.project_id == project_id


@dataclass(frozen=True, slots=True)
class ProjectionMutation:
    name: str

    def apply(self, payload: dict[str, Any]) -> None:
        process = payload["process"]
        nodes = {item["key"]: item for item in payload["nodes"]}
        flows = {item["key"]: item for item in payload["flows"]}
        lanes = {item["key"]: item for item in payload["lanes"]}

        if self.name == "process_name":
            process["process_element_name"] = "Mutated process name"
        elif self.name == "participant_name":
            process["name"] = "Mutated participant name"
            process["primary_participant_name"] = "Mutated participant name"
        elif self.name == "node_name":
            nodes["Task"]["name"] = "Mutated node name"
        elif self.name == "node_type":
            nodes["Task"].update({
                "node_type": "bpmnGateway",
                "task_type": None,
                "gateway_type": "exclusive",
            })
        elif self.name == "flow_kind":
            flows["Flow_1"]["flow_kind"] = "association"
        elif self.name == "flow_endpoints":
            flows["Flow_1"]["target_key"] = "End"
        elif self.name == "lane_ownership":
            nodes["Task"]["lane_key"] = "Lane_Approval"
        elif self.name == "pool_ownership":
            lanes["Lane_Review"]["pool_key"] = "Participant_Seller"
        elif self.name == "di_bounds":
            assert payload["diagram"] is not None
            shapes = {
                (item["shape_kind"], item["key"]): item
                for item in payload["diagram"]["shapes"]
            }
            shapes[("element", "Task")]["x"] += 37
        elif self.name == "di_waypoint":
            assert payload["diagram"] is not None
            edges = {
                item["key"]: item for item in payload["diagram"]["edges"]
            }
            edges["Flow_1"]["waypoints"][0]["y"] += 29
        elif self.name == "binding_drop":
            bindings = payload["normative_projection_bindings"]
            assert bindings
            bindings.pop()
        elif self.name == "binding_wrong_occurrence":
            definitions_key = payload["normative_document"]["definitions_key"]
            binding = next(
                item
                for item in payload["normative_projection_bindings"]
                if item["native_kind"] == "node"
            )
            assert binding["occurrence_key"] != definitions_key
            binding["occurrence_key"] = definitions_key
        elif self.name == "binding_wrong_ordinal":
            binding = next(
                item
                for item in payload["normative_projection_bindings"]
                if item["native_kind"] == "waypoint" and item["ordinal"] == 0
            )
            binding["ordinal"] = 99
        else:  # pragma: no cover - the parameter table is exhaustive
            raise AssertionError(self.name)


@pytest.mark.parametrize(
    "mutation",
    [
        ProjectionMutation("process_name"),
        ProjectionMutation("participant_name"),
        ProjectionMutation("node_name"),
        ProjectionMutation("node_type"),
        ProjectionMutation("flow_kind"),
        ProjectionMutation("flow_endpoints"),
        ProjectionMutation("lane_ownership"),
        ProjectionMutation("pool_ownership"),
        ProjectionMutation("di_bounds"),
        ProjectionMutation("di_waypoint"),
        ProjectionMutation("binding_drop"),
        ProjectionMutation("binding_wrong_occurrence"),
        ProjectionMutation("binding_wrong_ordinal"),
    ],
    ids=lambda item: item.name,
)
async def test_completion_rejects_every_mutated_native_projection_field(
    persisted_projection_project: tuple[UUID, UUID, UUID, UUID],
    mutation: ProjectionMutation,
) -> None:
    project_id, definition_id, version_id, _board_id = persisted_projection_project
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None
        original = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert original.normative_document is not None

        baseline = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version_id,
            affected_definition_ids=[definition_id],
        )
        baseline_definition_blockers = baseline.details.get("definitions", {}).get(
            str(definition_id),
            [],
        )
        assert "bpmn_normative_projection_mismatch" not in (
            baseline_definition_blockers
        )

        payload = deepcopy(definition.semantic_document)
        mutation.apply(payload)
        mutated = BpmnProcessDocument.model_validate(payload)
        assert mutated.normative_document == original.normative_document
        assert mutated != original
        definition.semantic_document = mutated.model_dump(mode="json")
        await session.flush()

        gate = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version_id,
            affected_definition_ids=[definition_id],
        )

        assert gate.allowed is False
        definition_blockers = gate.details["definitions"][str(definition_id)]
        assert "bpmn_normative_projection_mismatch" in definition_blockers
        assert "bpmn_normative_projection_mismatch" in gate.blocker_codes


@pytest.mark.parametrize(
    ("report_section", "hash_field", "expected_blocker"),
    (
        (
            "di_validation",
            "sha256",
            "bpmn_persisted_di_hash_mismatch",
        ),
        (
            "semantic_round_trip",
            "native_projection_sha256",
            "bpmn_persisted_round_trip_hash_mismatch",
        ),
    ),
    ids=("di-hash", "native-projection-hash"),
)
async def test_completion_rejects_independently_tampered_persisted_receipt_hashes(
    persisted_projection_project: tuple[UUID, UUID, UUID, UUID],
    report_section: str,
    hash_field: str,
    expected_blocker: str,
) -> None:
    project_id, definition_id, version_id, _board_id = persisted_projection_project
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None

        baseline = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version_id,
            affected_definition_ids=[definition_id],
        )
        baseline_blockers = baseline.details.get("definitions", {}).get(
            str(definition_id),
            [],
        )
        assert "bpmn_persisted_di_hash_mismatch" not in baseline_blockers
        assert "bpmn_persisted_round_trip_hash_mismatch" not in baseline_blockers

        report = deepcopy(definition.validation_report)
        assert isinstance(report.get(report_section), dict)
        original_hash = report[report_section].get(hash_field)
        assert isinstance(original_hash, str) and original_hash
        tampered_hash = "0" * 64 if original_hash != "0" * 64 else "1" * 64
        report[report_section][hash_field] = tampered_hash
        definition.validation_report = report
        await session.flush()

        gate = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version_id,
            affected_definition_ids=[definition_id],
        )

        assert gate.allowed is False
        definition_blockers = gate.details["definitions"][str(definition_id)]
        assert expected_blocker in definition_blockers
        assert expected_blocker in gate.blocker_codes
