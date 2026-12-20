"""Immutable, cursor-addressed BPMN release projection for client applications."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from .models import ProjectVersion


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def release_event_payload(entry: dict[str, Any], event_type: str) -> dict[str, Any]:
    """Return an immutable event envelope with a digest covering event meaning."""

    payload = {
        **entry,
        "event_type": event_type,
        "release_status": event_type,
    }
    payload.pop("content_sha256", None)
    payload["content_sha256"] = "sha256:" + hashlib.sha256(_canonical_bytes(payload)).hexdigest()
    return payload


def process_release_entries(
    version: ProjectVersion,
    state: dict[str, Any],
    *,
    review_ids: list[str] | None = None,
    definition_pin_by_identity: dict[str, dict[str, Any]] | None = None,
    include_canonical_reports: bool = False,
) -> list[dict[str, Any]]:
    """Project one released ProjectVersion into deterministic BPMN feed entries."""

    sections = state.get("sections", {}) if isinstance(state, dict) else {}
    definitions = sections.get("bpmn_definitions", {}) if isinstance(sections, dict) else {}
    objects = sections.get("model_objects", {}) if isinstance(sections, dict) else {}
    if not isinstance(definitions, dict) or not isinstance(objects, dict):
        return []
    rows: list[dict[str, Any]] = []
    for definition_id, raw in sorted(definitions.items()):
        if not isinstance(raw, dict):
            continue
        xml = raw.get("canonical_xml")
        semantic = raw.get("semantic_document")
        validation = raw.get("validation_report")
        if not isinstance(xml, str) or not xml or not isinstance(semantic, dict):
            continue
        if not isinstance(validation, dict):
            continue
        canonical_valid = include_canonical_reports and all(
            isinstance(validation.get(key), dict) and validation[key].get(flag) is True
            for key, flag in (
                ("post_validation", "valid"), ("xml_validation", "valid"),
                ("semantic_round_trip", "passed"), ("di_validation", "passed"),
                ("xsd_validation", "performed"),
            )
        )
        if validation.get("valid") is not True and not canonical_valid:
            continue
        validator_version = validation.get("validator_version", "unknown")
        if canonical_valid and validator_version == "unknown":
            validator_version = validation["post_validation"].get("validator_version", "unknown")
        model_object = objects.get(str(raw.get("process_model_object_id")), {})
        name = model_object.get("name") if isinstance(model_object, dict) else None
        metadata = model_object.get("metadata_values", {}) if isinstance(model_object, dict) else {}
        ownership = metadata.get("_costruct_mcp_bpmn", {}) if isinstance(metadata, dict) else {}
        process = semantic.get("process", {}) if isinstance(semantic, dict) else {}
        catalogue_binding = process.get("catalogue_binding") if isinstance(process, dict) else None
        lanes = semantic.get("lanes", []) if isinstance(semantic, dict) else []
        role_bindings = [
            {"lane_key": lane.get("key"), "actor_binding": lane.get("actor_binding")}
            for lane in lanes
            if isinstance(lane, dict) and isinstance(lane.get("actor_binding"), dict)
        ] if isinstance(lanes, list) else []
        referenced_identity_ids = {
            str(binding.get("identity_id"))
            for binding in [
                catalogue_binding,
                *[
                    role.get("actor_binding", {}).get("source_reference")
                    for role in role_bindings
                    if isinstance(role.get("actor_binding"), dict)
                ],
            ]
            if isinstance(binding, dict) and binding.get("identity_id")
        }
        referenced_application_role_keys = {
            ":".join((
                str((role["actor_binding"].get("role_release") or {}).get("release_key") or ""),
                str(application_role.get("application_key") or ""),
                str(application_role.get("role_key") or ""),
            ))
            for role in role_bindings
            if isinstance(role.get("actor_binding"), dict)
            for application_role in role["actor_binding"].get("application_roles", [])
            if isinstance(application_role, dict)
        }
        definition_revision_pins = [
            pin
            for identity_id, pin in sorted((definition_pin_by_identity or {}).items())
            if identity_id in referenced_identity_ids
            or pin.get("stable_id") in referenced_application_role_keys
        ]
        entry = {
            "schema_version": 1,
            "release_entry_id": str(
                uuid5(
                    NAMESPACE_URL,
                    f"costruct2-process-release:{version.project_id}:{version.id}:{definition_id}",
                )
            ),
            "costruct2_project_id": str(version.project_id),
            "costruct2_project_version_id": str(version.id),
            "costruct2_project_version_sequence": version.sequence,
            "costruct2_definition_id": str(definition_id),
            "source_revision": int(raw.get("revision", 0)),
            "name": str(name or "BPMN process"),
            "external_key": (
                str(ownership.get("externalKey"))
                if isinstance(ownership, dict) and ownership.get("externalKey")
                else None
            ),
            "process_xml_id": (
                str(ownership.get("processXmlId"))
                if isinstance(ownership, dict) and ownership.get("processXmlId")
                else None
            ),
            "standard_version": str(raw.get("standard_version", "2.0.2")),
            "conformance_class": str(raw.get("conformance_class", "process_modeling")),
            "canonical_xml": xml,
            "semantic_document": semantic,
            "validation_report": validation,
            "validator_version": str(validator_version),
            "release_notes": version.release_notes,
            "release_status": getattr(version, "release_status", "released"),
            "released_at": version.released_at.isoformat() if version.released_at else None,
            "review_ids": sorted(review_ids or []),
            "catalogue_binding": catalogue_binding,
            "role_bindings": role_bindings,
            "definition_revision_pins": definition_revision_pins,
            "bpmn_digest": "sha256:" + hashlib.sha256(xml.encode("utf-8")).hexdigest(),
        }
        entry["definition_revision_pins"].append({
            "source_system": "costruct",
            "definition_kind": "bpmn-process",
            "stable_id": str(definition_id),
            "revision_id": str(version.id),
            "version": str(version.sequence),
            "semantic_digest": entry["bpmn_digest"],
            "digest_contract_version": 1,
            "lifecycle": "active",
            "compatibility_decision": None,
        })
        entry["content_sha256"] = "sha256:" + hashlib.sha256(_canonical_bytes(entry)).hexdigest()
        rows.append(entry)
    return rows
