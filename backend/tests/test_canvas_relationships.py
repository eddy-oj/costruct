from types import SimpleNamespace
from uuid import uuid4

from app.canvas_relationships import (
    attachment_relationship_id,
    attachment_relationship_view,
    catalogue_containment_relationship_view,
    filter_relationship_neighborhood,
    is_visual_attachment,
    org_chart_reporting_policy_error,
    relationship_view,
    relationship_views,
    truncate_relationship_neighborhood,
    visual_attachment_policy_error,
)
from app.models import Board, CanvasEdge, CanvasNode
from app.routers.boards import normative_canvas_operation_is_noncanonical_only
from app.model_explorer import (
    collapse_relationship_occurrences,
    relationship_hops,
    validate_lineage_relationships,
)


def node(board_id, *, parent_node_id=None, node_type="icon", payload=None, **values):
    fields = {
        "x": 0, "y": 0, "width": 120, "height": 80, "style": {}, "label": {"text": "Item"},
        "layer_index": 0, "lift": 0, "locked": False, "hidden": False, "sort_order": 0, "revision": 0,
    }
    fields.update(values)
    return CanvasNode(
        id=uuid4(), board_id=board_id, node_type=node_type, parent_node_id=parent_node_id,
        payload=payload if payload is not None else {"modelObjectReference": True}, **fields,
    )


def edge(board_id, source, target, *, label="", directed=True, style=None):
    return CanvasEdge(
        id=uuid4(), board_id=board_id, source_node_id=source.id, target_node_id=target.id,
        source={}, target={}, waypoints=[], routing="smoothstep", style=style or {}, label=label,
        directed=directed, rewirable=True, sort_order=0, revision=0,
    )


def test_relationship_projection_uses_parentage_for_hierarchy_and_keeps_the_label_as_intent():
    board = Board(id=uuid4(), project_id=uuid4(), name="Architecture", camera={}, layers=[], revision=0)
    parent = node(board.id)
    child = node(board.id, parent_node_id=parent.id)
    contains = edge(board.id, parent, child, label="Hosts", style={"hierarchyRelationship": True})

    projected = relationship_view(contains, {parent.id: parent, child.id: child}, {board.id: board})

    assert projected == {
        "id": str(contains.id), "boardId": str(board.id), "boardName": "Architecture",
        "source": str(parent.id), "target": str(child.id),
        "sourceModelObjectId": None, "targetModelObjectId": None,
        "direction": "source-to-target", "label": "Hosts", "hierarchical": True,
        "kind": "hierarchy", "bpmnType": None,
        "semanticType": "hierarchy",
    }


def test_relationship_projection_preserves_ordinary_and_bpmn_meaning_without_a_generic_type_picker():
    board = Board(id=uuid4(), project_id=uuid4(), name="Process", camera={}, layers=[], revision=0)
    source = node(board.id)
    target = node(board.id)
    ordinary = edge(board.id, source, target, label="Calls")
    business_flow = edge(board.id, source, target, label="Next", style={"relationshipType": "business-flow"})
    enablement = edge(board.id, source, target, label="Enables", style={"relationshipType": "enablement"})
    message = edge(board.id, source, target, label="Order", style={"bpmnFlow": True, "bpmnFlowKind": "message"})
    nodes = {source.id: source, target.id: target}

    assert relationship_view(ordinary, nodes)["kind"] == "ordinary"
    assert relationship_view(ordinary, nodes)["label"] == "Calls"
    assert relationship_view(business_flow, nodes)["semanticType"] == "business-flow"
    assert relationship_view(enablement, nodes)["semanticType"] == "enablement"
    assert relationship_view(message, nodes)["kind"] == "bpmn"
    assert relationship_view(message, nodes)["bpmnType"] == "message"


def test_catalogue_containment_requires_exact_source_identity_and_stable_parentage():
    board = Board(id=uuid4(), project_id=uuid4(), name="Service map", camera={}, layers=[], revision=0)
    identity = {
        "source": "Definition library",
        "catalogueKey": "platform-service-catalogue",
        "catalogueVersion": "3",
        "catalogueDigest": "sha256:abc",
    }
    parent = node(
        board.id,
        model_object_id=uuid4(),
        payload={"catalogueSource": {**identity, "stableKey": "service"}},
    )
    child = node(
        board.id,
        parent_node_id=parent.id,
        model_object_id=uuid4(),
        payload={"catalogueSource": {**identity, "stableKey": "process", "parentStableKey": "service"}},
    )

    projected = catalogue_containment_relationship_view(
        child,
        {parent.id: parent, child.id: child},
        {board.id: board},
    )

    assert projected is not None
    assert projected["semanticType"] == "catalogue-containment"
    assert projected["source"] == str(parent.id)
    assert projected["target"] == str(child.id)

    child.payload = {
        "catalogueSource": {
            **identity,
            "catalogueDigest": "sha256:different",
            "stableKey": "process",
            "parentStableKey": "service",
        },
    }
    assert catalogue_containment_relationship_view(child, {parent.id: parent, child.id: child}) is None


def test_relationship_neighborhood_truncation_reports_exact_pre_cap_counts():
    result = {
        "startingNodeIds": ["node-0"],
        "nodes": [{"id": f"node-{index}"} for index in range(4)],
        "relationships": [
            {"id": "edge-0", "source": "node-0", "target": "node-1"},
            {"id": "edge-1", "source": "node-1", "target": "node-2"},
            {"id": "edge-2", "source": "node-2", "target": "node-3"},
        ],
    }

    truncated = truncate_relationship_neighborhood(result, max_nodes=3, max_relationships=1)

    assert truncated["counts"] == {
        "totalNodes": 4,
        "totalRelationships": 3,
        "returnedNodes": 3,
        "returnedRelationships": 1,
    }
    assert truncated["truncated"] is True
    assert [item["id"] for item in truncated["nodes"]] == ["node-0", "node-1", "node-2"]
    assert [item["id"] for item in truncated["relationships"]] == ["edge-0"]


def test_relationship_neighborhood_filters_before_limits_and_keeps_selected_node():
    result = {
        "startingNodeIds": ["node-0"],
        "nodes": [
            {"id": "node-0", "label": "Invoice"},
            {"id": "node-1", "label": "Supplier"},
            {"id": "node-2", "label": "Payment"},
        ],
        "relationships": [
            {"id": "edge-0", "source": "node-0", "target": "node-1", "label": "Uses", "semanticType": "enablement", "direction": "source-to-target"},
            {"id": "edge-1", "source": "node-2", "target": "node-0", "label": "Settles", "semanticType": "business-flow", "direction": "source-to-target"},
        ],
    }

    filtered = filter_relationship_neighborhood(
        result,
        semantic_type="business-flow",
        direction="incoming",
        query="payment",
    )
    limited = truncate_relationship_neighborhood(filtered, max_nodes=2, max_relationships=1)

    assert [item["id"] for item in limited["relationships"]] == ["edge-1"]
    assert {item["id"] for item in limited["nodes"]} == {"node-0", "node-2"}
    assert limited["counts"]["totalRelationships"] == 1
    assert limited["truncated"] is False


def test_model_explorer_collapses_repeated_board_occurrences_by_object_identity():
    occurrence = {
        "id": "edge-a",
        "boardId": "board-a",
        "boardName": "Architecture",
        "boardRevision": 3,
        "sourceNodeId": "placement-a1",
        "targetNodeId": "placement-a2",
        "sourceObjectId": "object-a",
        "targetObjectId": "object-b",
        "direction": "source-to-target",
        "relationshipType": "connection",
        "label": "Uses",
    }

    collapsed = collapse_relationship_occurrences([
        occurrence,
        {
            **occurrence,
            "id": "edge-b",
            "boardId": "board-b",
            "boardName": "Operations",
            "boardRevision": 7,
            "sourceNodeId": "placement-b1",
            "targetNodeId": "placement-b2",
        },
    ])

    assert len(collapsed) == 1
    assert collapsed[0]["sourceObjectId"] == "object-a"
    assert collapsed[0]["targetObjectId"] == "object-b"
    assert [item["boardName"] for item in collapsed[0]["occurrences"]] == [
        "Architecture", "Operations",
    ]


def test_model_explorer_lineage_rejects_multiple_parents_cycles_and_self_links():
    def relation(source: str, target: str) -> dict:
        return {
            "sourceObjectId": source,
            "targetObjectId": target,
        }

    validate_lineage_relationships([relation("root", "child")])

    for invalid, message in [
        ([relation("root-a", "child"), relation("root-b", "child")], "more than one parent"),
        ([relation("root", "child"), relation("child", "root")], "cycle"),
        ([relation("root", "root")], "self-link"),
    ]:
        try:
            validate_lineage_relationships(invalid)
        except ValueError as error:
            assert message in str(error)
        else:
            raise AssertionError(f"Expected invalid lineage: {message}")


def test_model_explorer_direction_is_applied_at_every_hop():
    def relation(source: str, target: str, relation_direction: str = "source-to-target") -> dict:
        return {
            "sourceObjectId": source,
            "targetObjectId": target,
            "direction": relation_direction,
        }

    relationships = [
        relation("grandparent", "parent"),
        relation("parent", "focus"),
        relation("focus", "child"),
        relation("child", "grandchild"),
        relation("focus", "peer", "undirected"),
    ]

    assert relationship_hops(relationships, "focus", 2, "incoming") == {
        "focus": 0, "parent": 1, "grandparent": 2, "peer": 1,
    }
    assert relationship_hops(relationships, "focus", 2, "outgoing") == {
        "focus": 0, "child": 1, "grandchild": 2, "peer": 1,
    }
    assert relationship_hops(relationships, "focus", 2, "undirected") == {
        "focus": 0, "peer": 1,
    }


def test_visual_attachment_projects_as_a_stable_synthetic_relationship_without_an_edge():
    board = Board(id=uuid4(), project_id=uuid4(), name="Context", camera={}, layers=[], revision=0)
    parent = node(board.id, node_type="rect", payload={})
    child = node(
        board.id,
        parent_node_id=parent.id,
        node_type="text",
        payload={"parentRelation": "visual_attachment"},
    )
    nodes = {parent.id: parent, child.id: child}

    projected = attachment_relationship_view(child, nodes, {board.id: board})

    assert projected == {
        "id": str(attachment_relationship_id(child)),
        "boardId": str(board.id),
        "boardName": "Context",
        "source": str(parent.id),
        "target": str(child.id),
        "sourceModelObjectId": None,
        "targetModelObjectId": None,
        "direction": "source-to-target",
        "label": "Attached",
        "hierarchical": False,
        "kind": "attachment",
        "semanticType": "attachment",
        "bpmnType": None,
    }
    assert relationship_views([], nodes, {board.id: board}) == [projected]
    assert attachment_relationship_id(child) == attachment_relationship_id(child)
    assert is_visual_attachment(child) is True


def test_visual_attachment_policy_rejects_managed_cross_layer_and_locked_nodes():
    board_id = uuid4()
    child = node(board_id, node_type="text", payload={"parentRelation": "visual_attachment"})
    parent = node(board_id, node_type="rect", payload={})
    assert visual_attachment_policy_error(child, parent) is None

    managed = node(board_id, node_type="bpmnTask", payload={})
    assert visual_attachment_policy_error(child, managed) is None
    assert visual_attachment_policy_error(managed, parent) == "visual_attachment_managed_node"

    badge = node(
        board_id,
        node_type="rect",
        payload={
            "parentRelation": "visual_attachment",
            "attachmentRole": "badge",
            "badge": {"version": 1, "source": "manual", "anchor": "bottom-left"},
        },
    )
    assert visual_attachment_policy_error(badge, managed) is None
    malformed_badge = node(
        board_id,
        node_type="rect",
        payload={"parentRelation": "visual_attachment", "attachmentRole": "badge"},
    )
    assert visual_attachment_policy_error(malformed_badge, managed) == "visual_attachment_invalid_child"
    badge_parent = node(board_id, node_type="rect", payload=badge.payload)
    assert visual_attachment_policy_error(badge, badge_parent) == "visual_attachment_invalid_parent"

    chart = node(board_id, node_type="container", payload={"orgChart": True})
    role = node(board_id, parent_node_id=chart.id, payload={"orgChartRole": True, "modelObjectReference": True})
    assert visual_attachment_policy_error(child, chart) is None
    assert visual_attachment_policy_error(child, role) is None

    semantic_child = node(
        board_id,
        node_type="icon",
        payload={"parentRelation": "visual_attachment", "modelObjectReference": True},
    )
    assert visual_attachment_policy_error(semantic_child, parent) == "visual_attachment_semantic_child"

    upstairs = node(board_id, node_type="rect", payload={}, layer_index=1)
    assert visual_attachment_policy_error(child, upstairs) == "visual_attachment_layer_mismatch"

    locked = node(board_id, node_type="rect", payload={}, locked=True)
    assert visual_attachment_policy_error(child, locked) == "visual_attachment_locked_or_hidden"

    other_board = node(uuid4(), node_type="rect", payload={})
    assert visual_attachment_policy_error(child, other_board) == "canvas_parent_board_mismatch"


def test_badge_operations_do_not_mutate_the_normative_bpmn_graph():
    badge_payload = {
        "parentRelation": "visual_attachment",
        "attachmentRole": "badge",
        "badge": {"version": 1, "source": "manual", "anchor": "bottom-left"},
    }

    assert normative_canvas_operation_is_noncanonical_only(
        SimpleNamespace(entity="node", action="create"),
        None,
        {"payload": badge_payload},
    ) is True


def test_org_chart_reporting_policy_enforces_safe_reporting_graphs():
    board_id = uuid4()
    chart = node(board_id, node_type="container", payload={"orgChart": True})

    def role():
        return node(
            board_id,
            parent_node_id=chart.id,
            payload={"orgChartRole": True, "orgChartId": str(chart.id)},
        )

    chief, operations, technology, finance = role(), role(), role(), role()
    nodes = [chart, chief, operations, technology, finance]
    chief_ops = edge(board_id, chief, operations, style={"orgChartReporting": True})
    chief_tech = edge(board_id, chief, technology, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error(nodes, [chief_ops, chief_tech]) is None

    undirected = edge(board_id, chief, finance, directed=False, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error(nodes, [undirected]) == "org_chart_reporting_must_be_directed"
    self_link = edge(board_id, chief, chief, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error(nodes, [self_link]) == "org_chart_reporting_self"
    duplicate = edge(board_id, chief, operations, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error(nodes, [chief_ops, duplicate]) == "org_chart_reporting_duplicate"
    second_manager = edge(board_id, finance, operations, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error(nodes, [chief_ops, second_manager]) == "org_chart_reporting_multiple_managers"
    ops_tech = edge(board_id, operations, technology, style={"orgChartReporting": True})
    tech_chief = edge(board_id, technology, chief, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error(nodes, [chief_ops, ops_tech, tech_chief]) == "org_chart_reporting_cycle"

    other_chart = node(board_id, node_type="container", payload={"orgChart": True})
    outsider = node(
        board_id,
        parent_node_id=other_chart.id,
        payload={"orgChartRole": True, "orgChartId": str(other_chart.id)},
    )
    cross_chart = edge(board_id, chief, outsider, style={"orgChartReporting": True})
    assert org_chart_reporting_policy_error([*nodes, other_chart, outsider], [cross_chart]) == "org_chart_reporting_cross_chart"
