"""Retiring decoded revisions must preserve durable history and exact reads."""
from collections import OrderedDict
from copy import deepcopy
import gc
from types import SimpleNamespace
from uuid import uuid4
import weakref
import pytest
from pydantic import ValidationError
from app.bpmn import service
from app.bpmn.schemas import BpmnProcessDocument
from app.immutable_json import owned_json_snapshot
from test_bpmn_document_decode import saved_document


@pytest.fixture(autouse=True)
def private_cache(monkeypatch):
    cache=OrderedDict();monkeypatch.setattr(service,'_PERSISTED_DOCUMENT_CACHE',cache)
    return cache


def definition(identity=None,revision=1,payload=None):
    return SimpleNamespace(id=identity or uuid4(),revision=revision,semantic_document=owned_json_snapshot(payload or saved_document()))


@pytest.mark.parametrize('verified',[False,True])
def test_successive_revisions_release_older_graphs_of_the_same_definition(verified,private_cache):
    first=definition();references=[]
    for revision in range(1,7):
        row=definition(first.id,revision,deepcopy(first.semantic_document))
        candidate=BpmnProcessDocument.model_validate(row.semantic_document) if verified else None
        document=service._cached_persisted_document(row,**({'verified_document':candidate} if verified else {}))
        references.append(weakref.ref(document));del document,candidate
    gc.collect()
    assert len(private_cache)==1 and all(reference() is None for reference in references[:-1])
    assert references[-1]() is service._cached_persisted_document(row)


def test_readers_can_finish_using_an_older_revision_after_retirement(private_cache):
    first=definition();old=service._cached_persisted_document(first);before=old.model_dump(mode='json')
    current=definition(first.id,2);new=service._cached_persisted_document(current)
    assert old is not new and old.model_dump(mode='json')==before
    assert len(private_cache)==1


def test_replacing_one_definition_does_not_evict_another_board(private_cache):
    first=definition();other=definition();other_document=service._cached_persisted_document(other)
    for revision in range(1,6):service._cached_persisted_document(definition(first.id,revision))
    assert len(private_cache)==2 and service._cached_persisted_document(other) is other_document


def test_reloading_a_rolled_back_revision_validates_and_then_reuses_it(private_cache):
    original=definition();before=service._cached_persisted_document(original).model_dump(mode='json')
    service._cached_persisted_document(definition(original.id,2))
    recovered=service._cached_persisted_document(original)
    assert recovered.model_dump(mode='json')==before
    assert service._cached_persisted_document(original) is recovered and len(private_cache)==1


def test_changed_stored_content_at_the_same_revision_cannot_reuse_old_values(private_cache):
    original=definition();old=service._cached_persisted_document(original)
    raw=deepcopy(original.semantic_document);raw['process']['name']='Changed stored name'
    changed=definition(original.id,original.revision,raw);fresh=service._cached_persisted_document(changed)
    assert fresh is not old and fresh.process.name=='Changed stored name'
    assert service._cached_persisted_document(original).process.name==old.process.name
    assert len(private_cache)==1


def test_invalid_new_content_does_not_retire_a_valid_cached_revision(private_cache):
    original=definition();old=service._cached_persisted_document(original)
    raw=deepcopy(original.semantic_document);occurrences=raw['normative_document']['occurrences'];occurrences[1]['key']=occurrences[0]['key']
    with pytest.raises(ValidationError):service._cached_persisted_document(definition(original.id,2,raw))
    assert service._cached_persisted_document(original) is old and len(private_cache)==1


def test_cache_remains_bounded_across_distinct_definitions(private_cache):
    rows=[definition() for _ in range(service._PERSISTED_DOCUMENT_CACHE_MAX+2)]
    for row in rows:service._cached_persisted_document(row)
    assert len(private_cache)==service._PERSISTED_DOCUMENT_CACHE_MAX
    assert {key[0] for key in private_cache}=={str(row.id) for row in rows[-service._PERSISTED_DOCUMENT_CACHE_MAX:]}
