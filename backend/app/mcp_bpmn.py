from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import json
import math
import re
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .board_revisions import BoardRevisionConflict, claim_board_revision
from .bpmn.io_service import commit_bpmn_xml_import, preview_bpmn_xml_import
from .bpmn.geometry_translation import translate_bpmn_document_geometry
from .bpmn.layout import layout_document
from .bpmn.schemas import BpmnDomainError, BpmnProcessDocument, BpmnProcessPatch
from .bpmn.service import (
    _accepted_findings_as_warnings,
    _canonical_validation_evidence,
    _load_canvas_state,
    _post_report,
    _raise_if_invalid,
    bpmn_canvas_validation_evidence,
    patch_bpmn_process,
)
from .bpmn.normative_authoring_service import _accepted_import_finding_identities
from .bpmn.normative_operations import normative_authoring_graph_sha256
from .bpmn.xml_codec import serialize_bpmn_document
from .bpmn.xml_validation import validate_bpmn_xml
from .bpmn.normative_codec import normative_import_catalog
from .bpmn.standard_import import parse_standard_bpmn_document
from .bpmn.xml_names import validate_xml_ncname
from .content_access import effective_permission
from .content_links import CONTENT_LINKS_KEY, canonicalize_content_links
from .database import SessionLocal
from .mcp_content import write_mcp_mutation
from .models import BpmnDefinition, Board, CanvasEdge, CanvasNode, ModelObject, Project, User
from .project_versions import create_project_version


MAX_MCP_BPMN_XML_BYTES = 512_000
MAX_MCP_BPMN_FINDINGS = 20
MAX_MCP_BPMN_VIEWS = 16
MAX_MCP_BPMN_MESSAGE_CHARS = 500
MAX_MCP_BPMN_GOVERNANCE_CONTROLS = 100
MAX_MCP_BPMN_CONTROL_JSON_BYTES = 32_000
MAX_MCP_BPMN_RELOCATION_MOVES = 20
MCP_BPMN_MARKER_KEY = "_costruct_mcp_bpmn"
MCP_BPMN_MARKER_VERSION = 1
MCP_GOVERNANCE_RELEASE_KEY = "_costruct_governance_release"
MCP_GOVERNANCE_RELEASE_VERSION = 1
KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
VIEW_TOKEN_PATTERN = re.compile(r"^bpmn-view-v1:[0-9a-f]{64}$")
CONTROL_KEY_PATTERN = re.compile(
    r"^[a-z][a-z0-9-]{1,39}(?:\.[a-z][a-z0-9-]{1,79}){2,4}$"
)
SEMVER_PATTERN = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_CONTROL_RISKS = {"low", "medium", "high", "critical"}
_CONTROL_STATUSES = {"draft", "active", "inactive", "deficient", "remediating"}
_CONTROL_TYPES = {"preventive", "detective"}
_CONTROL_EXECUTION_TYPES = {"manual", "automated"}
_CONTROL_TESTING_STATUSES = {"not_tested", "in_progress", "passed", "failed"}
_PARAMETER_SCHEMA_KEYS = {
    "$schema", "$id", "title", "description", "type", "additionalProperties",
    "required", "properties",
}
_PARAMETER_PROPERTY_KEYS = {
    "type", "title", "description", "enum", "const", "minimum", "maximum",
    "minLength", "maxLength", "pattern",
}
_PARAMETER_TYPES = {"integer", "number", "string", "boolean"}


def _external_key(value: Any) -> str:
    key = str(value or "").strip()
    if not KEY_PATTERN.fullmatch(key):
        raise ValueError(
            "external_key must be 1-80 characters using letters, digits, '.', '_', ':', or '-'"
        )
    return key


def _bounded_text(value: Any, maximum: int = MAX_MCP_BPMN_MESSAGE_CHARS) -> str:
    text = str(value or "")
    return text if len(text) <= maximum else f"{text[: maximum - 1]}…"


def _xml_source(value: Any) -> tuple[str, bytes]:
    if not isinstance(value, str) or not value:
        raise ValueError("xml is required and must be a UTF-8 string")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("xml must be valid UTF-8 text") from None
    if len(encoded) > MAX_MCP_BPMN_XML_BYTES:
        raise ValueError(f"xml must be at most {MAX_MCP_BPMN_XML_BYTES} UTF-8 bytes")
    return value, encoded


def _process_xml_id(value: Any) -> str:
    identifier = str(value or "").strip()
    if not identifier or len(identifier) > 200:
        raise ValueError("process_xml_id is required and must be at most 200 characters")
    try:
        return validate_xml_ncname(identifier)
    except ValueError as error:
        raise ValueError("process_xml_id must be a valid XML NCName") from error


def _diagram_xml_id(value: Any) -> str | None:
    if value in (None, ""):
        return None
    identifier = str(value).strip()
    if len(identifier) > 200:
        raise ValueError("diagram_xml_id must be at most 200 characters")
    try:
        return validate_xml_ncname(identifier)
    except ValueError as error:
        raise ValueError("diagram_xml_id must be a valid XML NCName") from error


def _placement_anchor(value: Any, *, field: str = "anchor") -> dict[str, int | float]:
    if not isinstance(value, dict) or set(value) != {"x", "y", "layer_index"}:
        raise ValueError(f"{field} must contain exactly x, y, and layer_index")
    x = value.get("x")
    y = value.get("y")
    layer_index = value.get("layer_index")
    if (
        isinstance(x, bool)
        or not isinstance(x, (int, float))
        or not math.isfinite(x)
        or abs(float(x)) > 1_000_000
    ):
        raise ValueError(f"{field}.x must be a finite coordinate from -1000000 to 1000000")
    if (
        isinstance(y, bool)
        or not isinstance(y, (int, float))
        or not math.isfinite(y)
        or abs(float(y)) > 1_000_000
    ):
        raise ValueError(f"{field}.y must be a finite coordinate from -1000000 to 1000000")
    if (
        isinstance(layer_index, bool)
        or not isinstance(layer_index, int)
        or not -1_000 <= layer_index <= 1_000
    ):
        raise ValueError(f"{field}.layer_index must be an integer from -1000 to 1000")
    return {"x": float(x), "y": float(y), "layer_index": layer_index}


def _view_token(value: Any) -> str:
    token = str(value or "").strip()
    if not VIEW_TOKEN_PATTERN.fullmatch(token):
        raise ValueError("view_token must be a view token returned by preview_canonical_bpmn_import")
    return token


def _limit(value: Any, *, field: str, default: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{field} must be an integer from 1 to {maximum}")
    return value


def _required_text(value: Any, *, field: str, maximum: int) -> str:
    text = str(value or "").strip()
    if not text or len(text) > maximum:
        raise ValueError(f"{field} is required and must be at most {maximum} characters")
    return text


def _optional_text(value: Any, *, field: str, maximum: int) -> str:
    text = str(value or "").strip()
    if len(text) > maximum:
        raise ValueError(f"{field} must be at most {maximum} characters")
    return text


def _canonical_json(value: Any, *, field: str) -> bytes:
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must contain only finite JSON values") from error
    if len(encoded) > MAX_MCP_BPMN_CONTROL_JSON_BYTES:
        raise ValueError(
            f"{field} must be at most {MAX_MCP_BPMN_CONTROL_JSON_BYTES} canonical UTF-8 bytes"
        )
    return encoded


def _rfc3339(value: Any, *, field: str) -> str:
    text = _required_text(value, field=field, maximum=40)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an RFC 3339 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset")
    return parsed.isoformat().replace("+00:00", "Z")


def _parameter_schema(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("parameter_schema must be an object")
    unknown = sorted(set(value) - _PARAMETER_SCHEMA_KEYS)
    if unknown:
        raise ValueError(f"parameter_schema contains unsupported fields: {', '.join(unknown)}")
    if value.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ValueError("parameter_schema.$schema must select JSON Schema Draft 2020-12")
    if value.get("type") != "object" or value.get("additionalProperties") is not False:
        raise ValueError("parameter_schema must be a closed object schema")
    properties = value.get("properties")
    required = value.get("required")
    if not isinstance(properties, dict) or not properties or len(properties) > 50:
        raise ValueError("parameter_schema.properties must contain 1-50 fields")
    if not isinstance(required, list) or not required or not all(isinstance(item, str) for item in required):
        raise ValueError("parameter_schema.required must list every required parameter")
    if len(required) != len(set(required)) or set(required) != set(properties):
        raise ValueError("every parameter must be required exactly once")
    for key, raw_rule in properties.items():
        if not re.fullmatch(r"^[a-z][a-z0-9_]{0,79}$", str(key)):
            raise ValueError("parameter names must use lower_snake_case")
        if not isinstance(raw_rule, dict):
            raise ValueError(f"parameter_schema.properties.{key} must be an object")
        unknown_rule = sorted(set(raw_rule) - _PARAMETER_PROPERTY_KEYS)
        if unknown_rule:
            raise ValueError(
                f"parameter {key!r} contains unsupported fields: {', '.join(unknown_rule)}"
            )
        if raw_rule.get("type") not in _PARAMETER_TYPES:
            raise ValueError(f"parameter {key!r} has an unsupported type")
        kind = raw_rule["type"]
        if "enum" in raw_rule:
            enum = raw_rule["enum"]
            if not isinstance(enum, list) or not 1 <= len(enum) <= 100:
                raise ValueError(f"parameter {key!r} enum must contain 1-100 values")
            for item in enum:
                _validate_parameter_value(key, {"type": kind}, item)
        if "const" in raw_rule:
            _validate_parameter_value(key, {"type": kind}, raw_rule["const"])
        for bound in ("minimum", "maximum"):
            if bound in raw_rule and (
                kind not in {"integer", "number"}
                or isinstance(raw_rule[bound], bool)
                or not isinstance(raw_rule[bound], (int, float))
                or not math.isfinite(raw_rule[bound])
            ):
                raise ValueError(f"parameter {key!r} {bound} must be a finite number")
        if "minimum" in raw_rule and "maximum" in raw_rule and raw_rule["minimum"] > raw_rule["maximum"]:
            raise ValueError(f"parameter {key!r} minimum exceeds maximum")
        for bound in ("minLength", "maxLength"):
            if bound in raw_rule and (
                kind != "string"
                or isinstance(raw_rule[bound], bool)
                or not isinstance(raw_rule[bound], int)
                or not 0 <= raw_rule[bound] <= 2_000
            ):
                raise ValueError(f"parameter {key!r} {bound} must be an integer from 0 to 2000")
        if "minLength" in raw_rule and "maxLength" in raw_rule and raw_rule["minLength"] > raw_rule["maxLength"]:
            raise ValueError(f"parameter {key!r} minLength exceeds maxLength")
        if "pattern" in raw_rule:
            pattern = str(raw_rule["pattern"])
            if (
                kind != "string"
                or len(pattern) > 200
                or re.fullmatch(r"[A-Za-z0-9\[\]\-_^$.{}+,?*]+", pattern) is None
            ):
                raise ValueError(
                    f"parameter {key!r} pattern must use the bounded safe character-class profile"
                )
            try:
                re.compile(pattern)
            except re.error as error:
                raise ValueError(f"parameter {key!r} has an invalid pattern") from error
    _canonical_json(value, field="parameter_schema")
    return json.loads(json.dumps(value))


def _validate_parameter_value(key: str, rule: dict[str, Any], value: Any) -> None:
    kind = rule["type"]
    if kind == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
        raise ValueError(f"parameter {key!r} must be an integer")
    if kind == "number" and (
        isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
    ):
        raise ValueError(f"parameter {key!r} must be a finite number")
    if kind == "string" and not isinstance(value, str):
        raise ValueError(f"parameter {key!r} must be a string")
    if kind == "boolean" and not isinstance(value, bool):
        raise ValueError(f"parameter {key!r} must be a boolean")
    if "enum" in rule and (not isinstance(rule["enum"], list) or value not in rule["enum"]):
        raise ValueError(f"parameter {key!r} is outside its enum")
    if "const" in rule and value != rule["const"]:
        raise ValueError(f"parameter {key!r} does not match its const value")
    if kind in {"integer", "number"}:
        if "minimum" in rule and value < rule["minimum"]:
            raise ValueError(f"parameter {key!r} is below its minimum")
        if "maximum" in rule and value > rule["maximum"]:
            raise ValueError(f"parameter {key!r} is above its maximum")
    if kind == "string":
        if "minLength" in rule and len(value) < rule["minLength"]:
            raise ValueError(f"parameter {key!r} is shorter than minLength")
        if "maxLength" in rule and len(value) > rule["maxLength"]:
            raise ValueError(f"parameter {key!r} is longer than maxLength")
        if "pattern" in rule and re.fullmatch(str(rule["pattern"]), value) is None:
            raise ValueError(f"parameter {key!r} does not match its pattern")


def _parameter_values(schema: dict[str, Any], value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("parameter_values must be an object")
    properties = schema["properties"]
    if set(value) != set(properties):
        raise ValueError("parameter_values must contain exactly the declared required parameters")
    for key, rule in properties.items():
        _validate_parameter_value(key, rule, value[key])
    _canonical_json(value, field="parameter_values")
    return json.loads(json.dumps(value))


def _uuid(value: Any, *, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be a UUID") from error


def _governance_controls(
    value: Any,
    *,
    semantic_document: dict[str, Any],
    external_key: str,
    semantic_sha256: str,
) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_MCP_BPMN_GOVERNANCE_CONTROLS:
        raise ValueError(
            f"governance_controls must be a list of at most {MAX_MCP_BPMN_GOVERNANCE_CONTROLS} controls"
        )
    target_types = {
        str(item.get("key")): str(item.get("node_type"))
        for item in semantic_document.get("nodes", [])
        if isinstance(item, dict)
    }
    controls: list[dict[str, Any]] = []
    identities: set[tuple[str, str]] = set()
    release_ids: set[str] = set()
    for index, raw in enumerate(value):
        if not isinstance(raw, dict):
            raise ValueError(f"governance_controls[{index}] must be an object")
        if set(raw) == {"element_xml_id", "control"} and isinstance(raw.get("control"), dict):
            stored_control = raw["control"]
            release = stored_control.get(MCP_GOVERNANCE_RELEASE_KEY)
            if not isinstance(release, dict):
                raise ValueError("normalized governance control is missing its release marker")
            raw = {
                "element_xml_id": raw["element_xml_id"],
                "id": stored_control.get("id"),
                "control_id": stored_control.get("control_id"),
                "control_key": release.get("controlKey"),
                "control_version": release.get("controlVersion"),
                "process_version": release.get("processVersion"),
                "name": stored_control.get("name"),
                "description": stored_control.get("description"),
                "owner_label": stored_control.get("owner_label"),
                "frequency": stored_control.get("frequency"),
                "risk_level": stored_control.get("risk_level"),
                "evidence_url": stored_control.get("evidence_url"),
                "status": stored_control.get("status"),
                "key_control": stored_control.get("key_control"),
                "control_type": stored_control.get("control_type"),
                "execution_type": stored_control.get("execution_type"),
                "assertions": stored_control.get("assertions"),
                "testing_status": stored_control.get("testing_status"),
                "last_tested_date": stored_control.get("last_tested_date"),
                "effective_from": release.get("effectiveFrom"),
                "effective_to": release.get("effectiveTo"),
                "parameter_schema": release.get("parameterSchema"),
                "parameter_values": release.get("parameterValues"),
                "parameter_release_id": release.get("parameterReleaseId"),
                "parameter_sha256": release.get("parameterSha256"),
            }
        allowed = {
            "element_xml_id", "control_id", "control_key", "control_version", "name",
            "description", "owner_label", "frequency", "risk_level", "evidence_url",
            "status", "key_control", "control_type", "execution_type", "assertions",
            "testing_status", "last_tested_date", "process_version", "effective_from",
            "effective_to", "parameter_schema", "parameter_values", "id",
            "parameter_release_id", "parameter_sha256",
        }
        unknown = sorted(set(raw) - allowed)
        if unknown:
            raise ValueError(
                f"governance_controls[{index}] contains unsupported fields: {', '.join(unknown)}"
            )
        element_xml_id = _required_text(
            raw.get("element_xml_id"), field="element_xml_id", maximum=200
        )
        if target_types.get(element_xml_id) not in {"bpmnTask", "bpmnGateway"}:
            raise ValueError(
                f"governance control target {element_xml_id!r} must be a task or gateway in the selected process"
            )
        control_key = _required_text(raw.get("control_key"), field="control_key", maximum=200)
        if not CONTROL_KEY_PATTERN.fullmatch(control_key):
            raise ValueError("control_key must be a domain-qualified stable key")
        identity = (element_xml_id, control_key)
        if identity in identities:
            raise ValueError("governance control target and control_key must be unique")
        identities.add(identity)
        control_version = raw.get("control_version")
        if isinstance(control_version, bool) or not isinstance(control_version, int) or control_version < 1:
            raise ValueError("control_version must be a positive integer")
        process_version = _required_text(
            raw.get("process_version"), field="process_version", maximum=40
        )
        if not SEMVER_PATTERN.fullmatch(process_version):
            raise ValueError("process_version must be semantic versioning major.minor.patch")
        schema = _parameter_schema(raw.get("parameter_schema"))
        values = _parameter_values(schema, raw.get("parameter_values"))
        effective_from = _rfc3339(raw.get("effective_from"), field="effective_from")
        effective_to = _rfc3339(raw.get("effective_to"), field="effective_to")
        if datetime.fromisoformat(effective_from.replace("Z", "+00:00")) >= datetime.fromisoformat(
            effective_to.replace("Z", "+00:00")
        ):
            raise ValueError("effective_to must be after effective_from")
        release_material = {
            "controlKey": control_key,
            "controlVersion": control_version,
            "processVersion": process_version,
            "effectiveFrom": effective_from,
            "effectiveTo": effective_to,
            "parameterSchema": schema,
            "parameterValues": values,
        }
        parameter_sha256 = "sha256:" + hashlib.sha256(
            _canonical_json(release_material, field="governance parameter release")
        ).hexdigest()
        expected_sha = raw.get("parameter_sha256")
        if expected_sha not in (None, parameter_sha256):
            raise ValueError("governance parameter release hash changed")
        release_id = (
            str(uuid5(
                NAMESPACE_URL,
                ":".join((
                    "costruct-governance-parameter-release-v1",
                    external_key,
                    semantic_sha256,
                    element_xml_id,
                    control_key,
                    str(control_version),
                    parameter_sha256,
                )),
            ))
            if raw.get("parameter_release_id") is None
            else _uuid(raw.get("parameter_release_id"), field="parameter_release_id")
        )
        if release_id in release_ids:
            raise ValueError("parameter_release_id must be unique")
        release_ids.add(release_id)
        control_id = (
            str(uuid5(
                NAMESPACE_URL,
                ":".join((
                    "costruct-governance-control-v1",
                    external_key,
                    semantic_sha256,
                    element_xml_id,
                    control_key,
                    str(control_version),
                )),
            ))
            if raw.get("id") is None
            else _uuid(raw.get("id"), field="id")
        )
        assertions = raw.get("assertions")
        if (
            not isinstance(assertions, list)
            or not assertions
            or len(assertions) > 30
            or not all(isinstance(item, str) and item.strip() and len(item.strip()) <= 200 for item in assertions)
        ):
            raise ValueError("assertions must contain 1-30 non-empty strings")
        risk = str(raw.get("risk_level") or "")
        status = str(raw.get("status") or "")
        control_type = str(raw.get("control_type") or "")
        execution_type = str(raw.get("execution_type") or "")
        testing_status = str(raw.get("testing_status") or "")
        if risk not in _CONTROL_RISKS or status not in _CONTROL_STATUSES:
            raise ValueError("governance control risk_level or status is invalid")
        if control_type not in _CONTROL_TYPES or execution_type not in _CONTROL_EXECUTION_TYPES:
            raise ValueError("governance control type or execution_type is invalid")
        if testing_status not in _CONTROL_TESTING_STATUSES:
            raise ValueError("governance control testing_status is invalid")
        last_tested = _optional_text(
            raw.get("last_tested_date"), field="last_tested_date", maximum=10
        )
        if testing_status == "passed" and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", last_tested):
            raise ValueError("passed controls require last_tested_date as YYYY-MM-DD")
        control = {
            "id": control_id,
            "control_id": _required_text(
                raw.get("control_id") or control_key, field="control_id", maximum=200
            ),
            "name": _required_text(raw.get("name"), field="name", maximum=200),
            "description": _required_text(
                raw.get("description"), field="description", maximum=2_000
            ),
            "owner_user_id": None,
            "owner_label": _required_text(
                raw.get("owner_label"), field="owner_label", maximum=200
            ),
            "frequency": _required_text(raw.get("frequency"), field="frequency", maximum=120),
            "risk_level": risk,
            "evidence_url": _required_text(
                raw.get("evidence_url"), field="evidence_url", maximum=2_000
            ),
            "status": status,
            "key_control": raw.get("key_control") is True,
            "control_type": control_type,
            "execution_type": execution_type,
            "assertions": [item.strip() for item in assertions],
            "testing_status": testing_status,
            "last_tested_date": last_tested,
            MCP_GOVERNANCE_RELEASE_KEY: {
                "version": MCP_GOVERNANCE_RELEASE_VERSION,
                "elementXmlId": element_xml_id,
                "controlKey": control_key,
                "controlVersion": control_version,
                "processVersion": process_version,
                "parameterReleaseId": release_id,
                "parameterSha256": parameter_sha256,
                "effectiveFrom": effective_from,
                "effectiveTo": effective_to,
                "parameterSchema": schema,
                "parameterValues": values,
            },
        }
        _canonical_json(control, field=f"governance_controls[{index}]")
        controls.append({"element_xml_id": element_xml_id, "control": control})
    return sorted(
        controls,
        key=lambda item: (
            item["element_xml_id"],
            item["control"][MCP_GOVERNANCE_RELEASE_KEY]["controlKey"],
        ),
    )


def _public_view(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {
        "processXmlId": value.get("process_xml_id"),
        "diagramXmlId": value.get("diagram_xml_id"),
        "planeXmlId": value.get("plane_xml_id"),
        "collaborationXmlId": value.get("collaboration_xml_id"),
        "primaryParticipantXmlId": value.get("primary_participant_xml_id"),
        "processName": _bounded_text(value.get("process_name"), 200),
        "diagramName": _bounded_text(value.get("diagram_name"), 200),
        "viewToken": value.get("view_token"),
    }


def _finding_rows(preview: dict[str, Any]) -> list[dict[str, Any]]:
    reports = preview.get("validation_report")
    if not isinstance(reports, dict):
        return []
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for phase in ("source_xml", "semantic", "projected_canvas", "canonical_xml"):
        report = reports.get(phase)
        if not isinstance(report, dict) or not isinstance(report.get("findings"), list):
            continue
        for raw in report["findings"]:
            if not isinstance(raw, dict):
                continue
            severity = str(raw.get("severity") or "")
            code = _bounded_text(raw.get("code"), 100)
            message = _bounded_text(raw.get("message"))
            identity = (severity, code, message)
            if severity not in {"error", "warning"} or identity in seen:
                continue
            seen.add(identity)
            refs = raw.get("element_refs")
            result.append({
                "phase": phase,
                "severity": severity,
                "code": code,
                "message": message,
                "elementRefs": [
                    _bounded_text(item, 120) for item in (refs if isinstance(refs, list) else [])[:5]
                ],
                "suggestedFix": _bounded_text(raw.get("suggested_fix"), 400),
            })
    return result


def bounded_bpmn_preview(
    preview: dict[str, Any],
    *,
    source_bytes: int,
    source_sha256: str,
    max_findings: int = MAX_MCP_BPMN_FINDINGS,
    max_views: int = MAX_MCP_BPMN_VIEWS,
) -> dict[str, Any]:
    """Project no source XML, canonical XML, or semantic graph into MCP output."""

    max_findings = _limit(
        max_findings,
        field="max_findings",
        default=MAX_MCP_BPMN_FINDINGS,
        maximum=MAX_MCP_BPMN_FINDINGS,
    )
    max_views = _limit(
        max_views,
        field="max_views",
        default=MAX_MCP_BPMN_VIEWS,
        maximum=MAX_MCP_BPMN_VIEWS,
    )
    findings = _finding_rows(preview)
    errors = [item for item in findings if item["severity"] == "error"]
    warnings = [item for item in findings if item["severity"] == "warning"]
    reported_codes = {item["code"] for item in errors}
    for code in preview.get("blocker_codes") or []:
        clean_code = _bounded_text(code, 100)
        if clean_code and clean_code not in reported_codes:
            errors.append({
                "phase": "projection",
                "severity": "error",
                "code": clean_code,
                "message": clean_code.replace("_", " "),
                "elementRefs": [],
                "suggestedFix": "",
            })
            reported_codes.add(clean_code)
    views = [
        item for item in (_public_view(value) for value in (preview.get("available_views") or []))
        if item is not None
    ]
    selected = _public_view(preview.get("selected_view"))
    return {
        "validBpmn20Xml": preview.get("valid") is True,
        "supported": preview.get("supported_for_commit") is True,
        "sourceBytes": source_bytes,
        "sourceSha256": source_sha256,
        "processCount": int(preview.get("process_count") or 0),
        "suggestedName": _bounded_text(preview.get("suggested_name"), 200),
        "semanticSha256": preview.get("semantic_sha256"),
        "diagramSha256": preview.get("diagram_sha256"),
        "selectedView": selected,
        "availableViewCount": len(views),
        "availableViews": views[:max_views],
        "viewsTruncated": len(views) > max_views,
        "blockerCount": len(errors),
        "blockers": errors[:max_findings],
        "blockersTruncated": len(errors) > max_findings,
        "warningCount": len(warnings),
        "warnings": warnings[:max_findings],
        "warningsTruncated": len(warnings) > max_findings,
    }


def _stored_import_catalog(definition: BpmnDefinition) -> list[dict[str, str]] | None:
    """Return the offline import catalog recorded by a stored definition's normative graph.

    A parent whose call activities reference child processes in other BPMN definitions can only
    pass strict validation with the exact imported documents its receipts recorded.
    """

    stored = BpmnProcessDocument.model_validate(definition.semantic_document)
    if stored.normative_document is None:
        return None
    return normative_import_catalog(stored.normative_document) or None


async def _managed_predecessor_import_catalog(
    project_id: UUID,
    external_key: str,
) -> tuple[UUID, list[dict[str, str]] | None]:
    """Read the stored import catalog of the one managed BPMN identity named by external_key."""

    async with SessionLocal() as session:
        rows = list((await session.execute(
            select(BpmnDefinition, ModelObject)
            .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
            .where(
                BpmnDefinition.project_id == project_id,
                ModelObject.project_id == project_id,
                ModelObject.deleted_at.is_(None),
            )
        )).all())
        matches = [
            definition
            for definition, model_object in rows
            if (marker := _marker(model_object)) is not None
            and marker.get("externalKey") == external_key
        ]
        if len(matches) != 1:
            raise ValueError("Select exactly one managed BPMN external_key")
        return matches[0].id, _stored_import_catalog(matches[0])


def _preview_payload(
    xml: str,
    *,
    import_catalog: list[dict[str, str]] | None = None,
    process_xml_id: str | None = None,
    diagram_xml_id: str | None = None,
    view_token: str | None = None,
    max_findings: int = MAX_MCP_BPMN_FINDINGS,
    max_views: int = MAX_MCP_BPMN_VIEWS,
) -> dict[str, Any]:
    source, encoded = _xml_source(xml)
    preview = preview_bpmn_xml_import(
        source,
        import_catalog=import_catalog,
        selected_process_xml_id=process_xml_id,
        selected_diagram_xml_id=diagram_xml_id,
        selected_view_token=view_token,
    )
    return bounded_bpmn_preview(
        preview,
        source_bytes=len(encoded),
        source_sha256=hashlib.sha256(encoded).hexdigest(),
        max_findings=max_findings,
        max_views=max_views,
    )


async def preview_canonical_bpmn_import(
    project_id: UUID,
    xml: str,
    *,
    user_id: UUID | None = None,
    catalog_definition_id: str | None = None,
    process_xml_id: str | None = None,
    diagram_xml_id: str | None = None,
    view_token: str | None = None,
    max_findings: int = MAX_MCP_BPMN_FINDINGS,
    max_views: int = MAX_MCP_BPMN_VIEWS,
) -> dict[str, Any]:
    """Validate one bounded BPMN source after proving its project scope exists.

    ``catalog_definition_id`` names a stored BPMN definition in this project whose recorded
    offline import catalog is used for validation. Callers cannot supply catalog content.
    """

    clean_catalog_id = (
        UUID(_uuid(catalog_definition_id, field="catalog_definition_id"))
        if catalog_definition_id is not None else None
    )
    import_catalog: list[dict[str, str]] | None = None
    async with SessionLocal() as session:
        exists = await session.scalar(select(Project.id).where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
        ))
        if exists is None:
            raise ValueError("Project not found")
        if clean_catalog_id is not None:
            if user_id is None:
                raise ValueError("catalog_definition_id requires an identified caller")
            row = (await session.execute(
                select(BpmnDefinition, ModelObject)
                .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
                .where(
                    BpmnDefinition.id == clean_catalog_id,
                    BpmnDefinition.project_id == project_id,
                    ModelObject.project_id == project_id,
                    ModelObject.deleted_at.is_(None),
                )
            )).first()
            if row is None or await effective_permission(
                session, project_id, user_id, "model_object", row[1].id,
            ) == "none":
                raise ValueError("catalog_definition_id was not found in this project")
            import_catalog = _stored_import_catalog(row[0])
    clean_process_id = _process_xml_id(process_xml_id) if process_xml_id else None
    clean_diagram_id = _diagram_xml_id(diagram_xml_id)
    clean_view_token = _view_token(view_token) if view_token else None
    return await asyncio.to_thread(
        _preview_payload,
        xml,
        import_catalog=import_catalog,
        process_xml_id=clean_process_id,
        diagram_xml_id=clean_diagram_id,
        view_token=clean_view_token,
        max_findings=max_findings,
        max_views=max_views,
    )


def validate_canonical_bpmn_import_payload(
    payload: dict[str, Any],
    *,
    import_catalog: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("BPMN import payload must be an object")
    external_key = _external_key(payload.get("external_key"))
    board_name = str(payload.get("board_name") or "").strip()
    if not board_name or len(board_name) > 200:
        raise ValueError("board_name is required and must be at most 200 characters")
    destination = str(payload.get("destination") or "new_board")
    if destination not in {"new_board", "existing_board"}:
        raise ValueError("destination must be new_board or existing_board")
    board_id: str | None = None
    expected_board_revision: int | None = None
    anchor: dict[str, int | float] | None = None
    if destination == "existing_board":
        board_id = _uuid(payload.get("board_id"), field="board_id")
        expected_board_revision = payload.get("expected_board_revision")
        if (
            isinstance(expected_board_revision, bool)
            or not isinstance(expected_board_revision, int)
            or expected_board_revision < 0
        ):
            raise ValueError("existing_board requires a non-negative expected_board_revision")
        anchor = _placement_anchor(payload.get("anchor"))
    process_xml_id = _process_xml_id(payload.get("process_xml_id"))
    diagram_xml_id = _diagram_xml_id(payload.get("diagram_xml_id"))
    view_token = _view_token(payload.get("view_token"))
    xml, encoded = _xml_source(payload.get("xml"))
    preview = preview_bpmn_xml_import(
        xml,
        import_catalog=import_catalog,
        selected_process_xml_id=process_xml_id,
        selected_diagram_xml_id=diagram_xml_id,
        selected_view_token=view_token,
    )
    summary = bounded_bpmn_preview(
        preview,
        source_bytes=len(encoded),
        source_sha256=hashlib.sha256(encoded).hexdigest(),
    )
    if not summary["supported"]:
        codes = [str(item.get("code") or "") for item in summary["blockers"]]
        raise ValueError(
            "BPMN XML is not supported for canonical import: "
            + (", ".join(code for code in codes if code) or "validation failed")
        )
    selected = summary.get("selectedView")
    if not isinstance(selected, dict) or (
        selected.get("processXmlId") != process_xml_id
        or selected.get("diagramXmlId") != diagram_xml_id
        or selected.get("viewToken") != view_token
    ):
        raise ValueError("process_xml_id, diagram_xml_id, and view_token must select one exact preview view")
    semantic_sha256 = str(summary.get("semanticSha256") or "")
    diagram_sha256 = str(summary.get("diagramSha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", semantic_sha256) or not re.fullmatch(
        r"[0-9a-f]{64}", diagram_sha256
    ):
        raise ValueError("Canonical BPMN preview did not produce stable semantic and diagram hashes")
    semantic_document = preview.get("semantic_document")
    if not isinstance(semantic_document, dict):
        raise ValueError("Canonical BPMN preview did not produce a semantic document")
    governance_controls = _governance_controls(
        payload.get("governance_controls"),
        semantic_document=semantic_document,
        external_key=external_key,
        semantic_sha256=semantic_sha256,
    )
    expected_semantic = payload.get("semantic_sha256")
    expected_diagram = payload.get("diagram_sha256")
    expected_source = payload.get("source_sha256")
    if expected_semantic not in (None, semantic_sha256):
        raise ValueError("BPMN semantic hash changed after the proposal was created")
    if expected_diagram not in (None, diagram_sha256):
        raise ValueError("BPMN diagram hash changed after the proposal was created")
    if expected_source not in (None, summary["sourceSha256"]):
        raise ValueError("BPMN source hash changed after the proposal was created")
    return {
        "external_key": external_key,
        "board_name": board_name,
        "destination": destination,
        "board_id": board_id,
        "expected_board_revision": expected_board_revision,
        "anchor": anchor,
        "process_xml_id": process_xml_id,
        "diagram_xml_id": diagram_xml_id,
        "view_token": view_token,
        "xml": xml,
        "source_sha256": summary["sourceSha256"],
        "semantic_sha256": semantic_sha256,
        "diagram_sha256": diagram_sha256,
        "governance_controls": governance_controls,
        "validation_summary": summary,
    }


def validate_canonical_bpmn_successor_payload(
    payload: dict[str, Any],
    *,
    import_catalog: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Validate a successor; ``import_catalog`` must be the predecessor's own stored catalog."""

    data = validate_canonical_bpmn_import_payload(payload, import_catalog=import_catalog)
    expected_revision = payload.get("expected_definition_revision")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
        raise ValueError("expected_definition_revision must be a positive integer")
    expected_semantic = str(payload.get("expected_predecessor_semantic_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_semantic):
        raise ValueError("expected_predecessor_semantic_sha256 must be a SHA-256 hex digest")
    successor_version = str(payload.get("successor_version") or "")
    if not SEMVER_PATTERN.fullmatch(successor_version):
        raise ValueError("successor_version must be a semantic version")
    if data["governance_controls"]:
        raise ValueError("successor governance-control replacement requires a separate reviewed operation")
    return {
        **data,
        "expected_definition_revision": expected_revision,
        "expected_predecessor_semantic_sha256": expected_semantic,
        "successor_version": successor_version,
    }


def bpmn_import_proposal_payload_view(payload: dict[str, Any]) -> dict[str, Any]:
    """Return review evidence without echoing stored XML through MCP or REST."""

    return {
        "external_key": payload.get("external_key"),
        "board_name": payload.get("board_name"),
        "destination": payload.get("destination", "new_board"),
        "board_id": payload.get("board_id"),
        "expected_board_revision": payload.get("expected_board_revision"),
        "anchor": payload.get("anchor"),
        "process_xml_id": payload.get("process_xml_id"),
        "diagram_xml_id": payload.get("diagram_xml_id"),
        "view_token": payload.get("view_token"),
        "source_bytes": (payload.get("validation_summary") or {}).get("sourceBytes"),
        "source_sha256": payload.get("source_sha256"),
        "semantic_sha256": payload.get("semantic_sha256"),
        "diagram_sha256": payload.get("diagram_sha256"),
        "governance_controls": [
            {
                "element_xml_id": item.get("element_xml_id"),
                "control": item.get("control"),
            }
            for item in payload.get("governance_controls") or []
            if isinstance(item, dict)
        ],
        "validation_summary": payload.get("validation_summary") or {},
        "xml_omitted": True,
    }


def _marker(model_object: ModelObject) -> dict[str, Any] | None:
    metadata = model_object.metadata_values if isinstance(model_object.metadata_values, dict) else {}
    value = metadata.get(MCP_BPMN_MARKER_KEY)
    return value if isinstance(value, dict) else None


async def _assert_new_import_target(
    session: AsyncSession,
    *,
    project_id: UUID,
    payload: dict[str, Any],
    lock: bool,
) -> None:
    query = (
        select(BpmnDefinition, ModelObject)
        .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
        .where(
            BpmnDefinition.project_id == project_id,
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
        )
        .order_by(BpmnDefinition.id)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    rows = list((await session.execute(query)).all())
    external_matches: list[tuple[BpmnDefinition, ModelObject, dict[str, Any]]] = []
    for definition, model_object in rows:
        marker = _marker(model_object)
        if marker and marker.get("externalKey") == payload["external_key"]:
            external_matches.append((definition, model_object, marker))
    if len(external_matches) > 1:
        raise ValueError("Multiple canonical BPMN definitions use this external_key")
    if external_matches:
        marker = external_matches[0][2]
        if (
            marker.get("semanticSha256") != payload["semantic_sha256"]
            or marker.get("diagramSha256") != payload["diagram_sha256"]
            or marker.get("processXmlId") != payload["process_xml_id"]
            or marker.get("boardName") != payload["board_name"]
        ):
            raise ValueError(
                "Managed BPMN drift detected for external_key; replacement is fail-closed"
            )
        raise ValueError(
            "Managed BPMN import already exists; replay the original idempotency_key instead of replacing it"
        )

    for definition, _model_object in rows:
        semantic = definition.semantic_document if isinstance(definition.semantic_document, dict) else {}
        process = semantic.get("process") if isinstance(semantic.get("process"), dict) else {}
        if process.get("process_element_id") == payload["process_xml_id"]:
            raise ValueError("process_xml_id already exists in this project; replacement is fail-closed")

    if payload["destination"] == "new_board":
        board_query = select(Board.id).where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            Board.name == payload["board_name"],
        )
        if lock:
            board_query = board_query.with_for_update()
        if await session.scalar(board_query) is not None:
            raise ValueError("board_name already exists in this project; replacement is fail-closed")
    else:
        board_query = select(Board).where(
            Board.id == UUID(payload["board_id"]),
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        )
        if lock:
            board_query = board_query.with_for_update().execution_options(populate_existing=True)
        board = await session.scalar(board_query)
        if board is None:
            raise ValueError("The existing BPMN destination board was not found in this project")
        if board.revision != payload["expected_board_revision"]:
            raise ValueError(
                f"The destination board changed: expected revision {payload['expected_board_revision']}, "
                f"current revision is {board.revision}"
            )


async def prepare_canonical_bpmn_import(
    project_id: UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    data = await asyncio.to_thread(validate_canonical_bpmn_import_payload, payload)
    async with SessionLocal() as session:
        project = await session.scalar(select(Project.id).where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
        ))
        if project is None:
            raise ValueError("Project not found")
        await _assert_new_import_target(
            session,
            project_id=project_id,
            payload=data,
            lock=False,
        )
    return data


async def apply_canonical_bpmn_import_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
    create_managed_version: bool,
) -> dict[str, Any]:
    data = validate_canonical_bpmn_import_payload(payload)
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise ValueError("Project not found")
    if (
        data["destination"] == "existing_board"
        and await effective_permission(
            session,
            project_id,
            user_id,
            "board",
            UUID(data["board_id"]),
        ) != "edit"
    ):
        raise ValueError("The existing BPMN destination board is unavailable or read-only")
    await _assert_new_import_target(
        session,
        project_id=project_id,
        payload=data,
        lock=True,
    )
    destination = (
        {"kind": "new_board", "name": data["board_name"]}
        if data["destination"] == "new_board"
        else {
            "kind": "existing_board",
            "board_id": data["board_id"],
            "expected_board_revision": data["expected_board_revision"],
            "anchor": data["anchor"],
        }
    )
    command = {
        "xml": data["xml"],
        "selection": {
            "process_xml_id": data["process_xml_id"],
            "diagram_xml_id": data["diagram_xml_id"],
            "view_token": data["view_token"],
        },
        "destination": destination,
        "target": {"kind": "new_process"},
    }
    try:
        imported = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command=command,
            prepare_drafts=False,
        )
    except BpmnDomainError as error:
        raise ValueError(f"{error.code}: {_bounded_text(error)}") from error

    definition = await session.scalar(select(BpmnDefinition).where(
        BpmnDefinition.id == UUID(imported["definition_id"]),
        BpmnDefinition.project_id == project_id,
    ).with_for_update())
    if definition is None:  # pragma: no cover - canonical import invariant
        raise ValueError("Canonical BPMN import did not persist a project-scoped definition")
    process_object = await session.scalar(select(ModelObject).where(
        ModelObject.id == definition.process_model_object_id,
        ModelObject.project_id == project_id,
        ModelObject.deleted_at.is_(None),
    ).with_for_update())
    if process_object is None:  # pragma: no cover - canonical import invariant
        raise ValueError("Canonical BPMN import did not persist a project-scoped process identity")
    imported_board = await session.get(Board, UUID(imported["board_id"]))
    if imported_board is None:  # pragma: no cover - canonical import invariant
        raise ValueError("Canonical BPMN import did not persist its destination board")
    actual_board_name = imported_board.name
    metadata = dict(process_object.metadata_values or {})
    if MCP_BPMN_MARKER_KEY in metadata:
        raise ValueError("Canonical BPMN process already has an MCP ownership marker")
    metadata[MCP_BPMN_MARKER_KEY] = {
        "version": MCP_BPMN_MARKER_VERSION,
        "externalKey": data["external_key"],
        "boardName": actual_board_name,
        "processXmlId": data["process_xml_id"],
        "diagramXmlId": data["diagram_xml_id"],
        "viewToken": data["view_token"],
        "sourceSha256": data["source_sha256"],
        "semanticSha256": data["semantic_sha256"],
        "diagramSha256": data["diagram_sha256"],
        "boardId": imported["board_id"],
        "definitionId": imported["definition_id"],
    }
    process_object.metadata_values = metadata

    governance_controls = data["governance_controls"]
    if governance_controls:
        target_keys = {item["element_xml_id"] for item in governance_controls}
        imported_nodes = list(await session.scalars(
            select(CanvasNode)
            .where(
                CanvasNode.board_id == UUID(imported["board_id"]),
                CanvasNode.deleted_at.is_(None),
            )
            .with_for_update()
        ))
        node_by_key: dict[str, CanvasNode] = {}
        for node in imported_nodes:
            node_payload = node.payload if isinstance(node.payload, dict) else {}
            semantic_key = str(node_payload.get("bpmn_semantic_key") or "")
            if semantic_key in target_keys:
                if semantic_key in node_by_key:
                    raise ValueError("Canonical BPMN import produced duplicate governance targets")
                node_by_key[semantic_key] = node
        if set(node_by_key) != target_keys:
            raise ValueError("Canonical BPMN import did not persist every governance control target")
        controls_by_target: dict[str, list[dict[str, Any]]] = {}
        for item in governance_controls:
            controls_by_target.setdefault(item["element_xml_id"], []).append(item["control"])
        for semantic_key, controls in controls_by_target.items():
            node = node_by_key[semantic_key]
            node_payload = dict(node.payload or {})
            existing = node_payload.get("bpmn_financial_controls")
            if existing not in (None, []):
                raise ValueError("Canonical BPMN governance target already contains controls")
            node_payload["bpmn_financial_controls"] = controls
            node.payload = node_payload
    await session.flush()

    project_version_id = imported["current_version_id"]
    if create_managed_version:
        actor = await session.get(User, user_id)
        if actor is None:
            raise ValueError("BPMN import actor is unavailable")
        managed_version = await create_project_version(
            session,
            project_id,
            actor,
            f"Managed BPMN import: {data['external_key']}"[:500],
            commit=False,
        )
        definition.validated_version_id = managed_version.id
        project_version_id = str(managed_version.id)
        await session.flush()

    from .bpmn.draft_service import seed_verified_draft_base
    await seed_verified_draft_base(session, definition=definition,
        board_id=UUID(imported["board_id"]), process_id=UUID(imported["process_id"]))

    record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type="bpmn.mcp_import.committed",
        entity_type="bpmn_definition",
        entity_id=definition.id,
        source="mcp",
        request_id=request_id[:100],
        data={
            "external_key": data["external_key"],
            "board_id": imported["board_id"],
            "board_name": actual_board_name,
            "process_id": imported["process_id"],
            "process_xml_id": data["process_xml_id"],
            "definition_id": imported["definition_id"],
            "project_version_id": project_version_id,
            "semantic_sha256": data["semantic_sha256"],
            "diagram_sha256": data["diagram_sha256"],
            "governance_control_count": len(governance_controls),
            "governance_parameter_release_ids": [
                item["control"][MCP_GOVERNANCE_RELEASE_KEY]["parameterReleaseId"]
                for item in governance_controls
            ],
        },
    )
    governance_summary = [
        {
            "elementXmlId": item["element_xml_id"],
            "controlId": item["control"]["id"],
            "controlKey": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["controlKey"],
            "controlVersion": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["controlVersion"],
            "processVersion": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["processVersion"],
            "parameterReleaseId": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["parameterReleaseId"],
            "parameterSha256": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["parameterSha256"],
            "effectiveFrom": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["effectiveFrom"],
            "effectiveTo": item["control"][MCP_GOVERNANCE_RELEASE_KEY]["effectiveTo"],
        }
        for item in governance_controls
    ]
    return {
        "operation": "import_canonical_bpmn",
        "externalKey": data["external_key"],
        "boardName": actual_board_name,
        "processXmlId": data["process_xml_id"],
        "diagramXmlId": data["diagram_xml_id"],
        "viewToken": data["view_token"],
        "boardId": imported["board_id"],
        "boardRevision": imported["board_revision"],
        "processId": imported["process_id"],
        "definitionId": imported["definition_id"],
        "definitionRevision": imported["definition_revision"],
        "semanticSha256": data["semantic_sha256"],
        "diagramSha256": data["diagram_sha256"],
        "canonicalImportVersionId": imported["current_version_id"],
        "projectVersionId": project_version_id,
        "governanceControlCount": len(governance_summary),
        "governanceControls": governance_summary,
        "selectedView": _public_view(imported.get("selected_view")),
    }


async def import_canonical_bpmn(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    # Validate the request before entering the ledger, but defer target-state
    # checks to the mutation. That lets an exact retry reach the idempotency
    # replay before the now-existing board/process would be treated as a new
    # replacement attempt.
    data = await asyncio.to_thread(validate_canonical_bpmn_import_payload, payload)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_canonical_bpmn_import_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            payload=data,
            request_id=idempotency_key,
            create_managed_version=True,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="import_canonical_bpmn",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


async def revise_canonical_bpmn(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    """Create an immutable project-version successor for one managed BPMN identity."""

    if not isinstance(payload, dict):
        raise ValueError("BPMN import payload must be an object")
    # A managed parent may import child processes from other definitions. Validate the successor
    # only with the catalog stored on that predecessor; callers never supply catalog content.
    predecessor_id, predecessor_catalog = await _managed_predecessor_import_catalog(
        project_id, _external_key(payload.get("external_key")),
    )
    data = await asyncio.to_thread(
        validate_canonical_bpmn_successor_payload, payload, import_catalog=predecessor_catalog,
    )

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        project = await session.scalar(
            select(Project)
            .where(Project.id == project_id, Project.deleted_at.is_(None))
            .with_for_update()
        )
        if project is None:
            raise ValueError("Project not found")
        rows = list((await session.execute(
            select(BpmnDefinition, ModelObject)
            .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
            .where(
                BpmnDefinition.project_id == project_id,
                ModelObject.project_id == project_id,
                ModelObject.deleted_at.is_(None),
            )
            .with_for_update()
        )).all())
        matches = [
            (definition, model_object, marker)
            for definition, model_object in rows
            if (marker := _marker(model_object)) is not None
            and marker.get("externalKey") == data["external_key"]
        ]
        if len(matches) != 1:
            raise ValueError("Select exactly one managed BPMN external_key")
        definition, process_object, marker = matches[0]
        if (
            marker.get("boardName") != data["board_name"]
            or marker.get("processXmlId") != data["process_xml_id"]
            or definition.revision != data["expected_definition_revision"]
            or marker.get("semanticSha256")
            != data["expected_predecessor_semantic_sha256"]
        ):
            raise ValueError("The managed BPMN predecessor changed before successor publication")
        import_catalog = _stored_import_catalog(definition)
        if definition.id != predecessor_id or import_catalog != predecessor_catalog:
            raise ValueError("The managed BPMN predecessor changed before successor publication")
        board_id = UUID(str(marker.get("boardId")))
        board = await session.scalar(
            select(Board)
            .where(Board.id == board_id, Board.project_id == project_id, Board.deleted_at.is_(None))
            .with_for_update()
        )
        process_node = await session.scalar(
            select(CanvasNode)
            .where(
                CanvasNode.board_id == board_id,
                CanvasNode.model_object_id == process_object.id,
                CanvasNode.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if board is None or process_node is None:
            raise ValueError("The managed BPMN board or process identity is unavailable")
        preview = preview_bpmn_xml_import(
            data["xml"],
            import_catalog=import_catalog,
            selected_process_xml_id=data["process_xml_id"],
            selected_diagram_xml_id=data["diagram_xml_id"],
            selected_view_token=data["view_token"],
        )
        if not preview.get("supported_for_commit"):
            raise ValueError("The successor BPMN is not supported for canonical publication")
        # Parsing with the same catalog records its import receipts in the stored normative
        # graph, so a later successor or relocation can rebuild the catalog.
        document = parse_standard_bpmn_document(
            data["xml"],
            import_catalog=import_catalog,
            selected_process_xml_id=data["process_xml_id"],
            selected_diagram_xml_id=data["diagram_xml_id"],
            selected_view_token=data["view_token"],
        )
        # A successor replaces content inside its existing comparison placement.
        # Source DI is local to the imported view, not an instruction to move it
        # over another variant on the board.
        source_geometry = layout_document(document).nodes[document.process.key]
        document = translate_bpmn_document_geometry(
            document,
            dx=float(process_node.x) - source_geometry.x,
            dy=float(process_node.y) - source_geometry.y,
        )
        try:
            result = await patch_bpmn_process(
                session,
                project_id=project_id,
                user_id=user_id,
                command=BpmnProcessPatch(
                    board_id=board.id,
                    process_id=process_node.id,
                    expected_board_revision=board.revision,
                ),
                authoritative_document=document,
                expected_definition_revision=data["expected_definition_revision"],
            )
        except BpmnDomainError as error:
            raise ValueError(f"{error.code}: {_bounded_text(error)}") from error
        predecessor = {
            "definitionRevision": data["expected_definition_revision"],
            "successorVersion": marker.get("successorVersion"),
            "sourceSha256": marker.get("sourceSha256"),
            "semanticSha256": marker.get("semanticSha256"),
            "diagramSha256": marker.get("diagramSha256"),
            "validatedVersionId": str(definition.validated_version_id)
            if definition.validated_version_id else None,
        }
        revisions = list(marker.get("revisions") or [])
        revisions.append(predecessor)
        metadata = dict(process_object.metadata_values or {})
        metadata[MCP_BPMN_MARKER_KEY] = {
            **marker,
            "diagramXmlId": data["diagram_xml_id"],
            "viewToken": data["view_token"],
            "sourceSha256": data["source_sha256"],
            "semanticSha256": data["semantic_sha256"],
            "diagramSha256": data["diagram_sha256"],
            "successorVersion": data["successor_version"],
            "revisions": revisions,
        }
        process_object.metadata_values = metadata
        actor = await session.get(User, user_id)
        if actor is None:
            raise ValueError("BPMN successor actor is unavailable")
        managed_version = await create_project_version(
            session,
            project_id,
            actor,
            f"Managed BPMN successor {data['successor_version']}: {data['external_key']}"[:500],
            commit=False,
        )
        definition.validated_version_id = managed_version.id
        await session.flush()
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user_id,
            event_type="bpmn.mcp_successor.committed",
            entity_type="bpmn_definition",
            entity_id=definition.id,
            source="mcp",
            request_id=idempotency_key[:100],
            data={
                "external_key": data["external_key"],
                "successor_version": data["successor_version"],
                "predecessor_definition_revision": data["expected_definition_revision"],
                "definition_revision": result.definition_revision,
                "semantic_sha256": data["semantic_sha256"],
                "diagram_sha256": data["diagram_sha256"],
                "project_version_id": str(managed_version.id),
            },
        )
        return {
            "operation": "revise_canonical_bpmn",
            "externalKey": data["external_key"],
            "successorVersion": data["successor_version"],
            "boardId": str(board.id),
            "boardRevision": result.board_revision,
            "processId": str(process_node.id),
            "definitionId": str(definition.id),
            "definitionRevision": result.definition_revision,
            "sourceSha256": data["source_sha256"],
            "semanticSha256": data["semantic_sha256"],
            "diagramSha256": data["diagram_sha256"],
            "projectVersionId": str(managed_version.id),
        }

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="revise_canonical_bpmn",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


def validate_canonical_bpmn_adoption_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("BPMN adoption payload must be an object")
    expected_revision = payload.get("expected_definition_revision")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
        raise ValueError("expected_definition_revision must be a positive integer")
    return {
        "external_key": _external_key(payload.get("external_key")),
        "board_id": _uuid(payload.get("board_id"), field="board_id"),
        "definition_id": _uuid(payload.get("definition_id"), field="definition_id"),
        "process_xml_id": _process_xml_id(payload.get("process_xml_id")),
        "expected_definition_revision": expected_revision,
    }


async def adopt_canonical_bpmn(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    """Give one existing unmanaged BPMN definition a managed identity without changing its content.

    Definitions created in the editor or through REST import carry no MCP ownership marker, so
    ``revise_canonical_bpmn`` cannot address them. Adoption records the marker for the exact
    current revision; the next content change still goes through the revision-checked successor.
    """

    data = validate_canonical_bpmn_adoption_payload(payload)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        project = await session.scalar(
            select(Project)
            .where(Project.id == project_id, Project.deleted_at.is_(None))
            .with_for_update()
        )
        if project is None:
            raise ValueError("Project not found")
        rows = list((await session.execute(
            select(BpmnDefinition, ModelObject)
            .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
            .where(
                BpmnDefinition.project_id == project_id,
                ModelObject.project_id == project_id,
                ModelObject.deleted_at.is_(None),
            )
            .with_for_update()
        )).all())
        if any(
            (marker := _marker(model_object)) is not None
            and marker.get("externalKey") == data["external_key"]
            for _, model_object in rows
        ):
            raise ValueError("external_key already identifies a managed BPMN process")
        matches = [
            (definition, model_object)
            for definition, model_object in rows
            if str(definition.id) == data["definition_id"]
        ]
        if len(matches) != 1:
            raise ValueError("The BPMN definition was not found in this project")
        definition, process_object = matches[0]
        if _marker(process_object) is not None:
            raise ValueError("The BPMN definition is already managed; use revise_canonical_bpmn")
        if definition.revision != data["expected_definition_revision"]:
            raise ValueError("The BPMN definition changed before adoption")
        if _process_xml_identity(definition) != data["process_xml_id"]:
            raise ValueError("process_xml_id does not match the BPMN definition")
        board = await session.scalar(
            select(Board)
            .where(
                Board.id == UUID(data["board_id"]),
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
            )
            .with_for_update()
        )
        process_node = await session.scalar(
            select(CanvasNode)
            .where(
                CanvasNode.board_id == UUID(data["board_id"]),
                CanvasNode.model_object_id == process_object.id,
                CanvasNode.deleted_at.is_(None),
            )
        )
        if board is None or process_node is None:
            raise ValueError("The BPMN definition is not placed on this board")
        canonical = definition.canonical_xml or ""
        if not canonical:
            raise ValueError("The BPMN definition has no canonical XML to adopt")
        semantic, diagram = _definition_digests(definition, process_object)
        selected: dict[str, Any] = {}
        # A parent with call activities imports its child processes; preview it with the offline
        # catalog its stored normative graph recorded, exactly as relocation does.
        preview = await asyncio.to_thread(
            preview_bpmn_xml_import,
            canonical,
            import_catalog=_stored_import_catalog(definition),
            selected_process_xml_id=data["process_xml_id"],
        )
        summary = bounded_bpmn_preview(
            preview,
            source_bytes=len(canonical.encode("utf-8")),
            source_sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        )
        if isinstance(summary.get("selectedView"), dict):
            selected = summary["selectedView"]
        if selected.get("processXmlId") != data["process_xml_id"]:
            raise ValueError("The stored BPMN does not select the requested process view")
        metadata = dict(process_object.metadata_values or {})
        metadata[MCP_BPMN_MARKER_KEY] = {
            "version": MCP_BPMN_MARKER_VERSION,
            "externalKey": data["external_key"],
            "boardName": board.name,
            "processXmlId": data["process_xml_id"],
            "diagramXmlId": selected.get("diagramXmlId"),
            "viewToken": selected.get("viewToken"),
            "sourceSha256": summary["sourceSha256"],
            "semanticSha256": semantic,
            "diagramSha256": diagram,
            "boardId": str(board.id),
            "definitionId": str(definition.id),
            "adoptedDefinitionRevision": definition.revision,
        }
        process_object.metadata_values = metadata
        await session.flush()
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user_id,
            event_type="bpmn.mcp_adoption.committed",
            entity_type="bpmn_definition",
            entity_id=definition.id,
            source="mcp",
            request_id=idempotency_key[:100],
            data={
                "external_key": data["external_key"],
                "definition_revision": definition.revision,
                "semantic_sha256": semantic,
            },
        )
        return {
            "operation": "adopt_canonical_bpmn",
            "externalKey": data["external_key"],
            "boardId": str(board.id),
            "boardName": board.name,
            "processId": str(process_node.id),
            "definitionId": str(definition.id),
            "definitionRevision": definition.revision,
            "processXmlId": data["process_xml_id"],
            "diagramXmlId": selected.get("diagramXmlId"),
            "semanticSha256": semantic,
            "diagramSha256": diagram,
        }

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="adopt_canonical_bpmn",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


def validate_canonical_bpmn_relocation_moves(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_MCP_BPMN_RELOCATION_MOVES:
        raise ValueError(
            f"moves must contain 1-{MAX_MCP_BPMN_RELOCATION_MOVES} BPMN relocations"
        )
    moves: list[dict[str, Any]] = []
    definition_ids: set[str] = set()
    board_revisions: dict[str, int] = {}
    required = {
        "definition_id",
        "source_board_id",
        "destination_board_id",
        "expected_definition_revision",
        "expected_source_board_revision",
        "expected_destination_board_revision",
        "destination_anchor",
    }
    for index, raw in enumerate(value):
        if not isinstance(raw, dict) or set(raw) != required:
            raise ValueError(f"moves[{index}] must contain exactly the documented relocation fields")
        definition_id = _uuid(raw.get("definition_id"), field=f"moves[{index}].definition_id")
        source_board_id = _uuid(
            raw.get("source_board_id"), field=f"moves[{index}].source_board_id"
        )
        destination_board_id = _uuid(
            raw.get("destination_board_id"), field=f"moves[{index}].destination_board_id"
        )
        if source_board_id == destination_board_id:
            raise ValueError(f"moves[{index}] must relocate the process to a different board")
        if definition_id in definition_ids:
            raise ValueError("Each BPMN definition may appear only once in a relocation batch")
        definition_ids.add(definition_id)
        expected_definition_revision = raw.get("expected_definition_revision")
        if (
            isinstance(expected_definition_revision, bool)
            or not isinstance(expected_definition_revision, int)
            or expected_definition_revision < 0
        ):
            raise ValueError(
                f"moves[{index}].expected_definition_revision must be a non-negative integer"
            )
        revisions: dict[str, int] = {}
        for field, board_id in (
            ("expected_source_board_revision", source_board_id),
            ("expected_destination_board_revision", destination_board_id),
        ):
            revision = raw.get(field)
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
                raise ValueError(f"moves[{index}].{field} must be a non-negative integer")
            existing = board_revisions.get(board_id)
            if existing is not None and existing != revision:
                raise ValueError("A board has conflicting expected revisions in the relocation batch")
            board_revisions[board_id] = revision
            revisions[field] = revision
        moves.append({
            "definition_id": definition_id,
            "source_board_id": source_board_id,
            "destination_board_id": destination_board_id,
            "expected_definition_revision": expected_definition_revision,
            **revisions,
            "destination_anchor": _placement_anchor(
                raw.get("destination_anchor"), field=f"moves[{index}].destination_anchor"
            ),
        })
    return sorted(moves, key=lambda item: item["definition_id"])


def _relocation_bounds(nodes: list[CanvasNode], *, dx: float = 0, dy: float = 0) -> dict[str, float]:
    minimum_x = min(float(node.x) for node in nodes) + dx
    minimum_y = min(float(node.y) for node in nodes) + dy
    maximum_x = max(float(node.x) + float(node.width) for node in nodes) + dx
    maximum_y = max(float(node.y) + float(node.height) for node in nodes) + dy
    return {
        "x": minimum_x,
        "y": minimum_y,
        "width": maximum_x - minimum_x,
        "height": maximum_y - minimum_y,
    }


def _relocation_rectangles_overlap(
    left: dict[str, float],
    right: dict[str, float],
    *,
    clearance: float = 80,
) -> bool:
    return (
        left["x"] < right["x"] + right["width"] + clearance
        and left["x"] + left["width"] + clearance > right["x"]
        and left["y"] < right["y"] + right["height"] + clearance
        and left["y"] + left["height"] + clearance > right["y"]
    )


def _definition_digests(definition: BpmnDefinition, process_object: ModelObject) -> tuple[str, str]:
    report = definition.validation_report if isinstance(definition.validation_report, dict) else {}
    di_validation = report.get("di_validation") if isinstance(report.get("di_validation"), dict) else {}
    marker = _marker(process_object) or {}
    semantic = str(report.get("semantic_sha256") or marker.get("semanticSha256") or "")
    diagram = str(di_validation.get("sha256") or marker.get("diagramSha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", semantic) or not re.fullmatch(r"[0-9a-f]{64}", diagram):
        raise ValueError("The canonical BPMN definition is missing stable semantic or diagram digests")
    return semantic, diagram


def _process_xml_identity(definition: BpmnDefinition) -> str:
    semantic = definition.semantic_document if isinstance(definition.semantic_document, dict) else {}
    process = semantic.get("process") if isinstance(semantic.get("process"), dict) else {}
    value = str(process.get("process_element_id") or process.get("xml_id") or "")
    if not value:
        raise ValueError("The canonical BPMN definition is missing its Process XML identity")
    return value


def _canonical_plan_sha256(plan: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(
        plan,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


async def _canonical_bpmn_relocation_plan_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    moves: list[dict[str, Any]],
    lock: bool,
) -> dict[str, Any]:
    project_query = select(Project.id).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    )
    if lock:
        project_query = project_query.with_for_update()
    if await session.scalar(project_query) is None:
        raise ValueError("Project not found")

    board_revision_expectations: dict[UUID, int] = {}
    source_board_ids: set[UUID] = set()
    destination_board_ids: set[UUID] = set()
    for move in moves:
        source_id = UUID(move["source_board_id"])
        destination_id = UUID(move["destination_board_id"])
        source_board_ids.add(source_id)
        destination_board_ids.add(destination_id)
        board_revision_expectations[source_id] = move["expected_source_board_revision"]
        board_revision_expectations[destination_id] = move["expected_destination_board_revision"]
    board_ids = sorted(board_revision_expectations, key=str)
    board_query = (
        select(Board)
        .where(
            Board.id.in_(board_ids),
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        )
        .order_by(Board.id)
    )
    if lock:
        board_query = board_query.with_for_update().execution_options(populate_existing=True)
    boards = list(await session.scalars(board_query))
    boards_by_id = {board.id: board for board in boards}
    if set(boards_by_id) != set(board_ids):
        raise ValueError("Every relocation board must be a live board in this project")
    for board_id in board_ids:
        board = boards_by_id[board_id]
        expected = board_revision_expectations[board_id]
        if board.revision != expected:
            raise ValueError(
                f"Board {board_id} changed: expected revision {expected}, current revision is {board.revision}"
            )
        if await effective_permission(session, project_id, user_id, "board", board_id) != "edit":
            raise ValueError("Every relocation board must be available with edit permission")

    definition_ids = [UUID(move["definition_id"]) for move in moves]
    definition_query = (
        select(BpmnDefinition, ModelObject)
        .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
        .where(
            BpmnDefinition.id.in_(definition_ids),
            BpmnDefinition.project_id == project_id,
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
        )
        .order_by(BpmnDefinition.id)
    )
    if lock:
        definition_query = definition_query.with_for_update().execution_options(populate_existing=True)
    definition_rows = list((await session.execute(definition_query)).all())
    definitions = {
        definition.id: (definition, process_object)
        for definition, process_object in definition_rows
        if definition.project_id == project_id
        and process_object.project_id == project_id
        and process_object.deleted_at is None
    }
    if set(definitions) != set(definition_ids):
        raise ValueError("Every BPMN definition must be live and belong to this project")
    for _definition, process_object in definitions.values():
        if await effective_permission(
            session,
            project_id,
            user_id,
            "model_object",
            process_object.id,
        ) != "edit":
            # Do not load or reveal any process geometry when the canonical
            # process object itself is hidden or read-only for this caller.
            raise ValueError(
                "Every BPMN process must be available with edit permission"
            )

    source_node_query = (
        select(CanvasNode)
        .where(CanvasNode.board_id.in_(sorted(source_board_ids, key=str)), CanvasNode.deleted_at.is_(None))
        .order_by(CanvasNode.id)
    )
    source_edge_query = (
        select(CanvasEdge)
        .where(CanvasEdge.board_id.in_(sorted(source_board_ids, key=str)), CanvasEdge.deleted_at.is_(None))
        .order_by(CanvasEdge.id)
    )
    if lock:
        source_node_query = source_node_query.with_for_update().execution_options(populate_existing=True)
        source_edge_query = source_edge_query.with_for_update().execution_options(populate_existing=True)
    source_nodes = list(await session.scalars(source_node_query))
    source_edges = list(await session.scalars(source_edge_query))
    nodes_by_board: dict[UUID, list[CanvasNode]] = {}
    edges_by_board: dict[UUID, list[CanvasEdge]] = {}
    for node in source_nodes:
        nodes_by_board.setdefault(node.board_id, []).append(node)
    for edge in source_edges:
        edges_by_board.setdefault(edge.board_id, []).append(edge)

    all_project_nodes = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
        )
        .order_by(CanvasNode.id)
    ))
    detailed_moves: list[dict[str, Any]] = []
    blockers: list[dict[str, Any]] = []
    board_links: list[dict[str, Any]] = []
    preserved_process_links: list[dict[str, Any]] = []

    for move in moves:
        definition_id = UUID(move["definition_id"])
        source_board_id = UUID(move["source_board_id"])
        destination_board_id = UUID(move["destination_board_id"])
        definition, process_object = definitions[definition_id]
        if definition.revision != move["expected_definition_revision"]:
            raise ValueError(
                f"Definition {definition_id} changed: expected revision "
                f"{move['expected_definition_revision']}, current revision is {definition.revision}"
            )
        roots = [
            node for node in nodes_by_board.get(source_board_id, [])
            if node.node_type == "bpmnContainer" and node.model_object_id == process_object.id
        ]
        if len(roots) != 1:
            raise ValueError("Each canonical BPMN definition must have exactly one live root on its source board")
        root = roots[0]
        access = (root.payload or {}).get("bpmn_financial_controls_access")
        if isinstance(access, dict) and bool(access.get("enabled")):
            authorized = {str(value) for value in access.get("authorized_user_ids", []) if value}
            if str(user_id) not in authorized:
                raise ValueError("The user is not authorized to relocate a governed BPMN process")

        board_nodes = nodes_by_board.get(source_board_id, [])
        aggregate_ids: set[UUID] = {root.id}
        changed = True
        while changed:
            changed = False
            for node in board_nodes:
                payload = node.payload if isinstance(node.payload, dict) else {}
                if (
                    node.id not in aggregate_ids
                    and (
                        node.parent_node_id in aggregate_ids
                        or str(payload.get("bpmn_process_container_id") or "") == str(root.id)
                    )
                ):
                    aggregate_ids.add(node.id)
                    changed = True
        aggregate_nodes = sorted(
            (node for node in board_nodes if node.id in aggregate_ids), key=lambda item: str(item.id)
        )
        external_parents = [
            {
                "nodeId": str(node.id),
                "parentNodeId": str(node.parent_node_id),
            }
            for node in aggregate_nodes
            if node.parent_node_id is not None and node.parent_node_id not in aggregate_ids
        ]
        if external_parents:
            blockers.append({
                "code": "bpmn_relocation_external_parent",
                "definitionId": str(definition.id),
                "items": external_parents,
            })

        internal_edges: list[CanvasEdge] = []
        external_connectors: list[dict[str, Any]] = []
        for edge in edges_by_board.get(source_board_id, []):
            source_inside = edge.source_node_id in aggregate_ids
            target_inside = edge.target_node_id in aggregate_ids
            if not source_inside and not target_inside:
                continue
            if (
                source_inside
                and target_inside
                and isinstance(edge.style, dict)
                and edge.style.get("bpmnFlow") is True
            ):
                internal_edges.append(edge)
            else:
                external_connectors.append({
                    "edgeId": str(edge.id),
                    "sourceNodeId": str(edge.source_node_id) if edge.source_node_id else None,
                    "targetNodeId": str(edge.target_node_id) if edge.target_node_id else None,
                    "bpmnFlow": bool(isinstance(edge.style, dict) and edge.style.get("bpmnFlow") is True),
                })
        internal_edges.sort(key=lambda item: str(item.id))
        if external_connectors:
            blockers.append({
                "code": "bpmn_relocation_boundary_connector",
                "definitionId": str(definition.id),
                "items": external_connectors,
            })

        anchor = move["destination_anchor"]
        dx = float(anchor["x"]) - float(root.x)
        dy = float(anchor["y"]) - float(root.y)
        semantic_sha256, diagram_sha256 = _definition_digests(definition, process_object)
        marker = _marker(process_object)
        detailed_moves.append({
            "definitionId": str(definition.id),
            "definitionRevision": definition.revision,
            "processId": str(process_object.id),
            "processXmlId": _process_xml_identity(definition),
            "rootContainerId": str(root.id),
            "sourceBoard": {
                "id": str(source_board_id),
                "name": boards_by_id[source_board_id].name,
                "revision": boards_by_id[source_board_id].revision,
            },
            "destinationBoard": {
                "id": str(destination_board_id),
                "name": boards_by_id[destination_board_id].name,
                "revision": boards_by_id[destination_board_id].revision,
            },
            "destinationAnchor": anchor,
            "translation": {"x": dx, "y": dy, "layerDelta": anchor["layer_index"] - root.layer_index},
            "beforeBounds": _relocation_bounds(aggregate_nodes),
            "afterBounds": _relocation_bounds(aggregate_nodes, dx=dx, dy=dy),
            "nodes": [
                {
                    "id": str(node.id),
                    "modelObjectId": str(node.model_object_id) if node.model_object_id else None,
                    "nodeType": node.node_type,
                    "parentNodeId": str(node.parent_node_id) if node.parent_node_id else None,
                    "semanticKey": str((node.payload or {}).get("bpmn_semantic_key") or "") or None,
                }
                for node in aggregate_nodes
            ],
            "edges": [
                {
                    "id": str(edge.id),
                    "modelObjectId": str(edge.model_object_id) if edge.model_object_id else None,
                    "sourceNodeId": str(edge.source_node_id) if edge.source_node_id else None,
                    "targetNodeId": str(edge.target_node_id) if edge.target_node_id else None,
                }
                for edge in internal_edges
            ],
            "externalParents": external_parents,
            "externalConnectors": external_connectors,
            "semanticSha256": semantic_sha256,
            "diagramSha256": diagram_sha256,
            "canonicalXmlSha256": hashlib.sha256(definition.canonical_xml.encode("utf-8")).hexdigest(),
            "mcpOwnershipMarkerPresent": marker is not None,
        })

        for owner in all_project_nodes:
            raw_links = (owner.payload or {}).get(CONTENT_LINKS_KEY)
            try:
                links = canonicalize_content_links(raw_links)
            except ValueError:
                continue
            for link in links:
                row = {
                    "ownerNodeId": str(owner.id),
                    "ownerBoardId": str(owner.board_id),
                    "linkId": link["id"],
                    "label": link["label"],
                    "targetBoardId": link.get("boardId"),
                    "targetNodeId": link.get("nodeId"),
                }
                if link["kind"] == "board" and link.get("boardId") == str(source_board_id):
                    board_links.append(row)
                elif link["kind"] == "process" and link.get("nodeId") == str(root.id):
                    preserved_process_links.append(row)

    # Evaluate the final board state, not the pre-move state. This permits an
    # atomic swap while refusing the overlapping imports that previously left
    # users with stacked, hard-to-select process containers.
    moving_node_ids = {
        UUID(item["id"])
        for planned in detailed_moves
        for item in planned["nodes"]
    }
    retained_roots_by_board: dict[UUID, list[CanvasNode]] = {}
    for node in all_project_nodes:
        if node.id in moving_node_ids or node.parent_node_id is not None:
            continue
        retained_roots_by_board.setdefault(node.board_id, []).append(node)
    incoming_by_board: dict[UUID, list[dict[str, Any]]] = {}
    for planned in detailed_moves:
        destination_id = UUID(planned["destinationBoard"]["id"])
        candidate = planned["afterBounds"]
        collisions = [
            {
                "nodeId": str(node.id),
                "nodeType": node.node_type,
                "bounds": {
                    "x": float(node.x),
                    "y": float(node.y),
                    "width": float(node.width),
                    "height": float(node.height),
                },
            }
            for node in retained_roots_by_board.get(destination_id, [])
            if _relocation_rectangles_overlap(candidate, {
                "x": float(node.x),
                "y": float(node.y),
                "width": float(node.width),
                "height": float(node.height),
            })
        ]
        collisions.extend({
            "definitionId": other["definitionId"],
            "rootContainerId": other["rootContainerId"],
            "bounds": other["afterBounds"],
        } for other in incoming_by_board.get(destination_id, [])
            if _relocation_rectangles_overlap(candidate, other["afterBounds"]))
        if collisions:
            blockers.append({
                "code": "bpmn_relocation_destination_collision",
                "definitionId": planned["definitionId"],
                "destinationBoardId": str(destination_id),
                "clearance": 80,
                "items": collisions,
            })
        incoming_by_board.setdefault(destination_id, []).append(planned)

    plan = {
        "operation": "relocate_canonical_bpmn",
        "projectId": str(project_id),
        "moveCount": len(detailed_moves),
        "moves": detailed_moves,
        "sourceBoardRevisions": [
            {"boardId": str(board_id), "revision": boards_by_id[board_id].revision}
            for board_id in sorted(source_board_ids, key=str)
        ],
        "destinationBoardRevisions": [
            {"boardId": str(board_id), "revision": boards_by_id[board_id].revision}
            for board_id in sorted(destination_board_ids, key=str)
        ],
        "boardLinksNeedingAttention": sorted(
            {json.dumps(item, sort_keys=True): item for item in board_links}.values(),
            key=lambda item: (item["ownerNodeId"], item["linkId"]),
        ),
        "preservedProcessLinks": sorted(
            {json.dumps(item, sort_keys=True): item for item in preserved_process_links}.values(),
            key=lambda item: (item["ownerNodeId"], item["linkId"]),
        ),
        "blockers": blockers,
        "canApply": not blockers,
    }
    return {**plan, "planSha256": _canonical_plan_sha256(plan)}


async def preview_canonical_bpmn_relocation(
    project_id: UUID,
    user_id: UUID,
    moves: list[dict[str, Any]],
) -> dict[str, Any]:
    data = validate_canonical_bpmn_relocation_moves(moves)
    async with SessionLocal() as session:
        return await _canonical_bpmn_relocation_plan_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            moves=data,
            lock=False,
        )


async def prepare_canonical_bpmn_relocation(
    project_id: UUID,
    user_id: UUID,
    *,
    moves: list[dict[str, Any]],
    plan_sha256: str,
) -> dict[str, Any]:
    data = validate_canonical_bpmn_relocation_moves(moves)
    if not re.fullmatch(r"[0-9a-f]{64}", str(plan_sha256 or "")):
        raise ValueError("plan_sha256 must be a SHA-256 hex digest returned by relocation preview")
    async with SessionLocal() as session:
        plan = await _canonical_bpmn_relocation_plan_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            moves=data,
            lock=False,
        )
    if plan["planSha256"] != plan_sha256:
        raise ValueError("The BPMN relocation preview changed; create and inspect a new preview")
    if not plan["canApply"]:
        raise ValueError("The BPMN relocation preview contains blocking external relationships")
    return {"moves": data, "plan_sha256": plan_sha256, "preview": plan}


def _translate_endpoint(value: Any, *, dx: float, dy: float) -> dict[str, Any]:
    translated = dict(value) if isinstance(value, dict) else {}
    if isinstance(translated.get("x"), (int, float)) and not isinstance(translated.get("x"), bool):
        translated["x"] = float(translated["x"]) + dx
    if isinstance(translated.get("y"), (int, float)) and not isinstance(translated.get("y"), bool):
        translated["y"] = float(translated["y"]) + dy
    return translated


async def apply_canonical_bpmn_relocation_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:
    moves = validate_canonical_bpmn_relocation_moves(payload.get("moves"))
    expected_plan_sha256 = str(payload.get("plan_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_plan_sha256):
        raise ValueError("plan_sha256 must be a SHA-256 hex digest returned by relocation preview")
    plan = await _canonical_bpmn_relocation_plan_in_session(
        session,
        project_id=project_id,
        user_id=user_id,
        moves=moves,
        lock=True,
    )
    if plan["planSha256"] != expected_plan_sha256:
        raise ValueError("The BPMN relocation preview changed; no processes were moved")
    if not plan["canApply"]:
        raise ValueError(
            "The BPMN relocation has blocking relationships or destination collisions; "
            "no processes were moved"
        )

    expected_board_revisions: dict[UUID, int] = {}
    for move in moves:
        expected_board_revisions[UUID(move["source_board_id"])] = move["expected_source_board_revision"]
        expected_board_revisions[UUID(move["destination_board_id"])] = move["expected_destination_board_revision"]
    claimed_boards: dict[UUID, Board] = {}
    for board_id in sorted(expected_board_revisions, key=str):
        try:
            claimed_boards[board_id] = await claim_board_revision(
                session,
                board_id=board_id,
                project_id=project_id,
                expected_revision=expected_board_revisions[board_id],
            )
        except BoardRevisionConflict as error:
            raise ValueError(f"Board {board_id} changed before relocation: {error}") from error

    actor = await session.get(User, user_id)
    if actor is None or not actor.is_active:
        raise ValueError("The BPMN relocation actor is unavailable")
    readback: list[dict[str, Any]] = []
    for planned in plan["moves"]:
        source_board_id = UUID(planned["sourceBoard"]["id"])
        destination_board_id = UUID(planned["destinationBoard"]["id"])
        dx = float(planned["translation"]["x"])
        dy = float(planned["translation"]["y"])
        layer_delta = int(planned["translation"]["layerDelta"])
        node_ids = [UUID(item["id"]) for item in planned["nodes"]]
        edge_ids = [UUID(item["id"]) for item in planned["edges"]]
        nodes = list(await session.scalars(
            select(CanvasNode).where(CanvasNode.id.in_(node_ids)).order_by(CanvasNode.id).with_for_update()
        ))
        edges = list(await session.scalars(
            select(CanvasEdge).where(CanvasEdge.id.in_(edge_ids)).order_by(CanvasEdge.id).with_for_update()
        )) if edge_ids else []
        if len(nodes) != len(node_ids) or len(edges) != len(edge_ids):
            raise ValueError("The BPMN aggregate changed after preview; no processes were moved")
        for node in nodes:
            if node.board_id != source_board_id:
                raise ValueError("The BPMN aggregate changed boards after preview; no processes were moved")
            node.board_id = destination_board_id
            node.x = float(node.x) + dx
            node.y = float(node.y) + dy
            node.layer_index += layer_delta
        for edge in edges:
            if edge.board_id != source_board_id:
                raise ValueError("A BPMN connector changed boards after preview; no processes were moved")
            edge.board_id = destination_board_id
            edge.source = _translate_endpoint(edge.source, dx=dx, dy=dy)
            edge.target = _translate_endpoint(edge.target, dx=dx, dy=dy)
            edge.waypoints = [
                {**point, "x": float(point["x"]) + dx, "y": float(point["y"]) + dy}
                for point in (edge.waypoints or [])
                if isinstance(point, dict) and "x" in point and "y" in point
            ]
        definition_id = UUID(planned["definitionId"])
        definition = await session.get(BpmnDefinition, definition_id)
        process_object = await session.get(ModelObject, UUID(planned["processId"]))
        if definition is None or process_object is None:
            raise ValueError("The canonical BPMN identity changed after preview; no processes were moved")
        original_document = BpmnProcessDocument.model_validate(definition.semantic_document)
        original_layout = layout_document(original_document)
        root = next(node for node in nodes if str(node.id) == planned["rootContainerId"])
        original_root = original_layout.nodes[original_document.process.key]
        document = translate_bpmn_document_geometry(
            original_document,
            dx=float(root.x) - original_root.x,
            dy=float(root.y) - original_root.y,
        )
        layout = layout_document(document)
        canonical = serialize_bpmn_document(document, layout)
        xml_result = validate_bpmn_xml(
            canonical.xml,
            import_catalog=normative_import_catalog(document.normative_document)
            if document.normative_document is not None else None,
            normative_authority=document.normative_document is not None,
        )
        if not xml_result.report.valid:
            raise ValueError("The relocated BPMN source failed XML validation")
        definition.revision += 1
        definition.semantic_document = canonical.semantic_document.model_dump(mode="json")
        definition.canonical_xml = canonical.xml
        definition.updated_by_id = user_id
        definition.validation_report = {
            **(definition.validation_report or {}),
            "semantic_sha256": canonical.semantic_sha256,
            **({"normative_authoring_graph_sha256": normative_authoring_graph_sha256(document.normative_document)}
               if document.normative_document is not None else {}),
            **_canonical_validation_evidence(document, canonical, layout, xml_result),
        }
        await session.flush()
        state = await _load_canvas_state(
            session, board=claimed_boards[destination_board_id], process_id=root.id,
        )
        post_report = _accepted_findings_as_warnings(
            _post_report(document, root, state.nodes_by_key, state.edges_by_key),
            accepted_findings=_accepted_import_finding_identities(definition),
        )
        _raise_if_invalid(post_report, code="bpmn_relocation_projection_invalid")
        definition.validation_report = {
            **definition.validation_report,
            "post_validation": post_report.model_dump(mode="json"),
            "canvas_state": bpmn_canvas_validation_evidence(
                board=claimed_boards[destination_board_id], process=root,
                nodes_by_key=state.nodes_by_key, edges_by_key=state.edges_by_key,
                model_objects_by_id=state.model_objects_by_id,
            ),
        }
        marker = _marker(process_object)
        if marker is not None:
            metadata = dict(process_object.metadata_values or {})
            metadata[MCP_BPMN_MARKER_KEY] = {
                **marker,
                "boardId": str(destination_board_id),
                "boardName": claimed_boards[destination_board_id].name,
                "semanticSha256": canonical.semantic_sha256,
                "diagramSha256": canonical.diagram_sha256,
            }
            process_object.metadata_values = metadata
        readback.append({
            "definitionId": planned["definitionId"],
            "definitionRevision": definition.revision,
            "processId": planned["processId"],
            "processXmlId": planned["processXmlId"],
            "rootContainerId": planned["rootContainerId"],
            "sourceBoardId": str(source_board_id),
            "sourceBoardRevision": claimed_boards[source_board_id].revision,
            "destinationBoardId": str(destination_board_id),
            "destinationBoardRevision": claimed_boards[destination_board_id].revision,
            "beforeBounds": planned["beforeBounds"],
            "afterBounds": planned["afterBounds"],
            "nodeIds": [item["id"] for item in planned["nodes"]],
            "edgeIds": [item["id"] for item in planned["edges"]],
            "semanticSha256": canonical.semantic_sha256,
            "diagramSha256": canonical.diagram_sha256,
            "canonicalXmlSha256": hashlib.sha256(canonical.xml.encode("utf-8")).hexdigest(),
        })
    await session.flush()
    version = await create_project_version(
        session,
        project_id,
        actor,
        f"Relocate {len(readback)} canonical BPMN process{'es' if len(readback) != 1 else ''}"[:500],
        commit=False,
    )
    # Relocation changes the canonical persisted projection (board and geometry).
    # Bind authority to the immutable post-move snapshot, as successor publication
    # does, so subsequent checked authoring validates the actual owning board.
    for item in readback:
        moved_definition = await session.get(BpmnDefinition, UUID(item["definitionId"]))
        if moved_definition is None:
            raise ValueError("The relocated BPMN definition is unavailable")
        moved_definition.validated_version_id = version.id
    await session.flush()
    audit = record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type="bpmn.mcp_relocation.committed",
        entity_type="project",
        entity_id=project_id,
        source="mcp",
        request_id=request_id[:100],
        data={
            "plan_sha256": expected_plan_sha256,
            "project_version_id": str(version.id),
            "definition_ids": [item["definitionId"] for item in readback],
            "board_revisions": {
                str(board_id): board.revision for board_id, board in claimed_boards.items()
            },
        },
    )
    await session.flush()
    return {
        "operation": "relocate_canonical_bpmn",
        "planSha256": expected_plan_sha256,
        "projectVersionId": str(version.id),
        "auditReference": str(audit.id),
        "boardRevisions": [
            {
                "boardId": str(board_id),
                "previousRevision": expected_board_revisions[board_id],
                "revision": claimed_boards[board_id].revision,
            }
            for board_id in sorted(claimed_boards, key=str)
        ],
        "moves": readback,
        "boardLinksNeedingAttention": plan["boardLinksNeedingAttention"],
        "preservedProcessLinks": plan["preservedProcessLinks"],
    }


async def relocate_canonical_bpmn(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    plan_sha256 = str(payload.get("plan_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", plan_sha256):
        raise ValueError("plan_sha256 must be a SHA-256 hex digest returned by relocation preview")
    prepared = {
        "moves": validate_canonical_bpmn_relocation_moves(payload.get("moves")),
        "plan_sha256": plan_sha256,
    }

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_canonical_bpmn_relocation_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            payload=prepared,
            request_id=idempotency_key,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="relocate_canonical_bpmn",
        idempotency_key=idempotency_key,
        payload=prepared,
        mutation=mutate,
    )


__all__ = (
    "MAX_MCP_BPMN_FINDINGS",
    "MAX_MCP_BPMN_VIEWS",
    "MAX_MCP_BPMN_XML_BYTES",
    "adopt_canonical_bpmn",
    "apply_canonical_bpmn_import_in_session",
    "apply_canonical_bpmn_relocation_in_session",
    "bpmn_import_proposal_payload_view",
    "import_canonical_bpmn",
    "relocate_canonical_bpmn",
    "revise_canonical_bpmn",
    "prepare_canonical_bpmn_import",
    "prepare_canonical_bpmn_relocation",
    "preview_canonical_bpmn_import",
    "preview_canonical_bpmn_relocation",
    "validate_canonical_bpmn_adoption_payload",
    "validate_canonical_bpmn_import_payload",
    "validate_canonical_bpmn_relocation_moves",
    "validate_canonical_bpmn_successor_payload",
)
