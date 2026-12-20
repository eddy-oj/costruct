"""Checked pure validation results prepared without database writer ownership.

The writer independently checks all source inputs and exact result contents
before using these calculations. This is never a public request format.
"""
from dataclasses import dataclass, fields, is_dataclass
import hashlib

from .draft_journal import canonical_draft_json


def _json_value(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


@dataclass(frozen=True, slots=True, init=False)
class PreparedDraftValidation:
    projected: object
    parsed: object
    raw_pre_report: object
    layout: object
    canonical: object
    xml_result: object
    evidence: dict
    output_sha256: str

    def _digest(self):
        from .verified_xml import VerifiedNormativeXml
        from .schemas import BpmnProcessDocument
        from .xml_codec import BpmnCanonicalXml
        if (type(self.parsed) is not VerifiedNormativeXml
                or type(self.projected) is not BpmnProcessDocument
                or type(self.canonical) is not BpmnCanonicalXml
                or self.projected.normative_document is not self.parsed.document
                or self.canonical.document is not self.projected
                or self.canonical.semantic_document is not self.projected):
            return None
        return hashlib.sha256(canonical_draft_json({
            # The exact graph is already checked by the strict parse proof.
            # Bind its digest and identity; retain every native projection field.
            "normative_graph_sha256": self.parsed.graph_sha256,
            "projected": self.projected.model_dump(mode="json", exclude={"normative_document"}),
            "raw_pre_report": self.raw_pre_report.model_dump(mode="json"),
            "layout": _json_value(self.layout),
            "canonical": {
                "xml": self.canonical.xml,
                "semantic_sha256": self.canonical.semantic_sha256,
                "diagram_sha256": self.canonical.diagram_sha256,
                "element_ids": self.canonical.element_ids,
            },
            "xml_result": self.xml_result.model_dump(mode="json"),
            "evidence": self.evidence,
        })).hexdigest()

    def _matches_verified_parse(self, xml, *, parsed):
        """Require this exact parse, checked in the caller's synchronous scope.

        PreparedDraftBuild.reuse_checked verifies parsed.matches(xml) before
        this call, with no await or externally shared mutable result between the checks.
        An old success flag or another equal parse cannot authorize reuse.
        """
        try:
            if parsed is not self.parsed or self.canonical.xml != xml:
                return False
            digest = self._digest()
            return digest is not None and digest == self.output_sha256
        except (AttributeError, TypeError, ValueError, KeyError):
            return False

    def matches(self, xml):
        """Standalone use always rechecks the full XML and graph content."""
        from .verified_xml import VerifiedNormativeXml
        return (type(self.parsed) is VerifiedNormativeXml and self.parsed.matches(xml)
                and self._matches_verified_parse(xml, parsed=self.parsed))


def calculate_draft_validation(state, materialization, candidate, xml, parsed):
    """Run the ordinary draft projection, reports and parity checks purely."""
    from .normative_authoring_service import (
        _diagram_container_identity, _accepted_import_finding_identities,
        _accepted_findings_as_warnings, _validation_finding_identity,
        _raise_if_invalid, LAYOUT_ADVISORY_CODES,
    )
    from .normative_authoring_contract import (
        BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1,
        BpmnPublicMoveDiShapeV1, BpmnPublicDetachBoundaryEventV1,
        BpmnPublicDeleteLanesV1,
    )
    from .normative_codec import (
        BpmnNormativeDocumentError, normative_import_catalog,
        normative_semantic_graph_sha256, normative_di_graph_sha256,
    )
    from .standard_import import project_bpmn_normative_document, BpmnXmlCodecError
    from .xml_codec import BpmnCanonicalXml
    from .layout import layout_document
    from .validator import validate_document
    from .xml_validation import validate_bpmn_xml
    from .service import _canonical_validation_evidence
    from .schemas import BpmnDomainError

    selection = state.document.normative_projection_selection
    if selection is None:
        raise BpmnDomainError("bpmn_normative_projection_selection_missing",
                              "The BPMN definition has no persisted projection selection")
    old_authority = state.document.normative_document
    before = {item.key: item for item in old_authority.occurrences}
    keys = {}
    for old_key, label in ((selection.process_occurrence_key, "process"),
                           (selection.diagram_occurrence_key, "diagram")):
        xml_id = before[old_key].xml_id
        matches = [item.key for item in candidate.occurrences if item.xml_id == xml_id] if xml_id else []
        if (not xml_id and label == "diagram" and old_key in old_authority.di_root_keys
                and _diagram_container_identity(old_authority) == _diagram_container_identity(candidate)):
            matches = [candidate.di_root_keys[old_authority.di_root_keys.index(old_key)]]
        if len(matches) != 1:
            raise BpmnDomainError("bpmn_normative_projection_selection_missing",
                                  f"The selected BPMN {label} lost its canonical identity")
        keys[label] = matches[0]
    try:
        projected = project_bpmn_normative_document(candidate,
            selected_process_occurrence_key=keys["process"],
            selected_diagram_occurrence_key=keys["diagram"],
            verified_serialized_xml=xml).document
    except (BpmnXmlCodecError, BpmnNormativeDocumentError, ValueError) as error:
        raise BpmnDomainError("bpmn_normative_projection_failed",
            f"The accepted normative graph cannot be projected to the governed canvas: {error}") from error
    raw_pre_report = validate_document(projected)
    accepted = _accepted_import_finding_identities(state.definition)
    scalar_or_shape = any(isinstance(op, (BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1,
        BpmnPublicMoveDiShapeV1, BpmnPublicDetachBoundaryEventV1)) for op in materialization.operations)
    if (any(isinstance(op, BpmnPublicDeleteLanesV1) for op in materialization.operations)
            and not projected.nodes and not projected.conversations):
        accepted |= frozenset(_validation_finding_identity(f) for f in raw_pre_report.findings
                              if f.code == "empty_process_model")
    if scalar_or_shape:
        accepted |= frozenset(_validation_finding_identity(f) for f in raw_pre_report.findings
                              if f.code in LAYOUT_ADVISORY_CODES)
    _raise_if_invalid(_accepted_findings_as_warnings(raw_pre_report, accepted_findings=accepted),
                      code="bpmn_normative_projection_failed")
    layout = layout_document(projected)
    canonical = BpmnCanonicalXml(xml=xml,
        semantic_sha256=normative_semantic_graph_sha256(candidate),
        diagram_sha256=normative_di_graph_sha256(candidate),
        element_ids={item.key: item.xml_id for item in candidate.occurrences if item.xml_id is not None},
        semantic_document=projected, document=projected)
    xml_result = validate_bpmn_xml(xml, import_catalog=normative_import_catalog(candidate),
                                   normative_authority=True)
    if scalar_or_shape:
        accepted |= frozenset(_validation_finding_identity(f) for f in xml_result.report.findings
                              if f.code in LAYOUT_ADVISORY_CODES)
    _raise_if_invalid(_accepted_findings_as_warnings(xml_result.report, accepted_findings=accepted),
                      code="bpmn_normative_validation_failed")
    evidence = _canonical_validation_evidence(projected, canonical, layout, xml_result,
                                              _parsed_xml=parsed)
    result = object.__new__(PreparedDraftValidation)
    for key, value in dict(projected=projected, parsed=parsed, raw_pre_report=raw_pre_report, layout=layout,
                           canonical=canonical, xml_result=xml_result, evidence=evidence).items():
        object.__setattr__(result, key, value)
    digest = result._digest()
    if digest is None:
        raise BpmnDomainError("bpmn_semantic_round_trip_failed", "Prepared validation lost its exact parsed graph")
    object.__setattr__(result, "output_sha256", digest)
    return result
