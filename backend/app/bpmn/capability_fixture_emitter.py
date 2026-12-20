from __future__ import annotations

"""Executable, fail-closed schema fixture emission for exact evidence rows.

This module is deliberately a *probe*, not a coverage issuer.  It consumes the
schema-derived plans, emits a minimal candidate XML instance, validates it
against the checksum-pinned OMG BPMN 2.0.2 XSD bundle, and binds the observed
token back to the exact capability row.  Failed candidates retain exact
diagnostics and a production-cause code.  Neither a valid fixture nor an
occurrence trace changes the public conformance ledger; persistence/export/
import/DI stage runners remain mandatory before a row can be activated.
"""

from collections import Counter
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
import re
from typing import Literal, Mapping

from lxml import etree

from .capability_fixture_synthesis import (
    SchemaAncestorStep,
    SchemaFixtureSynthesisPlan,
    minimal_owner_paths,
    schema_fixture_synthesis_inventory,
)
from .capability_stage_runner import EXTENSION_FREE_CORE_NATIVE_XML
from .capability_manifest import capability_manifest
from .capability_occurrence_trace import trace_bpmn_capability_occurrences
from .reference_integrity import reference_site_manifest
from .xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    XSD_NS,
    XsdAttributeRule,
    XsdElementParticle,
    clark,
    normative_xsd_registry,
    split_clark,
)
from .xsd_validation import PINNED_OMG_BPMN_202_XSD_VALIDATOR


XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
FIXTURE_EXTENSION_NS = "urn:costruct:bpmn-capability-evidence"
_NSMAP = {
    "bpmn": BPMN_MODEL_NS,
    "bpmndi": BPMN_DI_NS,
    "di": OMG_DI_NS,
    "dc": OMG_DC_NS,
    "xsi": XSI_NS,
    "xsd": XSD_NS,
    "evidence": FIXTURE_EXTENSION_NS,
}
_PREFIX_BY_NAMESPACE = {namespace: prefix for prefix, namespace in _NSMAP.items()}


FixtureEmissionState = Literal[
    "xsd_valid_target_bound",
    "xsd_valid_target_unbound",
    "xsd_invalid",
    "emission_blocked",
]


@dataclass(frozen=True, slots=True)
class ExactSchemaFixtureEmission:
    evidence_id: str
    row_kind: str
    state: FixtureEmissionState
    source_xml_variants: tuple[bytes, ...]
    source_sha256_variants: tuple[str, ...]
    target_occurrence_facets: tuple[str, ...]
    blocker_codes: tuple[str, ...]
    diagnostic_messages: tuple[str, ...]
    diagnostic_sha256: str


@dataclass(frozen=True, slots=True)
class SchemaFixtureEmissionInventory:
    synthesis_inventory_sha256: str
    candidate_rows: int
    xsd_valid_target_bound_rows: int
    xsd_valid_target_unbound_rows: int
    xsd_invalid_rows: int
    emission_blocked_rows: int
    state_counts: Mapping[str, int]
    blocker_counts: Mapping[str, int]
    emissions: tuple[ExactSchemaFixtureEmission, ...]
    inventory_sha256: str


def _sha256(value: object) -> str:
    if isinstance(value, bytes):
        raw = value
    else:
        raw = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    return hashlib.sha256(raw).hexdigest()


def _qname_lexical(qname: str) -> str:
    namespace, local_name = split_clark(qname)
    prefix = _PREFIX_BY_NAMESPACE.get(namespace)
    return f"{prefix}:{local_name}" if prefix else local_name


def _is_derived_type(candidate: str | None, base: str | None) -> bool:
    if not candidate or not base:
        return False
    registry = normative_xsd_registry()
    seen: set[str] = set()
    current: str | None = candidate
    while current and current in registry.types and current not in seen:
        if current == base:
            return True
        seen.add(current)
        current = registry.types[current].base_type_qname
    return False


class _FixtureBuilder:
    def __init__(
        self,
        plan: SchemaFixtureSynthesisPlan,
        *,
        compositor_branch_positions: tuple[int, ...] = (),
    ) -> None:
        self.plan = plan
        self.registry = normative_xsd_registry()
        self.serial = 0
        self.compositor_branch_positions = compositor_branch_positions
        manifest = capability_manifest()
        self._global_classifications = {
            item.element_qname: item.classification
            for item in manifest.global_elements
        }
        type_classifications: dict[str, set[str]] = {}
        for item in manifest.global_elements:
            if item.declared_type_qname is not None:
                type_classifications.setdefault(
                    item.declared_type_qname,
                    set(),
                ).add(item.classification)
        for qname, definition in self.registry.types.items():
            if definition.anonymous:
                type_classifications.setdefault(qname, set()).add(
                    "infrastructure",
                )
        missing_type_classifications = sorted(
            set(self.registry.types) - set(type_classifications)
        )
        if missing_type_classifications:
            raise AssertionError(
                "Fixture emitter type classification drift: "
                f"{missing_type_classifications!r}"
            )
        self._type_classifications = {
            qname: frozenset(classifications)
            for qname, classifications in type_classifications.items()
        }
        self._mixed_type_classifications = {
            qname: classifications
            for qname, classifications in self._type_classifications.items()
            if (
                any(
                    self._classification_is_excluded(classification)
                    for classification in classifications
                )
                and any(
                    not self._classification_is_excluded(classification)
                    for classification in classifications
                )
            )
        }
        self._placement_classifications = {
            (
                item.owner_type_qname,
                item.element_qname,
                item.compositor_path,
            ): item.classification
            for item in manifest.element_placements
        }
        self._compositor = next(
            (
                item for item in manifest.compositors
                if item.evidence.evidence_id == plan.evidence_id
            ),
            None,
        )

    @staticmethod
    def _classification_is_excluded(classification: str | None) -> bool:
        return classification in {
            "excluded_choreography",
            "excluded_execution",
        }

    def _type_is_excluded(self, type_qname: str | None) -> bool:
        classifications = self._type_classifications.get(
            type_qname or "",
            (),
        )
        return bool(classifications) and all(
            self._classification_is_excluded(classification)
            for classification in classifications
        )

    def _next_id(self, label: str) -> str:
        self.serial += 1
        clean = re.sub(r"[^A-Za-z0-9_.-]", "_", label)[:40] or "item"
        return f"Evidence_{clean}_{self.serial:04d}"

    def _minimal_value(
        self,
        type_qname: str | None,
        *,
        enum_values: tuple[str, ...] = (),
        fixed: str | None = None,
        label: str = "value",
    ) -> str:
        if fixed is not None:
            return fixed
        if enum_values:
            return enum_values[0]
        _namespace, local_name = split_clark(type_qname or "")
        if local_name == "boolean":
            return "false"
        if local_name in {
            "integer", "int", "long", "short", "byte",
            "nonNegativeInteger", "nonPositiveInteger", "unsignedLong",
            "unsignedInt", "unsignedShort", "unsignedByte",
        }:
            return "0"
        if local_name == "positiveInteger":
            return "1"
        if local_name == "negativeInteger":
            return "-1"
        if local_name in {"decimal", "double", "float"}:
            return "0"
        if local_name == "ID":
            return self._next_id(label)
        if local_name in {"IDREF", "IDREFS"}:
            return "Definitions_Evidence"
        if local_name == "QName":
            return "bpmn:EvidenceReference"
        if local_name == "anyURI":
            return "urn:costruct:bpmn-capability-evidence"

        simple = self.registry.simple_types.get(type_qname or "")
        if simple is not None:
            if simple.enum_values:
                return simple.enum_values[0]
            if simple.base_type_qnames:
                return self._minimal_value(
                    simple.base_type_qnames[0], label=label,
                )
        return "evidence"

    def _attribute_value(self, rule: XsdAttributeRule) -> str:
        if rule.local_name == "id":
            return self._next_id("id")
        return self._minimal_value(
            rule.type_qname,
            enum_values=rule.enum_values,
            fixed=rule.fixed,
            label=rule.local_name,
        )

    @staticmethod
    def _choice_branch(path: tuple[str, ...]) -> tuple[str, ...]:
        for index, value in enumerate(path):
            if value.startswith("choice["):
                # The token after the choice identifies either its direct
                # element branch or the containing sequence branch.
                return path[: index + 2]
        return ()

    @staticmethod
    def _inside_choice(path: tuple[str, ...]) -> bool:
        return any(value.startswith("choice[") for value in path)

    @staticmethod
    def _without_inheritance(path: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(
            value for value in path if not value.startswith("inherited[")
        )

    def _terminal_forced_particles(
        self,
        type_qname: str,
    ) -> tuple[XsdElementParticle, ...]:
        compositor = self._compositor
        if (
            self.plan.row_kind != "compositor"
            or compositor is None
            or type_qname != self.plan.owner_type_qname
        ):
            return ()
        selected_branches = {
            branch.position: branch
            for branch in compositor.branches
            if branch.position in self.compositor_branch_positions
        }
        normalized_compositor = self._without_inheritance(
            compositor.compositor_path,
        )
        values: list[XsdElementParticle] = []
        for particle in self.registry.type_particles(type_qname):
            normalized_particle = self._without_inheritance(
                particle.compositor_path,
            )
            for position, branch in selected_branches.items():
                if branch.particle_kind == "element" and (
                    particle.source_schema == compositor.source_schema
                    and particle.source_line == branch.source_line
                ):
                    values.append(particle)
                    break
                if branch.particle_kind == "sequence" and (
                    normalized_particle[: len(normalized_compositor) + 1]
                    == (*normalized_compositor, f"sequence[{position}]")
                ):
                    # One nested sequence branch is exercised by all of its
                    # required particles; optional members are not needed to
                    # bind the exclusive branch.
                    if particle.required:
                        values.append(particle)
                    break
        return tuple(values)

    def _concrete_particle_element(
        self,
        particle: XsdElementParticle,
    ) -> tuple[str, str | None]:
        element_qname = particle.element_qname
        type_qname = particle.declared_type_qname
        if particle.declaration_kind == "ref" and self.registry.element_is_abstract(
            element_qname,
        ):
            members = [
                member
                for member in self.registry.substitution_members(element_qname)
                if not self.registry.element_is_abstract(member)
                and self._global_classifications.get(member)
                not in {"excluded_choreography", "excluded_execution"}
            ]
            if members:
                element_qname = sorted(members)[0]
                type_qname = self.registry.element_type(element_qname)
        if type_qname in self.registry.types and self.registry.types[type_qname].abstract:
            derived = sorted(
                candidate
                for candidate, definition in self.registry.types.items()
                if (
                    not definition.abstract
                    and _is_derived_type(candidate, type_qname)
                    and not self._type_is_excluded(candidate)
                )
            )
            if derived:
                type_qname = derived[0]
        return element_qname, type_qname

    def _selected_particle(
        self,
        owner_type_qname: str,
        step: SchemaAncestorStep,
    ) -> XsdElementParticle:
        matches = [
            placement
            for placement in self.registry.effective_element_placements(
                owner_type_qname,
            )
            if placement.element_qname == step.element_qname
            and placement.compositor_path == step.compositor_path
        ]
        if len(matches) != 1:
            raise ValueError(
                "exact_target_particle_unresolved:"
                f"{owner_type_qname}:{step.element_qname}:{step.compositor_path!r}"
            )
        return matches[0].particle

    def _apply_attributes(
        self,
        element: etree._Element,
        type_qname: str | None,
        *,
        terminal: bool,
    ) -> None:
        target_qname = (
            self.plan.subject_qname
            if terminal and self.plan.row_kind == "attribute_placement"
            else None
        )
        rules = self.registry.type_attributes(type_qname)
        for rule in rules:
            if not rule.required and rule.qname != target_qname:
                continue
            element.set(rule.qname, self._attribute_value(rule))

        # Stable identities make later reference/import probes meaningful, but
        # remain schema-derived: only owners with an effective XSD ID rule get
        # one.  The exact target attribute, when @id, receives the same path.
        id_rule = next(
            (
                rule for rule in rules
                if rule.local_name == "id" and rule.qname not in element.attrib
            ),
            None,
        )
        if id_rule is not None:
            element.set(id_rule.qname, self._attribute_value(id_rule))
        if terminal and self.plan.row_kind == "wildcard":
            wildcard = next(
                (
                    item for item in capability_manifest().wildcards
                    if item.evidence.evidence_id == self.plan.evidence_id
                ),
                None,
            )
            if wildcard is None or wildcard.kind != "attribute":
                raise ValueError("wildcard_variant_synthesis_pending")
            if (
                wildcard.namespace_constraint != "##other"
                or wildcard.process_contents != "lax"
            ):
                raise ValueError("wildcard_namespace_payload_synthesis_pending")
            element.set(
                clark(FIXTURE_EXTENSION_NS, "exactEvidenceProbe"),
                self.plan.evidence_id,
            )

    def _build_element(
        self,
        *,
        element_qname: str,
        type_qname: str | None,
        remaining_steps: tuple[SchemaAncestorStep, ...],
        stack: tuple[str, ...],
        root: bool = False,
        on_target_path: bool = True,
    ) -> etree._Element:
        element = etree.Element(element_qname, nsmap=_NSMAP if root else None)
        terminal = on_target_path and not remaining_steps
        self._apply_attributes(element, type_qname, terminal=terminal)
        if root:
            element.set("id", "Definitions_Evidence")
            element.set(
                "targetNamespace",
                "urn:costruct:bpmn-capability-evidence",
            )

        if type_qname not in self.registry.types:
            element.text = self._minimal_value(type_qname, label="text")
            return element
        if len(stack) >= 48:
            raise ValueError("required_descendant_depth_exceeded")

        selected_step = remaining_steps[0] if remaining_steps else None
        selected_particle = (
            self._selected_particle(type_qname, selected_step)
            if selected_step is not None else None
        )
        selected_branch = (
            self._choice_branch(selected_particle.compositor_path)
            if selected_particle is not None else ()
        )
        terminal_forced = set(
            self._terminal_forced_particles(type_qname)
            if terminal else ()
        )
        forced_choice_branches = {
            self._choice_branch(particle.compositor_path)
            for particle in terminal_forced
            if self._choice_branch(particle.compositor_path)
        }
        for particle in self.registry.type_particles(type_qname):
            selected = bool(
                selected_particle is not None
                and particle.source_schema == selected_particle.source_schema
                and particle.source_line == selected_particle.source_line
                and particle.compositor_path == selected_particle.compositor_path
            )
            required = particle.required and not self._inside_choice(
                particle.compositor_path,
            )
            required_choice_companion = bool(
                (selected_branch or forced_choice_branches)
                and self._choice_branch(particle.compositor_path)
                in ({selected_branch} if selected_branch else forced_choice_branches)
                and particle.required
            )
            forced = particle in terminal_forced
            if not (selected or forced or required or required_choice_companion):
                continue
            occurrences = 1 if selected or forced else int(particle.min_occurs)
            for _ordinal in range(occurrences):
                if selected:
                    child_qname = selected_step.element_qname
                    child_type = (
                        selected_step.instance_type_qname
                        or selected_step.declared_type_qname
                    )
                    child_steps = remaining_steps[1:]
                else:
                    child_qname, child_type = self._concrete_particle_element(
                        particle,
                    )
                    child_steps = ()
                child = self._build_element(
                    element_qname=child_qname,
                    type_qname=child_type,
                    remaining_steps=child_steps,
                    stack=(*stack, type_qname),
                    on_target_path=selected and on_target_path,
                )
                declared_type = (
                    selected_step.declared_type_qname
                    if selected else particle.declared_type_qname
                )
                explicit_xsi_type = (
                    selected_step.xsi_type_qname if selected else None
                )
                if explicit_xsi_type or (
                    child_type != declared_type
                    and _is_derived_type(child_type, declared_type)
                ):
                    child.set(
                        clark(XSI_NS, "type"),
                        _qname_lexical(explicit_xsi_type or child_type or ""),
                    )
                element.append(child)
        return element

    def _particle_order_key(
        self,
        owner_type_qname: str,
        child: etree._Element,
        ordinal: int,
    ) -> tuple[int, int]:
        resolved = self.registry.resolve_child(
            parent_type_qname=owner_type_qname,
            child_element_qname=child.tag,
        )
        if resolved is None:
            return (100_000, ordinal)
        particle = resolved.particle
        for index, candidate in enumerate(
            self.registry.type_particles(owner_type_qname),
        ):
            if (
                candidate.source_schema == particle.source_schema
                and candidate.source_line == particle.source_line
                and candidate.compositor_path == particle.compositor_path
            ):
                return (index, ordinal)
        return (100_000, ordinal)

    def _merge_core_scaffold(
        self,
        target_root: etree._Element,
    ) -> etree._Element:
        """Merge the exact target into a known-valid import/DI baseline."""

        parser = etree.XMLParser(
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
            recover=False,
        )
        root = etree.fromstring(
            EXTENSION_FREE_CORE_NATIVE_XML.encode(),
            parser=parser,
        )
        process_tag = clark(BPMN_MODEL_NS, "process")
        diagram_tag = clark(BPMN_DI_NS, "BPMNDiagram")
        core_process = root.find(process_tag)
        if core_process is None:  # pragma: no cover - checked fixture invariant.
            raise ValueError("core_scaffold_process_missing")
        core_process_type = self.registry.element_type(process_tag)
        if core_process_type is None:  # pragma: no cover - schema invariant.
            raise ValueError("core_scaffold_process_type_missing")

        target_processes = target_root.findall(process_tag)
        for target_process in target_processes:
            target_is_exact_process_id = bool(
                self.plan.row_kind == "attribute_placement"
                and self.plan.owner_type_qname == core_process_type
                and split_clark(self.plan.subject_qname or "")[1] == "id"
            )
            for name, value in target_process.attrib.items():
                if split_clark(name)[1] == "id" and not target_is_exact_process_id:
                    continue
                core_process.set(name, value)
            for child in list(target_process):
                core_process.append(child)

        ordered_children = sorted(
            enumerate(list(core_process)),
            key=lambda value: self._particle_order_key(
                core_process_type, value[1], value[0],
            ),
        )
        core_process[:] = [child for _index, child in ordered_children]

        diagram_index = next(
            (
                index for index, child in enumerate(root)
                if child.tag == diagram_tag
            ),
            len(root),
        )
        for child in list(target_root):
            if child.tag in {process_tag, diagram_tag}:
                continue
            target_root.remove(child)
            root.insert(diagram_index, child)
            diagram_index += 1

        # Root-level exact foreign wildcard attributes are not in the current
        # schema-derived addressable set, while preserving all non-schema-instance values
        # here makes the merger fail-safe for future plans.
        for name, value in target_root.attrib.items():
            if name not in {"targetNamespace", "id"}:
                root.set(name, value)

        process_id = core_process.get("id") or "Process"
        plane = root.find(
            f"{diagram_tag}/{clark(BPMN_DI_NS, 'BPMNPlane')}",
        )
        if plane is None:  # pragma: no cover - checked fixture invariant.
            raise ValueError("core_scaffold_plane_missing")
        collaboration = self._add_collaboration_companions(
            root,
            process_id=process_id,
        )
        self._add_data_association_companions(root)
        self._complete_io_set_membership(root)
        self._add_association_companions(root)
        self._add_sequence_flow_companions(root)
        self._add_flow_node_reference_companions(root)
        self._repair_local_references(root)
        # Reference repair can synthesize CallableElement targets with their
        # required ioSpecification graph; complete those newly added IO sets
        # before DI and final XSD/token tracing.
        self._complete_io_set_membership(root)
        repaired_collaboration = self._add_collaboration_companions(
            root,
            process_id=process_id,
        )
        if repaired_collaboration is not None:
            collaboration = repaired_collaboration
        plane.set(
            "bpmnElement",
            collaboration.get("id") if collaboration is not None else process_id,
        )
        self._add_missing_di(root, plane)
        return root

    def _sort_children_for_type(
        self,
        element: etree._Element,
        owner_type_qname: str,
    ) -> None:
        ordered = sorted(
            enumerate(list(element)),
            key=lambda value: self._particle_order_key(
                owner_type_qname,
                value[1],
                value[0],
            ),
        )
        element[:] = [child for _index, child in ordered]

    def _add_collaboration_companions(
        self,
        root: etree._Element,
        *,
        process_id: str,
    ) -> etree._Element | None:
        """Complete the minimal Collaboration interaction/DI semantic scope.

        The XSD permits a Conversation node with fewer than two participant
        references, but the BPMN interaction semantics do not.  Likewise a
        MessageFlow or ConversationLink needs endpoints owned by the same
        Collaboration.  These companions are deterministic fixture inputs;
        they do not represent production support or evidence completion.

        One participant references the core Process and a second participant
        is a black-box pool.  Reusing the existing Process plane as a
        Collaboration plane then keeps all core Process shapes in scope while
        avoiding an artificial multi-diagram requirement.
        """

        collaboration_tag = clark(BPMN_MODEL_NS, "collaboration")
        participant_tag = clark(BPMN_MODEL_NS, "participant")
        conversation_tags = {
            clark(BPMN_MODEL_NS, name)
            for name in ("conversation", "subConversation", "callConversation")
        }
        conversation_tag = clark(BPMN_MODEL_NS, "conversation")
        conversation_link_tag = clark(BPMN_MODEL_NS, "conversationLink")
        message_flow_tag = clark(BPMN_MODEL_NS, "messageFlow")
        participant_ref_tag = clark(BPMN_MODEL_NS, "participantRef")

        collaboration_base_type = self.registry.element_type(collaboration_tag)
        collaborations = [
            child
            for child in root
            if isinstance(child.tag, str)
            and collaboration_base_type is not None
            and _is_derived_type(
                self.registry.element_type(child.tag),
                collaboration_base_type,
            )
        ]
        if not collaborations:
            return None
        # A generated witness has one exact Definitions path.  Refuse to blur
        # row identity if a future synthesizer emits several Collaborations.
        if len(collaborations) != 1:
            raise ValueError("fixture_multiple_collaboration_scopes_unsupported")
        collaboration = collaborations[0]
        if not collaboration.get("id"):
            collaboration.set("id", self._next_id("collaboration"))

        participants = list(collaboration.findall(participant_tag))
        while len(participants) < 2:
            participant = etree.Element(participant_tag)
            participant.set("id", self._next_id("participant_companion"))
            collaboration.append(participant)
            participants.append(participant)
        participants[0].set("processRef", process_id)
        participant_ids = tuple(
            participant.get("id") or "" for participant in participants[:2]
        )
        if not all(participant_ids):  # pragma: no cover - builder invariant.
            raise ValueError("fixture_participant_identity_missing")

        conversations = [
            child for child in collaboration.iter()
            if isinstance(child.tag, str) and child.tag in conversation_tags
        ]
        conversation_links = collaboration.findall(conversation_link_tag)
        if conversation_links and not conversations:
            conversation = etree.Element(conversation_tag)
            conversation.set("id", self._next_id("conversation_companion"))
            collaboration.append(conversation)
            conversations.append(conversation)

        for conversation in conversations:
            if not conversation.get("id"):
                conversation.set("id", self._next_id("conversation"))
            references = list(conversation.findall(participant_ref_tag))
            referenced = {(item.text or "").strip() for item in references}
            for participant_id in participant_ids:
                if participant_id in referenced:
                    continue
                reference = etree.Element(participant_ref_tag)
                reference.text = participant_id
                conversation.append(reference)
                references.append(reference)
                referenced.add(participant_id)
                if len(references) >= 2:
                    break
            conversation_type = self.registry.element_type(conversation.tag)
            if conversation_type is not None:
                self._sort_children_for_type(conversation, conversation_type)

        if conversation_links:
            conversation_id = conversations[0].get("id") if conversations else None
            if not conversation_id:  # pragma: no cover - constructed above.
                raise ValueError("fixture_conversation_identity_missing")
            for link in conversation_links:
                link.set("sourceRef", participant_ids[0])
                link.set("targetRef", conversation_id)

        for message_flow in collaboration.findall(message_flow_tag):
            message_flow.set("sourceRef", participant_ids[0])
            message_flow.set("targetRef", participant_ids[1])

        collaboration_type = self.registry.element_type(collaboration.tag)
        if collaboration_type is None:  # pragma: no cover - schema invariant.
            raise ValueError("fixture_collaboration_type_missing")
        self._sort_children_for_type(collaboration, collaboration_type)
        # The current production DI validator accepts only the literal
        # Collaboration element as a plane scope, not its legal
        # GlobalConversation subtype.  Keep that discrepancy observable as a
        # product blocker instead of pointing the plane at a scope production
        # will reject.
        return collaboration if collaboration.tag == collaboration_tag else None

    def _add_data_association_companions(
        self,
        root: etree._Element,
    ) -> None:
        """Bind DataAssociations to minimal schema-valid ItemAware graphs.

        Activities own their DataInput/DataOutput through an
        InputOutputSpecification; Catch/Throw Events own those elements
        directly.  The latter distinction is important: the fixture follows
        the XSD even where the current production semantic validator supports
        only the Activity form, so an Event-specific implementation gap stays
        visible as a product blocker rather than being hidden by invalid XML.
        """

        process_tag = clark(BPMN_MODEL_NS, "process")
        input_association_tag = clark(BPMN_MODEL_NS, "dataInputAssociation")
        output_association_tag = clark(BPMN_MODEL_NS, "dataOutputAssociation")
        io_specification_tag = clark(BPMN_MODEL_NS, "ioSpecification")
        data_input_tag = clark(BPMN_MODEL_NS, "dataInput")
        data_output_tag = clark(BPMN_MODEL_NS, "dataOutput")
        input_set_tag = clark(BPMN_MODEL_NS, "inputSet")
        output_set_tag = clark(BPMN_MODEL_NS, "outputSet")
        data_input_refs_tag = clark(BPMN_MODEL_NS, "dataInputRefs")
        data_output_refs_tag = clark(BPMN_MODEL_NS, "dataOutputRefs")
        source_ref_tag = clark(BPMN_MODEL_NS, "sourceRef")
        target_ref_tag = clark(BPMN_MODEL_NS, "targetRef")
        data_object_reference_tag = clark(
            BPMN_MODEL_NS,
            "dataObjectReference",
        )
        activity_type = clark(BPMN_MODEL_NS, "tActivity")
        catch_event_type = clark(BPMN_MODEL_NS, "tCatchEvent")
        throw_event_type = clark(BPMN_MODEL_NS, "tThrowEvent")

        effective_types = self._effective_types(root)
        owners = [
            element
            for element in root.iter()
            if isinstance(element.tag, str)
            and (
                element.find(input_association_tag) is not None
                or element.find(output_association_tag) is not None
            )
        ]
        if not owners:
            return
        process = root.find(process_tag)
        if process is None:  # pragma: no cover - core scaffold invariant.
            raise ValueError("fixture_data_association_process_missing")
        process_type = self.registry.element_type(process_tag)
        if process_type is None:  # pragma: no cover - schema invariant.
            raise ValueError("fixture_data_association_process_type_missing")

        external = process.find(data_object_reference_tag)
        if external is None:
            external = etree.Element(data_object_reference_tag)
            external.set("id", self._next_id("data_object_reference_companion"))
            process.append(external)
        external_id = external.get("id")
        if not external_id:  # pragma: no cover - constructed above.
            raise ValueError("fixture_data_object_reference_identity_missing")

        def ensure_child(
            parent: etree._Element,
            tag: str,
            label: str,
        ) -> etree._Element:
            child = parent.find(tag)
            if child is None:
                child = etree.Element(tag)
                child.set("id", self._next_id(label))
                parent.append(child)
            elif not child.get("id"):
                child.set("id", self._next_id(label))
            return child

        def bind_association(
            association: etree._Element,
            *,
            source_id: str,
            target_id: str,
        ) -> None:
            sources = association.findall(source_ref_tag)
            if not sources:
                source = etree.Element(source_ref_tag)
                association.append(source)
                sources = [source]
            for source in sources:
                source.text = source_id
            targets = association.findall(target_ref_tag)
            if not targets:
                target = etree.Element(target_ref_tag)
                association.append(target)
                targets = [target]
            for target in targets:
                target.text = target_id
            association_type = self.registry.element_type(association.tag)
            if association_type is not None:
                self._sort_children_for_type(association, association_type)

        for owner in owners:
            owner_type = effective_types.get(owner)
            if owner_type is None:
                raise ValueError("fixture_data_association_owner_type_missing")
            input_associations = owner.findall(input_association_tag)
            output_associations = owner.findall(output_association_tag)
            data_input: etree._Element | None = None
            data_output: etree._Element | None = None
            if _is_derived_type(owner_type, activity_type):
                io_specification = ensure_child(
                    owner,
                    io_specification_tag,
                    "io_specification_companion",
                )
                if input_associations:
                    data_input = ensure_child(
                        io_specification,
                        data_input_tag,
                        "data_input_companion",
                    )
                if output_associations:
                    data_output = ensure_child(
                        io_specification,
                        data_output_tag,
                        "data_output_companion",
                    )
                input_set = ensure_child(
                    io_specification,
                    input_set_tag,
                    "input_set_companion",
                )
                output_set = ensure_child(
                    io_specification,
                    output_set_tag,
                    "output_set_companion",
                )
                if data_input is not None:
                    input_ref = input_set.find(data_input_refs_tag)
                    if input_ref is None:
                        input_ref = etree.Element(data_input_refs_tag)
                        input_set.append(input_ref)
                    input_ref.text = data_input.get("id") or ""
                    input_set_type = self.registry.element_type(input_set_tag)
                    if input_set_type is not None:
                        self._sort_children_for_type(input_set, input_set_type)
                if data_output is not None:
                    output_ref = output_set.find(data_output_refs_tag)
                    if output_ref is None:
                        output_ref = etree.Element(data_output_refs_tag)
                        output_set.append(output_ref)
                    output_ref.text = data_output.get("id") or ""
                    output_set_type = self.registry.element_type(output_set_tag)
                    if output_set_type is not None:
                        self._sort_children_for_type(output_set, output_set_type)
                io_type = self.registry.element_type(io_specification_tag)
                if io_type is not None:
                    self._sort_children_for_type(io_specification, io_type)
            elif _is_derived_type(owner_type, catch_event_type):
                if output_associations:
                    data_output = ensure_child(
                        owner,
                        data_output_tag,
                        "event_data_output_companion",
                    )
                    output_set = ensure_child(
                        owner,
                        output_set_tag,
                        "event_output_set_companion",
                    )
                    output_ref = output_set.find(data_output_refs_tag)
                    if output_ref is None:
                        output_ref = etree.Element(data_output_refs_tag)
                        output_set.append(output_ref)
                    output_ref.text = data_output.get("id") or ""
                    output_set_type = self.registry.element_type(
                        output_set_tag
                    )
                    if output_set_type is not None:
                        self._sort_children_for_type(
                            output_set,
                            output_set_type,
                        )
            elif _is_derived_type(owner_type, throw_event_type):
                if input_associations:
                    data_input = ensure_child(
                        owner,
                        data_input_tag,
                        "event_data_input_companion",
                    )
                    input_set = ensure_child(
                        owner,
                        input_set_tag,
                        "event_input_set_companion",
                    )
                    input_ref = input_set.find(data_input_refs_tag)
                    if input_ref is None:
                        input_ref = etree.Element(data_input_refs_tag)
                        input_set.append(input_ref)
                    input_ref.text = data_input.get("id") or ""
                    input_set_type = self.registry.element_type(input_set_tag)
                    if input_set_type is not None:
                        self._sort_children_for_type(
                            input_set,
                            input_set_type,
                        )

            if input_associations and data_input is None:
                # The official schema has another placement shape not covered
                # by the current semantic validator.  Do not manufacture an
                # illegal ioSpecification under that owner.
                continue
            if output_associations and data_output is None:
                continue
            for association in input_associations:
                bind_association(
                    association,
                    source_id=external_id,
                    target_id=data_input.get("id") or "",
                )
            for association in output_associations:
                bind_association(
                    association,
                    source_id=data_output.get("id") or "",
                    target_id=external_id,
                )
            self._sort_children_for_type(owner, owner_type)

        self._sort_children_for_type(process, process_type)

    def _complete_io_set_membership(self, root: etree._Element) -> None:
        """Complete generated IO companions with required primary Set refs."""

        io_specification_tag = clark(BPMN_MODEL_NS, "ioSpecification")
        data_input_tag = clark(BPMN_MODEL_NS, "dataInput")
        data_output_tag = clark(BPMN_MODEL_NS, "dataOutput")
        input_set_tag = clark(BPMN_MODEL_NS, "inputSet")
        output_set_tag = clark(BPMN_MODEL_NS, "outputSet")
        data_input_refs_tag = clark(BPMN_MODEL_NS, "dataInputRefs")
        data_output_refs_tag = clark(BPMN_MODEL_NS, "dataOutputRefs")

        def complete(
            container: etree._Element,
            *,
            item_tag: str,
            set_tag: str,
            reference_tag: str,
        ) -> None:
            items = [
                item for item in container.findall(item_tag)
                if item.get("id")
            ]
            io_sets = container.findall(set_tag)
            if not items or not io_sets:
                return
            referenced = {
                (reference.text or "").strip()
                for io_set in io_sets
                for reference in io_set.findall(reference_tag)
            }
            primary_set = io_sets[0]
            changed = False
            for item in items:
                item_id = item.get("id") or ""
                if item_id in referenced:
                    continue
                reference = etree.Element(reference_tag)
                reference.text = item_id
                primary_set.append(reference)
                changed = True
            if changed:
                set_type = self.registry.element_type(set_tag)
                if set_type is not None:
                    self._sort_children_for_type(primary_set, set_type)

        containers = {
            *root.iter(io_specification_tag),
            *(
                element
                for element in root.iter()
                if isinstance(element.tag, str)
                and (
                    element.find(data_input_tag) is not None
                    or element.find(data_output_tag) is not None
                )
            ),
        }
        for container in containers:
            complete(
                container,
                item_tag=data_input_tag,
                set_tag=input_set_tag,
                reference_tag=data_input_refs_tag,
            )
            complete(
                container,
                item_tag=data_output_tag,
                set_tag=output_set_tag,
                reference_tag=data_output_refs_tag,
            )

    def _add_association_companions(self, root: etree._Element) -> None:
        """Give every generated Association two visible, scoped endpoints."""

        association_tag = clark(BPMN_MODEL_NS, "association")
        annotation_tag = clark(BPMN_MODEL_NS, "textAnnotation")
        effective_types = self._effective_types(root)
        parent_by_element = {
            child: parent
            for parent in root.iter()
            for child in parent
            if isinstance(child.tag, str)
        }
        for association in tuple(root.iter(association_tag)):
            if association.get("id") in {None, ""}:
                association.set("id", self._next_id("association"))
            owner = parent_by_element.get(association)
            owner_type = effective_types.get(owner) if owner is not None else None
            if owner is None or owner_type is None:
                continue
            endpoints: list[etree._Element] = []
            for ordinal in (1, 2):
                endpoint = etree.Element(annotation_tag)
                endpoint.set(
                    "id",
                    self._next_id(f"association_endpoint_{ordinal}"),
                )
                owner.append(endpoint)
                endpoints.append(endpoint)
            association.set("sourceRef", endpoints[0].get("id") or "")
            association.set("targetRef", endpoints[1].get("id") or "")
            self._sort_children_for_type(owner, owner_type)

    def _add_sequence_flow_companions(self, root: etree._Element) -> None:
        """Keep synthesized SequenceFlows and default flows container-local."""

        sequence_flow_tag = clark(BPMN_MODEL_NS, "sequenceFlow")
        task_tag = clark(BPMN_MODEL_NS, "task")
        flow_container_names = {
            "adHocSubProcess",
            "process",
            "subProcess",
            "transaction",
        }
        effective_types = self._effective_types(root)
        parent_by_element = {
            child: parent
            for parent in root.iter()
            for child in parent
            if isinstance(child.tag, str)
        }

        def container_for(element: etree._Element) -> etree._Element | None:
            current = parent_by_element.get(element)
            while current is not None:
                if split_clark(current.tag)[1] in flow_container_names:
                    return current
                current = parent_by_element.get(current)
            return None

        def new_task(container: etree._Element, label: str) -> etree._Element:
            task = etree.Element(task_tag)
            task.set("id", self._next_id(label))
            container.append(task)
            return task

        for flow in tuple(root.iter(sequence_flow_tag)):
            if flow.get("id") in {"Flow1", "Flow2"}:
                continue
            container = container_for(flow)
            if container is None:
                continue
            source = new_task(container, "sequence_source_companion")
            target = new_task(container, "sequence_target_companion")
            flow.set("sourceRef", source.get("id") or "")
            flow.set("targetRef", target.get("id") or "")
            container_type = effective_types.get(container)
            if container_type is not None:
                self._sort_children_for_type(container, container_type)

        # A default reference is legal only when it names an outgoing
        # SequenceFlow whose source is the owning Activity/Gateway.
        for owner in tuple(root.iter()):
            if not isinstance(owner.tag, str) or not owner.get("default"):
                continue
            if owner.get("default") not in {
                "bpmn:EvidenceReference",
                "Definitions_Evidence",
                "EvidenceReference",
                "Flow1",
            }:
                continue
            owner_id = owner.get("id")
            container = container_for(owner)
            if not owner_id or container is None:
                continue
            target = new_task(container, "default_target_companion")
            flow = etree.Element(sequence_flow_tag)
            flow.set("id", self._next_id("default_sequence_companion"))
            flow.set("sourceRef", owner_id)
            flow.set("targetRef", target.get("id") or "")
            container.append(flow)
            owner.set("default", flow.get("id") or "")
            container_type = effective_types.get(container)
            if container_type is not None:
                self._sort_children_for_type(container, container_type)

    def _add_flow_node_reference_companions(
        self,
        root: etree._Element,
    ) -> None:
        """Bind each ``incoming``/``outgoing`` child to its exact owner.

        QName/IDREF assignability alone is insufficient for FlowNode
        references: BPMN semantics require the named SequenceFlow to target
        the owner for ``incoming`` and source from it for ``outgoing``.  This
        fixture-only graph completion keeps those endpoint constraints exact;
        concrete event restrictions remain visible to the production
        validator instead of being hidden by a mismatched generic Flow1.
        """

        incoming_tag = clark(BPMN_MODEL_NS, "incoming")
        outgoing_tag = clark(BPMN_MODEL_NS, "outgoing")
        sequence_flow_tag = clark(BPMN_MODEL_NS, "sequenceFlow")
        task_tag = clark(BPMN_MODEL_NS, "task")
        receive_task_tag = clark(BPMN_MODEL_NS, "receiveTask")
        flow_container_names = {
            "adHocSubProcess",
            "process",
            "subProcess",
            "transaction",
        }
        effective_types = self._effective_types(root)
        parent_by_element = {
            child: parent
            for parent in root.iter()
            for child in parent
            if isinstance(child.tag, str)
        }

        def container_for(element: etree._Element) -> etree._Element | None:
            current = parent_by_element.get(element)
            while current is not None:
                if split_clark(current.tag)[1] in flow_container_names:
                    return current
                current = parent_by_element.get(current)
            return None

        for owner in tuple(root.iter()):
            if not isinstance(owner.tag, str):
                continue
            references = (
                *(("incoming", item) for item in owner.findall(incoming_tag)),
                *(("outgoing", item) for item in owner.findall(outgoing_tag)),
            )
            if not references:
                continue
            owner_id = owner.get("id")
            container = container_for(owner)
            if not owner_id or container is None:
                continue
            for direction, reference in references:
                companion_tag = (
                    receive_task_tag
                    if (
                        direction == "outgoing"
                        and split_clark(owner.tag)[1] == "eventBasedGateway"
                    )
                    else task_tag
                )
                companion = etree.Element(companion_tag)
                companion.set(
                    "id",
                    self._next_id(f"{direction}_flow_node_companion"),
                )
                flow = etree.Element(sequence_flow_tag)
                flow_id = self._next_id(f"{direction}_sequence_companion")
                flow.set("id", flow_id)
                if direction == "incoming":
                    flow.set("sourceRef", companion.get("id") or "")
                    flow.set("targetRef", owner_id)
                else:
                    flow.set("sourceRef", owner_id)
                    flow.set("targetRef", companion.get("id") or "")
                reference.text = flow_id
                container.extend((companion, flow))
            container_type = effective_types.get(container)
            if container_type is not None:
                self._sort_children_for_type(container, container_type)

    def _effective_types(
        self,
        root: etree._Element,
    ) -> Mapping[etree._Element, str]:
        values: dict[etree._Element, str] = {}
        root_type = self.registry.element_type(root.tag)
        if root_type is None:
            return values

        def expanded_xsi_type(
            element: etree._Element,
            declared: str | None,
        ) -> str | None:
            raw = element.get(clark(XSI_NS, "type"))
            if not raw:
                return declared
            if ":" in raw:
                prefix, local_name = raw.split(":", 1)
                namespace = element.nsmap.get(prefix)
            else:
                local_name = raw
                namespace = element.nsmap.get(None)
            if not namespace:
                return declared
            candidate = clark(str(namespace), local_name)
            return candidate if candidate in self.registry.types else declared

        def visit(element: etree._Element, type_qname: str) -> None:
            effective = expanded_xsi_type(element, type_qname) or type_qname
            values[element] = effective
            for child in element:
                if not isinstance(child.tag, str):
                    continue
                resolved = self.registry.resolve_child(
                    parent_type_qname=effective,
                    child_element_qname=child.tag,
                )
                if resolved is not None and resolved.type_qname is not None:
                    visit(child, resolved.type_qname)

        visit(root, root_type)
        return values

    def _assert_no_excluded_companion_graph(
        self,
        root: etree._Element,
    ) -> None:
        """Fail if any emitted semantic node enters an excluded capability.

        The invariant covers the complete merged witness, including required
        children, derived-type fallbacks, and reference/DI companions.  It is
        intentionally stricter than checking only the exact target row.
        """

        effective_types = self._effective_types(root)
        parent_by_element = {
            child: parent
            for parent in root.iter()
            for child in parent
            if isinstance(child.tag, str)
        }
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            namespace, _local_name = split_clark(element.tag)
            standard_element = namespace in {
                BPMN_MODEL_NS,
                BPMN_DI_NS,
                OMG_DC_NS,
                OMG_DI_NS,
            }
            element_classification = self._global_classifications.get(
                element.tag,
            )
            if self._classification_is_excluded(element_classification):
                raise ValueError(
                    "fixture_excluded_companion_element:"
                    f"{element.tag}:{element_classification}"
                )
            effective_type = effective_types.get(element)
            if (
                effective_type in self.registry.types
                and effective_type not in self._type_classifications
            ):
                raise ValueError(
                    "fixture_unclassified_companion_type:"
                    f"{effective_type}"
                )
            if self._type_is_excluded(effective_type):
                classifications = tuple(sorted(
                    self._type_classifications.get(effective_type or "", ()),
                ))
                raise ValueError(
                    "fixture_excluded_companion_type:"
                    f"{effective_type}:{classifications!r}"
                )
            parent = parent_by_element.get(element)
            parent_type = effective_types.get(parent) if parent is not None else None
            if parent_type is None:
                continue
            resolved = self.registry.resolve_child(
                parent_type_qname=parent_type,
                child_element_qname=element.tag,
            )
            if resolved is None or resolved.effective_placement is None:
                # Foreign wildcard payloads and extension elements do not have
                # a BPMN placement classification and cannot select an
                # excluded BPMN family by themselves.
                if standard_element:
                    raise ValueError(
                        "fixture_unclassified_companion_placement:"
                        f"{parent_type}:{element.tag}"
                    )
                continue
            placement = resolved.effective_placement
            placement_classification = self._placement_classifications.get((
                parent_type,
                element.tag,
                placement.compositor_path,
            ))
            if placement_classification is None:
                raise ValueError(
                    "fixture_unclassified_companion_placement:"
                    f"{parent_type}:{element.tag}:"
                    f"{placement.compositor_path!r}"
                )
            if self._classification_is_excluded(placement_classification):
                raise ValueError(
                    "fixture_excluded_companion_placement:"
                    f"{parent_type}:{element.tag}:"
                    f"{placement.compositor_path!r}:"
                    f"{placement_classification}"
                )

    def _reference_target_assignable(
        self,
        candidate_type: str,
        allowed_types: tuple[str, ...],
        forbidden_types: tuple[str, ...],
        *,
        allow_derived_types: bool,
    ) -> bool:
        lineage: set[str] = set()
        current: str | None = candidate_type
        while current and current in self.registry.types and current not in lineage:
            lineage.add(current)
            current = self.registry.types[current].base_type_qname
        if lineage & set(forbidden_types):
            return False
        if not allowed_types:
            return False
        if allow_derived_types:
            return bool(lineage & set(allowed_types))
        return candidate_type in allowed_types

    def _synthesize_reference_target(
        self,
        root: etree._Element,
        *,
        allowed_types: tuple[str, ...],
        forbidden_types: tuple[str, ...],
        allow_derived_types: bool,
    ) -> str | None:
        """Add the shortest legal same-document target for one exact site.

        Target selection comes from the pinned XSD's Definitions reachability
        graph, not from a hand-maintained QName catalogue.  The selected type
        must be concrete, assignable under the reference-site rule, and end in
        a non-excluded Process Modeling placement.  The resulting mini-tree is
        built by the same required-particle emitter and merged into either the
        core Process or Definitions root.
        """

        if not allowed_types:
            return None
        paths = minimal_owner_paths()
        candidates: list[tuple[int, str, tuple[SchemaAncestorStep, ...]]] = []
        for candidate_type, path in paths.items():
            definition = self.registry.types.get(candidate_type)
            if definition is None or definition.abstract or not path:
                continue
            if not self._reference_target_assignable(
                candidate_type,
                allowed_types,
                forbidden_types,
                allow_derived_types=allow_derived_types,
            ):
                continue
            final_element = path[-1].element_qname
            if self._global_classifications.get(final_element) in {
                "excluded_choreography",
                "excluded_execution",
            }:
                continue
            candidates.append((len(path), candidate_type, path))
        if not candidates:
            return None
        _depth, target_type, path = min(candidates)
        root_qname = clark(BPMN_MODEL_NS, "definitions")
        root_type = self.registry.element_type(root_qname)
        if root_type is None:  # pragma: no cover - schema invariant.
            return None
        companion_root = self._build_element(
            element_qname=root_qname,
            type_qname=root_type,
            remaining_steps=path,
            stack=(),
            root=True,
            on_target_path=False,
        )
        companion_types = self._effective_types(companion_root)
        target = next(
            (
                element
                for element, effective_type in companion_types.items()
                if effective_type == target_type and element.get("id")
            ),
            None,
        )
        if target is None:
            return None
        target_id = target.get("id")
        process_tag = clark(BPMN_MODEL_NS, "process")
        collaboration_tag = clark(BPMN_MODEL_NS, "collaboration")
        diagram_tag = clark(BPMN_DI_NS, "BPMNDiagram")
        core_process = root.find(process_tag)
        core_process_type = self.registry.element_type(process_tag)
        collaboration_base_type = self.registry.element_type(collaboration_tag)
        for child in list(companion_root):
            companion_root.remove(child)
            if child.tag == process_tag and core_process is not None:
                for process_child in list(child):
                    child.remove(process_child)
                    core_process.append(process_child)
                continue
            child_type = self.registry.element_type(child.tag)
            existing_collaboration = next(
                (
                    existing
                    for existing in root
                    if isinstance(existing.tag, str)
                    and collaboration_base_type is not None
                    and _is_derived_type(
                        self.registry.element_type(existing.tag),
                        collaboration_base_type,
                    )
                ),
                None,
            )
            if (
                existing_collaboration is not None
                and collaboration_base_type is not None
                and _is_derived_type(child_type, collaboration_base_type)
            ):
                for collaboration_child in list(child):
                    child.remove(collaboration_child)
                    existing_collaboration.append(collaboration_child)
                existing_type = self.registry.element_type(
                    existing_collaboration.tag,
                )
                if existing_type is not None:
                    self._sort_children_for_type(
                        existing_collaboration,
                        existing_type,
                    )
                continue
            diagram_index = next(
                (
                    index
                    for index, existing in enumerate(root)
                    if existing.tag == diagram_tag
                ),
                len(root),
            )
            root.insert(diagram_index, child)
        if core_process is not None and core_process_type is not None:
            self._sort_children_for_type(core_process, core_process_type)
        return target_id

    def _repair_local_references(self, root: etree._Element) -> None:
        """Retarget schema-generated references to compatible scaffold IDs.

        This is intentionally bounded to already-present elements.  Missing
        participant/resource/item-aware companion graphs remain explicit
        production blockers instead of being papered over with arbitrary IDs.
        """

        sites = {
            (item.owner_type_qname, item.kind, item.field_qname): item
            for item in reference_site_manifest().sites
        }

        def site_for(owner_type: str, kind: str, field_qname: str):
            current: str | None = owner_type
            seen: set[str] = set()
            while current and current not in seen:
                seen.add(current)
                site = sites.get((current, kind, field_qname))
                if site is not None:
                    return site
                definition = self.registry.types.get(current)
                current = (
                    definition.base_type_qname
                    if definition is not None else None
                )
            return None

        def target_for(
            site,
            field_local_name: str,
            candidates: tuple[tuple[str, str], ...],
        ) -> str | None:
            preferred = {
                "attachedToRef": "Task",
                "default": "Flow1",
                "incoming": "Flow1",
                "outgoing": "Flow1",
                "processRef": "Process",
                "sourceRef": "Start",
                "targetRef": "End",
            }.get(field_local_name)
            compatible = [
                xml_id
                for xml_id, candidate_type in candidates
                if self._reference_target_assignable(
                    candidate_type,
                    site.target_rule.allowed_type_qnames,
                    site.target_rule.forbidden_type_qnames,
                    allow_derived_types=site.target_rule.allow_derived_types,
                )
            ]
            if preferred in compatible:
                return preferred
            return compatible[0] if compatible else None

        placeholders = {
            "bpmn:EvidenceReference",
            "Definitions_Evidence",
            "EvidenceReference",
        }
        # Each iteration may add one schema-derived companion graph.  Restart
        # after insertion so every site's effective owner type and candidate
        # index are independently recomputed from the resulting document.
        for _iteration in range(128):
            effective_types = self._effective_types(root)
            candidates = tuple(sorted(
                (
                    element.get("id") or "",
                    type_qname,
                )
                for element, type_qname in effective_types.items()
                if element.get("id")
            ))
            synthesized = False
            for element, owner_type in effective_types.items():
                if split_clark(owner_type)[0] != BPMN_MODEL_NS:
                    continue
                pending: list[tuple[str, str, etree._Element | None]] = []
                for attribute_qname in tuple(element.attrib):
                    if element.get(attribute_qname) in placeholders:
                        pending.append(("attribute", attribute_qname, None))
                for child in element:
                    if (
                        isinstance(child.tag, str)
                        and (child.text or "").strip() in placeholders
                    ):
                        pending.append(("child_element", child.tag, child))
                for kind, field_qname, child in pending:
                    site = site_for(owner_type, kind, field_qname)
                    if site is None:
                        continue
                    target = target_for(
                        site,
                        split_clark(field_qname)[1],
                        candidates,
                    )
                    if target is None:
                        rule = site.target_rule
                        target = self._synthesize_reference_target(
                            root,
                            allowed_types=rule.allowed_type_qnames,
                            forbidden_types=rule.forbidden_type_qnames,
                            allow_derived_types=rule.allow_derived_types,
                        )
                        if target is not None:
                            synthesized = True
                    if target is None:
                        continue
                    if kind == "attribute":
                        element.set(field_qname, target)
                    elif child is not None:
                        child.text = target
                    if synthesized:
                        break
                if synthesized:
                    break
            if not synthesized:
                return
        raise ValueError("fixture_reference_companion_iteration_limit")

    def _add_missing_di(
        self,
        root: etree._Element,
        plane: etree._Element,
    ) -> None:
        shape_tag = clark(BPMN_DI_NS, "BPMNShape")
        edge_tag = clark(BPMN_DI_NS, "BPMNEdge")
        bounds_tag = clark(OMG_DC_NS, "Bounds")
        waypoint_tag = clark(OMG_DI_NS, "waypoint")
        represented = {
            item.get("bpmnElement")
            for item in plane
            if item.tag in {shape_tag, edge_tag}
        }
        edge_names = {
            "association",
            "conversationLink",
            "dataInputAssociation",
            "dataOutputAssociation",
            "messageFlow",
            "sequenceFlow",
        }
        visible_shape_names = {
            "participant", "lane",
            "startEvent", "endEvent", "intermediateCatchEvent",
            "intermediateThrowEvent", "boundaryEvent",
            "task", "userTask", "serviceTask", "manualTask", "scriptTask",
            "businessRuleTask", "sendTask", "receiveTask",
            "subProcess", "adHocSubProcess", "transaction", "callActivity",
            "exclusiveGateway", "parallelGateway", "inclusiveGateway",
            "eventBasedGateway", "complexGateway",
            "dataObjectReference", "dataStoreReference", "dataInput",
            "dataOutput", "textAnnotation", "group",
            "conversation", "subConversation", "callConversation",
        }
        semantic_by_id = {
            element.get("id"): element
            for element in root.iter()
            if isinstance(element.tag, str) and element.get("id")
        }
        flow_node_companion_owners: dict[str, tuple[str, str]] = {}
        for flow in root.iter(clark(BPMN_MODEL_NS, "sequenceFlow")):
            flow_id = flow.get("id") or ""
            if flow_id.startswith("Evidence_incoming_sequence_companion_"):
                companion_id = flow.get("sourceRef")
                owner_id = flow.get("targetRef")
                direction = "incoming"
            elif flow_id.startswith("Evidence_outgoing_sequence_companion_"):
                companion_id = flow.get("targetRef")
                owner_id = flow.get("sourceRef")
                direction = "outgoing"
            else:
                continue
            if companion_id and owner_id:
                flow_node_companion_owners[companion_id] = (
                    direction,
                    owner_id,
                )
        plane_target = semantic_by_id.get(plane.get("bpmnElement"))
        process_scope: set[etree._Element] = set()
        if plane_target is not None:
            process_scope.update(plane_target.iter())
            if split_clark(plane_target.tag)[1] == "collaboration":
                for participant in plane_target.findall(
                    clark(BPMN_MODEL_NS, "participant"),
                ):
                    process = semantic_by_id.get(participant.get("processRef"))
                    if process is not None:
                        process_scope.update(process.iter())

        def bounds_values(shape: etree._Element) -> tuple[float, float, float, float] | None:
            bounds = shape.find(bounds_tag)
            if bounds is None:
                return None
            try:
                return tuple(
                    float(bounds.get(name, ""))
                    for name in ("x", "y", "width", "height")
                )  # type: ignore[return-value]
            except ValueError:
                return None

        shape_bounds = {
            shape.get("bpmnElement"): values
            for shape in plane.findall(shape_tag)
            if shape.get("bpmnElement")
            and (values := bounds_values(shape)) is not None
        }
        parent_by_element = {
            child: parent
            for parent in root.iter()
            for child in parent
            if isinstance(child.tag, str)
        }
        linked_process_id = next(
            (
                item.get("processRef")
                for item in process_scope
                if isinstance(item.tag, str)
                and split_clark(item.tag)[1] == "participant"
                and item.get("processRef")
            ),
            None,
        )
        participant_index = conversation_index = 0
        container_next_x: dict[str, float] = {}
        # Leave a full companion slot after the immutable core fixture.  Exact
        # incoming FlowNode witnesses can then sit left of their owner without
        # overlapping the core EndEvent.
        x = 820.0
        # Shapes precede new edges so route endpoints can be derived from the
        # final semantic bounds rather than arbitrary points.
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            xml_id = element.get("id")
            if not xml_id or xml_id in represented:
                continue
            namespace, local_name = split_clark(element.tag)
            if namespace != BPMN_MODEL_NS:
                continue
            if element not in process_scope:
                # A Collaboration requires its own plane.  Adding its shapes
                # to the core Process plane would manufacture an invalid DI
                # context and obscure the true production blocker.
                continue
            if local_name in edge_names:
                continue
            if local_name in visible_shape_names:
                shape = etree.SubElement(plane, shape_tag)
                shape.set("id", self._next_id(f"shape_{local_name}"))
                shape.set("bpmnElement", xml_id)
                if local_name in {
                    "subProcess", "adHocSubProcess", "transaction",
                }:
                    shape.set("isExpanded", "true")
                geometry: tuple[float, float, float, float]
                companion_owner = flow_node_companion_owners.get(xml_id)
                owner_bounds = (
                    shape_bounds.get(companion_owner[1])
                    if companion_owner is not None else None
                )
                if companion_owner is not None and owner_bounds is not None:
                    direction, _owner_id = companion_owner
                    owner_x, owner_y, owner_width, _owner_height = owner_bounds
                    geometry = (
                        owner_x - 220.0
                        if direction == "incoming"
                        else owner_x + owner_width + 120.0,
                        owner_y,
                        100.0,
                        80.0,
                    )
                elif local_name == "participant":
                    participant_index += 1
                    if element.get("processRef") == linked_process_id:
                        geometry = (20.0, 20.0, 20_000.0, 10_000.0)
                    else:
                        geometry = (
                            22_000.0,
                            20.0 + (participant_index - 1) * 700.0,
                            1_600.0,
                            600.0,
                        )
                elif local_name in {
                    "conversation", "subConversation", "callConversation",
                }:
                    geometry = (
                        21_000.0,
                        300.0 + conversation_index * 160.0,
                        100.0,
                        80.0,
                    )
                    conversation_index += 1
                elif local_name == "boundaryEvent":
                    attached = element.get("attachedToRef")
                    activity = shape_bounds.get(attached)
                    if activity is not None:
                        activity_x, activity_y, activity_width, activity_height = activity
                        width = height = 36.0
                        geometry = (
                            activity_x + activity_width / 2.0 - width / 2.0,
                            activity_y + activity_height - height / 2.0,
                            width,
                            height,
                        )
                    else:
                        geometry = (x, 300.0, 36.0, 36.0)
                elif local_name == "lane":
                    referenced_bounds = [
                        shape_bounds[value]
                        for reference in element.findall(
                            clark(BPMN_MODEL_NS, "flowNodeRef"),
                        )
                        if (value := (reference.text or "").strip()) in shape_bounds
                    ]
                    semantic_parent = parent_by_element.get(element)
                    containing_bounds: tuple[float, float, float, float] | None = None
                    while semantic_parent is not None:
                        parent_id = semantic_parent.get("id")
                        if parent_id in shape_bounds:
                            containing_bounds = shape_bounds[parent_id]
                            break
                        semantic_parent = parent_by_element.get(semantic_parent)
                    if containing_bounds is not None:
                        parent_x, parent_y, parent_width, parent_height = containing_bounds
                        geometry = (
                            parent_x + 30.0,
                            parent_y + 50.0,
                            max(100.0, parent_width - 60.0),
                            max(80.0, parent_height - 80.0),
                        )
                    elif referenced_bounds:
                        left = min(item[0] for item in referenced_bounds)
                        top = min(item[1] for item in referenced_bounds)
                        right = max(item[0] + item[2] for item in referenced_bounds)
                        bottom = max(item[1] + item[3] for item in referenced_bounds)
                        geometry = (
                            left - 40.0,
                            top - 50.0,
                            right - left + 80.0,
                            bottom - top + 100.0,
                        )
                    else:
                        geometry = (x, 300.0, 2_400.0, 800.0)
                        x += geometry[2] + 120.0
                else:
                    parent = parent_by_element.get(element)
                    parent_bounds: tuple[float, float, float, float] | None = None
                    parent_container_id: str | None = None
                    while parent is not None:
                        parent_id = parent.get("id")
                        parent_local_name = split_clark(parent.tag)[1]
                        if (
                            parent_id in shape_bounds
                            and parent_local_name in {
                                "adHocSubProcess",
                                "lane",
                                "participant",
                                "subProcess",
                                "transaction",
                            }
                        ):
                            parent_bounds = shape_bounds[parent_id]
                            parent_container_id = parent_id
                            break
                        parent = parent_by_element.get(parent)
                    width = (
                        6_000.0 if local_name in {
                            "subProcess", "adHocSubProcess", "transaction", "lane",
                        } else 100.0
                    )
                    height = (
                        1_400.0 if local_name in {
                            "subProcess", "adHocSubProcess", "transaction", "lane",
                        } else 80.0
                    )
                    if parent_bounds is not None:
                        parent_x, parent_y, _parent_width, _parent_height = parent_bounds
                        child_x = container_next_x.get(
                            parent_container_id or "",
                            parent_x + 400.0,
                        )
                        geometry = (
                            child_x,
                            parent_y + 120.0,
                            width,
                            height,
                        )
                        container_next_x[parent_container_id or ""] = (
                            child_x + width + 120.0
                        )
                    else:
                        geometry = (
                            x,
                            300.0,
                            8_000.0 if local_name in {
                                "subProcess", "adHocSubProcess", "transaction", "lane",
                            } else width,
                            2_000.0 if local_name in {
                                "subProcess", "adHocSubProcess", "transaction", "lane",
                            } else height,
                        )
                        x += geometry[2] + 120.0
                bounds = etree.SubElement(shape, bounds_tag)
                for name, value in zip(
                    ("x", "y", "width", "height"),
                    geometry,
                    strict=True,
                ):
                    bounds.set(name, str(value))
                shape_bounds[xml_id] = geometry
            else:
                continue
            represented.add(xml_id)

        def route_endpoints(
            source: tuple[float, float, float, float],
            target: tuple[float, float, float, float],
        ) -> tuple[tuple[float, float], ...]:
            source_x, source_y, source_width, source_height = source
            target_x, target_y, target_width, target_height = target
            source_centre = (source_x + source_width / 2.0, source_y + source_height / 2.0)
            target_centre = (target_x + target_width / 2.0, target_y + target_height / 2.0)
            if source_centre[0] <= target_centre[0]:
                start = (source_x + source_width, source_centre[1])
                end = (target_x, target_centre[1])
            else:
                start = (source_x, source_centre[1])
                end = (target_x + target_width, target_centre[1])
            if abs(start[1] - end[1]) <= 0.01:
                return (start, end)
            middle_x = (start[0] + end[0]) / 2.0
            return (start, (middle_x, start[1]), (middle_x, end[1]), end)

        data_association_index = 0
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            xml_id = element.get("id")
            if not xml_id or xml_id in represented or element not in process_scope:
                continue
            namespace, local_name = split_clark(element.tag)
            if namespace != BPMN_MODEL_NS or local_name not in edge_names:
                continue
            source_ref = element.get("sourceRef")
            target_ref = element.get("targetRef")
            if local_name in {
                "dataInputAssociation",
                "dataOutputAssociation",
            }:
                source_child = element.find(clark(BPMN_MODEL_NS, "sourceRef"))
                target_child = element.find(clark(BPMN_MODEL_NS, "targetRef"))
                source_ref = (
                    (source_child.text or "").strip()
                    if source_child is not None else None
                )
                target_ref = (
                    (target_child.text or "").strip()
                    if target_child is not None else None
                )
            source = shape_bounds.get(source_ref)
            target = shape_bounds.get(target_ref)
            edge = etree.SubElement(plane, edge_tag)
            edge.set("id", self._next_id(f"edge_{local_name}"))
            edge.set("bpmnElement", xml_id)
            if (
                local_name in {
                    "dataInputAssociation",
                    "dataOutputAssociation",
                }
                and source is not None
                and target is not None
            ):
                source_x, source_y, source_width, source_height = source
                target_x, target_y, target_width, target_height = target
                band_y = max(
                    source_y + source_height,
                    target_y + target_height,
                ) + 120.0 + data_association_index * 100.0
                if data_association_index % 2 == 0:
                    start = (source_x, source_y + source_height / 2.0)
                    source_stub = (source_x - 50.0, start[1])
                    end = (
                        target_x + target_width / 2.0,
                        target_y + target_height,
                    )
                    points = (
                        start,
                        source_stub,
                        (source_stub[0], band_y),
                        (end[0], band_y),
                        end,
                    )
                else:
                    start = (
                        source_x + source_width / 2.0,
                        source_y,
                    )
                    band_y = min(source_y, target_y) - (
                        100.0 + data_association_index * 50.0
                    )
                    end = (
                        target_x + target_width,
                        target_y + target_height / 2.0,
                    )
                    target_stub = (target_x + target_width + 50.0, end[1])
                    points = (
                        start,
                        (start[0], band_y),
                        (target_stub[0], band_y),
                        target_stub,
                        end,
                    )
                data_association_index += 1
            else:
                points = (
                    route_endpoints(source, target)
                    if source is not None and target is not None
                    else ((x, 420.0), (x + 80.0, 420.0))
                )
            for point_x, point_y in points:
                point = etree.SubElement(edge, waypoint_tag)
                point.set("x", str(point_x))
                point.set("y", str(point_y))
            represented.add(xml_id)
            x += 120.0

    def build(self) -> bytes:
        steps = list(self.plan.ancestor_steps)
        if self.plan.row_kind in {"global_element", "element_placement"}:
            if self.plan.target_element_step is None:
                raise ValueError("target_element_step_missing")
            steps.append(self.plan.target_element_step)
        root_qname = clark(BPMN_MODEL_NS, "definitions")
        root_type = self.registry.element_type(root_qname)
        if root_type is None:
            raise ValueError("definitions_type_missing")
        root = self._build_element(
            element_qname=root_qname,
            type_qname=root_type,
            remaining_steps=tuple(steps),
            stack=(),
            root=True,
        )
        root = self._merge_core_scaffold(root)
        self._assert_no_excluded_companion_graph(root)
        return etree.tostring(
            root,
            xml_declaration=True,
            encoding="UTF-8",
            pretty_print=False,
        )


def _diagnostic_cause(messages: tuple[str, ...]) -> str:
    value = " ".join(messages).lower()
    if "missing child element" in value or "expected is" in value:
        return "fixture_missing_required_child_companion"
    if "attribute" in value and "required" in value:
        return "fixture_missing_required_attribute_companion"
    if "not expected" in value or "content is not complete" in value:
        return "fixture_particle_order_or_choice_conflict"
    if "not a valid value" in value or "facet" in value:
        return "fixture_datatype_value_synthesis_rejected"
    if "idref" in value or "qname" in value:
        return "fixture_reference_target_graph_incomplete"
    return "pinned_xsd_rejected_synthesized_source"


def emit_exact_schema_fixture(
    plan: SchemaFixtureSynthesisPlan,
) -> ExactSchemaFixtureEmission:
    """Emit and XSD-check one exact candidate without claiming coverage."""

    if plan.disposition != "addressable_schema_probe_candidate":
        raise ValueError(
            "Only addressable_schema_probe_candidate rows may be emitted"
        )
    compositor = next(
        (
            item for item in capability_manifest().compositors
            if item.evidence.evidence_id == plan.evidence_id
        ),
        None,
    )
    variant_positions: tuple[tuple[int, ...], ...] = ((),)
    if compositor is not None:
        variant_positions = (
            (tuple(branch.position for branch in compositor.branches),)
            if compositor.kind != "choice"
            else tuple((branch.position,) for branch in compositor.branches)
        )
    try:
        sources = tuple(
            _FixtureBuilder(
                plan,
                compositor_branch_positions=positions,
            ).build()
            for positions in variant_positions
        )
    except (AssertionError, ValueError) as error:
        message = str(error)
        blocker = message.split(":", 1)[0]
        return ExactSchemaFixtureEmission(
            evidence_id=plan.evidence_id,
            row_kind=plan.row_kind,
            state="emission_blocked",
            source_xml_variants=(),
            source_sha256_variants=(),
            target_occurrence_facets=(),
            blocker_codes=(blocker,),
            diagnostic_messages=(message,),
            diagnostic_sha256=_sha256((message,)),
        )

    findings_by_variant = tuple(
        PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(source)
        for source in sources
    )
    messages = tuple(
        item.message
        for findings in findings_by_variant
        for item in findings
    )
    if messages:
        blocker = _diagnostic_cause(messages)
        return ExactSchemaFixtureEmission(
            evidence_id=plan.evidence_id,
            row_kind=plan.row_kind,
            state="xsd_invalid",
            source_xml_variants=sources,
            source_sha256_variants=tuple(_sha256(source) for source in sources),
            target_occurrence_facets=(),
            blocker_codes=(blocker,),
            diagnostic_messages=messages,
            diagnostic_sha256=_sha256(messages),
        )

    traces = tuple(trace_bpmn_capability_occurrences(source) for source in sources)
    facets = tuple(sorted({
        facet for trace in traces for facet in trace.facets(plan.evidence_id)
    }))
    expected_facets = (
        {
            f"branch_exercised:{branch.branch_id}"
            for branch in compositor.branches
        }
        if compositor is not None else set()
    )
    bound = bool(facets) and (
        not expected_facets or expected_facets <= set(facets)
    )
    return ExactSchemaFixtureEmission(
        evidence_id=plan.evidence_id,
        row_kind=plan.row_kind,
        state=(
            "xsd_valid_target_bound" if bound else "xsd_valid_target_unbound"
        ),
        source_xml_variants=sources,
        source_sha256_variants=tuple(_sha256(source) for source in sources),
        target_occurrence_facets=facets,
        blocker_codes=(() if bound else ("target_occurrence_not_bound",)),
        diagnostic_messages=(),
        diagnostic_sha256=_sha256(()),
    )


@lru_cache(maxsize=1)
def schema_fixture_emission_inventory() -> SchemaFixtureEmissionInventory:
    """Execute emission/XSD/token binding for every addressable schema plan."""

    synthesis = schema_fixture_synthesis_inventory()
    candidates = tuple(
        plan for plan in synthesis.plans
        if plan.disposition == "addressable_schema_probe_candidate"
    )
    emissions = tuple(emit_exact_schema_fixture(plan) for plan in candidates)
    state_counts = dict(sorted(Counter(item.state for item in emissions).items()))
    blocker_counts = dict(sorted(Counter(
        blocker for item in emissions for blocker in item.blocker_codes
    ).items()))
    payload = {
        "synthesis_inventory_sha256": synthesis.inventory_sha256,
        "candidate_rows": len(candidates),
        "state_counts": state_counts,
        "blocker_counts": blocker_counts,
        "emissions": [
            {
                **asdict(item),
                # The exact content is committed through its digest.  Keeping
                # Hundreds of XML blobs stay out of the inventory fingerprint, bounding
                # memory/serialization cost.
                "source_xml_variants": (),
            }
            for item in emissions
        ],
    }
    return SchemaFixtureEmissionInventory(
        synthesis_inventory_sha256=synthesis.inventory_sha256,
        candidate_rows=len(candidates),
        xsd_valid_target_bound_rows=state_counts.get(
            "xsd_valid_target_bound", 0,
        ),
        xsd_valid_target_unbound_rows=state_counts.get(
            "xsd_valid_target_unbound", 0,
        ),
        xsd_invalid_rows=state_counts.get("xsd_invalid", 0),
        emission_blocked_rows=state_counts.get("emission_blocked", 0),
        state_counts=state_counts,
        blocker_counts=blocker_counts,
        emissions=emissions,
        inventory_sha256=_sha256(payload),
    )
