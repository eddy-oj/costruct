"""Private, scoped row replay and self-contained structural draft recovery."""
import hashlib,json,zlib
from copy import deepcopy
from uuid import uuid4

from .draft_journal import (NODE_FIELDS,EDGE_FIELDS,canonical_draft_json,_seal,_valid_signature,
    _drift,base_claims,read_draft_snapshot)

CONTRACTS={'nodes':NODE_FIELDS,'edges':EDGE_FIELDS,'model_objects':('id','project_id','object_type','name','metadata_values')}


def membership_targets(edits):
    targets={}
    for edit in edits:
        for section,rows in edit['after_rows'].items():
            for key,after in rows.items():
                if after is None or edit['before_rows'][section][key] is None:
                    targets.setdefault(section,set()).add(key)
    return targets


def validate_member_rows(capsule,base,snapshot):
    targets=membership_targets(capsule['edits'])
    supplied=capsule.get('membership_rows')
    if supplied is None:return # Older, scalar-only capsules remain readable.
    if set(supplied)!=set(targets) or any(set(supplied[section])!=ids for section,ids in targets.items()):
        raise _drift('The saved structural recovery targets are inconsistent')
    last={}
    for edit in capsule['edits']:
        for section,rows in edit['after_rows'].items():
            for key,after in rows.items():last[(section,key)]=after
    for section,rows in supplied.items():
        if section not in CONTRACTS:raise _drift('The saved structural recovery section is unsupported')
        for key,row in rows.items():
            if (row is None)!=(last[(section,key)] is None):raise _drift('The saved structural recovery membership is inconsistent')
            if row is None:continue
            if set(row)!=set(CONTRACTS[section]) or row.get('id')!=key:
                raise _drift('The saved structural recovery row changed its field contract')
            scope='project_id' if section=='model_objects' else 'board_id'
            if str(row[scope])!=str(getattr(base,scope)):
                raise _drift('The saved structural recovery row belongs to another scope')


    # The extra presentation snapshots must still describe the exact business
    # projection signed by the final journal entry, not a different graph.
    native={section:dict(snapshot[section]) for section in CONTRACTS}
    for edit in capsule['edits']:
        for section,rows in edit['after_rows'].items():
            for key,after in rows.items():
                if after is None:native[section].pop(key,None)
                else:native[section][key]={**native[section].get(key,{}),**after}
    for section,rows in supplied.items():
        for key,row in rows.items():
            if row is None:native[section].pop(key,None)
            else:native[section][key]=row
    nodes={str(row.get('payload',{}).get('bpmn_semantic_key') or key):row for key,row in native['nodes'].items()}
    edges={str(row.get('style',{}).get('bpmn_semantic_key') or key):row for key,row in native['edges'].items()}
    model_ids={str(row['model_object_id']) for row in [*nodes.values(),*edges.values()] if row.get('model_object_id')}
    models={key:row for key,row in native['model_objects'].items() if key in model_ids}
    if set(models)!=model_ids:raise _drift('The saved structural recovery references a missing catalogue item')
    process=native['nodes'].get(str(base.process_id))
    if process is None:raise _drift('The saved structural recovery process is missing')
    from .service import bpmn_canvas_projection_digest
    if bpmn_canvas_projection_digest(process,nodes,edges,models,encoding='orjson')!=capsule['edits'][-1]['projection_sha256']:
        raise _drift('The saved structural recovery differs from its signed projection')
    fragments=capsule.get('flow_fragments',{})
    if not isinstance(fragments,dict) or set(fragments)-targets.get('edges',set()):
        raise _drift('The saved connector XML recovery targets are inconsistent')
    node_fragments=capsule.get('node_fragments',{})
    if not isinstance(node_fragments,dict) or set(node_fragments)-targets.get('nodes',set()):
        raise _drift('The saved node XML recovery targets are inconsistent')


def issue_replay_rows(base,user_id,request_id,revision,before,after):
    claims=_replay_claims(base,user_id,request_id,revision,before,after)
    return {'claims':claims,'signature':_seal('history-row-replay',claims)}


def _replay_claims(base,user_id,request_id,revision,before,after):
    return {'format':'bpmn.history-row-replay.v1','base_id':str(base.id),'project_id':str(base.project_id),
        'definition_id':str(base.definition_id),'board_id':str(base.board_id),'process_id':str(base.process_id),
        'user_id':str(user_id),'request_id':request_id,'board_revision':revision,
        'before_sha256':hashlib.sha256(canonical_draft_json(before)).hexdigest(),
        'after_sha256':hashlib.sha256(canonical_draft_json(after)).hexdigest()}


def verify_replay_rows(proof,base,user_id,request_id,revision,before,after):
    expected=_replay_claims(base,user_id,request_id,revision,before,after)
    if (not isinstance(proof,dict) or proof.get('claims')!=expected
        or not _valid_signature('history-row-replay',expected,proof.get('signature'))):
        raise _drift('The history row replay is damaged or belongs to another restore')
    return {section:{key for key,value in rows.items() if value is None and after[section][key] is not None}
        for section,rows in before.items()}


async def fork_flow_recovery_base(session,base,fragments,node_fragments=None):
    if not fragments and not node_fragments:return base
    from ..models import BpmnDraftBase
    snapshot=await read_draft_snapshot(session,base)
    snapshot['recovery_flow_fragments']={**snapshot.get('recovery_flow_fragments',{}),**deepcopy(fragments)}
    if node_fragments:snapshot['recovery_node_fragments']={**snapshot.get('recovery_node_fragments',{}),**deepcopy(node_fragments)}
    encoded=canonical_draft_json(snapshot)
    from .draft_journal import MAX_DRAFT_SNAPSHOT_BYTES
    if len(encoded)>MAX_DRAFT_SNAPSHOT_BYTES:raise _drift('The recovered flow archive exceeds its size limit')
    stored=b'BDJ1'+len(encoded).to_bytes(8,'big')+zlib.compress(encoded,level=3)
    claims=base_claims(base);claims.update(id=uuid4(),snapshot_sha256=hashlib.sha256(stored).hexdigest())
    fork=BpmnDraftBase(**claims,snapshot=stored)
    fork.signature=_seal('base',base_claims(fork));session.add(fork);await session.flush()
    return fork
