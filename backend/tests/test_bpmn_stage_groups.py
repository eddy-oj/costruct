"""BPMN Groups name process stages through one shared category."""
from uuid import UUID, uuid4

import pytest
from lxml import etree

from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_node_creation import node_key
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.layout import layout_document
from app.bpmn.normalization import normalize_role_lanes
from app.bpmn.normative_authoring_contract import (
    BpmnPublicCreateNodeV1,
    BpmnPublicEditElementV1,
    BpmnPublicMoveDiShapeV1,
    BpmnPublicRemoveElementV1,
)
from app.bpmn.io_service import preview_bpmn_xml_import
from app.bpmn.schemas import BpmnDomainError, BpmnProcessDocument
from app.bpmn.validator import validate_document, validate_projected_canvas_state
from app.bpmn.xml_codec import parse_bpmn_document, serialize_bpmn_document
from app.bpmn.xml_validation import validate_bpmn_xml
from app.database import SessionLocal
from app.models import Board, BpmnDefinition, BpmnDraftBase
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import BPMNDI, DC, MODEL, XML, save

GROUP_EXEMPT_CODES = {"node_overlap", "flow_route_intersects_element", "container_heading_collision", "node_without_lane"}


def group_creation(name, *, x=160, y=60, width=380, height=330):
    return BpmnPublicCreateNodeV1(
        client_node_id=uuid4(), node_type="bpmnGroup", name=name,
        x=x, y=y, width=width, height=height,
    )


def stages_xml(*, shared_value=False):
    """The partial-group fixture with imported groups around its tasks."""
    root = etree.fromstring(XML.encode())
    category = etree.Element(f"{{{MODEL}}}category", id="Category_Risk", name="Risk taxonomy")
    etree.SubElement(category, f"{{{MODEL}}}categoryValue", id="CV_Capture", value="Capture")
    if not shared_value:
        etree.SubElement(category, f"{{{MODEL}}}categoryValue", id="CV_Checks", value="Checks")
    root.insert(0, category)
    process = root.find(f"{{{MODEL}}}process")
    etree.SubElement(process, f"{{{MODEL}}}group", id="Group_Capture", categoryValueRef="CV_Capture")
    etree.SubElement(process, f"{{{MODEL}}}group", id="Group_Checks",
                     categoryValueRef="CV_Capture" if shared_value else "CV_Checks")
    plane = root.find(f".//{{{BPMNDI}}}BPMNPlane")
    for group, bounds in (("Group_Capture", ("160", "20", "360", "370")), ("Group_Checks", ("560", "20", "200", "370"))):
        shape = etree.SubElement(plane, f"{{{BPMNDI}}}BPMNShape", id=f"{group}Shape", bpmnElement=group)
        etree.SubElement(shape, f"{{{DC}}}Bounds", **dict(zip(("x", "y", "width", "height"), bounds)))
    return etree.tostring(root).decode()


async def validate(session, base, human, receipt):
    result = await materialize_draft_base(session, base=base, user_id=human, expected_board_revision=receipt["board_revision"])
    assert result["validated"], result
    await session.commit()
    return await session.get(BpmnDraftBase, UUID(result["base_id"])), result


async def canonical_root(session, base):
    return etree.fromstring((await session.get(BpmnDefinition, base.definition_id)).canonical_xml.encode())


def categories(root):
    return {
        item.get("id"): (item.get("name"), [(value.get("id"), value.get("value")) for value in item.findall(f"{{{MODEL}}}categoryValue")])
        for item in root.findall(f"{{{MODEL}}}category")
    }


def stage_of(root, group_id):
    group = root.find(f".//{{{MODEL}}}group[@id='{group_id}']")
    value = root.find(f".//{{{MODEL}}}categoryValue[@id='{group.get('categoryValueRef')}']")
    return group, value


async def test_new_groups_share_one_stage_category_rename_and_delete(client, auth):
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=XML)
    first, second = group_creation("Capture"), group_creation("Checks", x=560, width=200)
    first_key, second_key = node_key(first.client_node_id), node_key(second.client_node_id)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        receipt = await save(session, base, human, imported["board_revision"], [first, second])
        state = await load_draft_projection(session, base)
        draft = state.nodes_by_key[first_key]
        assert draft.node_type == "bpmnGroup" and draft.payload["bpmn_category_value"] == "Capture"
        assert draft.parent_node_id == state.process.id
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert {key: (name, sorted(values)) for key, (name, values) in categories(root).items()} == {"Category_Steps": ("Steps", sorted([
            (f"{first_key}_stage", "Capture"), (f"{second_key}_stage", "Checks"),
        ]))}
        group, value = stage_of(root, first_key)
        assert "name" not in group.attrib and value.get("value") == "Capture"
        assert root.find(f".//{{{BPMNDI}}}BPMNShape[@bpmnElement='{first_key}']/{{{DC}}}Bounds").get("width") == "380.0"
        # Groups are artifacts: never lane members.
        assert first_key not in {ref.text for ref in root.iter(f"{{{MODEL}}}flowNodeRef")}
        assert validate_bpmn_xml(etree.tostring(root).decode()).report.valid
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key[first_key].id == first.client_node_id
        assert state.nodes_by_key[first_key].payload["bpmn_category_value"] == "Capture"

        rename = BpmnPublicEditElementV1(semantic_node_key=first_key, node_type="bpmnGroup", name="Intake")
        move = BpmnPublicMoveDiShapeV1(semantic_node_key=second_key, x=580, y=40, width=260, height=300)
        revision = (await session.get(Board, base.board_id)).revision
        receipt = await save(session, base, human, revision, [rename, move])
        assert (await load_draft_projection(session, base)).nodes_by_key[first_key].payload["bpmn_category_value"] == "Intake"
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert sorted(categories(root)["Category_Steps"][1]) == sorted([(f"{first_key}_stage", "Intake"), (f"{second_key}_stage", "Checks")])
        bounds = root.find(f".//{{{BPMNDI}}}BPMNShape[@bpmnElement='{second_key}']/{{{DC}}}Bounds")
        assert (bounds.get("x"), bounds.get("width")) == ("580.0", "260.0")

        revision = (await session.get(Board, base.board_id)).revision
        receipt = await save(session, base, human, revision, [BpmnPublicRemoveElementV1(semantic_element_key=first_key, element_kind="node")])
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert categories(root) == {"Category_Steps": ("Steps", [(f"{second_key}_stage", "Checks")])}
        assert root.find(f".//{{{BPMNDI}}}BPMNShape[@bpmnElement='{first_key}']") is None

        revision = (await session.get(Board, base.board_id)).revision
        receipt = await save(session, base, human, revision, [BpmnPublicRemoveElementV1(semantic_element_key=second_key, element_kind="node")])
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert categories(root) == {} and root.find(f".//{{{MODEL}}}group") is None


async def test_new_group_reuses_existing_stage_category(client, auth):
    root = etree.fromstring(XML.encode())
    category = etree.Element(f"{{{MODEL}}}category", id="Category_Steps", name="Steps")
    etree.SubElement(category, f"{{{MODEL}}}categoryValue", id="CV_Unused", value="Earlier")
    root.insert(0, category)
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=etree.tostring(root).decode())
    operation = group_creation("Screening")
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        receipt = await save(session, base, human, imported["board_revision"], [operation])
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert categories(root) == {"Category_Steps": ("Steps", [
            ("CV_Unused", "Earlier"), (f"{node_key(operation.client_node_id)}_stage", "Screening"),
        ])}


async def test_imported_groups_keep_their_categories_until_edited(client, auth):
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=stages_xml(shared_value=True))
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        root = await canonical_root(session, base)
        assert categories(root) == {"Category_Risk": ("Risk taxonomy", [("CV_Capture", "Capture")])}
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key["Group_Checks"].payload["bpmn_category_value"] == "Capture"
        # Two groups share one imported value: renaming one must not rename
        # the other, so the edited group gets its own value.
        receipt = await save(session, base, human, imported["board_revision"], [
            BpmnPublicEditElementV1(semantic_node_key="Group_Checks", node_type="bpmnGroup", name="Checks"),
        ])
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert categories(root) == {
            "Category_Risk": ("Risk taxonomy", [("CV_Capture", "Capture")]),
            "Category_Steps": ("Steps", [("Group_Checks_stage", "Checks")]),
        }
        assert stage_of(root, "Group_Capture")[1].get("id") == "CV_Capture"
        state = await load_draft_projection(session, base)
        assert state.nodes_by_key["Group_Checks"].payload["bpmn_category_value"] == "Checks"
        assert state.nodes_by_key["Group_Capture"].payload["bpmn_category_value"] == "Capture"


async def test_group_delete_keeps_a_value_another_group_still_uses(client, auth):
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=stages_xml(shared_value=True))
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        receipt = await save(session, base, human, imported["board_revision"], [
            BpmnPublicRemoveElementV1(semantic_element_key="Group_Checks", element_kind="node"),
        ])
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        assert categories(root) == {"Category_Risk": ("Risk taxonomy", [("CV_Capture", "Capture")])}
        assert root.find(f".//{{{MODEL}}}group[@id='Group_Checks']") is None


async def test_group_delete_undo_after_validation_restores_its_stage(client, auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=stages_xml())
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        node_id = (await load_draft_projection(session, base)).nodes_by_key["Group_Checks"].id
        receipt = await save(session, base, human, imported["board_revision"], [
            BpmnPublicRemoveElementV1(semantic_element_key="Group_Checks", element_kind="node"),
        ])
        base, _ = await validate(session, base, human, receipt)
        assert categories(await canonical_root(session, base)) == {"Category_Risk": ("Risk taxonomy", [("CV_Capture", "Capture")])}
        revision = (await session.get(Board, base.board_id)).revision
        receipt = await save(session, base, human, revision, [BpmnPublicRestoreNodeV1(client_node_id=node_id)])
        base, _ = await validate(session, base, human, receipt)
        root = await canonical_root(session, base)
        group, value = stage_of(root, "Group_Checks")
        assert group is not None and value is not None and value.get("value") == "Checks"
        assert (await load_draft_projection(session, base)).nodes_by_key["Group_Checks"].id == node_id


async def test_group_is_not_created_inside_one_lane_or_converted(client, auth):
    _p, _b, imported, base_id, human = await prepared(client, auth, second_editor=True, xml=stages_xml())
    in_lane = group_creation("Capture").model_copy(update={"parent_node_key": "LaneA"})
    attempts = [
        (in_lane, "bpmn_group_parent_invalid"),
        (BpmnPublicEditElementV1(semantic_node_key="Group_Capture", node_type="bpmnTask", name="Changed"), "bpmn_group_conversion_denied"),
        (BpmnPublicEditElementV1(semantic_node_key="A", node_type="bpmnGroup", name="Changed"), "bpmn_group_conversion_denied"),
    ]
    for operation, code in attempts:
        async with SessionLocal() as session:
            base = await session.get(BpmnDraftBase, base_id)
            with pytest.raises(BpmnDomainError) as error:
                await save(session, base, human, imported["board_revision"], [operation])
            assert error.value.code == code


def test_groups_import_losslessly_and_are_exempt_from_overlap_warnings():
    source = stages_xml()
    preview = preview_bpmn_xml_import(source)
    findings = [
        finding
        for report in preview["validation_report"].values() if isinstance(report, dict)
        for finding in report.get("findings", [])
    ]
    group_findings = [
        finding for finding in findings
        if finding["code"] in GROUP_EXEMPT_CODES
        and any("Group_" in ref for ref in finding.get("element_refs", []))
    ]
    assert group_findings == []
    canonical = etree.fromstring(preview["canonical_xml"].encode())
    assert categories(canonical) == {"Category_Risk": ("Risk taxonomy", [("CV_Capture", "Capture"), ("CV_Checks", "Checks")])}
    assert stage_of(canonical, "Group_Checks")[1].get("value") == "Checks"


def test_group_exemptions_keep_overlap_and_crossing_checks_for_other_elements():
    root = etree.fromstring(stages_xml().encode())
    # Move task C under task B: tasks still overlap, and the flow BC now
    # crosses task A's neighbour. Those findings must remain.
    bounds = root.find(f".//{{{BPMNDI}}}BPMNShape[@bpmnElement='B']/{{{DC}}}Bounds")
    bounds.set("x", "200")
    preview = preview_bpmn_xml_import(etree.tostring(root).decode(), error_policy="allow_errors")
    codes = [
        (finding["code"], tuple(finding.get("element_refs", [])))
        for report in preview["validation_report"].values() if isinstance(report, dict)
        for finding in report.get("findings", [])
    ]
    assert any(code == "node_overlap" and {"node:A", "node:B"} <= set(refs) for code, refs in codes), codes
    assert not any(code in GROUP_EXEMPT_CODES and any("Group_" in ref for ref in refs) for code, refs in codes)


def stage_document():
    return normalize_role_lanes(BpmnProcessDocument.model_validate({
        "process": {"key": "supplier", "name": "Register and approve a supplier", "primary_participant_name": "Client Cell"},
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Supplier requested", "role": "Buyer"},
            {"key": "capture", "node_type": "bpmnTask", "name": "Capture supplier", "role": "Buyer"},
            {"key": "check", "node_type": "bpmnTask", "name": "Check details", "role": "Buyer"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "Supplier active", "role": "Buyer"},
            {"key": "stage-capture", "node_type": "bpmnGroup", "name": "Capture", "role": "Buyer", "category_value": "Capture"},
            {"key": "stage-checks", "node_type": "bpmnGroup", "name": "Checks", "role": "Buyer", "category_value": "Checks"},
        ],
        "flows": [
            {"key": "f1", "source_key": "start", "target_key": "capture"},
            {"key": "f2", "source_key": "capture", "target_key": "check"},
            {"key": "f3", "source_key": "check", "target_key": "end"},
        ],
        "lane_inference": {"defaults": [{"role": "Buyer", "lane_key": "buyer", "lane_name": "Buyer", "order": 0}]},
    })).document


def test_native_serialization_puts_groups_in_one_shared_category():
    document = stage_document()
    layout = layout_document(document)
    canonical = serialize_bpmn_document(document, layout)
    root = etree.fromstring(canonical.xml.encode())
    assert [(item.get("id"), item.get("name")) for item in root.findall(f"{{{MODEL}}}category")] == [("Category_Steps", "Steps")]
    values = [item.get("value") for item in root.iter(f"{{{MODEL}}}categoryValue")]
    assert values == ["Capture", "Checks"]
    referenced = {group.get("categoryValueRef") for group in root.iter(f"{{{MODEL}}}group")}
    assert referenced == {item.get("id") for item in root.iter(f"{{{MODEL}}}categoryValue")}
    assert validate_bpmn_xml(canonical.xml).report.valid
    decoded = parse_bpmn_document(canonical.xml)
    assert serialize_bpmn_document(decoded, layout).xml == canonical.xml
    # XML stored before groups shared a category still verifies.
    legacy = serialize_bpmn_document(document, layout, _per_group_categories=True).xml
    assert len(etree.fromstring(legacy.encode()).findall(f"{{{MODEL}}}category")) == 2
    assert parse_bpmn_document(legacy).nodes == decoded.nodes


def test_native_document_groups_have_no_overlap_or_header_warnings():
    document = stage_document()
    codes = {
        (finding.code, tuple(finding.element_refs))
        for finding in [*validate_document(document).findings, *validate_projected_canvas_state(document).findings]
    }
    assert not any(code in GROUP_EXEMPT_CODES and any("stage-" in ref for ref in refs) for code, refs in codes)


async def test_canonical_group_removal_cleans_its_value_and_empty_category(client, auth):
    from test_bpmn_normative_authoring_api import _authority_page, _definition_path, _import_definition, _mutation_payload
    project, board, imported = await _import_definition(client, auth, xml=stages_xml())
    for key, expected in (
        ("Group_Checks", {"Category_Risk": ("Risk taxonomy", [("CV_Capture", "Capture")])}),
        ("Group_Capture", {}),
    ):
        _response, authority = await _authority_page(client, auth, project, board, imported)
        committed = await client.post(
            f"{_definition_path(project, imported)}/normative/operations",
            headers=auth,
            json=_mutation_payload(board=board, imported=imported, authority=authority, operations=[
                {"kind": "remove_bpmn_element", "semantic_element_key": key, "element_kind": "node"},
            ]),
        )
        assert committed.status_code == 200, committed.text
        async with SessionLocal() as session:
            definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
            root = etree.fromstring(definition.canonical_xml.encode())
        assert categories(root) == expected
        assert root.find(f".//{{{MODEL}}}group[@id='{key}']") is None
