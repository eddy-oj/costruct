"""Pure, provider-independent authoring contracts for specialist domains.

The modules in this package deliberately do not open database transactions or
allocate persistent identifiers.  They validate an intended semantic state and
produce deterministic, symbolic mutation plans for the API layer to apply.
"""

from .common import (
    DomainEdgeSpec,
    DomainGraphSpec,
    DomainNodeSpec,
    DomainValidationError,
    DomainValidationIssue,
)
from .registry import (
    GENERIC_CANVAS_NODE_TYPES,
    MANAGED_MODEL_OBJECT_TYPES,
    SPECIALIST_CANVAS_NODE_TYPES,
    assert_generic_model_object_type,
    apply_specialist_operation,
    is_managed_model_object_type,
    SPECIALIST_OPERATION_NAMES,
    SPECIALIST_OPERATION_HANDLERS,
    specialist_operation_json_schema,
    specialist_payload_model,
    validate_specialist_operation,
)

__all__ = [
    "DomainEdgeSpec",
    "DomainGraphSpec",
    "DomainNodeSpec",
    "DomainValidationError",
    "DomainValidationIssue",
    "GENERIC_CANVAS_NODE_TYPES",
    "MANAGED_MODEL_OBJECT_TYPES",
    "SPECIALIST_CANVAS_NODE_TYPES",
    "assert_generic_model_object_type",
    "apply_specialist_operation",
    "is_managed_model_object_type",
    "SPECIALIST_OPERATION_NAMES",
    "SPECIALIST_OPERATION_HANDLERS",
    "specialist_operation_json_schema",
    "specialist_payload_model",
    "validate_specialist_operation",
]
