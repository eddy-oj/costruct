from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from xml.etree import ElementTree

import pytest
from pydantic import ValidationError

from app.bpmn.layout import layout_document
from app.bpmn.element_edit import update_normative_lane_actor_bindings, validate_lane_actor_patch
from app.bpmn.normative_operations import normative_authoring_graph_sha256
from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
from app.bpmn.normative_codec import normative_import_catalog, serialize_bpmn_normative_document
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.standard_import import parse_standard_bpmn_document, project_bpmn_normative_document
from app.bpmn.xml_codec import (
    parse_bpmn_document,
    semantic_document_sha256,
    serialize_bpmn_document,
)


def _payload() -> dict:
    fixture = Path(__file__).parent / "fixtures/bpmn_lane_actor_binding_v1.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def test_actor_binding_changes_semantic_digest_and_round_trips_native_xml() -> None:
    document = BpmnProcessDocument.model_validate(_payload())
    changed_payload = deepcopy(_payload())
    changed_payload["lanes"][0]["actor_binding"]["application_roles"][1]["usage_kind"] = "required"
    changed = BpmnProcessDocument.model_validate(changed_payload)

    assert semantic_document_sha256(document) != semantic_document_sha256(changed)

    canonical = serialize_bpmn_document(document, layout_document(document))
    assert "laneActorBinding" in canonical.xml
    assert "_actor_binding_documentation" in canonical.xml
    assert "Business role: Invoice Reviewer. Application roles: 2." in canonical.xml
    decoded = parse_bpmn_document(canonical.xml)
    assert decoded.lanes[0].actor_binding == document.lanes[0].actor_binding


def test_standard_import_reads_lane_actor_binding_without_native_sidecar() -> None:
    document = BpmnProcessDocument.model_validate(_payload())
    encoded = serialize_bpmn_document(document, layout_document(document))
    root = ElementTree.fromstring(encoded.xml)
    product_namespace = "https://costruct.app/schema/bpmn/1.0"
    for extension in root.findall(
        ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
    ):
        for child in list(extension):
            if child.tag in {
                f"{{{product_namespace}}}semanticDocument",
                f"{{{product_namespace}}}diagramDocument",
            }:
                extension.remove(child)
    for element in root.iter():
        for attribute in list(element.attrib):
            if attribute.startswith(f"{{{product_namespace}}}"):
                del element.attrib[attribute]
    root.attrib.pop("exporter", None)
    root.attrib.pop("exporterVersion", None)
    for actor in root.iter(f"{{{product_namespace}}}laneActorBinding"):
        actor.tag = f"{{{product_namespace}}}laneActorBinding"

    imported = parse_standard_bpmn_document(ElementTree.tostring(root, encoding="unicode"))

    assert imported.lanes[0].actor_binding == document.lanes[0].actor_binding


def test_normative_lane_actor_update_changes_graph_and_projection_together() -> None:
    document = BpmnProcessDocument.model_validate(_payload())
    encoded = serialize_bpmn_document(document, layout_document(document))
    root = ElementTree.fromstring(encoded.xml)
    product_namespace = "https://costruct.app/schema/bpmn/1.0"
    for extension in root.findall(".//{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"):
        for child in list(extension):
            if child.tag in {f"{{{product_namespace}}}semanticDocument", f"{{{product_namespace}}}diagramDocument"}:
                extension.remove(child)
    for element in root.iter():
        for attribute in list(element.attrib):
            if attribute.startswith(f"{{{product_namespace}}}"):
                del element.attrib[attribute]
    root.attrib.pop("exporter", None)
    root.attrib.pop("exporterVersion", None)
    imported = parse_standard_bpmn_document(ElementTree.tostring(root, encoding="unicode"))
    changed_binding = imported.lanes[0].actor_binding.model_copy(deep=True)
    changed_binding.primary_business_role.name = "Senior Invoice Reviewer"
    changed_binding.application_roles.pop()
    changed_lane = imported.lanes[0].model_copy(update={"actor_binding": changed_binding})

    updated_authority = update_normative_lane_actor_bindings(imported, [changed_lane])
    projected = project_bpmn_normative_document(updated_authority).document

    assert normative_authoring_graph_sha256(updated_authority) != normative_authoring_graph_sha256(imported.normative_document)
    assert projected.lanes[0].actor_binding.primary_business_role.name == "Senior Invoice Reviewer"
    raw = ElementTree.fromstring(serialize_bpmn_normative_document(
        updated_authority,
        import_catalog=normative_import_catalog(updated_authority),
    ))
    documentation = raw.findall(".//{http://www.omg.org/spec/BPMN/20100524/MODEL}documentation")
    actor_documentation = [item for item in documentation if (item.attrib.get("id") or "").endswith("_actor_binding_documentation")]
    assert len(actor_documentation) == 1
    assert actor_documentation[0].text == "Business role: Senior Invoice Reviewer. Application roles: 1."
    actor_extensions = [item for item in raw.iter() if item.tag.endswith("}laneActorBinding")]
    assert len(actor_extensions) == 1


def test_patch_cannot_change_verified_actor_content_without_reverification() -> None:
    payload = _payload()
    binding = payload["lanes"][0]["actor_binding"]
    binding["mapping_state"] = "verified"
    binding["source_reference"] = {
        "kind": "linked_record",
        "locator": "roles/invoice-reviewer",
        "digest": "sha256:" + "b" * 64,
    }
    for child in binding["application_roles"]:
        child["mapping_state"] = "verified"
    current = BpmnProcessDocument.model_validate(payload).lanes[0]
    changed_binding = current.actor_binding.model_copy(deep=True)
    changed_binding.primary_business_role.name = "Senior Invoice Reviewer"
    incoming = current.model_copy(update={"actor_binding": changed_binding})

    with pytest.raises(Exception, match="validated import"):
        validate_lane_actor_patch(current, incoming)


def test_normative_lane_edit_accepts_typed_actor_binding() -> None:
    binding = _payload()["lanes"][0]["actor_binding"]

    operation = BpmnPublicEditElementV1.model_validate({
        "kind": "edit_element",
        "semantic_node_key": "lane-review",
        "node_type": "bpmnLane",
        "name": "Review invoices",
        "subtype": "",
        "actor_binding": binding,
    })

    assert "actor_binding" in operation.model_fields_set
    assert operation.actor_binding.primary_business_role.name == "Invoice Reviewer"


def test_verified_manual_binding_is_rejected() -> None:
    payload = _payload()
    payload["lanes"][0]["actor_binding"]["mapping_state"] = "verified"
    payload["lanes"][0]["actor_binding"]["source_reference"]["digest"] = "sha256:" + "b" * 64
    payload["lanes"][0]["actor_binding"]["application_roles"][0]["mapping_state"] = "verified"
    payload["lanes"][0]["actor_binding"]["application_roles"][1]["mapping_state"] = "verified"

    with pytest.raises(ValidationError, match="manually entered"):
        BpmnProcessDocument.model_validate(payload)


def test_non_human_actor_rejects_human_roles() -> None:
    payload = _payload()
    binding = payload["lanes"][0]["actor_binding"]
    binding["actor_kind"] = "system"
    binding["non_human_actor"] = {"actor_key": "finance-engine", "name": "Finance engine"}

    with pytest.raises(ValidationError, match="cannot declare a business role release"):
        BpmnProcessDocument.model_validate(payload)


@pytest.mark.parametrize("actor_kind", ["system", "external"])
def test_non_human_actor_kinds_accept_only_their_stable_actor(actor_kind: str) -> None:
    payload = _payload()
    payload["lanes"][0]["actor_binding"] = {
        "schema_version": 1,
        "actor_kind": actor_kind,
        "mapping_state": "verified",
        "source_reference": {
            "kind": "linked_record",
            "locator": f"actors/{actor_kind}",
            "digest": "sha256:" + "b" * 64,
        },
        "non_human_actor": {
            "actor_key": f"{actor_kind}-actor",
            "name": f"{actor_kind.title()} actor",
        },
    }

    document = BpmnProcessDocument.model_validate(payload)

    assert document.lanes[0].actor_binding.actor_kind == actor_kind


def test_agent_binding_requires_exact_ai_role_and_supported_human_role() -> None:
    payload = _payload()
    payload["lanes"][0]["actor_binding"] = {
        "schema_version": 1,
        "actor_kind": "agent",
        "mapping_state": "draft",
        "source_reference": {"kind": "manual", "locator": "agent-manager/draft"},
        "role_release": {
            "release_key": "msp-p2p-agent-roles",
            "version": 1,
            "content_digest": "sha256:" + "b" * 64,
        },
        "primary_business_role": {
            "role_key": "msp.agent.invoice-processing",
            "role_version": 1,
            "name": "AI Agent - Invoice Processing",
            "kind": "msp_agent",
        },
        "supported_business_role_key": "msp.accounts-payable.operator",
        "application_roles": [],
        "non_human_actor": {
            "actor_key": "invoice-processing",
            "name": "Invoice processing capability",
        },
    }

    document = BpmnProcessDocument.model_validate(payload)

    assert document.lanes[0].actor_binding.primary_business_role.name == (
        "AI Agent - Invoice Processing"
    )

    del payload["lanes"][0]["actor_binding"]["supported_business_role_key"]
    with pytest.raises(ValidationError, match="supported business role"):
        BpmnProcessDocument.model_validate(payload)


def test_generic_agent_lane_without_a_catalogue_role_is_rejected() -> None:
    payload = _payload()
    payload["lanes"][0]["name"] = "AI agent"
    payload["lanes"][0]["actor_binding"] = {
        "schema_version": 1,
        "actor_kind": "agent",
        "mapping_state": "needs_review",
        "source_reference": {"kind": "manual", "locator": "agent-manager/draft"},
        "non_human_actor": {
            "actor_key": "generic-agent",
            "name": "Generic agent",
        },
    }

    with pytest.raises(ValidationError, match="role release and AI business role"):
        BpmnProcessDocument.model_validate(payload)


def test_human_binding_requires_release_primary_role_and_unique_application_roles() -> None:
    missing_release = _payload()
    del missing_release["lanes"][0]["actor_binding"]["role_release"]
    with pytest.raises(ValidationError, match="requires a role release"):
        BpmnProcessDocument.model_validate(missing_release)

    duplicate = _payload()
    duplicate_role = deepcopy(duplicate["lanes"][0]["actor_binding"]["application_roles"][0])
    duplicate_role["display_order"] = 3
    duplicate["lanes"][0]["actor_binding"]["application_roles"].append(duplicate_role)
    with pytest.raises(ValidationError, match="must be unique"):
        BpmnProcessDocument.model_validate(duplicate)

    duplicate_order = _payload()
    duplicate_order["lanes"][0]["actor_binding"]["application_roles"][1]["display_order"] = 0
    with pytest.raises(ValidationError, match="display orders must be unique"):
        BpmnProcessDocument.model_validate(duplicate_order)


def test_verified_binding_rejects_unverified_children() -> None:
    payload = _payload()
    binding = payload["lanes"][0]["actor_binding"]
    binding["mapping_state"] = "verified"
    binding["source_reference"] = {
        "kind": "linked_record",
        "locator": "roles/invoice-reviewer",
        "digest": "sha256:" + "b" * 64,
    }
    binding["application_roles"][0]["mapping_state"] = "verified"

    with pytest.raises(ValidationError, match="only verified child mappings"):
        BpmnProcessDocument.model_validate(payload)
