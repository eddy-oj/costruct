"""Replaced decoded BPMN snapshots must not occupy the read cache forever."""
import gc
import json
import weakref
from copy import deepcopy
from uuid import UUID
import pytest
from lxml import etree
from sqlalchemy.dialects import sqlite
from app import bpmn_json
from app.immutable_json import JsonSnapshotCache,owned_json_snapshot,canonical_json_bytes


@pytest.fixture(autouse=True)
def private_cache(monkeypatch):
    cache=JsonSnapshotCache();monkeypatch.setattr(bpmn_json,'_cache',cache);return cache


def payload(name='Original'):
    return {'process':{'name':name},'normative_document':{'occurrences':[]},'large':'x'*70_000,'numbers':[-0.0,1e-20]}


def test_exact_retirement_releases_all_matching_entries_without_evicting_equal_readers(private_cache):
    first=owned_json_snapshot(payload());same_contents=owned_json_snapshot(payload())
    for key,value in [(b'a',first),(b'b',first),(b'other',same_contents)]:private_cache.put(key,value)
    reference=weakref.ref(first);expected=len(canonical_json_bytes(same_contents))
    assert private_cache.discard(first)==2
    assert private_cache.get(b'other') is same_contents and private_cache.byte_count==expected
    del first;gc.collect();assert reference() is None
    assert private_cache.discard(owned_json_snapshot(payload()))==0


def test_history_readers_and_checksum_validation_survive_retirement(private_cache):
    codec=bpmn_json.BpmnSemanticJSON();dialect=sqlite.dialect()
    old=owned_json_snapshot(payload());stored=codec.process_bind_param(old,dialect)
    new=owned_json_snapshot(payload('New'));next_stored=codec.process_bind_param(new,dialect)
    reader=codec.process_result_value(stored,dialect)
    assert bpmn_json.retire_semantic_snapshot(reader)==1
    assert private_cache.get(stored) is None and codec.process_result_value(next_stored,dialect) is new
    assert reader['process']['name']=='Original'
    fragment=bpmn_json.history_json_fragment(stored)
    assert json.loads(__import__('orjson').dumps(fragment))==payload()
    assert private_cache.get(stored) is None # history does not resurrect the edit cache
    reloaded=codec.process_result_value(stored,dialect)
    assert reloaded==old and reloaded is not reader
    broken=stored[:6]+bytes([stored[6]^1])+stored[7:]
    with pytest.raises(ValueError):codec.process_result_value(broken,dialect)


def large_xml():
    from test_bpmn_subprocess_geometry_drafts import subprocess_xml,MODEL
    root=etree.fromstring(subprocess_xml().encode());process=root.find(f'{{{MODEL}}}process')
    extension=etree.Element(f'{{{MODEL}}}extensionElements');process.insert(0,extension)
    etree.SubElement(extension,'{urn:retention:test}note').text='x'*70_000
    return etree.tostring(root).decode()


@pytest.mark.parametrize('commit',[False,True])
async def test_real_edit_retires_prior_snapshot_and_rollback_or_reload_retains_exact_contents(client,auth,monkeypatch,private_cache,commit):
    from app.database import SessionLocal
    from app.models import BpmnDraftBase,BpmnDefinition
    from app.bpmn.draft_service import materialize_draft_base
    from app.bpmn.draft_write_retry import run_draft_before_commit
    from test_bpmn_draft_journal import prepared
    from test_bpmn_partial_geometry_drafts import save
    from test_bpmn_subprocess_lifecycle_drafts import rename
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=large_xml())
    retired=[];original=bpmn_json.retire_semantic_snapshot
    def retire(value):
        count=original(value);retired.append((value,count));return count
    monkeypatch.setattr(bpmn_json,'retire_semantic_snapshot',retire)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);definition_id=base.definition_id
        old=(await session.get(BpmnDefinition,definition_id)).semantic_document;before=json.loads(canonical_json_bytes(old))
        assert any(entry[0] is old for entry in private_cache.entries.values())
        codec=bpmn_json.BpmnSemanticJSON();others=[]
        for index in range(3):
            other=owned_json_snapshot(payload('Other board '+str(index)))
            others.append((codec.process_bind_param(other,sqlite.dialect()),other))
        assert len(private_cache.entries)==4
        receipt=await save(session,base,human,imported['board_revision'],[rename('Outside','Updated task')])
        async def validate(actor):return await materialize_draft_base(session,base=base,user_id=actor.id,expected_board_revision=receipt['board_revision'])
        result=await run_draft_before_commit(session,actor_id=human,write=validate);assert result['validated']
        assert any(value is old and count==1 for value,count in retired)
        assert all(entry[0] is not old for entry in private_cache.entries.values())
        assert all(private_cache.get(stored) is other for stored,other in others)
        assert json.loads(canonical_json_bytes(old))==before
        if commit:await session.commit()
        else:await session.rollback()
    async with SessionLocal() as session:
        current=(await session.get(BpmnDefinition,definition_id)).semantic_document
        names={item['key']:item['name'] for item in current['nodes']}
        assert names['Outside']==('Updated task' if commit else 'Unchanged task')
        if not commit:assert json.loads(canonical_json_bytes(current))==before


async def test_invalid_validation_does_not_retire_the_last_saved_snapshot(client,auth,monkeypatch,private_cache):
    from app.database import SessionLocal
    from app.models import BpmnDraftBase,BpmnDefinition
    from app.bpmn.draft_service import materialize_draft_base
    from app.bpmn.draft_write_retry import run_draft_before_commit
    from app.bpmn.schemas import BpmnDomainError
    from test_bpmn_draft_journal import prepared
    from test_bpmn_partial_geometry_drafts import save
    from test_bpmn_subprocess_lifecycle_drafts import rename
    _p,_b,imported,base_id,human=await prepared(client,auth,xml=large_xml())
    retired=[];original=bpmn_json.retire_semantic_snapshot
    def retire(value):retired.append(value);return original(value)
    monkeypatch.setattr(bpmn_json,'retire_semantic_snapshot',retire)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);old=(await session.get(BpmnDefinition,base.definition_id)).semantic_document
        receipt=await save(session,base,human,imported['board_revision'],[rename('Outside','')])
        async def validate(actor):return await materialize_draft_base(session,base=base,user_id=actor.id,expected_board_revision=receipt['board_revision'])
        with pytest.raises(BpmnDomainError):await run_draft_before_commit(session,actor_id=human,write=validate)
        await session.rollback();assert not retired
        assert any(entry[0] is old for entry in private_cache.entries.values())
