"""Reuse exact verified recovery packages without retaining mutable row trees."""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import threading
from uuid import UUID

from sqlalchemy import LargeBinary,Text,cast,select

from ..models import BpmnDraftEdit,ModelObject
from ..serialization import model_dict
from .draft_journal import base_claims,canonical_draft_json,native_snapshot,_drift

MODEL_FIELDS=('id','project_id','object_type','name','metadata_values')


@dataclass(frozen=True)
class _Capture:
    encoded: bytes
    body_size: int
    extra_models: bytes


class CaptureCache:
    def __init__(self,*,max_bytes=16_000_000,max_entries=32,max_value_bytes=8_000_000):
        self.max_bytes=max_bytes;self.max_entries=max_entries;self.max_value_bytes=max_value_bytes
        self.byte_count=0;self.entries=OrderedDict();self.lock=threading.Lock()

    def get(self,key):
        with self.lock:
            value=self.entries.get(key)
            if value is not None:self.entries.move_to_end(key)
            return value

    def put(self,key,capsule,body_size,extra_models):
        if body_size>min(self.max_bytes,self.max_value_bytes) or self.max_entries<1:return
        value=_Capture(canonical_draft_json(capsule),body_size,canonical_draft_json(extra_models))
        size=len(value.encoded)+len(value.extra_models)
        if size>min(self.max_bytes,self.max_value_bytes) or self.max_entries<1:return
        with self.lock:
            old=self.entries.pop(key,None)
            if old is not None:self.byte_count-=len(old.encoded)+len(old.extra_models)
            self.entries[key]=value;self.byte_count+=size
            while self.byte_count>self.max_bytes or len(self.entries)>self.max_entries:
                _,removed=self.entries.popitem(last=False)
                self.byte_count-=len(removed.encoded)+len(removed.extra_models)


_CACHE=CaptureCache()


def _add(digest,raw):
    digest.update(len(raw).to_bytes(8,'big'));digest.update(raw)


async def capture_key(session,base,head,state,stored):
    """Fingerprint actual stored rows, not merely a head ID or signatures.

    Changing any historical body, author, completion marker, membership or
    presentation invalidates reuse. JSON columns stay encoded during this
    extra check, avoiding a second mutable copy of long unrelated journals.
    """
    digest=hashlib.sha256()
    _add(digest,canonical_draft_json({'base':base_claims(base),'signature':base.signature,'head_id':head.id}))
    _add(digest,stored)
    _add(digest,canonical_draft_json(native_snapshot(state)))
    columns=BpmnDraftEdit.__table__.c
    json_fields=('operations','before_rows','after_rows','receipt')
    headers=tuple(column.name for column in columns if column.name not in json_fields)
    raw_type=LargeBinary if session.get_bind().dialect.name=='sqlite' else Text
    statement=select(*(columns[name] for name in headers),
        *(cast(columns[name],raw_type).label(name) for name in json_fields)).where(
            columns.base_id==base.id).order_by(columns.board_revision)
    result=await session.stream(statement)
    try:
        async for row in result.mappings():
            _add(digest,canonical_draft_json({name:row[name] for name in headers}))
            for name in json_fields:
                raw=row[name]
                _add(digest,raw if isinstance(raw,bytes) else str(raw).encode('utf-8'))
    finally:await result.close()
    return digest.digest()


async def cached_capture(session,key,*,project_id,max_body_bytes):
    value=_CACHE.get(key)
    if value is None:return None
    if value.body_size>max_body_bytes:raise _drift('Recovery history exceeds its size limit')
    expected=json.loads(value.extra_models)
    if expected:
        # A structural draft may refer to an item used only on another board.
        # It is absent from the current process projection, but still belongs
        # to this package and must be checked before any cached reuse.
        rows=await session.scalars(select(ModelObject).where(ModelObject.project_id==project_id,
            ModelObject.id.in_([UUID(key) for key in expected]),ModelObject.deleted_at.is_(None))
            .execution_options(populate_existing=True))
        actual={str(row.id):model_dict(row,*MODEL_FIELDS) for row in rows}
        values={key:actual.get(key) for key in expected}
        if canonical_draft_json(values)!=value.extra_models:return None
    return json.loads(value.encoded)


def remember_capture(key,capsule,*,body_size,members,state):
    present={str(key) for key in state.model_objects_by_id}
    extra={key:value for key,value in members.get('model_objects',{}).items() if key not in present}
    _CACHE.put(key,capsule,body_size,extra)
