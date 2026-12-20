from __future__ import annotations

"""Checksum-pinned BPMN semantic rules not expressible by the OMG XSDs."""

from dataclasses import dataclass
import hashlib
import json


BPMN_MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"


def _clark(local_name: str) -> str:
    return f"{{{BPMN_MODEL_NS}}}{local_name}"


@dataclass(frozen=True, slots=True)
class BpmnSemanticRuleV1:
    rule_id: str
    normative_code: str
    provenance: str
    owner_base_type_qname: str
    child_element_qnames: tuple[str, ...]
    native_owner_kinds: tuple[str, ...]

    def payload(self) -> dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "normative_code": self.normative_code,
            "provenance": self.provenance,
            "owner_base_type_qname": self.owner_base_type_qname,
            "child_element_qnames": list(self.child_element_qnames),
            "native_owner_kinds": list(self.native_owner_kinds),
        }


EMBEDDED_SUBPROCESS_DIRECT_IO_RULE = BpmnSemanticRuleV1(
    rule_id="omg-bpmn-2.0.2-10.3.1-embedded-subprocess-direct-io",
    normative_code="embedded_subprocess_direct_io_forbidden",
    provenance=(
        "OMG BPMN 2.0.2 section 10.3.1, pages 210-211: embedded "
        "SubProcesses have no direct DataInputs or DataOutputs"
    ),
    owner_base_type_qname=_clark("tSubProcess"),
    child_element_qnames=tuple(sorted({
        _clark("ioSpecification"),
        _clark("dataInputAssociation"),
        _clark("dataOutputAssociation"),
    })),
    native_owner_kinds=("bpmnSubProcess",),
)


_SEMANTIC_RULES = (EMBEDDED_SUBPROCESS_DIRECT_IO_RULE,)
SEMANTIC_RULE_REGISTRY_SHA256 = hashlib.sha256(
    json.dumps(
        [rule.payload() for rule in _SEMANTIC_RULES],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
).hexdigest()
EXPECTED_SEMANTIC_RULE_REGISTRY_SHA256 = (
    "302a76d656889cb4828534027f644c611191ba2650cc71a15ff43ef0fb3d726f"
)


def semantic_rule_registry() -> tuple[BpmnSemanticRuleV1, ...]:
    if SEMANTIC_RULE_REGISTRY_SHA256 != EXPECTED_SEMANTIC_RULE_REGISTRY_SHA256:
        raise RuntimeError(
            "Pinned BPMN semantic-rule registry changed: expected "
            f"{EXPECTED_SEMANTIC_RULE_REGISTRY_SHA256}, got "
            f"{SEMANTIC_RULE_REGISTRY_SHA256}"
        )
    return _SEMANTIC_RULES


def embedded_subprocess_direct_io_rule() -> BpmnSemanticRuleV1:
    semantic_rule_registry()
    return EMBEDDED_SUBPROCESS_DIRECT_IO_RULE


def _type_derives_from(type_qname: str | None, base_type_qname: str) -> bool:
    if not type_qname:
        return False
    # Import lazily so the immutable XSD registry can itself include this
    # module in its execution dependency closure without a module cycle.
    from .xsd_registry import normative_xsd_registry

    registry = normative_xsd_registry()
    current = type_qname
    seen: set[str] = set()
    while current and current in registry.types and current not in seen:
        if current == base_type_qname:
            return True
        seen.add(current)
        current = registry.types[current].base_type_qname
    return False


def semantic_rule_applies_to_xml_child(
    rule: BpmnSemanticRuleV1,
    *,
    owner_element_qname: str,
    child_element_qname: str,
    owner_effective_type_qname: str | None = None,
) -> bool:
    if child_element_qname not in rule.child_element_qnames:
        return False
    from .xsd_registry import normative_xsd_registry

    owner_type_qname = (
        owner_effective_type_qname
        or normative_xsd_registry().element_type(owner_element_qname)
    )
    return _type_derives_from(owner_type_qname, rule.owner_base_type_qname)


def semantic_rule_applies_to_native_child(
    rule: BpmnSemanticRuleV1,
    *,
    owner_kind: str,
    child_element_qname: str,
) -> bool:
    return (
        owner_kind in rule.native_owner_kinds
        and child_element_qname in rule.child_element_qnames
    )
