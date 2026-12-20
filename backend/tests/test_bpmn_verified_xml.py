import pytest
from app.bpmn.verified_xml import VerifiedNormativeXml
from app.bpmn.normative_codec import BpmnNormativeDocumentError
from test_bpmn_normative_authoring_api import BASE_XML


def test_parse_proof_accepts_only_the_exact_checked_bytes():
    proof=VerifiedNormativeXml.parse(BASE_XML)
    assert proof.matches(BASE_XML) and proof.matches(BASE_XML.encode())
    assert not proof.matches(BASE_XML+'\n')


def test_parse_proof_rejects_any_later_graph_mutation():
    proof=VerifiedNormativeXml.parse(BASE_XML)
    proof.document.source_sha256='0'*64
    assert not proof.matches(BASE_XML)
    proof=VerifiedNormativeXml.parse(BASE_XML)
    proof.document.occurrences[0].namespace_declarations=[]
    assert not proof.matches(BASE_XML)


def test_parse_proof_cannot_be_built_with_unchecked_fields():
    with pytest.raises(TypeError):VerifiedNormativeXml(document=None,xml_sha256='0'*64,byte_count=0,graph_sha256='0'*64)
    assert not VerifiedNormativeXml().matches(BASE_XML)


def test_parse_proof_keeps_strict_schema_and_reference_validation():
    broken=BASE_XML.replace('sourceRef="Start"','sourceRef="Missing"')
    with pytest.raises(BpmnNormativeDocumentError):VerifiedNormativeXml.parse(broken)
