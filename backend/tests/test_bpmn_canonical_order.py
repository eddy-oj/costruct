from __future__ import annotations

from copy import deepcopy

from app.bpmn.layout import diagram_from_layout, layout_document
from app.bpmn.schemas import BpmnDiagramXmlIdBinding, BpmnProcessDocument
from app.bpmn.xml_codec import (
    canonical_semantic_document,
    semantic_document_sha256,
    serialize_bpmn_document,
)


def _document_payload() -> dict:
    return {
        "process": {"key": "order-process", "name": "Order process"},
        "pools": [
            {"key": "supplier", "name": "Supplier", "order": 20},
            {"key": "carrier", "name": "Carrier", "order": 10},
        ],
        "lanes": [
            {"key": "review-lane", "name": "Review", "order": 20},
            {"key": "intake-lane", "name": "Intake", "order": 10},
            {"key": "supplier-lane", "name": "Supply", "pool_key": "supplier", "order": 5},
            {"key": "carrier-lane", "name": "Carry", "pool_key": "carrier", "order": 5},
        ],
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Start", "lane_key": "intake-lane", "rank": 0},
            {"key": "review", "node_type": "bpmnTask", "name": "Review", "lane_key": "review-lane", "rank": 1},
            {
                "key": "wait",
                "node_type": "bpmnIntermediateEvent",
                "name": "Wait",
                "lane_key": "review-lane",
                "rank": 2,
                "event_definition": "multiple",
                "event_definitions": [
                    {"definition": "timer", "expression": "PT1M"},
                    {"definition": "signal", "reference": "ready-signal"},
                ],
            },
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End", "lane_key": "review-lane", "rank": 3},
            {"key": "supply", "node_type": "bpmnTask", "name": "Supply", "lane_key": "supplier-lane", "rank": 0},
            {"key": "carry", "node_type": "bpmnTask", "name": "Carry", "lane_key": "carrier-lane", "rank": 0},
        ],
        "flows": [
            {"key": "to-review", "source_key": "start", "target_key": "review"},
            {"key": "to-wait", "source_key": "review", "target_key": "wait"},
            {"key": "to-end", "source_key": "wait", "target_key": "end"},
            {"key": "request", "source_key": "order-process", "target_key": "supplier", "flow_kind": "message"},
            {"key": "dispatch", "source_key": "supplier", "target_key": "carrier", "flow_kind": "message"},
        ],
        "messages": [
            {"key": "order-message", "name": "Order"},
            {"key": "dispatch-message", "name": "Dispatch"},
        ],
        "correlations": [
            {"key": "order-correlation", "name": "Order correlation"},
            {"key": "dispatch-correlation", "name": "Dispatch correlation"},
        ],
        "resources": [
            {"key": "reviewer", "name": "Reviewer"},
            {"key": "supplier-team", "name": "Supplier team"},
        ],
        "performers": [
            {"key": "review-performer", "activity_key": "review", "resource_key": "reviewer"},
            {"key": "supply-performer", "activity_key": "supply", "resource_key": "supplier-team"},
        ],
        "conversations": [
            {
                "key": "ordering",
                "name": "Ordering",
                "participant_keys": ["supplier", "order-process"],
                "message_flow_keys": ["request"],
                "correlation_keys": ["order-correlation"],
            },
            {
                "key": "shipping",
                "name": "Shipping",
                "participant_keys": ["carrier", "supplier"],
                "message_flow_keys": ["dispatch"],
                "correlation_keys": ["dispatch-correlation"],
            },
        ],
        "conversation_links": [
            {"key": "order-link", "conversation_key": "ordering", "participant_key": "order-process"},
            {"key": "shipping-link", "conversation_key": "shipping", "participant_key": "carrier"},
        ],
        "semantic_extensions": [
            {
                "key": "review-property",
                "anchor_key": "review",
                "element": {
                    "local_name": "property",
                    "attributes": [
                        {"local_name": "name", "value": "Review token"},
                        {"local_name": "id", "value": "Property_Review"},
                    ],
                },
            },
            {
                "key": "supply-property",
                "anchor_key": "supply",
                "element": {
                    "local_name": "property",
                    "attributes": [
                        {"local_name": "name", "value": "Supply token"},
                        {"local_name": "id", "value": "Property_Supply"},
                    ],
                },
            },
        ],
        "native_attribute_bindings": [
            {
                "key": "review-quantities",
                "target_key": "review",
                "attributes": [
                    {"local_name": "startQuantity", "value": "1"},
                    {"local_name": "completionQuantity", "value": "2"},
                ],
            },
            {
                "key": "supply-quantities",
                "target_key": "supply",
                "attributes": [
                    {"local_name": "startQuantity", "value": "2"},
                    {"local_name": "completionQuantity", "value": "1"},
                ],
            },
        ],
        "lane_inference": {
            "enabled": False,
            "defaults": [
                {"role": "Reviewer", "lane_key": "review-lane", "lane_name": "Review", "order": 20},
                {"role": "Intake", "lane_key": "intake-lane", "lane_name": "Intake", "order": 10},
            ],
        },
    }


def _reverse_unordered_collections(payload: dict) -> dict:
    result = deepcopy(payload)
    for field in (
        "pools",
        "lanes",
        "nodes",
        "flows",
        "messages",
        "correlations",
        "resources",
        "performers",
        "conversations",
        "conversation_links",
        "semantic_extensions",
        "native_attribute_bindings",
    ):
        result[field].reverse()
    result["lane_inference"]["defaults"].reverse()
    for node in result["nodes"]:
        node.get("event_definitions", []).reverse()
    for conversation in result["conversations"]:
        conversation["participant_keys"].reverse()
        conversation["message_flow_keys"].reverse()
        conversation["correlation_keys"].reverse()
    for extension in result["semantic_extensions"]:
        extension["element"]["attributes"].reverse()
    for binding in result["native_attribute_bindings"]:
        binding["attributes"].reverse()
    return result


def test_keyed_collection_permutations_have_identical_semantic_hash_xml_and_di():
    first = BpmnProcessDocument.model_validate(_document_payload())
    second = BpmnProcessDocument.model_validate(_reverse_unordered_collections(_document_payload()))

    first_canonical = serialize_bpmn_document(first, layout_document(first))
    second_canonical = serialize_bpmn_document(second, layout_document(second))

    assert first_canonical.semantic_sha256 == second_canonical.semantic_sha256
    assert first_canonical.diagram_sha256 == second_canonical.diagram_sha256
    assert first_canonical.xml == second_canonical.xml
    assert first_canonical.semantic_document == second_canonical.semantic_document
    assert semantic_document_sha256(first) == semantic_document_sha256(second)


def test_explicit_order_and_rank_are_retained_and_semantic_changes_change_digest():
    document = BpmnProcessDocument.model_validate(_document_payload())
    normalized = canonical_semantic_document(document)

    assert {pool.key: pool.order for pool in normalized.pools} == {"supplier": 20, "carrier": 10}
    assert {lane.key: lane.order for lane in normalized.lanes}["review-lane"] == 20
    assert {node.key: node.rank for node in normalized.nodes}["wait"] == 2

    changed_payload = _document_payload()
    next(node for node in changed_payload["nodes"] if node["key"] == "review")["name"] = "Approve"
    changed = BpmnProcessDocument.model_validate(changed_payload)

    original = serialize_bpmn_document(document, layout_document(document))
    updated = serialize_bpmn_document(changed, layout_document(changed))
    assert original.semantic_sha256 != updated.semantic_sha256
    assert original.xml != updated.xml
    # A label-only semantic edit does not perturb canonical geometry.
    assert original.diagram_sha256 == updated.diagram_sha256


def test_di_xml_identity_changes_only_the_di_hash_not_semantic_identity():
    document = BpmnProcessDocument.model_validate(_document_payload())
    layout = layout_document(document)
    diagram = diagram_from_layout(document, layout)
    first = document.model_copy(
        update={
            "diagram": diagram.model_copy(update={
                "xml_id_bindings": [
                    BpmnDiagramXmlIdBinding(
                        category="shape",
                        key="review",
                        xml_id="Shape_Review_A",
                    ),
                ],
            }),
        },
        deep=True,
    )
    second = document.model_copy(
        update={
            "diagram": diagram.model_copy(update={
                "xml_id_bindings": [
                    BpmnDiagramXmlIdBinding(
                        category="shape",
                        key="review",
                        xml_id="Shape_Review_B",
                    ),
                ],
            }),
        },
        deep=True,
    )

    first_canonical = serialize_bpmn_document(first, layout_document(first))
    second_canonical = serialize_bpmn_document(second, layout_document(second))
    assert first_canonical.semantic_sha256 == second_canonical.semantic_sha256
    assert first_canonical.diagram_sha256 != second_canonical.diagram_sha256
    assert 'id="Shape_Review_A"' in first_canonical.xml
    assert 'id="Shape_Review_B"' in second_canonical.xml


def test_structured_extension_child_order_remains_semantically_significant():
    payload = _document_payload()
    payload["semantic_extensions"] = [{
        "key": "review-property",
        "anchor_key": "review",
        "element": {
            "local_name": "property",
            "attributes": [{"local_name": "id", "value": "Property_Review"}],
            "children": [
                {"local_name": "documentation", "text": "first"},
                {"local_name": "documentation", "text": "second"},
            ],
        },
    }]
    first = BpmnProcessDocument.model_validate(payload)
    payload["semantic_extensions"][0]["element"]["children"].reverse()
    second = BpmnProcessDocument.model_validate(payload)

    assert semantic_document_sha256(first) != semantic_document_sha256(second)
    assert [child.text for child in canonical_semantic_document(first).semantic_extensions[0].element.children] == [
        "first",
        "second",
    ]
