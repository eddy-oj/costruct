"""Unchanged immutable history content is not compressed again."""
from copy import deepcopy
from uuid import UUID
import hashlib,zlib
import pytest
from sqlalchemy import select,func
from app import project_versions as versions
from app.database import SessionLocal
from app.models import ProjectVersionBlob
from test_project_versions import create_project_board


@pytest.mark.parametrize('kind',['authority','field'])
async def test_blob_reuse_preserves_exact_bytes_and_hashes_without_recompression(client,auth,monkeypatch,kind):
    project,_board=await create_project_board(client,auth);project_id=UUID(project['id'])
    text='日本語 "immutable recovery" '+('history-value-'*12000)
    if kind=='authority':
        row={'id':'definition','semantic_document':{'normative_document':{'source':text}},'canonical_xml':'<definitions>'+text+'</definitions>','validation_report':{'findings':[]}}
        expected=versions.encode_payload({'schema_version':versions.BPMN_AUTHORITY_BLOB_SCHEMA_VERSION,**{k:row.get(k) for k in versions.BPMN_AUTHORITY_FIELDS}})
        section='bpmn_definitions';externalize=versions._externalize_bpmn_authority;ref=versions.BPMN_AUTHORITY_BLOB_REF
    else:
        row={'id':'document','body':{'text':text,'numbers':[1,1.0,-0.0],'nested':{'yes':True}}}
        expected=versions.encode_payload({'schema_version':versions.PROJECT_FIELD_BLOB_SCHEMA_VERSION,'blob_kind':versions.PROJECT_FIELD_BLOB_KIND,'value':row['body']})
        section='project_documents';externalize=versions._externalize_large_fields;ref=versions.PROJECT_FIELD_BLOB_REFS
    calls=[];compress=zlib.compress
    def measured(raw,*args,**kwargs):calls.append(len(raw));return compress(raw,*args,**kwargs)
    monkeypatch.setattr(versions.zlib,'compress',measured)
    def state():return {'sections':{section:{'added':{'one':deepcopy(row),'two':{**deepcopy(row),'id':'other'}},'updated':{},'removed':[]}}}
    async with SessionLocal() as session:
        first=state();await externalize(session,project_id,first)
        unflushed=state();await externalize(session,project_id,unflushed);assert first==unflushed
        await session.flush()
        assert len(calls)==1
        blobs=list(await session.scalars(select(ProjectVersionBlob).where(ProjectVersionBlob.project_id==project_id)))
        assert len(blobs)==1;blob=blobs[0]
        assert blob.checksum==expected['checksum'] and bytes(blob.payload)==expected['payload']
        assert blob.raw_byte_count==expected['raw_byte_count'] and blob.compressed_byte_count==expected['compressed_byte_count']
        assert hashlib.sha256(zlib.decompress(bytes(blob.payload))).hexdigest()==blob.checksum
        calls.clear();second=state();await externalize(session,project_id,second);await session.flush()
        assert calls==[] and first==second
        assert await session.scalar(select(func.count()).select_from(ProjectVersionBlob).where(ProjectVersionBlob.project_id==project_id))==1
        if kind=='field':assert first['sections'][section]['added']['one'][ref]['body']==blob.checksum
        else:assert first['sections'][section]['added']['one'][ref]==blob.checksum
        changed=state()
        if kind=='field':changed['sections'][section]['added']['one']['body']['text']+=' changed'
        else:changed['sections'][section]['added']['one']['canonical_xml']+=' changed'
        calls.clear();await externalize(session,project_id,changed);await session.flush()
        assert len(calls)==1
        assert await session.scalar(select(func.count()).select_from(ProjectVersionBlob).where(ProjectVersionBlob.project_id==project_id))==2
        await session.rollback()


@pytest.mark.parametrize('kind',['authority','field'])
async def test_new_history_value_cannot_change_between_hashing_and_persistence(client,auth,monkeypatch,kind):
    project,_board=await create_project_board(client,auth);project_id=UUID(project['id'])
    value={'text':'Unchanged history '*12000}
    if kind=='authority':
        row={'id':'definition','semantic_document':value,'canonical_xml':'<definitions/>','validation_report':{}}
        section='bpmn_definitions';externalize=versions._externalize_bpmn_authority
    else:
        row={'id':'document','body':value};section='project_documents';externalize=versions._externalize_large_fields
    state={'sections':{section:{'row':row}}}
    async with SessionLocal() as session:
        scalars=session.scalars
        async def changed_during_lookup(*args,**kwargs):
            result=await scalars(*args,**kwargs)
            value['text']+=' changed after the planned hash'
            return result
        monkeypatch.setattr(session,'scalars',changed_during_lookup)
        with pytest.raises(ValueError,match='content changed'):
            await externalize(session,project_id,state)
        assert not any(isinstance(item,ProjectVersionBlob) for item in session.new)
        await session.rollback()
