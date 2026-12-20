from __future__ import annotations

from typing import Literal

MCPCapability = Literal[
    "project.read", "boards.read", "objects.read", "documents.read", "proposals.read",
    "roadmaps.read", "architecture.read", "bpmn.read", "dbml.read", "versions.read",
    "objects.propose", "canvas.propose", "boards.propose", "roadmaps.propose",
    "documents.propose", "architecture.propose", "bpmn.propose", "dbml.propose", "versions.propose",
    "objects.write", "canvas.write", "boards.write", "roadmaps.write", "documents.write",
    "architecture.write", "bpmn.write", "dbml.write", "versions.write",
    "boards.presentation.write",
]

READ_CAPABILITIES = frozenset({
    "project.read", "boards.read", "objects.read", "documents.read", "proposals.read",
    "roadmaps.read", "architecture.read", "bpmn.read", "dbml.read", "versions.read",
})
PROPOSAL_CAPABILITIES = frozenset({
    "objects.propose", "canvas.propose", "boards.propose", "roadmaps.propose",
    "documents.propose", "architecture.propose", "bpmn.propose", "dbml.propose", "versions.propose",
})
WRITE_CAPABILITIES = frozenset({
    "objects.write", "canvas.write", "boards.write", "roadmaps.write", "documents.write",
    "architecture.write", "bpmn.write", "dbml.write", "versions.write",
    "boards.presentation.write",
})
ALL_CAPABILITIES = READ_CAPABILITIES | PROPOSAL_CAPABILITIES | WRITE_CAPABILITIES


def capability_ceiling(access_level: str) -> frozenset[str]:
    if access_level == "read":
        return READ_CAPABILITIES
    if access_level == "propose":
        return READ_CAPABILITIES | PROPOSAL_CAPABILITIES
    if access_level == "write":
        return ALL_CAPABILITIES
    return frozenset()


def default_capabilities(access_level: str) -> list[str]:
    if access_level == "write":
        # Cross-surface publishing, canonical BPMN import, and immutable
        # version-candidate creation stay proposal-first even for broad write
        # tokens; their direct authority must be selected explicitly.
        values = (
            READ_CAPABILITIES
            | (WRITE_CAPABILITIES - {
                "roadmaps.write", "documents.write", "architecture.write", "bpmn.write",
                "dbml.write", "versions.write", "boards.presentation.write",
            })
            | {
                "roadmaps.propose", "documents.propose", "architecture.propose",
                "bpmn.propose", "dbml.propose", "versions.propose",
            }
        )
    else:
        values = capability_ceiling(access_level)
    return sorted(values)


def validate_capabilities(access_level: str, capabilities: list[str] | None) -> list[str]:
    values = default_capabilities(access_level) if capabilities is None else sorted(set(capabilities))
    unsupported = set(values) - capability_ceiling(access_level)
    if unsupported:
        raise ValueError(f"Capabilities exceed {access_level} access: {', '.join(sorted(unsupported))}")
    return values
