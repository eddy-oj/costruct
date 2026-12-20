"""Interactive snapshots reuse server-derived digests without reparsing BPMN."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from app.routers import boards
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.bpmn.normative_operations import normative_authoring_graph_sha256
from test_bpmn_normative_authoring_api import BASE_XML


def definition(report=None):
    document=parse_standard_bpmn_document(BASE_XML)
    semantic=document.model_dump(mode='json')
    return SimpleNamespace(semantic_document=semantic,validation_report=report or {}),document.normative_document


def test_snapshot_reuses_persisted_server_digest_without_rebuilding_the_full_graph(monkeypatch):
    item,normative=definition();digest=normative_authoring_graph_sha256(normative)
    item.validation_report={'normative_authoring_graph_sha256':digest,'semantic_sha256':'semantic','di_validation':{'sha256':'diagram'}}
    before=deepcopy(item.semantic_document)
    def rebuilding_forbidden(*args,**kwargs):raise AssertionError('Interactive snapshot rebuilt the verified graph')
    monkeypatch.setattr(boards,'normative_authoring_graph_sha256',rebuilding_forbidden)
    semantic,authority=boards.compact_bpmn_semantic_document(item)
    assert authority=={'format':normative.format,'occurrenceCount':len(normative.occurrences),'semanticSha256':'semantic','diagramSha256':'diagram','graphSha256':digest}
    assert 'normative_document' not in semantic and item.semantic_document==before


@pytest.mark.parametrize('stored',[None,'','bad','a'*63,'A'*64,{'digest':'a'*64},123])
def test_older_or_malformed_summary_recomputes_the_real_digest(stored):
    item,normative=definition({'normative_authoring_graph_sha256':stored})
    _semantic,authority=boards.compact_bpmn_semantic_document(item)
    assert authority['graphSha256']==normative_authoring_graph_sha256(normative)


def test_invalid_legacy_graph_does_not_invent_an_authority_digest():
    item=SimpleNamespace(semantic_document={'normative_document':{'format':'broken','occurrences':[]}},validation_report={})
    _semantic,authority=boards.compact_bpmn_semantic_document(item)
    assert authority['graphSha256'] is None
