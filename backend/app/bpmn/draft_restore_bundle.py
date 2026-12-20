"""Bounded draft-only bulk recovery; ordinary authoring limits stay intact."""
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .normative_authoring_contract import (
    BpmnPublicNormativeOperationV1, BpmnPublicCreateFlowV1, BpmnPublicRestoreNodeV1,
)
from .schemas import BpmnDomainError

MAX_RESTORE_NODES = 1024
MAX_RESTORE_FLOWS = 2048


class BpmnDraftRestoreElementsV1(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal["restore_elements"] = "restore_elements"
    node_ids: list[UUID] = Field(default_factory=list, max_length=MAX_RESTORE_NODES)
    flows: list[BpmnPublicCreateFlowV1] = Field(default_factory=list, max_length=MAX_RESTORE_FLOWS)

    @model_validator(mode="after")
    def bounded_unique_targets(self):
        if not self.node_ids and not self.flows:
            raise ValueError("Choose at least one recoverable element")
        if len(set(self.node_ids)) != len(self.node_ids) or len({op.client_edge_id for op in self.flows}) != len(self.flows):
            raise ValueError("A restoration may identify each element only once")
        return self


BpmnDraftOperationPayloadV1 = Annotated[
    BpmnPublicNormativeOperationV1 | BpmnDraftRestoreElementsV1, Field(discriminator="kind")
]


def expand_restore_operations(operations):
    bundled = any(isinstance(op, BpmnDraftRestoreElementsV1) for op in operations)
    if not bundled:
        return operations, False
    if len(operations) != 1:
        raise BpmnDomainError("bpmn_draft_request_invalid", "Save a restoration separately from other edits")
    bundle = operations[0]
    return tuple(BpmnPublicRestoreNodeV1(client_node_id=key) for key in bundle.node_ids) + tuple(bundle.flows), True


def serialized_restore_intents(operations):
    """The signed journal retains the exact request; Validate lifts its intents."""
    for operation in operations:
        if operation.get("kind") != "restore_elements":
            yield operation
            continue
        expanded, _ = expand_restore_operations([BpmnDraftRestoreElementsV1.model_validate(operation)])
        for intent in expanded:
            yield {"kind": intent.kind, **intent.model_dump(mode="json", exclude_unset=True)}


def require_signed_restoration(recovery, operations):
    # Larger requests cannot use create-flow to evade the ordinary creation
    # cap. Every target must have a scoped, verified signed deletion. Normal
    # compilers still check exact tombstones, parents, locks and permissions.
    from .draft_node_creation import conflict
    for op in operations:
        section, key = ("nodes", str(op.client_node_id)) if op.kind == "restore_node" else ("edges", str(op.client_edge_id))
        if recovery is None or (section, key) not in recovery.deletions:
            raise conflict("This grouped Undo needs a signed deletion for every element")
