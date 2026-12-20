"""Version unfinished canvas edits without presenting them as validated XML.

Each version stores canonical native rows plus a self-contained signed draft
capsule. Preview and restore replay the capsule; no recovery record relies on
the live journal still existing. The singleton section is also replaced in
sparse version diffs, so resolving drafts cannot leave stale recovery data.
"""
import base64
from copy import deepcopy
import hmac
import json
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from ..models import Board, BpmnDraftBase, BpmnDraftEdit
from .draft_journal import (
    MAX_DRAFT_SNAPSHOT_BYTES, _seal_canonical, _drift, base_claims, edit_claims,
    canonical_draft_json, decode_draft_snapshot, draft_projection_sha256,
    draft_storage_available, load_draft_projection, read_draft_chain, sign_draft_resolution,
    verify_draft_base, verify_draft_edit,
)

SECTION = "bpmn_draft_recovery"
FORMAT = "bpmn.draft-history.v1"
_RESTORES = "bpmn_draft_restores"


@event.listens_for(Session, "before_commit")
def _require_complete_restore(session):
    if session.info.get(_RESTORES) and not session.in_nested_transaction():
        raise _drift("Finish restoring saved draft edits before committing the restored project")


@event.listens_for(Session, "after_soft_rollback")
def _clear_rolled_back_restore(session, previous_transaction):
    if previous_transaction.parent is None:
        session.info.pop(_RESTORES, None)


def _json(value):
    return json.loads(canonical_draft_json(value))


def unpack_capsule(capsule, *, project_id):
    try:
        body = {key: value for key, value in capsule.items() if key != "signature"}
        if body["format"] != FORMAT:
            raise ValueError("Invalid history signature")
        encoded = canonical_draft_json(body)
        if not isinstance(capsule["signature"], str) or not hmac.compare_digest(
                _seal_canonical("history", encoded), capsule["signature"]):
            raise ValueError("Invalid history signature")
        if len(encoded) > MAX_DRAFT_SNAPSHOT_BYTES:
            raise ValueError("Recovery history exceeds its size limit")
        base = SimpleNamespace(**body["base"])
        if str(base.project_id) != str(project_id):
            raise ValueError("Recovery history belongs to another project")
        stored = base64.b64decode(body["snapshot"], validate=True)
        snapshot = decode_draft_snapshot(base, stored)
        previous, revision, seen = "", -1, set()
        if not body["edits"]:
            raise ValueError("Empty recovery history")
        for item in body["edits"]:
            edit = SimpleNamespace(actor_id=None, **item)
            verify_draft_edit(edit)
            if (str(edit.base_id), str(edit.project_id), str(edit.definition_id), str(edit.board_id), str(edit.process_id)) != (
                str(base.id), str(base.project_id), str(base.definition_id), str(base.board_id), str(base.process_id)):
                raise ValueError("Recovery history has inconsistent ownership")
            if not edit.pending or edit.materialized_version_id is not None:
                raise ValueError("Recovery history contains resolved edits")
            if edit.previous_signature != previous or edit.board_revision <= revision or edit.id in seen:
                raise ValueError("Incomplete recovery history")
            previous, revision = edit.signature, edit.board_revision
            seen.add(edit.id)
        from .draft_membership_history import validate_member_rows
        validate_member_rows(body,base,snapshot)
        return base, snapshot
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError) as error:
        raise _drift("The version's draft recovery data is damaged or belongs to another project") from error


async def capture_project_drafts(session, project_id):
    staged = session.info.get(_RESTORES, {}).get(str(project_id))
    if staged is not None:
        return staged["context"]
    if not await draft_storage_available(session):
        return {}
    newest = select(BpmnDraftEdit.definition_id, func.max(BpmnDraftEdit.board_revision).label("revision")).where(
        BpmnDraftEdit.project_id == project_id).group_by(BpmnDraftEdit.definition_id).subquery()
    heads = list(await session.scalars(select(BpmnDraftEdit).join(newest,
        (BpmnDraftEdit.definition_id == newest.c.definition_id) & (BpmnDraftEdit.board_revision == newest.c.revision))
        .execution_options(populate_existing=True)))
    context = {}
    for head in heads:
        verify_draft_edit(head)
        if not head.pending:
            continue
        base = await session.get(BpmnDraftBase, head.base_id, populate_existing=True)
        if base is None:
            raise _drift("Pending edits have lost their recovery baseline")
        await verify_draft_base(session, base, project_id=project_id, definition_id=head.definition_id,
            board_id=head.board_id, process_id=head.process_id)
        state = await load_draft_projection(session, base)
        if draft_projection_sha256(state) != head.projection_sha256:
            raise _drift("The canvas changed outside its saved recovery sequence")
        stored = bytes(await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id == base.id)))
        from .draft_capture_cache import capture_key, cached_capture, remember_capture
        key = await capture_key(session, base, head, state, stored)
        cached = await cached_capture(session, key, project_id=project_id, max_body_bytes=MAX_DRAFT_SNAPSHOT_BYTES)
        if cached is not None:
            context[str(base.definition_id)] = (cached, decode_draft_snapshot(base, stored))
            continue
        chain = await read_draft_chain(session, base=base)
        if not chain or chain[-1].id != head.id or not all(edit.pending for edit in chain):
            raise _drift("Pending edits have an inconsistent recovery sequence")
        # The live base, chain and projection were verified above. Decode the
        # exact stored snapshot once and sign the package's canonical bytes;
        # unpack_capsule still independently verifies externally loaded history.
        snapshot = decode_draft_snapshot(base, stored)
        from .draft_membership_history import membership_targets
        edits=[{**edit_claims(edit), "signature":edit.signature,"pending":edit.pending,
            "materialized_version_id":edit.materialized_version_id,"resolution_signature":edit.resolution_signature} for edit in chain]
        from ..serialization import model_dict
        from .draft_membership_history import CONTRACTS
        targets=membership_targets(edits);members={}
        for section,ids in targets.items():
            values=(state.nodes_by_key.values() if section=="nodes" else state.edges_by_key.values() if section=="edges" else state.model_objects_by_id.values())
            indexed={str(row["id"] if isinstance(row,dict) else row.id):row for row in values}
            if section=="model_objects":
                from ..models import ModelObject
                missing=ids-indexed.keys()
                if missing:
                    extra=await session.scalars(select(ModelObject).where(ModelObject.project_id==project_id,
                        ModelObject.id.in_([UUID(key) for key in missing]),ModelObject.deleted_at.is_(None)))
                    indexed.update((str(row.id),row) for row in extra)
            members[section]={key:(_json({field:row.get(field) for field in CONTRACTS[section]} if isinstance(row,dict) else model_dict(row,*CONTRACTS[section])) if (row:=indexed.get(key)) is not None else None) for key in ids}
        # Archived restores may refer to a deletion before this baseline.
        # Copy their exact XML fragments so later history cleanup is harmless.
        from .draft_flow_creation import flow_archives,serialize_flow_fragments
        creations={key:row for edit in edits for key,row in edit["after_rows"].get("edges",{}).items()
                   if edit["before_rows"].get("edges",{}).get(key,"existing") is None and row is not None}
        wanted={"edges":creations}
        fragments=serialize_flow_fragments(await flow_archives(session,base=base,desired=wanted,created_ids=set(creations)),wanted)
        from .draft_node_recovery import node_archives,serialize_node_fragments
        node_creations={key:row for edit in edits for key,row in edit["after_rows"].get("nodes",{}).items()
            if edit["before_rows"].get("nodes",{}).get(key,"existing") is None and row is not None}
        wanted_nodes={"nodes":node_creations}
        node_fragments=serialize_node_fragments(await node_archives(session,base=base,desired=wanted_nodes,created_ids=set(node_creations)),wanted_nodes)
        encoded = canonical_draft_json({"format": FORMAT, **({"membership_rows":members} if members else {}), **({"flow_fragments":fragments} if fragments else {}), **({"node_fragments":node_fragments} if node_fragments else {}), "base": {**base_claims(base), "signature": base.signature},
            "snapshot": base64.b64encode(stored).decode("ascii"),
            "edits": edits})
        if len(encoded) > MAX_DRAFT_SNAPSHOT_BYTES:
            raise _drift("Recovery history exceeds its size limit")
        body = json.loads(encoded)
        capsule = {**body, "signature": _seal_canonical("history", encoded)}
        remember_capture(key, capsule, body_size=len(encoded), members=members, state=state)
        context[str(base.definition_id)] = (capsule, snapshot)
    return context


_MISSING = object()


def _mask_delta(current, baseline, before, after):
    """Mask only edited leaves; retain later unrelated presentation changes."""
    if before == after:
        return current
    if isinstance(before, dict) and isinstance(after, dict) and isinstance(current, dict):
        result = dict(current)
        baseline = baseline if isinstance(baseline, dict) else {}
        for key in before.keys() | after.keys():
            value = _mask_delta(result.get(key, _MISSING), baseline.get(key, _MISSING),
                                before.get(key, _MISSING), after.get(key, _MISSING))
            if value is _MISSING:
                result.pop(key, None)
            else:
                result[key] = value
        return result
    return _MISSING if baseline is _MISSING else deepcopy(baseline)


def canonical_history_sections(sections, context, *, project_id, sparse=False):
    result = dict(sections)
    names = {"nodes":"canvas_nodes","edges":"canvas_edges","model_objects":"model_objects"}
    for capsule,snapshot in context.values():
        changes={}
        for edit in capsule["edits"]:
            for section,rows in edit["after_rows"].items():
                keys = rows.keys()
                if sparse:
                    keys = keys & result.get(names[section], {}).keys()
                for key in keys:
                    changes.setdefault(section,{}).setdefault(key,[]).append((edit["before_rows"][section][key],rows[key]))
        for section,targets in changes.items():
            name=names[section]
            if sparse and name not in result:continue
            result[name]=dict(result.get(name,{}))
            for key,edits in targets.items():
                if sparse and key not in result[name]:continue
                base_row=snapshot[section].get(key)
                if base_row is None and section == "model_objects":
                    # Catalogue items can already be referenced on other boards.
                    # Keep their initial creation in canonical project history;
                    # the signed capsule still owns subsequent draft edits.
                    base_row=next((after for before,after in edits if after is not None),None)
                if base_row is None:
                    if sparse:result[name][key]=None
                    else:result[name].pop(key,None)
                    continue
                current=result[name].get(key)
                if current is None:
                    current=next((before for before,after in reversed(edits) if before is not None),base_row)
                restored=dict(current);previous=base_row
                for before,after in edits:
                    if after is None:
                        previous=before
                        continue
                    before=before if before is not None else previous
                    for field in before.keys() | after.keys():
                        if field in {"id","revision"}:continue
                        value=_mask_delta(restored.get(field,_MISSING),base_row.get(field,_MISSING),before.get(field,_MISSING),after.get(field,_MISSING))
                        if value is _MISSING:restored.pop(field,None)
                        else:restored[field]=value
                    previous=after
                result[name][key]=restored
    key=str(project_id)
    row={"id":key,"project_id":key,"definitions":{key:value[0] for key,value in context.items()}}
    result[SECTION]={key:row} if context else ({key:None} if sparse else {})
    return result


def context_from_state(state, *, project_id):
    rows = state.get("sections", {}).get(SECTION, {})
    if not rows:
        return {}
    if set(rows) != {str(project_id)}:
        raise _drift("The version's draft recovery section belongs to another project")
    row = rows[str(project_id)]
    if row.get("project_id") != str(project_id):
        raise _drift("The version's draft recovery section has inconsistent ownership")
    result = {}
    for key, capsule in row["definitions"].items():
        base, snapshot = unpack_capsule(capsule, project_id=project_id)
        if key != str(base.definition_id):
            raise _drift("The version repeats or misidentifies a draft definition")
        result[key] = (capsule, snapshot)
    return result


def draft_view_state(state, *, project_id, copy_state=True):
    context=context_from_state(state,project_id=project_id)
    if not context:return state
    # A freshly reconstructed preview owns its state and can consume it.
    # Other callers retain the independent-copy contract by default.
    result={**state,"sections":deepcopy(state["sections"]) if copy_state else state["sections"]}
    names={"nodes":"canvas_nodes","edges":"canvas_edges","model_objects":"model_objects"}
    for capsule,_snapshot in context.values():
        deleted={};previous={}
        for edit in capsule["edits"]:
            for section,rows in edit["after_rows"].items():
                target=result["sections"].setdefault(names[section],{})
                for key,after in rows.items():
                    before=edit["before_rows"][section][key]
                    if after is None:
                        deleted[(section,key)]=target.pop(key,None);previous[(section,key)]=before
                        continue
                    if before is None:
                        current=deleted.get((section,key))
                        if current is None:
                            target[key]=deepcopy(after)
                            continue
                        before=previous[(section,key)]
                    else:
                        current=target.get(key)
                        if current is None:raise _drift("The version's draft target is missing")
                    replacement=dict(current)
                    for field in after:
                        if field not in {"id","revision"}:
                            replacement[field]=_mask_delta(replacement.get(field,_MISSING),after[field],before.get(field,_MISSING),after[field])
                    target[key]=replacement
        # Full signed snapshots keep presentation changes on rows which do
        # not exist in the canonical baseline and cannot be stored there.
        for section,rows in capsule.get("membership_rows",{}).items():
            target=result["sections"].setdefault(names[section],{})
            for key,row in rows.items():
                if row is None:target.pop(key,None)
                else:target[key]=deepcopy(row)
    return result


async def stage_project_restore(session, *, project_id, state, user_id):
    context = context_from_state(state, project_id=project_id)
    current = await capture_project_drafts(session, project_id)
    if not context and not current:
        return
    if user_id is None:
        raise _drift("Restoring saved drafts requires an authenticated editor and a recovery version")
    # Confirm that recovery data belongs to the exact native baseline saved in
    # this version, rather than another version with the same definition ID.
    from .service import bpmn_canvas_projection_digest
    sections = state["sections"]
    for capsule, snapshot in context.values():
        base = capsule["base"]
        try:
            process = sections["canvas_nodes"][base["process_id"]]
            nodes = {key: sections["canvas_nodes"][value] for key, value in snapshot["node_keys"].items()}
            edges = {key: sections["canvas_edges"][value] for key, value in snapshot["edge_keys"].items()}
            models = {key: sections["model_objects"][key] for key in snapshot["model_objects"]}
            digest = bpmn_canvas_projection_digest(process, nodes, edges, models, encoding="orjson")
            if digest != base["projection_sha256"]:
                raise ValueError("Native baseline mismatch")
        except (KeyError, TypeError, ValueError) as error:
            raise _drift("The version's draft recovery baseline does not match its saved canvas") from error
    clocks = dict((str(key), value) for key, value in (await session.execute(
        select(Board.id, Board.revision).where(Board.project_id == project_id))).all())
    for key, value in (await session.execute(select(BpmnDraftEdit.board_id, func.max(BpmnDraftEdit.board_revision))
        .where(BpmnDraftEdit.project_id == project_id).group_by(BpmnDraftEdit.board_id))).all():
        clocks[str(key)] = max(clocks.get(str(key), 0), value)
    for capsule, _snapshot in current.values():
        base_id = UUID(capsule["base"]["id"])
        edits = list(await session.scalars(select(BpmnDraftEdit).where(BpmnDraftEdit.base_id == base_id)))
        for edit in edits:
            verify_draft_edit(edit)
            edit.pending = False
            edit.materialized_version_id = None  # Archived, not declared valid.
            sign_draft_resolution(edit)
    await session.flush()
    session.info.setdefault(_RESTORES, {})[str(project_id)] = {"context": context, "clocks": clocks, "user_id": user_id}


async def advance_restored_board_clocks(session, project_id):
    staged = session.info.get(_RESTORES, {}).get(str(project_id))
    if staged is None:
        return
    for board in await session.scalars(select(Board).where(Board.project_id == project_id, Board.deleted_at.is_(None))):
        board.revision = max(board.revision, staged["clocks"].get(str(board.id), -1)) + 1
    await session.flush()


async def replay_restored_drafts(session, *, project_id, user_id):
    staged = session.info.get(_RESTORES, {}).get(str(project_id))
    if staged is None:
        return
    if staged["user_id"] != user_id:
        raise _drift("The draft restore editor changed during the transaction")
    # Consume staging only after the canonical restored version is bound.
    # Its capture path must include the historical capsule until that point.
    from .draft_service import prepare_draft_base
    from .draft_journal import append_verified_draft_rows, native_snapshot
    for capsule, _snapshot in staged["context"].values():
        old = capsule["base"]
        base = await prepare_draft_base(session, project_id=project_id, definition_id=UUID(old["definition_id"]),
            board_id=UUID(old["board_id"]), process_id=UUID(old["process_id"]), user_id=user_id)
        from .draft_membership_history import fork_flow_recovery_base,issue_replay_rows
        base=await fork_flow_recovery_base(session,base,capsule.get("flow_fragments",{}),capsule.get("node_fragments",{}))
        last_touch={(section,key):index for index,edit in enumerate(capsule["edits"])
                    for section,rows in edit["after_rows"].items() for key in rows}
        for index, edit in enumerate(capsule["edits"]):
            live = _json(native_snapshot(await load_draft_projection(session, base)))
            before, after = {}, {}
            for section, rows in edit["after_rows"].items():
                before[section], after[section] = {}, {}
                for key, replacement in rows.items():
                    if replacement is None:
                        current=live[section].get(key)
                        if current is None:raise _drift("A recovered deletion has lost its target")
                        before[section][key]=current;after[section][key]=None
                        continue
                    if edit["before_rows"][section][key] is None:
                        if key in live[section]:raise _drift("A recovered creation already exists")
                        before[section][key]=None
                        wanted=deepcopy(replacement)
                        if last_touch[(section,key)]==index:
                            wanted=deepcopy(capsule.get("membership_rows",{}).get(section,{}).get(key) or wanted)
                        if "revision" in wanted:
                            from ..models import CanvasEdge,CanvasNode
                            target=await session.get(CanvasEdge if section=="edges" else CanvasNode,UUID(key)) if section in {"edges","nodes"} else None
                            wanted["revision"]=(target.revision+1 if target is not None else max(wanted["revision"],1))
                        after[section][key]=wanted
                        continue
                    current = live[section][key]
                    before[section][key] = current
                    wanted = deepcopy(current)
                    for field in replacement:
                        if field not in {"id", "revision"}:
                            wanted[field] = _mask_delta(wanted[field], replacement[field],
                                edit["before_rows"][section][key].get(field, _MISSING), replacement[field])
                    if last_touch[(section,key)]==index:
                        final=capsule.get("membership_rows",{}).get(section,{}).get(key)
                        if final is not None:wanted={**deepcopy(final),"revision":current.get("revision",0)} if "revision" in current else deepcopy(final)
                    if "revision" in wanted:
                        wanted["revision"] += 1
                    after[section][key] = wanted
            board = await session.get(Board, base.board_id)
            request_id=f"draft-restore:{base.id}:{index}"
            proof=issue_replay_rows(base,user_id,request_id,board.revision,before,after)
            await append_verified_draft_rows(session, base=base, user_id=user_id,
                client_request_id=request_id, expected_board_revision=board.revision,
                operations=edit["operations"], before_rows=before, after_rows=after,_history_replay=proof)
    session.info[_RESTORES].pop(str(project_id), None)
