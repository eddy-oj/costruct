from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .schemas import (
    BpmnLaneSpec,
    BpmnProcessDocument,
    BpmnValidationFinding,
)


@dataclass(frozen=True, slots=True)
class BpmnNormalizationResult:
    document: BpmnProcessDocument
    inferred_lane_keys: tuple[str, ...]
    findings: tuple[BpmnValidationFinding, ...]


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return value[:48] or "owner"


def _generated_lane_key(
    *,
    prefix: str,
    pool_key: str | None,
    owner_subprocess_key: str | None,
    role: str,
    occupied: set[str],
) -> str:
    participant = pool_key or "process"
    owner = owner_subprocess_key or "root"
    raw = f"{prefix}:{_slug(participant)}:{_slug(owner)}:{_slug(role)}"
    candidate = raw[:100]
    if candidate not in occupied:
        return candidate
    digest = hashlib.sha256(f"{pool_key or ''}\0{owner_subprocess_key or ''}\0{role}".encode()).hexdigest()[:8]
    candidate = f"{raw[:91]}-{digest}"
    suffix = 2
    while candidate in occupied:
        suffix_text = f"-{suffix}"
        candidate = f"{raw[:100 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return candidate


def _fallback_key(base: str, pool_key: str | None, owner_subprocess_key: str | None, occupied: set[str]) -> str:
    if pool_key is None and owner_subprocess_key is None and base not in occupied:
        return base
    raw = f"{base}:{_slug(pool_key or 'process')}:{_slug(owner_subprocess_key or 'root')}"
    candidate = raw[:100]
    if candidate not in occupied:
        return candidate
    digest = hashlib.sha256(f"fallback\0{pool_key or ''}\0{owner_subprocess_key or ''}".encode()).hexdigest()[:8]
    return f"{raw[:91]}-{digest}"


def normalize_role_lanes(document: BpmnProcessDocument) -> BpmnNormalizationResult:
    """Resolve role ownership into explicit lanes without mutating the caller's model.

    Explicit lane assignments always win.  Configured role defaults win over
    inferred names.  Remaining roles are allocated in first-node order, making
    the result deterministic for the same semantic document.
    """

    # Lane normalization never writes authority. Clone only the mutable native
    # fields and retain the immutable graph by reference.
    normalized = document.model_copy(update={"normative_document": None}).model_copy(deep=True)
    normalized.normative_document = document.normative_document
    policy = normalized.lane_inference
    if not policy.enabled:
        return BpmnNormalizationResult(normalized, (), ())

    lanes = list(normalized.lanes)
    lane_keys = {lane.key for lane in lanes}
    occupied = {
        normalized.process.key,
        *[pool.key for pool in normalized.pools],
        *lane_keys,
        *[node.key for node in normalized.nodes],
        *[flow.key for flow in normalized.flows],
        *[message.key for message in normalized.messages],
        *[correlation.key for correlation in normalized.correlations],
        *[resource.key for resource in normalized.resources],
        *[performer.key for performer in normalized.performers],
        *[conversation.key for conversation in normalized.conversations],
        *[link.key for link in normalized.conversation_links],
        *[extension.key for extension in normalized.semantic_extensions],
        *[binding.key for binding in normalized.native_attribute_bindings],
    }
    inferred: list[str] = []

    for default in sorted(policy.defaults, key=lambda item: (item.pool_key or "", item.order, item.lane_key)):
        if default.lane_key in lane_keys:
            continue
        lanes.append(BpmnLaneSpec(
            key=default.lane_key,
            name=default.lane_name,
            pool_key=default.pool_key,
            parent_lane_key=default.parent_lane_key,
            owner_subprocess_key=default.owner_subprocess_key,
            role=default.role,
            order=default.order,
            inferred=True,
        ))
        occupied.add(default.lane_key)
        lane_keys.add(default.lane_key)
        inferred.append(default.lane_key)

    lanes_by_key = {lane.key: lane for lane in lanes}

    def lane_pool(lane: BpmnLaneSpec) -> str | None:
        cursor = lane
        seen: set[str] = set()
        while cursor.parent_lane_key and cursor.parent_lane_key not in seen:
            seen.add(cursor.key)
            parent = lanes_by_key.get(cursor.parent_lane_key)
            if parent is None:
                break
            cursor = parent
        return lane.pool_key if lane.pool_key is not None else cursor.pool_key

    def lane_owner(lane: BpmnLaneSpec) -> str | None:
        cursor = lane
        seen: set[str] = set()
        while cursor.parent_lane_key and cursor.parent_lane_key not in seen:
            seen.add(cursor.key)
            parent = lanes_by_key.get(cursor.parent_lane_key)
            if parent is None:
                break
            cursor = parent
        return cursor.owner_subprocess_key

    def role_map() -> dict[tuple[str | None, str | None, str], BpmnLaneSpec]:
        return {
            (lane_pool(lane), lane_owner(lane), lane.role.casefold()): lane
            for lane in lanes
            if lane.role
        }

    def next_order(pool_key: str | None, owner_subprocess_key: str | None) -> int:
        values = [
            lane.order for lane in lanes
            if lane_pool(lane) == pool_key and lane_owner(lane) == owner_subprocess_key
        ]
        return max(values, default=-1) + 1

    roles = role_map()
    fallback_by_scope: dict[tuple[str | None, str | None], BpmnLaneSpec] = {}
    nodes_by_key = {node.key: node for node in normalized.nodes}
    for node in normalized.nodes:
        if node.node_type == "bpmnBoundaryEvent" and node.attached_to_key:
            attached = nodes_by_key.get(node.attached_to_key)
            if attached:
                node.parent_subprocess_key = (
                    node.parent_subprocess_key
                    if node.parent_subprocess_key is not None
                    else attached.parent_subprocess_key
                )
        if node.parent_subprocess_key:
            parent = nodes_by_key.get(node.parent_subprocess_key)
            if parent:
                node.pool_key = node.pool_key if node.pool_key is not None else parent.pool_key
                node.role = node.role if node.role is not None else parent.role
        if node.lane_key:
            lane = lanes_by_key.get(node.lane_key)
            if lane and node.pool_key is None:
                node.pool_key = lane_pool(lane)
            continue

        lane: BpmnLaneSpec | None = None
        owner_subprocess_key = node.parent_subprocess_key
        if node.role:
            lane = roles.get((node.pool_key, owner_subprocess_key, node.role.casefold()))
            if lane is None:
                key = _generated_lane_key(
                    prefix=policy.key_prefix,
                    pool_key=node.pool_key,
                    owner_subprocess_key=owner_subprocess_key,
                    role=node.role,
                    occupied=occupied,
                )
                lane = BpmnLaneSpec(
                    key=key,
                    name=node.role,
                    pool_key=node.pool_key,
                    owner_subprocess_key=owner_subprocess_key,
                    role=node.role,
                    order=next_order(node.pool_key, owner_subprocess_key),
                    inferred=True,
                )
                lanes.append(lane)
                occupied.add(key)
                inferred.append(key)
                roles[(node.pool_key, owner_subprocess_key, node.role.casefold())] = lane
                lanes_by_key[key] = lane
        elif policy.include_fallback_for_unassigned:
            scope = (node.pool_key, owner_subprocess_key)
            lane = fallback_by_scope.get(scope)
            if lane is None:
                key = _fallback_key(policy.fallback_lane_key, node.pool_key, owner_subprocess_key, occupied)
                lane = BpmnLaneSpec(
                    key=key,
                    name=policy.fallback_lane_name,
                    pool_key=node.pool_key,
                    owner_subprocess_key=owner_subprocess_key,
                    role=None,
                    order=next_order(node.pool_key, owner_subprocess_key),
                    inferred=True,
                )
                lanes.append(lane)
                occupied.add(key)
                inferred.append(key)
                fallback_by_scope[scope] = lane
                lanes_by_key[key] = lane
        if lane:
            node.lane_key = lane.key
            node.pool_key = lane_pool(lane)

    normalized.lanes = sorted(
        lanes,
        key=lambda lane: (
            lane.pool_key or "", lane.owner_subprocess_key or "", lane.parent_lane_key or "", lane.order, lane.key,
        ),
    )
    findings: tuple[BpmnValidationFinding, ...] = ()
    if inferred:
        findings = (BpmnValidationFinding(
            code="lanes_inferred_from_roles",
            severity="info",
            message=f"Created {len(inferred)} deterministic lane definition(s) from role ownership/defaults.",
            element_refs=[f"lane:{key}" for key in inferred],
            suggested_fix="Persist explicit lane definitions if different participant ownership is required.",
        ),)
    return BpmnNormalizationResult(normalized, tuple(inferred), findings)
