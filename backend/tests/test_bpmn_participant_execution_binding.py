from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from app.bpmn.agent_classification import (
    classification_only_agent_binding,
    classification_only_canvas_payload,
    classification_only_semantic_document,
)
from app.bpmn.layout import layout_document
from app.bpmn.rollout import _existing_definition_repair_codes
from app.bpmn.schemas import (
    BpmnLaneActorBindingV1,
    BpmnNodeSpec,
    BpmnPoolSpec,
    BpmnProcessDocument,
)
from pydantic import ValidationError
import pytest
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.bpmn.xml_codec import BpmnXmlCodecError, parse_bpmn_document, serialize_bpmn_document


def _document() -> BpmnProcessDocument:
    fixture = Path(__file__).parent / "fixtures/bpmn_lane_actor_binding_v1.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    source = {
        "kind": "linked_record",
        "locator": "platform/finance/p2p",
        "digest": "sha256:" + "a" * 64,
    }
    payload["process"].update({
        "primary_participant_id": "Participant_Client",
        "primary_participant_name": "Client organisation",
        "participant_binding": {
            "schema_version": 1,
            "participant_family": "client_organisation",
            "participant_classification": "platform_boundary",
            "mapping_state": "verified",
            "source_reference": source,
        },
    })
    payload["lanes"][0]["actor_binding"]["participant_affiliation"] = {
        "participant_key": payload["process"]["key"],
        "participant_family": "client_organisation",
    }
    payload["nodes"][0]["execution_binding"] = {
        "schema_version": 1,
        "execution_location": "client_cell",
        "application_component": {
            "application_component_key": "platform-client.finance",
            "application_component_version_reference": "resource-version:17",
            "component_digest": "sha256:" + "b" * 64,
        },
        "registered_action": {
            "action_key": "finance.invoice.capture",
            "action_version": "1.2.0",
            "action_digest": "sha256:" + "c" * 64,
        },
        "mapping_state": "verified",
        "source_reference": source,
    }
    return BpmnProcessDocument.model_validate(payload)


def _without_native_sidecars(xml: str) -> str:
    root = ElementTree.fromstring(xml)
    namespace = "https://costruct.app/schema/bpmn/1.0"
    model = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    for extension in root.findall(f".//{{{model}}}extensionElements"):
        for child in list(extension):
            if child.tag in {
                f"{{{namespace}}}semanticDocument",
                f"{{{namespace}}}diagramDocument",
            }:
                extension.remove(child)
    for element in root.iter():
        for attribute in list(element.attrib):
            if attribute.startswith(f"{{{namespace}}}"):
                del element.attrib[attribute]
    root.attrib.pop("exporter", None)
    root.attrib.pop("exporterVersion", None)
    return ElementTree.tostring(root, encoding="unicode")


def _agent_document() -> BpmnProcessDocument:
    payload = _document().model_dump(mode="json")
    payload["lanes"].append({
        "key": "invoice-assistant",
        "name": "AI Agent - Invoice Processing",
        "actor_binding": {
            "schema_version": 1,
            "actor_kind": "agent",
            "mapping_state": "needs_review",
            "source_reference": {"kind": "manual", "locator": "agent-manager/draft"},
            "role_release": {
                "release_key": "msp-p2p-agent-roles",
                "version": 1,
                "content_digest": "sha256:" + "e" * 64,
            },
            "primary_business_role": {
                "role_key": "msp.agent.invoice-processing",
                "role_version": 1,
                "name": "AI Agent - Invoice Processing",
                "kind": "msp_agent",
            },
            "supported_business_role_key": "msp.accounts-payable.operator",
            "application_roles": [],
            "secondary_responsibilities": [],
            "non_human_actor": {
                "actor_key": "platform.client.agent.invoice-evidence-assistant",
                "name": "Invoice Evidence Assistant",
            },
            "participant_affiliation": {
                "participant_key": "invoice-review",
                "participant_family": "client_organisation",
            },
        },
    })
    payload["nodes"][0].update({
        "name": "Extract candidate invoice fields with citations",
        "lane_key": "invoice-assistant",
        "execution_binding": None,
        "agent_binding": {
            "schema_version": 1,
            "executor_kind": "agent",
            "mapping_state": "needs_review",
            "agent_definition": {
                "agent_key": "platform.client.agent.invoice-evidence-assistant",
                "name": "Invoice Evidence Assistant",
                "version": None,
                "digest": None,
            },
            "accountable_business_role": {
                "role_key": "platform.client.accounts-payable.operator",
                "role_version": 1,
                "name": "Accounts Payable Operator",
            },
            "business_role_relationship": "assists",
            "business_role_assumption": {
                "mode": "delegated-assistance",
                "may_act_as_role": False,
                "authority_inherited_from_role": False,
            },
            "application_role": None,
            "agent_classification": "non-deterministic",
            "authority_level": "R1",
            "permitted_action_keys": [],
            "permitted_tool_keys": [],
            "human_review_activity_id": "confirm",
            "manual_takeover_activity_id": "confirm",
            "failure_boundary_event_id": "agent-failed",
            "input_references": ["supplier_invoice_artifact"],
            "citation_classes": ["supplier_invoice"],
            "output_reference": "invoice_field_proposal",
            "evidence_required": True,
            "unresolved_reasons": [
                "The exact Agent Manager release and activity execution binding are not published"
            ],
        },
    })
    payload["nodes"].extend([
        {
            "key": "confirm",
            "node_type": "bpmnTask",
            "task_type": "userTask",
            "name": "Confirm the extracted invoice fields",
            "lane_key": "reviewer",
        },
        {
            "key": "agent-failed",
            "node_type": "bpmnBoundaryEvent",
            "name": "AI service unavailable",
            "lane_key": "invoice-assistant",
            "attached_to_key": "review",
        },
    ])
    return BpmnProcessDocument.model_validate(payload)


def test_classification_only_ai_metadata_round_trips_without_control_fields() -> None:
    payload = _document().model_dump(mode="json")
    payload["nodes"][0]["execution_binding"] = None
    payload["nodes"][0]["agent_binding"] = {
        "schema_version": 3,
        "agent_classification": "non-deterministic",
    }
    document = BpmnProcessDocument.model_validate(payload)

    encoded = serialize_bpmn_document(document, layout_document(document))
    imported = parse_standard_bpmn_document(_without_native_sidecars(encoded.xml))
    binding = next(node.agent_binding for node in imported.nodes if node.agent_binding)

    assert binding.schema_version == 3
    assert binding.agent_classification == "non-deterministic"
    assert "implementation_state" not in binding.model_dump(mode="json")


def test_historical_classification_metadata_discards_task_implementation_state() -> None:
    payload = _document().model_dump(mode="json")
    payload["nodes"][0]["execution_binding"] = None
    payload["nodes"][0]["agent_binding"] = {
        "schema_version": 3,
        "agent_classification": "non-deterministic",
    }
    document = BpmnProcessDocument.model_validate(payload)
    xml = _without_native_sidecars(serialize_bpmn_document(document, layout_document(document)).xml)
    root = ElementTree.fromstring(xml)
    binding_element = next(
        element for element in root.iter()
        if element.tag.endswith("}agentActivityBinding")
    )
    historical = json.loads(binding_element.text or "{}")
    historical["implementation_state"] = "executable"
    canonical = json.dumps(historical, sort_keys=True, separators=(",", ":"))
    binding_element.text = canonical
    binding_element.set("sha256", hashlib.sha256(canonical.encode()).hexdigest())

    imported = parse_standard_bpmn_document(ElementTree.tostring(root, encoding="unicode"))
    binding = next(node.agent_binding for node in imported.nodes if node.agent_binding)

    assert binding.schema_version == 3
    assert binding.agent_classification == "non-deterministic"
    assert "implementation_state" not in binding.model_dump(mode="json")


def test_classification_only_metadata_cannot_assert_executable_state() -> None:
    payload = _document().model_dump(mode="json")
    payload["nodes"][0]["agent_binding"] = {
        "schema_version": 3,
        "agent_classification": "deterministic",
        "implementation_state": "executable",
    }

    with pytest.raises(ValidationError):
        BpmnProcessDocument.model_validate(payload)


def test_legacy_task_implementation_state_is_removed_from_backend_readbacks() -> None:
    binding = {
        "schema_version": 3,
        "agent_classification": "deterministic",
        "implementation_state": "design-only",
    }
    payload = {"bpmn_agent_activity_binding": binding, "other": "retained"}

    assert classification_only_agent_binding(binding) == {
        "schema_version": 3,
        "agent_classification": "deterministic",
    }
    assert classification_only_canvas_payload(payload) == {
        "bpmn_agent_activity_binding": {
            "schema_version": 3,
            "agent_classification": "deterministic",
        },
        "other": "retained",
    }

    semantic = {
        "nodes": [{"key": "Task_1", "agent_binding": binding}],
        "process": {"key": "Process_1"},
    }
    assert classification_only_semantic_document(semantic) == {
        "nodes": [{
            "key": "Task_1",
            "agent_binding": {
                "schema_version": 3,
                "agent_classification": "deterministic",
            },
        }],
        "process": {"key": "Process_1"},
    }
    assert semantic["nodes"][0]["agent_binding"]["implementation_state"] == "design-only"


def test_rollout_accepts_historical_classification_only_state() -> None:
    payload = _document().model_dump(mode="json")
    payload["nodes"][0]["execution_binding"] = None
    payload["nodes"][0]["agent_binding"] = {
        "schema_version": 3,
        "agent_classification": "deterministic",
        "implementation_state": "design-only",
    }
    definition = SimpleNamespace(
        validation_report={},
        semantic_document=payload,
        canonical_xml="",
    )

    repair_codes = _existing_definition_repair_codes(definition)

    assert "invalid_persisted_bpmn_definition" not in repair_codes
    assert "canonical_xml_missing" in repair_codes


def _business_responsibility_agent_document() -> BpmnProcessDocument:
    payload = _document().model_dump(mode="json")
    payload["process"]["view_binding"] = {
        "schema_version": 1,
        "view_kind": "business_responsibility",
        "lane_basis": "business_responsibility",
    }
    payload["nodes"][0].update({
        "name": "Extract candidate invoice fields with citations",
        "lane_key": "reviewer",
        "execution_binding": None,
        "agent_binding": {
            "schema_version": 2,
            "participation_mode": "delegated_executor",
            "executor_kind": "agent",
            "mapping_state": "needs_review",
            "agent_capability": {
                "capability_key": "platform.client.agent.invoice-evidence-assistant",
                "name": "Invoice Evidence Assistant",
            },
            "agent_release": None,
            "accountable_business_role": {
                "role_key": "invoice-reviewer",
                "role_version": 2,
                "name": "Invoice Reviewer",
            },
            "business_role_relationship": "assists",
            "business_role_assumption": {
                "mode": "delegated-assistance",
                "may_act_as_role": False,
                "authority_inherited_from_role": False,
            },
            "application_role": None,
            "agent_classification": "non-deterministic",
            "authority_level": "R1",
            "permitted_action_keys": [],
            "permitted_tool_keys": [],
            "human_review_activity_id": "confirm",
            "manual_takeover_activity_id": "confirm",
            "failure_boundary_event_id": "agent-failed",
            "input_references": ["supplier_invoice_artifact"],
            "citation_classes": ["supplier_invoice"],
            "output_reference": "invoice_field_proposal",
            "evidence_required": True,
            "unresolved_reasons": [
                "The exact Agent Manager release and activity execution binding are not published"
            ],
        },
    })
    payload["nodes"].extend([
        {
            "key": "confirm",
            "node_type": "bpmnTask",
            "task_type": "userTask",
            "name": "Confirm the extracted invoice fields",
            "lane_key": "reviewer",
        },
        {
            "key": "agent-failed",
            "node_type": "bpmnBoundaryEvent",
            "name": "AI service unavailable",
            "lane_key": "reviewer",
            "attached_to_key": "review",
        },
    ])
    return BpmnProcessDocument.model_validate(payload)


def test_participant_affiliation_and_activity_execution_round_trip() -> None:
    document = _document()
    encoded = serialize_bpmn_document(document, layout_document(document))

    assert "participantBinding" in encoded.xml
    assert "activityExecutionBinding" in encoded.xml
    canonical = parse_bpmn_document(encoded.xml)
    assert canonical.process.participant_binding == document.process.participant_binding
    assert canonical.lanes[0].actor_binding.participant_affiliation.participant_family == "client_organisation"
    assert canonical.nodes[0].execution_binding == document.nodes[0].execution_binding

    imported = parse_standard_bpmn_document(_without_native_sidecars(encoded.xml))
    assert imported.process.participant_binding == document.process.participant_binding
    assert imported.nodes[0].execution_binding == document.nodes[0].execution_binding


def test_external_is_a_participant_classification_not_an_authority_role() -> None:
    document = _document()
    external = BpmnPoolSpec.model_validate({
        "key": "supplier",
        "name": "Supplier",
        "black_box": True,
        "participant_binding": {
            "schema_version": 1,
            "participant_family": "supplier",
            "participant_classification": "external",
            "mapping_state": "needs_review",
            "source_reference": {"kind": "manual"},
        },
    })
    updated = document.model_copy(update={
        "pools": [*document.pools, external],
    })
    validated = BpmnProcessDocument.model_validate(updated.model_dump(mode="json"))
    assert validated.pools[-1].participant_binding.participant_classification == "external"
    assert not hasattr(validated.pools[-1].participant_binding, "business_role")


def test_external_participant_family_cannot_claim_a_platform_boundary() -> None:
    with pytest.raises(ValidationError, match="cannot claim a platform boundary"):
        BpmnPoolSpec.model_validate({
            "key": "supplier",
            "name": "Supplier",
            "black_box": True,
            "participant_binding": {
                "schema_version": 1,
                "participant_family": "supplier",
                "participant_classification": "platform_boundary",
                "mapping_state": "needs_review",
                "source_reference": {"kind": "manual"},
            },
        })


def test_lane_affiliation_must_match_an_existing_participant_family() -> None:
    payload = _document().model_dump(mode="json")
    payload["lanes"][0]["actor_binding"]["participant_affiliation"] = {
        "participant_key": "missing-participant",
        "participant_family": "client_organisation",
    }
    with pytest.raises(ValidationError, match="existing participant"):
        BpmnProcessDocument.model_validate(payload)


def test_platform_boundary_pool_admits_other_platform_parties_but_external_pools_do_not() -> None:
    payload = _document().model_dump(mode="json")
    # MSP Provider staff work inside the Client Cell under a service mandate.
    payload["lanes"][0]["actor_binding"]["participant_affiliation"]["participant_family"] = (
        "managed_service_provider"
    )
    BpmnProcessDocument.model_validate(payload)

    payload["process"]["participant_binding"].update({
        "participant_family": "supplier",
        "participant_classification": "external",
    })
    with pytest.raises(ValidationError, match="must match the participant family"):
        BpmnProcessDocument.model_validate(payload)


def test_verified_lane_affiliation_cannot_be_reassigned_during_standard_import() -> None:
    encoded = serialize_bpmn_document(_document(), layout_document(_document()))
    root = ElementTree.fromstring(_without_native_sidecars(encoded.xml))
    namespace = "https://costruct.app/schema/bpmn/1.0"
    binding = root.find(f".//{{{namespace}}}laneActorBinding")
    assert binding is not None and binding.text
    payload = json.loads(binding.text)
    payload["participant_affiliation"]["participant_key"] = "different-participant"
    payload["mapping_state"] = "verified"
    payload["source_reference"] = {
        "kind": "linked_record",
        "locator": "platform/finance/p2p",
        "digest": "sha256:" + "d" * 64,
    }
    for child in payload["application_roles"] + payload["secondary_responsibilities"]:
        child["mapping_state"] = "verified"
    binding.text = json.dumps(
        BpmnLaneActorBindingV1.model_validate(payload).model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    binding.attrib["sha256"] = hashlib.sha256(binding.text.encode()).hexdigest()

    with pytest.raises(BpmnXmlCodecError, match="verified lane participant affiliation"):
        parse_standard_bpmn_document(ElementTree.tostring(root, encoding="unicode"))


def test_activity_execution_binding_is_rejected_on_non_activity_nodes() -> None:
    binding = _document().nodes[0].execution_binding
    assert binding is not None
    with pytest.raises(ValidationError, match="only valid for BPMN activities"):
        BpmnNodeSpec(
            key="approval-gateway",
            node_type="bpmnGateway",
            name="Approved?",
            gateway_type="exclusive",
            execution_binding=binding,
        )


def test_agent_activity_binding_round_trips_separately_from_execution_binding() -> None:
    document = _agent_document()
    encoded = serialize_bpmn_document(document, layout_document(document))

    assert "agentActivityBinding" in encoded.xml
    assert "activityExecutionBinding" not in encoded.xml
    imported = parse_standard_bpmn_document(_without_native_sidecars(encoded.xml))
    imported_agent = next(node for node in imported.nodes if node.agent_binding is not None)
    imported_confirm = next(
        node for node in imported.nodes
        if node.name == "Confirm the extracted invoice fields"
    )
    imported_failure = next(
        node for node in imported.nodes if node.name == "AI service unavailable"
    )
    expected = document.nodes[0].agent_binding.model_copy(update={
        "human_review_activity_id": imported_confirm.key,
        "manual_takeover_activity_id": imported_confirm.key,
        "failure_boundary_event_id": imported_failure.key,
    })
    assert imported_agent.agent_binding == expected
    assert imported_agent.execution_binding is None
    assert any(
        lane.actor_binding is not None and lane.actor_binding.actor_kind == "agent"
        for lane in imported.lanes
    )


def test_verified_agent_activity_requires_verified_execution_binding() -> None:
    payload = _agent_document().model_dump(mode="json")
    payload["nodes"][0]["agent_binding"].update({
        "mapping_state": "verified",
        "agent_definition": {
            "agent_key": "platform.client.agent.invoice-evidence-assistant",
            "name": "Invoice Evidence Assistant",
            "version": 1,
            "digest": "sha256:" + "d" * 64,
        },
        "application_role": {
            "role_key": "invoice-assistant.execute",
            "name": "Invoice assistant executor",
            "role_version": 1,
            "release_digest": "sha256:" + "e" * 64,
        },
        "permitted_action_keys": ["finance.invoice.extract"],
        "unresolved_reasons": [],
    })

    with pytest.raises(ValidationError, match="verified activity execution binding"):
        BpmnProcessDocument.model_validate(payload)


def test_v2_agent_activity_is_valid_in_matching_accountable_human_lane() -> None:
    document = _business_responsibility_agent_document()
    encoded = serialize_bpmn_document(document, layout_document(document))

    assert 'processViewBinding' in encoded.xml
    assert 'schemaVersion="2"' in encoded.xml
    imported = parse_standard_bpmn_document(_without_native_sidecars(encoded.xml))
    imported_agent = next(node for node in imported.nodes if node.agent_binding is not None)
    assert imported.process.view_binding.view_kind == "business_responsibility"
    assert imported_agent.agent_binding.schema_version == 2
    assert imported_agent.agent_binding.agent_capability.name == "Invoice Evidence Assistant"


def test_v2_agent_activity_is_valid_in_matching_business_responsibility_agent_lane() -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    payload["lanes"].append({
        "key": "invoice-evidence-agent",
        "name": "AI Agent - Invoice Processing",
        "actor_binding": {
            "schema_version": 1,
            "actor_kind": "agent",
            "mapping_state": "needs_review",
            "source_reference": {"kind": "manual", "locator": "agent-manager/draft"},
            "role_release": {
                "release_key": "msp-p2p-agent-roles",
                "version": 1,
                "content_digest": "sha256:" + "e" * 64,
            },
            "primary_business_role": {
                "role_key": "msp.agent.invoice-processing",
                "role_version": 1,
                "name": "AI Agent - Invoice Processing",
                "kind": "msp_agent",
            },
            "supported_business_role_key": "invoice-reviewer",
            "application_roles": [],
            "secondary_responsibilities": [],
            "non_human_actor": {
                "actor_key": "platform.client.agent.invoice-evidence-assistant",
                "name": "Invoice Evidence Assistant",
            },
            "participant_affiliation": None,
        },
    })
    payload["nodes"][0]["lane_key"] = "invoice-evidence-agent"

    document = BpmnProcessDocument.model_validate(payload)

    assert document.process.view_binding.view_kind == "business_responsibility"
    assert document.nodes[0].lane_key == "invoice-evidence-agent"


def test_v2_agent_activity_rejects_mismatched_human_responsibility() -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    payload["nodes"][0]["agent_binding"]["accountable_business_role"]["role_key"] = (
        "platform.client.finance.preparer"
    )

    with pytest.raises(ValidationError, match="accountable human lane"):
        BpmnProcessDocument.model_validate(payload)


def test_inline_assistance_is_valid_only_on_a_human_user_task() -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    binding = payload["nodes"][0]["agent_binding"]
    binding["participation_mode"] = "inline_assistant"
    binding["executor_kind"] = "human"
    payload["nodes"][0]["task_type"] = "serviceTask"

    with pytest.raises(ValidationError, match="human user task"):
        BpmnProcessDocument.model_validate(payload)


def test_delegated_execution_is_rejected_on_a_human_user_task() -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    payload["nodes"][0]["task_type"] = "userTask"

    with pytest.raises(ValidationError, match="generic or service task"):
        BpmnProcessDocument.model_validate(payload)


def test_agent_control_references_have_human_and_attached_semantics() -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    failure = next(node for node in payload["nodes"] if node["key"] == "agent-failed")
    failure["attached_to_key"] = "confirm"

    with pytest.raises(ValidationError, match="boundary event attached to that activity"):
        BpmnProcessDocument.model_validate(payload)


def test_agent_cannot_receive_approval_posting_payment_or_signing_action() -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    payload["nodes"][0]["agent_binding"]["permitted_action_keys"] = [
        "finance.journal.post"
    ]

    with pytest.raises(ValidationError, match="cannot approve, post, pay or sign"):
        BpmnProcessDocument.model_validate(payload)


@pytest.mark.parametrize("action_key", [
    "finance_pay_execute",
    "finance-pay-execute",
    "finance.payExecute",
])
def test_agent_action_prohibition_covers_common_key_separators(action_key: str) -> None:
    payload = _business_responsibility_agent_document().model_dump(mode="json")
    payload["nodes"][0]["agent_binding"]["permitted_action_keys"] = [action_key]

    with pytest.raises(ValidationError, match="cannot approve, post, pay or sign"):
        BpmnProcessDocument.model_validate(payload)
