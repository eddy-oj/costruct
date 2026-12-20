"""An explicit catalogue edit replaces the historical spelling in its namespace."""

import json
from uuid import uuid4

import pytest
from lxml import etree

from app.bpmn.element_edit import edit_normative_element
from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
from app.bpmn.normative_codec import serialize_bpmn_normative_document
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.bpmn.xml_codec import COSTRUCT_NS
from test_bpmn_normative_authoring_api import BASE_XML


def source(namespace):
    return BASE_XML.replace(
        'id="Definitions"',
        f'xmlns:old="{namespace}" xmlns:current="{COSTRUCT_NS}" xmlns:foreign="urn:unrelated" id="Definitions"',
    ).replace(
        '<bpmn:startEvent id="Start"',
        '<bpmn:extensionElements>'
        '<old:catalogueProcessBinding>historical</old:catalogueProcessBinding>'
        '<foreign:catalogueProcessBinding>preserve unrelated content</foreign:catalogueProcessBinding>'
        '</bpmn:extensionElements><bpmn:startEvent id="Start"',
    )


def binding():
    return {
        "schema_version": 1, "source_id": str(uuid4()), "identity_id": str(uuid4()),
        "revision_id": str(uuid4()), "semantic_key": "catalogue:process.define-assistant",
        "source_version": "4", "semantic_digest": "sha256:" + "a" * 64,
        "digest_contract_version": 1, "catalogue_key": "catalogue", "service_key": "application-administration",
    }


@pytest.mark.parametrize("namespace", [COSTRUCT_NS])
@pytest.mark.parametrize("clear", [False, True])
def test_explicit_edit_replaces_or_clears_the_historical_alias(namespace, clear):
    document = parse_standard_bpmn_document(source(namespace))
    value = None if clear else binding()
    operation = BpmnPublicEditElementV1(
        semantic_node_key=document.process.key, node_type="bpmnContainer",
        name="Define an assistant", catalogue_binding=value,
    )
    edited = edit_normative_element(document, operation)
    root = etree.fromstring(serialize_bpmn_normative_document(edited).encode())
    assert not root.findall(f".//{{{namespace}}}catalogueProcessBinding")
    assert root.find(".//{urn:unrelated}catalogueProcessBinding").text == "preserve unrelated content"
    current = root.findall(f".//{{{COSTRUCT_NS}}}processCatalogueBinding")
    if clear:
        assert current == []
    else:
        assert len(current) == 1
        assert json.loads(current[0].text)["revision_id"] == value["revision_id"]


def test_a_title_edit_preserves_opaque_historical_content():
    document = parse_standard_bpmn_document(source(COSTRUCT_NS))
    edited = edit_normative_element(document, BpmnPublicEditElementV1(
        semantic_node_key=document.process.key, node_type="bpmnContainer", name="Define an assistant",
    ))
    root = etree.fromstring(serialize_bpmn_normative_document(edited).encode())
    assert root.find(f".//{{{COSTRUCT_NS}}}catalogueProcessBinding").text == "historical"
