from __future__ import annotations

"""Bounded public projections for BPMN validation and operation errors."""

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .schemas import BpmnValidationReport

MAX_PUBLIC_ERROR_SAMPLES = 24
MAX_PUBLIC_ERROR_BYTES = 64 * 1024
MAX_PUBLIC_MESSAGE_BYTES = 768
MAX_PUBLIC_REFERENCE_BYTES = 256
MAX_PUBLIC_REFERENCES = 8


def truncate_utf8(value: Any, byte_limit: int) -> str:
    encoded = str(value).encode("utf-8", errors="replace")
    if len(encoded) <= byte_limit:
        return encoded.decode("utf-8")
    suffix = "…".encode("utf-8")
    return (encoded[: max(0, byte_limit - len(suffix))]
            .decode("utf-8", errors="ignore") + "…")


def bounded_public_diagnostics(
    values: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    # Hash and count the full encounter-ordered diagnostic stream without
    # retaining it. Public samples stay bounded even when the internal
    # validator legitimately reports tens of thousands of findings.
    digest = hashlib.sha256()
    count = 0
    samples: list[dict[str, Any]] = []
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    sample_bytes_exhausted = False
    for index, raw_value in enumerate(values):
        value = dict(raw_value)
        digest.update(str(index).encode())
        digest.update(b"\0")
        digest.update(json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode())
        digest.update(b"\0")
        count += 1
        raw_refs = value.get("element_refs") or value.get("refs") or ()
        if isinstance(raw_refs, (str, bytes)):
            raw_refs = (raw_refs,)
        elif not isinstance(raw_refs, Sequence):
            raw_refs = tuple(raw_refs) if isinstance(raw_refs, Iterable) else ()
        refs = tuple(
            truncate_utf8(ref, MAX_PUBLIC_REFERENCE_BYTES)
            for ref in raw_refs[:MAX_PUBLIC_REFERENCES]
        )
        code = truncate_utf8(value.get("code") or "bpmn_error", 120)
        message = truncate_utf8(
            value.get("message") or "The BPMN operation was rejected",
            MAX_PUBLIC_MESSAGE_BYTES,
        )
        identity = (code, message, refs)
        if (
            sample_bytes_exhausted
            or identity in seen
            or len(samples) >= MAX_PUBLIC_ERROR_SAMPLES
        ):
            continue
        seen.add(identity)
        sample: dict[str, Any] = {
            "code": code,
            "message": message,
            "element_refs": list(refs),
        }
        if value.get("severity") is not None:
            sample["severity"] = truncate_utf8(value["severity"], 24)
        if value.get("operation_index") is not None:
            sample["operation_index"] = value["operation_index"]
        if value.get("occurrence_key") is not None:
            sample["occurrence_key"] = truncate_utf8(
                value["occurrence_key"], MAX_PUBLIC_REFERENCE_BYTES
            )
        candidate = [*samples, sample]
        if len(json.dumps(candidate, ensure_ascii=False, default=str).encode()) > (
            MAX_PUBLIC_ERROR_BYTES // 2
        ):
            sample_bytes_exhausted = True
            continue
        samples.append(sample)
    return {
        "diagnostics": samples,
        "diagnostic_count": count,
        "diagnostic_sequence_sha256": digest.hexdigest(),
        "diagnostics_truncated": len(samples) < count,
    }


def bounded_public_report(report: BpmnValidationReport) -> dict[str, Any]:
    bounded = bounded_public_diagnostics(
        item.model_dump(mode="json") for item in report.findings
    )
    return {
        "standard": report.standard,
        "profile": report.profile,
        "validation_scope": report.validation_scope,
        "validator_version": report.validator_version,
        "supported_element_matrix_version": report.supported_element_matrix_version,
        "phase": report.phase,
        "valid": report.valid,
        "error_count": report.error_count,
        "warning_count": report.warning_count,
        "finding_count": len(report.findings),
        "findings": bounded["diagnostics"],
        "finding_sequence_sha256": bounded["diagnostic_sequence_sha256"],
        "findings_truncated": bounded["diagnostics_truncated"],
        "validated_version_ref": report.validated_version_ref,
        "process_modeling_conformance_ready": (
            report.process_modeling_conformance_ready
        ),
        "conformance_gap_codes": [
            truncate_utf8(value, 120)
            for value in report.conformance_gap_codes[:MAX_PUBLIC_ERROR_SAMPLES]
        ],
    }


__all__ = (
    "MAX_PUBLIC_ERROR_BYTES",
    "bounded_public_diagnostics",
    "bounded_public_report",
    "truncate_utf8",
)
