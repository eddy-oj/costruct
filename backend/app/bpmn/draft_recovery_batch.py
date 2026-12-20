"""Locked, request-local recovery inputs; full signatures remain mandatory."""
from copy import deepcopy
import json
import orjson
from dataclasses import dataclass
from uuid import UUID
from sqlalchemy import select,union_all
from ..immutable_json import owned_json_snapshot
from ..models import BpmnDraftEdit,CanvasNode,CanvasEdge,ModelObject
from .draft_journal import verify_draft_edit

@dataclass(frozen=True)
class VerifiedDeletion:
    id: UUID
    base_id: UUID
    project_id: UUID
    definition_id: UUID
    board_id: UUID
    process_id: UUID
    pending: bool
    board_revision: int
    before_rows: dict
    after_rows: dict

@dataclass
class RecoveryBatch:
    nodes: dict
    edges: dict
    models: dict
    deletions: dict

def _own_verified_rows(rows):
    # The signed database JSON has already passed full canonical validation.
    # Encode the selected projection once, then let Python's JSON decoder
    # retain its exact integer/float types in an independent tree. Oversized
    # integers or other values outside the fast encoder retain the old copy.
    try:
        return json.loads(orjson.dumps(rows))
    except TypeError:
        return deepcopy(rows)


def verified_snapshot(edit,targets):
    # Verify the complete original, including unrelated sibling fields, before
    # retaining independent read-only copies of the required signed rows.
    verify_draft_edit(edit)
    before_rows={};after_rows={}
    for section,key in targets:
        before=edit.before_rows.get(section,{})
        after=edit.after_rows.get(section,{})
        if key in before:before_rows.setdefault(section,{})[key]=before[key]
        if key in after:after_rows.setdefault(section,{})[key]=after[key]
        original=before.get(key)
        model_id=original.get('model_object_id') if section=='nodes' and original else None
        if model_id and model_id in edit.before_rows.get('model_objects',{}):
            before_rows.setdefault('model_objects',{})[model_id]=edit.before_rows['model_objects'][model_id]
            if model_id in edit.after_rows.get('model_objects',{}):after_rows.setdefault('model_objects',{})[model_id]=edit.after_rows['model_objects'][model_id]
    owned=_own_verified_rows({'before':before_rows,'after':after_rows})
    return VerifiedDeletion(edit.id,edit.base_id,edit.project_id,edit.definition_id,edit.board_id,edit.process_id,
        edit.pending,edit.board_revision,owned_json_snapshot(owned['before']),owned_json_snapshot(owned['after']))

async def verified_origin(session,base,edit_id,targets,cache):
    if edit_id not in cache:
        edit=await session.get(BpmnDraftEdit,edit_id,with_for_update=True,populate_existing=True)
        if edit is None or (edit.project_id,edit.definition_id,edit.board_id,edit.process_id)!=(base.project_id,base.definition_id,base.board_id,base.process_id):return None
        cache[edit_id]=verified_snapshot(edit,((section,key) for section,ids in targets.items() for key in ids))
    return cache[edit_id]

async def load_recovery_batch(session,base,operations):
    node_ids={op.client_node_id for op in operations if op.kind=='restore_node'}
    edge_ids={op.client_edge_id for op in operations if op.kind=='create_flow'}
    if not node_ids and not edge_ids:return None
    targets={}
    for section,model,ids in [('nodes',CanvasNode,node_ids),('edges',CanvasEdge,edge_ids)]:
        targets[section]={str(identity):None for identity in ids}
        if ids:
            for row in await session.scalars(select(model).where(model.id.in_(ids)).order_by(model.id)
                .with_for_update().execution_options(populate_existing=True)):
                targets[section][str(row.id)]=row
    model_ids={row.model_object_id for row in targets['nodes'].values() if row is not None and row.model_object_id}
    models={}
    if model_ids:
        models={row.id:row for row in await session.scalars(select(ModelObject).where(ModelObject.id.in_(model_ids))
            .order_by(ModelObject.id).with_for_update().execution_options(populate_existing=True))}
    wanted={(section,key) for section,rows in targets.items() for key,row in rows.items()
        if row is not None and row.board_id==base.board_id and row.deleted_at is not None}
    if not wanted:return RecoveryBatch(targets['nodes'],targets['edges'],models,{})
    scope=(BpmnDraftEdit.project_id==base.project_id,BpmnDraftEdit.definition_id==base.definition_id,
        BpmnDraftEdit.board_id==base.board_id,BpmnDraftEdit.process_id==base.process_id)
    deletions={};remaining=set(wanted)
    def consume(edit):
        matched=[]
        for section,key in remaining:
            before=edit.before_rows.get(section,{}).get(key);after=edit.after_rows.get(section,{})
            if before is not None and before.get('id')==key and (key not in after or after[key] is None):matched.append((section,key))
        if matched:
            snapshot=verified_snapshot(edit,matched)
            for key in matched:deletions[key]=snapshot
            remaining.difference_update(matched)
    # Bulk Undo usually shares a recent deletion. Inspect a bounded newest
    # window in exact revision order, streaming one large JSON image at a time.
    # This proves the newest match without hundreds of JSON-path subqueries.
    recent=list(await session.scalars(select(BpmnDraftEdit.id).where(*scope)
        .order_by(BpmnDraftEdit.board_revision.desc()).limit(16)))
    if recent:
        result=await session.stream_scalars(select(BpmnDraftEdit).where(BpmnDraftEdit.id.in_(recent))
            .order_by(BpmnDraftEdit.board_revision.desc()).with_for_update()
            .execution_options(populate_existing=True,yield_per=1))
        try:
            async for edit in result:
                consume(edit)
                if not remaining:break
        finally:await result.close()
    if remaining:
        # Older or unrelated deletions retain the exact newest-per-target
        # lookup. Load each unique origin once; never truncate old history.
        latest=[]
        for section,key in sorted(remaining):
            query=select(BpmnDraftEdit.id).where(*scope,
                BpmnDraftEdit.before_rows[section][key]['id'].as_string()==key,
                BpmnDraftEdit.after_rows[section][key].as_string().is_(None))
            latest.append(select(query.order_by(BpmnDraftEdit.board_revision.desc()).limit(1).correlate(None).scalar_subquery()))
        # SQLite bounds compound SELECT terms. Large grouped Undo retains
        # exact latest-per-target lookup without exceeding that SQL limit.
        selected_ids=set()
        for offset in range(0,len(latest),250):
            window=latest[offset:offset+250]
            selected=union_all(*window) if len(window)>1 else window[0]
            selected_ids.update(key for key in await session.scalars(selected) if key is not None)
        # Preserve global newest-first ordering across all lookup windows.
        # An older shared deletion must not win over another window's newer one.
        edits=await session.stream_scalars(select(BpmnDraftEdit).where(BpmnDraftEdit.id.in_(selected_ids))
            .order_by(BpmnDraftEdit.board_revision.desc()).with_for_update()
            .execution_options(populate_existing=True,yield_per=1))
        try:
            async for edit in edits:
                consume(edit)
                if not remaining:break
        finally:await edits.close()
    return RecoveryBatch(targets['nodes'],targets['edges'],models,deletions)
