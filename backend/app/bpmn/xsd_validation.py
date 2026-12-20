from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from threading import RLock

from .schemas import BpmnValidationFinding


SCHEMA_DIRECTORY = Path(__file__).with_name("vendor") / "omg-bpmn-2.0.2"
SCHEMA_MANIFEST = SCHEMA_DIRECTORY / "checksums.json"
ROOT_SCHEMA_NAME = "BPMN20.xsd"
EXPECTED_SCHEMA_FILES = frozenset({
    "BPMN20.xsd",
    "BPMNDI.xsd",
    "DC.xsd",
    "DI.xsd",
    "Semantic.xsd",
})


# A shared compiled schema also owns its most recent diagnostic log.
_SCHEMA_VALIDATION_LOCK = RLock()


class PinnedBpmnSchemaError(RuntimeError):
    pass


def _load_lxml():
    try:
        from lxml import etree
    except ImportError as error:  # pragma: no cover - deployment dependency guard
        raise PinnedBpmnSchemaError("lxml is required for pinned OMG BPMN XSD validation") from error
    return etree


def verify_pinned_schema_bundle() -> str:
    """Verify exact file membership and SHA-256 digests; return bundle fingerprint."""

    try:
        manifest = json.loads(SCHEMA_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PinnedBpmnSchemaError(f"Cannot read pinned BPMN schema manifest: {error}") from error
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != EXPECTED_SCHEMA_FILES:
        raise PinnedBpmnSchemaError("Pinned BPMN schema manifest must name exactly the five official OMG XSD files")
    actual_entries: list[str] = []
    for name in sorted(EXPECTED_SCHEMA_FILES):
        expected = str(files.get(name) or "")
        if len(expected) != 64:
            raise PinnedBpmnSchemaError(f"Pinned checksum for {name} is invalid")
        path = SCHEMA_DIRECTORY / name
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise PinnedBpmnSchemaError(f"Pinned OMG BPMN schema {name} is unavailable: {error}") from error
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected:
            raise PinnedBpmnSchemaError(f"Pinned OMG BPMN schema checksum mismatch for {name}")
        actual_entries.append(f"{name}:{actual}")
    return hashlib.sha256("\n".join(actual_entries).encode()).hexdigest()


def _safe_schema_path(url: str) -> Path | None:
    """Resolve only a basename from the checksum-pinned allowlist."""

    clean_url = url.split("?", 1)[0].split("#", 1)[0]
    name = Path(clean_url).name
    if name not in EXPECTED_SCHEMA_FILES:
        return None
    candidate = (SCHEMA_DIRECTORY / name).resolve()
    if candidate.parent != SCHEMA_DIRECTORY.resolve():
        return None
    return candidate


@lru_cache(maxsize=4)
def _compiled_schema(bundle_fingerprint: str):
    del bundle_fingerprint  # cache key proves the verified bundle identity
    etree = _load_lxml()

    class OfflinePinnedResolver(etree.Resolver):
        def resolve(self, url, _public_id, context):
            candidate = _safe_schema_path(str(url))
            if candidate is None:
                raise PinnedBpmnSchemaError(f"BPMN XSD attempted to resolve a non-pinned resource: {url}")
            return self.resolve_filename(str(candidate), context)

    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        recover=False,
    )
    parser.resolvers.add(OfflinePinnedResolver())
    root_path = SCHEMA_DIRECTORY / ROOT_SCHEMA_NAME
    try:
        root = etree.fromstring(root_path.read_bytes(), parser=parser, base_url=root_path.as_uri())
        return etree.XMLSchema(etree.ElementTree(root))
    except (OSError, etree.XMLSyntaxError, etree.XMLSchemaParseError, PinnedBpmnSchemaError) as error:
        raise PinnedBpmnSchemaError(f"Pinned OMG BPMN schema set could not be compiled: {error}") from error


class PinnedOmgBpmn202XsdValidator:
    """Offline validator for the checksum-pinned official OMG BPMN 2.0.2 set."""

    @property
    def identity(self) -> str:
        return f"omg-bpmn-2.0.2-dtc-10-05-04:{verify_pinned_schema_bundle()[:16]}"

    def validate(self, xml: bytes) -> list[BpmnValidationFinding]:
        etree = _load_lxml()
        fingerprint = verify_pinned_schema_bundle()
        schema = _compiled_schema(fingerprint)
        try:
            parser = etree.XMLParser(
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                dtd_validation=False,
                huge_tree=False,
                recover=False,
            )
            document = etree.fromstring(xml, parser=parser)
        except etree.XMLSyntaxError as error:
            return [BpmnValidationFinding(
                code="normative_xsd_validation_failed",
                severity="error",
                message=f"OMG BPMN 2.0.2 XSD parser rejected the XML: {error}",
                suggested_fix="Correct the BPMN model/DI XML to satisfy the pinned official schema set.",
            )]
        findings: list[BpmnValidationFinding] = []
        with _SCHEMA_VALIDATION_LOCK:
            if schema.validate(document):
                return []
            for entry in list(schema.error_log)[:50]:
                findings.append(BpmnValidationFinding(
                    code="normative_xsd_validation_failed",
                    severity="error",
                    message=f"OMG BPMN 2.0.2 XSD: {entry.message[:850]}",
                    element_refs=[f"xml-line:{entry.line}"] if entry.line else [],
                    suggested_fix="Correct the BPMN model/DI XML to satisfy the pinned official schema set.",
                    data={"domain": entry.domain_name, "type": entry.type_name, "level": entry.level_name},
                ))
        if not findings:
            findings.append(BpmnValidationFinding(
                code="normative_xsd_validation_failed",
                severity="error",
                message="The document failed the pinned OMG BPMN 2.0.2 XSD set without a diagnostic.",
            ))
        return findings


PINNED_OMG_BPMN_202_XSD_VALIDATOR = PinnedOmgBpmn202XsdValidator()
