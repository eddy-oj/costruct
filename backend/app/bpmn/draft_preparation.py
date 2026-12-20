"""Prepare a strict draft XML build before reserving database write access.

Only internal code can supply this result. The final transaction still reads
and authorizes every target and rechecks the complete build inputs.
"""
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import UUID
import hashlib
import json

from lxml import etree
from pydantic import ValidationError
from sqlalchemy import select

from ..models import Board, BpmnDefinition, CanvasNode, CanvasEdge, ModelObject
from .canvas_query import CanvasReadRow
from .cpu_work import run_bpmn_cpu
from .draft_journal import (
    NODE_FIELDS, EDGE_FIELDS, _draft_writer_access, canonical_draft_json,
    native_snapshot, draft_projection_sha256, load_draft_projection,
    read_draft_chain, read_draft_snapshot, verify_draft_base,
)
from .normative_operations import normative_authoring_graph_sha256
from .schemas import BpmnDomainError


def _archive_value(value):
    if isinstance(value, etree._Element):
        return ["xml", etree.tostring(value, encoding="unicode")]
    if isinstance(value, dict):
        return ["mapping", [[key, _archive_value(item)] for key, item in sorted(value.items())]]
    if isinstance(value, (list, tuple)):
        return ["sequence", [_archive_value(item) for item in value]]
    return ["scalar", type(value).__name__, value]


def _build_fingerprint(materialization, state):
    native = native_snapshot(state)
    # Revisions advance when journalling and resolving. Builders consume the
    # independently checked row content, never its mutable revision counter.
    for section in ("nodes", "edges"):
        native[section] = {
            key: {field: value for field, value in row.items() if field != "revision"}
            for key, row in native[section].items()
        }
    values = {
        "native": native,
        "xml": state.definition.canonical_xml,
        "validation_report": state.definition.validation_report,
        "document": state.document.model_dump(mode="json", exclude={"normative_document"}),
        "graph": normative_authoring_graph_sha256(state.document.normative_document),
        "operations": [op.model_dump(mode="json", exclude_unset=True) for op in materialization.operations],
        "final_rows": materialization.final_rows,
        "touched": {section: sorted(ids) for section, ids in materialization.touched.items()},
        "archived_flows": _archive_value(materialization.archived_flows),
        "archived_nodes": _archive_value(materialization.archived_nodes),
        "translation_scopes": materialization.translation_scopes,
    }
    return hashlib.sha256(canonical_draft_json(values)).hexdigest()


@dataclass(frozen=True, slots=True, init=False)
class PreparedDraftBuild:
    actor_id: UUID
    base_id: UUID
    expected_board_revision: int
    base_signature: str
    head_signature: str
    input_sha256: str
    xml: str
    parsed: object
    validation: object

    def owns(self, *, base, user_id, expected_board_revision, head_signature):
        return (
            self.actor_id == user_id and self.base_id == base.id
            and self.expected_board_revision == expected_board_revision
            and self.base_signature == base.signature and self.head_signature == head_signature
        )

    def reuse(self, materialization, state):
        from .verified_xml import VerifiedNormativeXml
        try:
            if (type(self.parsed) is VerifiedNormativeXml and self.parsed.matches(self.xml)
                    and _build_fingerprint(materialization, state) == self.input_sha256):
                return self.parsed.document, self.xml, self.parsed
        except (TypeError, ValueError, AttributeError, KeyError):
            pass
        return None


    def reuse_checked(self, materialization, state):
        """Check the owned source once, then its complete prepared result.

        The caller runs this whole synchronous scope in one worker. There is
        no await or transaction transition between checking the source and
        checking the output, and no source-check result is cached for later.
        """
        reused = self.reuse(materialization, state)
        if reused is None:
            return None
        from .draft_prepared_validation import PreparedDraftValidation
        candidate, xml, parsed = reused
        validation = self.validation
        if type(validation) is not PreparedDraftValidation or not validation._matches_verified_parse(xml, parsed=parsed):
            validation = None
        return candidate, xml, parsed, validation


def _baseline_state(snapshot, document, xml, process_id, validation_report):
    def rows(section, uuid_fields):
        result = {}
        for key, original in snapshot[section].items():
            row = dict(original)
            for field in uuid_fields:
                if row.get(field) is not None:
                    row[field] = UUID(str(row[field]))
            result[key] = CanvasReadRow(row)
        return result

    nodes = rows("nodes", ("id", "board_id", "model_object_id", "source_model_object_id", "parent_node_id"))
    edges = rows("edges", ("id", "board_id", "model_object_id", "source_node_id", "target_node_id"))
    models = rows("model_objects", ("id", "project_id"))
    return SimpleNamespace(
        document=document, definition=SimpleNamespace(canonical_xml=xml, validation_report=validation_report),
        process=nodes[str(process_id)],
        nodes_by_key={key: nodes[identity] for key, identity in snapshot["node_keys"].items()},
        edges_by_key={key: edges[identity] for key, identity in snapshot["edge_keys"].items()},
        model_objects_by_id={row.id: row for row in models.values()},
    )


def _calculate(materialization, snapshot, definition, xml, anchors, graph_sha256, process_id):
    from .service import _cached_persisted_document
    try:
        document = _cached_persisted_document(definition)
        if (document.normative_document is None
                or normative_authoring_graph_sha256(document.normative_document) != graph_sha256):
            return None
        state = _baseline_state(snapshot, document, xml, process_id, definition.validation_report)
        input_sha256 = _build_fingerprint(materialization, state)
        candidate, built_xml, parsed = materialization.build(state)
        from .draft_prepared_validation import calculate_draft_validation
        validation = calculate_draft_validation(state, materialization, candidate, built_xml, parsed)
    except (BpmnDomainError, ValidationError, TypeError, ValueError, KeyError):
        # Preserve existing error precedence and targeted warning construction
        # in the authoritative transaction, including invalid temporary edits.
        return None
    prepared = object.__new__(PreparedDraftBuild)
    for name, value in {
        **anchors, "input_sha256": input_sha256, "xml": built_xml, "parsed": parsed, "validation": validation,
    }.items():
        object.__setattr__(prepared, name, value)
    return prepared


async def prepare_draft_build(session, *, base, user_id, expected_board_revision):
    """Read/check inputs, release the read transaction, then calculate privately."""
    from .draft_service import (
        _conflict, _draft_materialization_inputs, _read_materialization_targets,
    )
    calculation = None
    try:
        actor = await _draft_writer_access(session, base, user_id, lock=False)
        await verify_draft_base(session, base, project_id=base.project_id,
            definition_id=base.definition_id, board_id=base.board_id, process_id=base.process_id)
        chain = await read_draft_chain(session, base=base)
        if not chain or not all(edit.pending for edit in chain):
            return None
        current = await load_draft_projection(session, base)
        if draft_projection_sha256(current) != chain[-1].projection_sha256:
            raise _conflict("The process changed outside its saved draft sequence")
        revision = await session.scalar(select(Board.revision).where(Board.id == base.board_id))
        if revision != expected_board_revision:
            return None  # The final compare-and-swap retains its existing conflict.
        desired = json.loads(canonical_draft_json(native_snapshot(current)))
        sections = {
            "nodes": (CanvasNode, NODE_FIELDS), "edges": (CanvasEdge, EDGE_FIELDS),
            "model_objects": (ModelObject, ("id", "project_id", "object_type", "name", "metadata_values")),
        }
        # This is the same target check and authorization as the final writer.
        await _read_materialization_targets(session, base=base, chain=chain, current=current,
            actor=actor, desired=desired, sections=sections)
        touched = {section: {key for edit in chain for key in edit.after_rows.get(section, {})}
                   for section in sections}
        materialization = await _draft_materialization_inputs(session, base=base,
            user_id=user_id, chain=chain, desired=desired, touched=touched)
        definition = await session.get(BpmnDefinition, base.definition_id)
        snapshot = await read_draft_snapshot(session, base)
        anchors = {
            "actor_id": user_id, "base_id": base.id, "expected_board_revision": expected_board_revision,
            "base_signature": base.signature, "head_signature": chain[-1].signature,
        }
        definition_data = SimpleNamespace(id=definition.id, revision=definition.revision,
            semantic_document=definition.semantic_document, validation_report=definition.validation_report)
        calculation = (materialization, snapshot, definition_data,
                       definition.canonical_xml, anchors, base.graph_sha256, base.process_id)
        if session.new or session.dirty or session.deleted:
            calculation = None  # Preparation must never persist incidental writes.
    except BpmnDomainError:
        # Re-read under the authoritative transaction before reporting failure.
        calculation = None
    finally:
        await session.rollback()
    return await run_bpmn_cpu(_calculate, *calculation) if calculation is not None else None
