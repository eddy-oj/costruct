"""Costruct-native BPMN semantic authoring domain.

The package targets full BPMN 2.0.2 Process Modeling Conformance while exposing
an honest operational-coverage gate.  It does not claim formal OMG conformance;
see :mod:`app.bpmn.conformance` for required families and remaining gaps.
"""

from .conformance import (
    BPMN_PROCESS_MODELING_PROFILE,
    PROCESS_MODELING_CONFORMANCE_MATRIX,
    SUPPORTED_ELEMENT_MATRIX,
    process_modeling_conformance_status,
)
from .contract import bpmn_specialist_contract
from .completion import evaluate_bpmn_goal_completion_gate
from .schemas import (
    BpmnProcessCreate,
    BpmnProcessDocument,
    BpmnProcessPatch,
    BpmnValidationReport,
)
from .service import (
    apply_bpmn_operation,
    create_bpmn_process_v2,
    patch_bpmn_process,
    validate_bpmn_operation,
)
from .rollout import (
    BpmnBackfillItem,
    BpmnBackfillResult,
    LegacyBpmnProcessCreate,
    apply_legacy_create_bpmn_process_adapter,
    backfill_bpmn_definitions,
)
from .xml_codec import (
    BpmnCanonicalXml,
    BpmnXmlCodecError,
    parse_bpmn_document,
    semantic_document_sha256,
    serialize_bpmn_document,
)
from .xml_validation import BpmnXsdValidationAdapter, validate_bpmn_xml

__all__ = [
    "BPMN_PROCESS_MODELING_PROFILE",
    "SUPPORTED_ELEMENT_MATRIX",
    "PROCESS_MODELING_CONFORMANCE_MATRIX",
    "process_modeling_conformance_status",
    "bpmn_specialist_contract",
    "evaluate_bpmn_goal_completion_gate",
    "BpmnProcessCreate",
    "BpmnProcessDocument",
    "BpmnProcessPatch",
    "BpmnValidationReport",
    "apply_bpmn_operation",
    "create_bpmn_process_v2",
    "patch_bpmn_process",
    "validate_bpmn_operation",
    "LegacyBpmnProcessCreate",
    "BpmnBackfillItem",
    "BpmnBackfillResult",
    "apply_legacy_create_bpmn_process_adapter",
    "backfill_bpmn_definitions",
    "BpmnCanonicalXml",
    "BpmnXmlCodecError",
    "parse_bpmn_document",
    "semantic_document_sha256",
    "serialize_bpmn_document",
    "BpmnXsdValidationAdapter",
    "validate_bpmn_xml",
]
