"""Transactional preparation, draft saving and explicit canonical validation.

Public draft endpoints use these services for durable edits, recovery and
explicit validation without reparsing canonical documents on every save.
"""
from copy import deepcopy
import json
from uuid import UUID

from sqlalchemy import select

from ..models import Board, BpmnDraftBase, BpmnDraftEdit, CanvasNode, CanvasEdge, ModelObject
from .schemas import BpmnDomainError
from .draft_journal import (
    NODE_FIELDS, EDGE_FIELDS, _draft_writer_access, append_verified_draft_rows,
    canonical_draft_json, canonical_draft_row, draft_projection_sha256, draft_storage_available,
    load_draft_projection, read_draft_chain, record_verified_draft_base,
    sign_draft_resolution, verify_draft_base, verify_draft_edit, verify_saved_draft_base,
    definition_storage_fingerprint, version_storage_fingerprint, native_snapshot,
)


def _conflict(message):
    return BpmnDomainError("bpmn_draft_authority_drift", message)


RECOVERABLE_DRAFT_VALIDATION_CODES = frozenset({
    "bpmn_element_name_required", "bpmn_element_name_too_long",
    "bpmn_task_type_invalid", "bpmn_gateway_type_invalid", "bpmn_event_type_invalid",
    "bpmn_element_type_invalid", "bpmn_element_subtype_invalid", "bpmn_element_conversion_invalid",
    "bpmn_event_definition_conversion_blocked", "bpmn_annotation_format_incompatible",
    "bpmn_annotation_content_invalid", "bpmn_element_controls_incompatible",
    "bpmn_element_boundary_incompatible", "bpmn_lane_actor_source_unresolved",
    "bpmn_normative_projection_failed", "bpmn_primary_participant_name_required",
    "bpmn_primary_participant_missing", "bpmn_flow_restore_source_missing",
})


async def seed_verified_draft_base(session, *, definition, board_id=None, process_id=None):
    """Prepare human editing after creation/binding, before its transaction commits.

    Seeding is an optimization, not another acceptance gate for legacy imports.
    Only the normal full authority verifier can sign the baseline. An ineligible
    definition remains on its existing editing path; database/access failures
    still propagate and the caller owns the outer transaction.
    """
    from collections.abc import Mapping
    if (definition.validated_version_id is None
        or not isinstance(definition.semantic_document, Mapping)
        or not isinstance(definition.semantic_document.get("normative_document"), Mapping)
        or not await draft_storage_available(session)):
        return None
    from .normative_authoring_service import _definition_projections, _load_authority_state
    definition_id, project_id = definition.id, definition.project_id
    try:
        async with session.begin_nested():
            if board_id is None or process_id is None:
                projections = await _definition_projections(session, project_id=project_id,
                    definition=definition, lock=True)
                if len(projections) != 1:
                    return None
                board_id, process_id = projections[0].board_id, projections[0].id
            state = await _load_authority_state(session, project_id=project_id,
                definition_id=definition_id, board_id=board_id, process_id=process_id, lock=True)
            return await record_verified_draft_base(session, state)
    except BpmnDomainError as error:
        import logging
        logging.getLogger(__name__).info("Draft baseline not prepared for definition %s (%s)", definition_id, error.code)
        return None


async def prepare_draft_base(session, *, project_id, definition_id, board_id, process_id, user_id):
    """Verify canonical authority once, then reuse its signed native baseline."""
    from types import SimpleNamespace
    from .normative_authoring_service import _load_authority_state
    if not await draft_storage_available(session):
        raise BpmnDomainError("bpmn_draft_storage_unavailable", "Draft recovery storage needs its database update")
    scope = dict(project_id=project_id, definition_id=definition_id, board_id=board_id, process_id=process_id)
    await _draft_writer_access(session, SimpleNamespace(**scope), user_id)
    latest = await session.scalar(select(BpmnDraftEdit).where(
        BpmnDraftEdit.definition_id == definition_id, BpmnDraftEdit.project_id == project_id
    ).order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
    if latest is not None:
        verify_draft_edit(latest)
    if latest is not None and latest.pending:
        base = await session.get(BpmnDraftBase, latest.base_id)
        if base is None:
            raise _conflict("The saved edits have lost their recovery baseline")
        await verify_draft_base(session, base, **scope)
        state = await load_draft_projection(session, base)
        if draft_projection_sha256(state) != latest.projection_sha256:
            raise _conflict("The process changed outside its saved draft sequence")
        return base
    # Opening another editor or reloading an unchanged board must not repeat
    # the full canonical-document parse. Reuse only a signed baseline whose
    # exact stored authority bytes and current native projection still match.
    saved = await session.scalar(select(BpmnDraftBase).where(
        BpmnDraftBase.project_id == project_id, BpmnDraftBase.definition_id == definition_id,
        BpmnDraftBase.board_id == board_id, BpmnDraftBase.process_id == process_id,
    ).order_by(BpmnDraftBase.created_at.desc()).limit(1))
    if saved is not None:
        await verify_saved_draft_base(session, saved)
        definition_fingerprint = await definition_storage_fingerprint(session, project_id=project_id, definition_id=definition_id)
        version_fingerprint = await version_storage_fingerprint(session, project_id=project_id, version_id=saved.validated_version_id)
        if definition_fingerprint == saved.definition_fingerprint and version_fingerprint == saved.version_fingerprint:
            native = await load_draft_projection(session, saved)
            if draft_projection_sha256(native) == saved.projection_sha256:
                return saved
    state = await _load_authority_state(session, **scope, lock=True)
    return await record_verified_draft_base(session, state)


async def save_draft_operations(session, *, base, user_id, client_request_id, expected_board_revision, operations, _replay_only=False):
    """Compile supported, typed intents and atomically journal the native edit."""
    from .normative_authoring_contract import MAX_NORMATIVE_PUBLIC_OPERATIONS, MAX_NORMATIVE_PUBLIC_BATCH_BYTES
    if not operations or len(operations) > MAX_NORMATIVE_PUBLIC_OPERATIONS:
        raise BpmnDomainError("bpmn_draft_request_invalid", "Choose a bounded, nonempty set of draft edits")
    from .draft_restore_bundle import expand_restore_operations
    expand_restore_operations(operations)  # Validate the single-bundle boundary for direct callers too.
    from .draft_operations import normalize_draft_operations
    operations=normalize_draft_operations(operations)
    encoded = [{"kind": operation.kind, **operation.model_dump(mode="json", exclude_unset=True)} for operation in operations]
    if len(canonical_draft_json(encoded)) > MAX_NORMATIVE_PUBLIC_BATCH_BYTES:
        raise BpmnDomainError("bpmn_draft_request_invalid", "This draft request exceeds the supported request size")
    # The writer authenticates and claims the revision before compiling. This
    # reuses its verified native rows and still handles replay before looking
    # up an old target that validation or another edit may have changed.
    return await append_verified_draft_rows(session, base=base, user_id=user_id,
        client_request_id=client_request_id, expected_board_revision=expected_board_revision,
        operations=encoded, before_rows={}, after_rows={}, _compiled_operations=operations, _replay_only=_replay_only)


_MISSING = object()


def _reverse_delta(current, before, after):
    """Undo only journal-owned leaves; keep unrelated presentation changes."""
    if before == after:
        return deepcopy(current)
    if isinstance(before, dict) and isinstance(after, dict) and isinstance(current, dict):
        result = deepcopy(current)
        for key in before.keys() | after.keys():
            value = _reverse_delta(result.get(key, _MISSING), before.get(key, _MISSING), after.get(key, _MISSING))
            if value is _MISSING:
                result.pop(key, None)
            else:
                result[key] = value
        return result
    if current != after:
        raise _conflict("A saved draft field changed outside its recovery sequence")
    return _MISSING if before is _MISSING else deepcopy(before)


async def _draft_materialization_inputs(session, *, base, user_id, chain, desired, touched):
    from .draft_materialization import DraftMaterialization
    from .normative_authoring_contract import (
        BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1, BpmnPublicRewireFlowV1, BpmnPublicRemoveElementV1, BpmnPublicCreateFlowV1, BpmnPublicCreateNodeV1, BpmnPublicRestoreNodeV1,
        BpmnPublicMoveDiShapeV1, BpmnPublicSetDiEdgeRouteV1, BpmnPublicTranslateDiAggregateV1, BpmnPublicDetachBoundaryEventV1,
    )
    kinds = {"edit_element": BpmnPublicEditElementV1, "edit_flow_label": BpmnPublicEditFlowLabelV1,
             "move_di_shape": BpmnPublicMoveDiShapeV1, "set_di_edge_route": BpmnPublicSetDiEdgeRouteV1,
             "translate_di_aggregate": BpmnPublicTranslateDiAggregateV1,
             "detach_boundary_event": BpmnPublicDetachBoundaryEventV1,
             "rewire_flow": BpmnPublicRewireFlowV1,
             "remove_bpmn_element": BpmnPublicRemoveElementV1,
             "create_flow": BpmnPublicCreateFlowV1, "create_node": BpmnPublicCreateNodeV1, "restore_node":BpmnPublicRestoreNodeV1}
    # Validate the final state, not every temporary blank/type/position.
    # The immutable signed journal retains the full original history.
    last = {};scopes_by_identity={}
    from .draft_restore_bundle import serialized_restore_intents
    from .draft_translation_scopes import translation_scopes_for_edit
    for edit in chain:
        edit_scopes=translation_scopes_for_edit(edit)
        for operation_index,operation in enumerate(serialized_restore_intents(edit.operations)):
            kind = operation["kind"]
            if kind not in kinds:
                raise _conflict("This saved intent needs its native draft materializer")
            identity = (kind, operation.get("semantic_node_key", operation.get("semantic_edge_key", operation.get("semantic_element_key"))))
            if kind in {"translate_di_aggregate", "rewire_flow", "create_flow", "create_node", "restore_node"}:
                # Retain bounded individual deltas. Their cumulative shift
                # may exceed the single-request range while final coordinates
                # remain valid; the materializer sums them without retyping.
                identity = (kind, operation.get("semantic_root_key", operation.get("semantic_edge_key")), len(last))
            previous=last.get(identity)
            if kind=="edit_element" and previous is not None:
                merged=previous.model_dump(mode="json",exclude_unset=True)
                if "actor_binding" in operation and "actor_binding_source_revision_id" not in operation:
                    merged.pop("actor_binding_source_revision_id",None)
                operation={**merged,**operation}
            last[identity] = kinds[kind].model_validate(operation)
            if kind=='translate_di_aggregate':
                scope=edit_scopes.get(operation_index)
                if scope is not None:scopes_by_identity[identity]=scope
    operations = tuple(last.values())
    translation_scopes={index:scopes_by_identity[identity] for index,identity in enumerate(last) if identity in scopes_by_identity}
    from .actor_catalogue import resolve_actor_catalogue_operations,draft_actor_binding
    from fastapi import HTTPException
    resolved=[]
    original_actors = {}
    original_agents = {}
    if any(getattr(operation, "actor_binding", None) is not None
        or (getattr(operation, "agent_binding", None) is not None and operation.agent_binding.schema_version != 3)
        for operation in operations):
        from .draft_journal import read_draft_snapshot
        from .schemas import BpmnLaneActorBindingV1
        snapshot = await read_draft_snapshot(session, base)
        for operation in operations:
            key = getattr(operation, "semantic_node_key", None)
            native_id = snapshot["node_keys"].get(key)
            node = snapshot["nodes"].get(native_id, {})
            value = (node.get("payload") or {}).get("bpmn_actor_binding")
            if node.get("node_type") == "bpmnLane" and value is not None:
                original_actors[key] = BpmnLaneActorBindingV1.model_validate(value)
            original_agents[key] = (node.get("payload") or {}).get("bpmn_agent_activity_binding")
    for operation in operations:
        binding=getattr(operation,"actor_binding",None)
        original_binding=original_actors.get(getattr(operation,"semantic_node_key",None))
        original_revision=getattr(getattr(original_binding,"source_reference",None),"revision_id",None)
        same_actor=binding is not None and binding==original_binding and getattr(operation,"actor_binding_source_revision_id",None) in (None,original_revision)
        try:
            current=operation if same_actor else (await resolve_actor_catalogue_operations(session,base.project_id,[operation],user_id=user_id))[0]
        except HTTPException as error:
            code=error.detail.get("code","") if isinstance(error.detail,dict) else ""
            if error.status_code!=409 or not code.startswith("catalogue_"):raise
            from .schemas import BpmnValidationFinding,BpmnValidationReport
            key=operation.semantic_node_key
            report=BpmnValidationReport(phase="pre_apply",valid=False,error_count=1,warning_count=0,
                findings=[BpmnValidationFinding(code="bpmn_lane_actor_source_unresolved",severity="error",
                    message="Choose an available catalogue role for this lane, or correct its actor source.",element_refs=[key],
                    data={"node_ids":[desired["node_keys"][key]]},suggested_fix="Open the lane's actor assignment and choose an available role")])
            raise BpmnDomainError("bpmn_lane_actor_source_unresolved", "This lane's actor source needs attention",report=report) from None
        if getattr(current,"actor_binding",None) is not None and not same_actor:
            current=current.model_copy(update={"actor_binding":draft_actor_binding(current.actor_binding,requested_state="retired" if binding.mapping_state=="retired" else None)})
        if "agent_binding" in current.model_fields_set:
            from .binding_proposals import draft_agent_binding
            current = current.model_copy(update={"agent_binding": draft_agent_binding(
                current.agent_binding, original_agents.get(current.semantic_node_key))})
        resolved.append(current)
    operations=tuple(resolved)
    if not operations:
        raise _conflict("The saved draft has no materializable intents")
    from .draft_flow_creation import flow_archives
    archived_flows = await flow_archives(session,base=base,desired=desired,created_ids={key for edit in chain for key,before in edit.before_rows.get("edges",{}).items() if before is None})
    from .draft_node_recovery import node_archives
    desired["node_restore_sources"]={key:row.get("payload",{}).get("bpmn_draft_restored_from")
        for edit in chain for key,row in edit.after_rows.get("nodes",{}).items()
        if edit.before_rows.get("nodes",{}).get(key,"existing") is None and row is not None}
    archived_nodes=await node_archives(session,base=base,desired=desired,
        created_ids={key for edit in chain for key,before in edit.before_rows.get("nodes",{}).items() if before is None})
    return DraftMaterialization(operations, desired, touched, archived_flows, archived_nodes, translation_scopes)


async def _read_materialization_targets(session, *, base, chain, current, actor, desired, sections):
    target_ids = {section: set() for section in sections}
    last_rows = {section: {} for section in sections}
    for edit in chain:
        for section, replacements in edit.after_rows.items():
            for key, after in replacements.items():
                target_ids[section].add(UUID(key))
                last_rows[section][key] = (edit.before_rows[section][key], after)
    for section in ("nodes","edges","model_objects"):
        desired["removed_"+section] = {key:before for key,(before,after) in last_rows[section].items() if after is None}
    desired["live_catalogue_rows"] = {}
    targets = {}
    object_ids = set()
    for section, (model, _fields) in sections.items():
        ids = sorted(target_ids[section], key=str)
        loaded = {}
        for start in range(0, len(ids), 500):
            rows = await session.scalars(select(model).where(model.id.in_(ids[start:start + 500]))
                .order_by(model.id).with_for_update().execution_options(populate_existing=True))
            loaded.update((str(row.id), row) for row in rows)
        if set(loaded) != {str(key) for key in ids}:
            raise _conflict("A saved draft target was removed")
        for key, row in loaded.items():
            before, after = last_rows[section][key]
            if after is None:
                expected = {**before, **({"revision":before["revision"]+1} if "revision" in before else {})}
                if row.deleted_at is None or canonical_draft_row(row, sections[section][1]) != canonical_draft_json(expected):
                    raise _conflict("A removed connector changed outside its signed recovery record")
                if section=="edges":
                    from .draft_flow_deletion import require_removal_controls
                    require_removal_controls(row, state=current)
                elif section=="nodes":
                    from .draft_node_creation import controlled_parent_ids
                    controlled_parent_ids(row,state=current,geometry=lambda value:{"parent_node_id":value.parent_node_id})
            elif row.deleted_at is not None:
                raise _conflict("A saved draft target was removed")
            if section=="model_objects" and row.deleted_at is None and key not in desired["model_objects"]:
                desired["live_catalogue_rows"][key]=json.loads(canonical_draft_row(row,_fields))
        for row in loaded.values():
            object_id = row.id if section == "model_objects" else row.model_object_id
            if object_id:
                object_ids.add(object_id)
        targets[section] = loaded
    from ..content_access_bulk import require_model_object_edit_permissions
    await require_model_object_edit_permissions(session, base.project_id, actor.id, object_ids,include_deleted=True)
    return targets


async def materialize_draft_base(session, *, base, user_id, expected_board_revision, _prepared_build=None):
    """Validate pending intents atomically; failures leave every draft intact.

    The final candidate is validated and persisted once inside one savepoint
    and outer transaction. Recovery reversal is never visible to another
    connection, and a failure leaves the entire signed journal pending.
    """
    from ..board_revisions import claim_board_revision, BoardRevisionConflict
    from .normative_authoring_contract import (BpmnNormativeMutationRequestV1, BpmnPublicEditElementV1, BpmnPublicCreateNodeV1, BpmnPublicRestoreNodeV1)
    from .normative_authoring_service import (
        _load_authority_state, commit_normative_operations, _changed_node_view, _changed_edge_view,
    )
    async with session.begin_nested():
        await _draft_writer_access(session, base, user_id)
        await verify_draft_base(session, base, project_id=base.project_id, definition_id=base.definition_id,
                                board_id=base.board_id, process_id=base.process_id)
        try:
            board = await claim_board_revision(session, board_id=base.board_id, project_id=base.project_id,
                                               expected_revision=expected_board_revision)
        except BoardRevisionConflict as error:
            raise BpmnDomainError("stale_board_revision", str(error)) from None
        await _draft_writer_access(session, base, user_id)
        chain = await read_draft_chain(session, base=base)
        if not chain or not all(edit.pending for edit in chain):
            raise BpmnDomainError("bpmn_draft_not_pending", "This draft has already been validated or has no pending edits")
        latest = await session.scalar(select(BpmnDraftEdit).where(
            BpmnDraftEdit.definition_id == base.definition_id).order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
        if latest is None or latest.id != chain[-1].id:
            raise _conflict("A newer draft baseline owns this process")
        current = await load_draft_projection(session, base)
        if draft_projection_sha256(current) != chain[-1].projection_sha256:
            raise _conflict("The process changed outside its saved draft sequence")
        if current.process.locked:
            raise BpmnDomainError("bpmn_process_locked", "Unlock this process before validating its edits")
        desired = json.loads(canonical_draft_json(native_snapshot(current)))
        current_nodes = {str(row.id): row for row in current.nodes_by_key.values()}
        revisions, touched = {}, {"nodes": set(), "edges": set(), "model_objects": set()}
        sections = {"nodes": (CanvasNode, NODE_FIELDS), "edges": (CanvasEdge, EDGE_FIELDS),
                    "model_objects": (ModelObject, ("id", "project_id", "object_type", "name", "metadata_values"))}
        actor = await _draft_writer_access(session, base, user_id)
        # Resolve and authorize all recovery targets before changing any row.
        # Otherwise each next permission/read query auto-flushes the previous
        # reversed row, turning a large validation into per-item SQL traffic.
        targets = await _read_materialization_targets(session, base=base, chain=chain, current=current, actor=actor, desired=desired, sections=sections)
        for edit in reversed(chain):
            for section, replacements in edit.after_rows.items():
                model, fields = sections[section]
                for key, after in replacements.items():
                    before = edit.before_rows[section][key]
                    target = targets[section][key]
                    if section == "nodes" and target.locked or section == "edges" and (target.style or {}).get("locked"):
                        raise BpmnDomainError("bpmn_element_locked", "Unlock the edited elements before validating them")
                    if section == "nodes":
                        parent, seen = target.parent_node_id, set()
                        while parent is not None and str(parent) not in seen:
                            seen.add(str(parent))
                            ancestor = current_nodes.get(str(parent))
                            if ancestor is None:
                                break
                            if ancestor.locked:
                                raise BpmnDomainError("bpmn_element_locked", "Unlock the containing lane before validating its edits")
                            parent = ancestor.parent_node_id
                    touched[section].add(key)
                    if "revision" in fields:
                        revisions.setdefault((section, key), target.revision)
                    if before is None:
                        from ..models import utc_now
                        target.deleted_at = utc_now()
                        continue
                    if after is None:
                        # Restore only this signed tombstone inside the atomic
                        # savepoint; failure rolls it back to the saved deletion.
                        target.deleted_at = None
                        from sqlalchemy.types import Uuid
                        for field,value in before.items():
                            if field in {"id","revision"}:continue
                            if value is not None and isinstance(model.__table__.c[field].type,Uuid):value=UUID(str(value))
                            setattr(target,field,deepcopy(value))
                        continue
                    for field in fields:
                        if field in {"id", "revision"} or field not in before or before[field] == after[field]:
                            # Recovery owns changed leaves only. Avoid copying
                            # and reassigning untouched metadata for every move.
                            continue
                        value = getattr(target, field)
                        # JSON round-trip supplies stable UUID/string equality.
                        value = json.loads(canonical_draft_json(value))
                        restored = _reverse_delta(value, before[field], after[field])
                        from sqlalchemy.types import Uuid
                        if restored is not None and isinstance(model.__table__.c[field].type, Uuid):
                            restored = UUID(str(restored))
                        setattr(target, field, restored)
        await session.flush()
        # This marker is changed only inside the atomic savepoint. Canonical
        # authoring must otherwise refuse to bypass an outstanding draft.
        for edit in chain:
            edit.pending = False
            sign_draft_resolution(edit)
        await session.flush()
        # The canonical commit below owns the starting authority load. The
        # signed baseline supplies its expected revision/graph, so preparing
        # this request must not load and verify the same document first.
        materialization = await _draft_materialization_inputs(session, base=base, user_id=user_id, chain=chain, desired=desired, touched=touched)
        if _prepared_build is not None:
            from .draft_preparation import PreparedDraftBuild
            from dataclasses import replace
            if (type(_prepared_build) is PreparedDraftBuild and _prepared_build.owns(
                    base=base, user_id=user_id, expected_board_revision=expected_board_revision,
                    head_signature=chain[-1].signature)):
                materialization = replace(materialization, _prepared_build=_prepared_build)
        operations = materialization.operations
        request = BpmnNormativeMutationRequestV1(
            board_id=base.board_id, process_id=base.process_id,
            client_request_id=f"draft-validate:{base.id}",
            expected_board_revision=board.revision, expected_definition_revision=base.definition_revision,
            expected_graph_sha256=base.graph_sha256, version_label="Validate saved canvas edits", operations=[operations[0]])
        try:
            committed = await commit_normative_operations(session, project_id=base.project_id,
                definition_id=base.definition_id, user_id=user_id, request=request,
                _draft_materialization=materialization)
        except BpmnDomainError as error:
            if error.report is None and error.code in RECOVERABLE_DRAFT_VALIDATION_CODES:
                from .schemas import BpmnValidationFinding, BpmnValidationReport
                from .draft_node_creation import node_key
                keys = [operation.semantic_node_key for operation in operations if isinstance(operation, BpmnPublicEditElementV1)]
                keys += [node_key(operation.client_node_id) for operation in operations if isinstance(operation,BpmnPublicCreateNodeV1)]
                keys += [key for key,identity in desired["node_keys"].items() if any(isinstance(op,BpmnPublicRestoreNodeV1) and str(op.client_node_id)==identity for op in operations)]
                if error.code == "bpmn_element_name_required":
                    keys = [operation.semantic_node_key for operation in operations
                        if isinstance(operation, BpmnPublicEditElementV1) and not operation.name.strip()]
                    keys += [key for key,identity in desired["node_keys"].items() if identity in touched["nodes"]
                        and not desired["nodes"][identity]["label"].get("text","").strip()]
                elif error.code in {"bpmn_primary_participant_name_required", "bpmn_primary_participant_missing"}:
                    keys = [operation.semantic_node_key for operation in operations if isinstance(operation, BpmnPublicEditElementV1)
                        and operation.node_type == "bpmnContainer" and "primary_participant_name" in operation.model_fields_set
                        and not (operation.primary_participant_name or "").strip()] or keys

                error.report = BpmnValidationReport(phase="pre_apply", valid=False, error_count=1, warning_count=0,
                    findings=[BpmnValidationFinding(code=error.code, severity="error",
                        message=("Some process settings or AI references need attention. Review the highlighted elements before validating again."
                            if error.code == "bpmn_normative_projection_failed" else str(error)[:1000]),
                        element_refs=keys[:100], suggested_fix="Edit or restore the highlighted element and validate again")])
            raise
        result = committed.result
        for (section, key), previous in revisions.items():
            target = await session.get(sections[section][0], UUID(key))
            target.revision = max(target.revision, previous + 1)
        for edit in chain:
            edit.materialized_version_id = result.current_version_id
            sign_draft_resolution(edit)
        await session.flush()
        final = await _load_authority_state(session, project_id=base.project_id, definition_id=base.definition_id,
            board_id=base.board_id, process_id=base.process_id, lock=True)
        new_base = await record_verified_draft_base(session, final)
        receipt = result.model_dump(mode="json")
        # Validation may resize a derived outer frame as well as the directly
        # edited shape. Return those acknowledged rows too, so the canvas can
        # update without waiting for a later whole-board refresh.
        node_ids = touched["nodes"] | {str(row["id"]) for row in result.changed_nodes}
        edge_ids = touched["edges"] | {str(row["id"]) for row in result.changed_edges}
        receipt.update(validated=True, requires_validation=False, base_id=str(new_base.id),
            changed_nodes=[_changed_node_view(row) for row in final.nodes_by_key.values() if str(row.id) in node_ids],
            changed_edges=[_changed_edge_view(row) for row in final.edges_by_key.values() if str(row.id) in edge_ids])
        return receipt
