from __future__ import annotations

"""Build-only registry for exact, registry-owned BPMN evidence runners.

The registry has no receipt/report ingestion API.  Its definitions are pinned
to this repository's runner source, schema-derived ledgers, immutable fixtures,
exact row IDs, and invariant output-artifact projections.  Verification always
executes the built-in runners itself against the supplied database factory.

This module intentionally does *not* feed the runtime conformance gate.  An
independent activation review is required before any verified build coverage
may affect public readiness.
"""

from collections import Counter
import ast
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from typing import Mapping

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .capability_evidence_registry import (
    capability_evidence_registry,
    normative_applicability_projection,
)
from .capability_manifest import capability_manifest
from .capability_stage_runner import (
    CORE_NATIVE_RUNNER_ID,
    CORE_SEMANTIC_METADATA_RUNNER_ID,
    EXTENSION_FREE_CORE_NATIVE_XML,
    UNICODE_LONG_EXTENSION_FREE_CORE_NATIVE_XML,
    ExactCapabilityEvidenceExecution,
    _author_document,
    _unicode_long_author_document,
    core_native_target_evidence_ids,
    core_semantic_metadata_target_evidence_ids,
    run_core_native_capability_evidence,
    run_core_semantic_metadata_capability_evidence,
)


__all__ = (
    "BuiltinCoverageDriftError",
    "BuiltinCoverageRegistry",
    "BuiltinCoverageVerification",
    "BuiltinRunnerDefinition",
    "BuiltinRunnerVerification",
    "builtin_coverage_registry",
    "builtin_coverage_status",
    "activated_builtin_coverage_status",
    "clear_activated_builtin_coverage_status_cache",
    "verify_builtin_coverage",
)


class BuiltinCoverageDriftError(RuntimeError):
    """Raised when checked runner code/fixtures/artifacts no longer match pins."""


_PUBLIC_ACTIVATION_AUDIT_APPROVAL: tuple[str, str, str] | None = None


# This pin is computed over the normalized AST of this verifier module.  The
# value assigned here and the approval value above are the only normalized
# fields, preventing either recursive self-hashing or an approval-only repin.
_PINNED_SELF_VERIFIER_PROJECTION_SHA256 = (
    "70a7d723fea0ff0c28afdfefedac2d7df596952f0d1639d556321bfcf48ade93"
)


_PINNED_MANIFEST_SHA256 = (
    "f79f406e995b91436f71bb08928a88e680dc5fbc4f77b51f1ea82f38e34f5b86"
)
_PINNED_EVIDENCE_REGISTRY_SHA256 = (
    "9791f3c200a733a6d4620c2f865f34ebdf0fc3e96cef6fdb082723b8050594dc"
)
_PINNED_APPLICABILITY_SHA256 = (
    "9815497ed5f1ed33e20fd30347e98643e5fc5bde91a7a4b09d7edeff2a3086a3"
)
_PINNED_STAGE_RUNNER_SOURCE_SHA256 = (
    "c6e17432d941a76e497f3fc62a629d4d4f8464eaf7abb58c84a28fb1bd0b0d93"
)
_PINNED_EXTENSION_FREE_FIXTURE_SHA256 = (
    "02d4fbcfd8f173e91c8c8dfdee40a196ab6abf99d7b04c0fa90d47e5136a6f09"
)
_PINNED_PUBLIC_AUTHOR_FIXTURE_SHA256 = (
    "03a9db89765c9fa7ca2447e451fa01af3d171fa5ec519ce78635d330531ee771"
)
_PINNED_UNICODE_LONG_FIXTURE_SHA256 = (
    "d32aca83b6f2d30cd29fd747febe5275404316abac334d1022659af1ef99ea69"
)
_PINNED_UNICODE_LONG_PUBLIC_AUTHOR_FIXTURE_SHA256 = (
    "6fed0bf53454a93c1b856e158ebbe21a7933fb9edee46df3b398d4ef4539cfb7"
)
_PINNED_EXECUTION_DEPENDENCY_SOURCES = (
    ("__init__.py", "2f413f7c32b20472314fc69f08497bcb6343cde33884d3fba312bd60a2bb09df"),
    ("ai_model_catalog.py", "98deeee9dba9edb98960161ab2a3e722e6ad8dc4897d6f718d0e1f40fdc23c8b"),
    ("ai_provider_credentials.py", "ea6bc15848b73d7b3cba102db2943f650c3b32555cfd881333dd8849176a4978"),
    ("billing_catalog_seed.py", "2e393087f65e2ab1963d208fe71177ce168824077a4494e1b28734f7d77ef233"),
    ("bpmn/__init__.py", "f31ca34611a275cf0bc04da762ee6b68076c99b0ddadaf5ac2cf62a41771b54e"),
    ("bpmn/boundary_event_audit.py", "15cde2a3a9c324141d780cc546e02025aabc482e7eece61071ad2ff674e97e73"),
    ("bpmn/capabilities.py", "dc3968c8b201415a5853ae0debf0a7b784f3aa68ee024bfa52a9c2cefe77da51"),
    ("bpmn/capability_evidence_registry.py", "9b0614ca5f9b2b66eff5caa3cb1c594f35083499e3b71b11295fdd692a4d15ce"),
    ("bpmn/capability_fixture_emitter.py", "7ca4ed03272b939ae74e627d52289ca74f22f187bb165d67b9348f9f7a90a3df"),
    ("bpmn/capability_fixture_probe.py", "7bfb757d62c8bb72703349bd12622610a2bb61d6337d8a1affa99b72fceb0e97"),
    ("bpmn/capability_fixture_synthesis.py", "fca01d8ac8bbc69bfd8db8115e3a21bfa6c50507cbfafa9eccb1742a36fc1b16"),
    ("bpmn/capability_manifest.py", "080f9e448f1c6c9df2888ea8071429596150babff651ce2e13468819f243aa99"),
    ("bpmn/capability_occurrence_trace.py", "da91d5c5132ab654d03841aba288d6eb8435ed7ae6c8350bb1a25f68512d95c9"),
    ("bpmn/completion.py", "1f795fb7d4b32511bdca99cfb18a2aa666d926e65539211e9458fe7da741eba6"),
    ("bpmn/conformance.py", "3eb44c4f5cb7e1f9901b9a693e39fdc17758cefac20225b5e9b8ac095c2928fc"),
    ("bpmn/contract.py", "297271891b40cec39e35555e08e4e11d8f7ca25a4a84806637c09e67ead1687a"),
    ("bpmn/element_edit.py", "3e21850887dce040b86ac838b0bf0d9a1d489ec4dd6cf14128a5f79179f423ea"),
    ("bpmn/export_drawing.py", "8bf34c6da51265f2c4202c5a870f94dd0a4ebe98f5c0b08d0645ac8de430c6fa"),
    ("bpmn/geometry_translation.py", "415aeceeaffd545c766ce7e5eeaa00e565f678b6e678105d2ec55f79d9c1fbc3"),
    ("bpmn/io_service.py", "ff701b4e5472665928152b93e6786f539748efe89737f50eda09314d1e2f36f6"),
    ("bpmn/lane_header.py", "39d5fa5c4e62852835d39bd521e5784a60a35f03b9d8eb34b074293fd03db7d6"),
    ("bpmn/layout.py", "05cbb151cd985889aebe7c15154b9612c05d3f2c44f7417eb37558b180ad6e9b"),
    ("bpmn/normalization.py", "4f2ff434564bb821ba80d6c75cd3190348820e4cbc3a7708cfd8fa3727e7803a"),
    ("bpmn/normative_authoring_contract.py", "442a1b726028e7cabcbe084862cdb25072f9f74ab93ef087d667d3e92680e37c"),
    ("bpmn/normative_authoring_service.py", "ca931b29c6b9bad362f15bcf69c1e7f81b4005e0fca5ca73f5435e87eac73f1e"),
    ("bpmn/normative_codec.py", "a4a6f34913b6eb809501981cc4c4c7c4be55e84c2b277142c0e0e9a8b4b97d1c"),
    ("bpmn/normative_content_model.py", "29013cf8280edb7c98eb8ce10d95003b78de64db1c703edd4ce8a9cd06a415f2"),
    ("bpmn/normative_document.py", "6490ce86f41a97980217a8bc753962a5d85ddb7e57883070b75e66af83ebc39a"),
    ("bpmn/normative_operations.py", "0eb973294182a03816aa5453f060ecde48c17b821bb0629d33d615c0cf330faf"),
    ("bpmn/normative_public_operations.py", "8765a31f4d65cbbac9f992f3e78a1ab76ed0ad11bc2c44dfefc15ef2845dc7c2"),
    ("bpmn/pool_from_lanes.py", "499046c2d79de33d0d8b4baf63da94530c1d269cac156d46bd5c8f300bb067ff"),
    ("bpmn/public_errors.py", "76d9932aac9a20aa3c90c82ecbf69f35ab8673b7edd55145d942977e42f75b3c"),
    ("bpmn/reference_integrity.py", "a0781f9efe30680d838a23e618beb9e496c6206262f7f5efd301b08084a1c6ad"),
    ("bpmn/rollout.py", "d37083aaddd9488ecc1388b19e4cf5d1b7be44455678416b148b7a979c3793a1"),
    ("bpmn/schemas.py", "bd3f10a6134a4910496b83be94b0b55abfacfdeb2ac72aa1f22f619a6e6aa457"),
    ("bpmn/semantic_rules.py", "7d5039703d6bb2a695468e8f71c4d4fbc448a05d7ca8a6415500c8dc9426b027"),
    ("bpmn/service.py", "cf9d12281f1504bab30020cbcc4739073d8a1cacd4922c0c4592378350f13ffe"),
    ("bpmn/spacing.py", "740b83bf2c8f8110f3fef9bab85009af481e49d5dfcf300e7d6fbffad09324cf"),
    ("bpmn/standard_import.py", "02c0bd9290e3b806aa3b66a0561178b4d1dc7967e5f704847d73d54e243569cc"),
    ("bpmn/validator.py", "0381c520ab48ce535892128a5c53e06f9b37354424e9d4540646ec09ef433d67"),
    ("bpmn/xml_codec.py", "ef38d96d2c37a9060e80d623ca8b2b1a71e9be48fd44f17c00a5ba33cc7bdd0b"),
    ("bpmn/xml_names.py", "ebdeabf79a2972a32a1d9014ba6f12c30cf5d9b7f8dd4a5c8864bd77352925de"),
    ("bpmn/xml_semantics.py", "afaba5ce350c142babd6f11b74ca2b014ef292951e6718cd33c3a84214bfdcb8"),
    ("bpmn/xml_validation.py", "ac566eaa7a122daf81255060a464618ca0d004c3cb0ea0cefede3595c4abc4c7"),
    ("bpmn/xsd_registry.py", "1a63d9ab66b97f1887e5dd1da69f0f22899b9715b76f936966fc33ae7c9b88df"),
    ("bpmn/xsd_validation.py", "ba0595d50e8e380a23e29509f6f6e0a125e1cdf06b80257f2d4da4a99725eede"),
    ("canvas_placement.py", "9bf98997936ea4ad234b675b73988cc04ede67f7f0c7595cd520bf22379fc9d7"),
    ("config.py", "8168d7b3185de88e99bba61b7c40f07f12377b6fc74d9c17394b0b1a237e77a8"),
    ("content_access.py", "ddb9407dc29e568656f560bcd9e811b6c68fdd83d89bb40f5fbaafb325becea4"),
    ("database.py", "b378631d1b737486a88a02ed6cdf8d8473fc78253c48ae43d9027264115da70e"),
    ("dependencies.py", "509ab103f8d0547ff314478cf2ec33e35dffcb79efe814cc8b8d117cc0bc413f"),
    ("domain_specialists/__init__.py", "885b8e2f7ea04b5d0512067ffb9ebd470cdcc5bc903a6f812f411234063bb90e"),
    ("domain_specialists/board_folders.py", "de1234a24a5ca889f6d952cbb2965efecaa9420515e2eb3be6ab7a7758c9787f"),
    ("domain_specialists/common.py", "8627af832422d40f7f096b3a9b96071442b5904fa153244737712e615209eef6"),
    ("domain_specialists/dbml.py", "8f0da42fc384a298534024a9943ddb104d3e37430a90138004408e6a36851f11"),
    ("domain_specialists/documentation.py", "e44029321fb3a15e9bd579834400eb36c425d2f7f8068b20ac701ce7c8d61ef0"),
    ("domain_specialists/generic_canvas.py", "4785e3920c8f5b7988e3d63bb74ff347294339f6feaf48c54dd6e3365eb37143"),
    ("domain_specialists/operations.py", "209564f908b88bbb70c700eac7afed26ae02f4d7c3588887f8d669e4d4873d5b"),
    ("domain_specialists/org_chart.py", "e542bc86d150c3973b4d72599d7d5bc9a37ba4a54ecdedc509b52aafeb5fd95e"),
    ("domain_specialists/registry.py", "6bc594fdc10307810c251ca125fbbffa6e9d1c0bc3503095bd65ba66e7802635"),
    ("domain_specialists/timeline.py", "936b87a5163f0abcbcab7b4248eafc6ad298de11b015f3341702c14f2385f62b"),
    ("entitlements.py", "03270e8e9132d73008bd6ba812c2a97da625fd963278a1496f5274446d3bf1dd"),
    ("model_objects.py", "a8baaaef0331fdf3387a544e409daca98280d6ffcea2bd7b25a3dbebb688f5fd"),
    ("models.py", "2afbb090ade9c501e069c366c6d9b85422e518d6fd99f7bb26b1d0d19d790475"),
    ("product_catalog.py", "11fe976a0a6875c952df13d9e9128d7bacc5e2f47a1aa67b066aa65e79f4b0f7"),
    ("project_versions.py", "992fb9c5eaf8d22b6c283116dafcf019742718c5e748faa4e815d1527869e572"),
    ("security.py", "0bd778c5a8eaf035924a2c4f2c0bda24d4a5aab678846ad9b7ebe676f90e10c9"),
    ("serialization.py", "0a63c8a82a7e614a390c4ad7cc5e3ce29415795de9a4444e029603360692b843"),
    ("table_contracts.py", "8f755b32facde1f44655ab187e2d216cbbfccf42bf083a80a687636fc4146a88"),
)
_PINNED_STATIC_LOCAL_IMPORT_CLOSURE = (
    "__init__.py",
    "ai_model_catalog.py",
    "ai_provider_credentials.py",
    "billing_catalog_seed.py",
    "bpmn/__init__.py",
    "bpmn/capabilities.py",
    "bpmn/capability_builtin_coverage.py",
    "bpmn/capability_evidence_registry.py",
    "bpmn/capability_manifest.py",
    "bpmn/capability_occurrence_trace.py",
    "bpmn/capability_stage_runner.py",
    "bpmn/completion.py",
    "bpmn/conformance.py",
    "bpmn/contract.py",
    "bpmn/element_edit.py",
    "bpmn/geometry_translation.py",
    "bpmn/io_service.py",
    "bpmn/lane_header.py",
    "bpmn/layout.py",
    "bpmn/normalization.py",
    "bpmn/normative_authoring_contract.py",
    "bpmn/normative_codec.py",
    "bpmn/normative_content_model.py",
    "bpmn/normative_document.py",
    "bpmn/normative_operations.py",
    "bpmn/public_errors.py",
    "bpmn/reference_integrity.py",
    "bpmn/rollout.py",
    "bpmn/schemas.py",
    "bpmn/semantic_rules.py",
    "bpmn/service.py",
    "bpmn/spacing.py",
    "bpmn/standard_import.py",
    "bpmn/validator.py",
    "bpmn/xml_codec.py",
    "bpmn/xml_names.py",
    "bpmn/xml_semantics.py",
    "bpmn/xml_validation.py",
    "bpmn/xsd_registry.py",
    "bpmn/xsd_validation.py",
    "canvas_placement.py",
    "config.py",
    "content_access.py",
    "database.py",
    "dependencies.py",
    "domain_specialists/__init__.py",
    "domain_specialists/board_folders.py",
    "domain_specialists/common.py",
    "domain_specialists/dbml.py",
    "domain_specialists/documentation.py",
    "domain_specialists/generic_canvas.py",
    "domain_specialists/operations.py",
    "domain_specialists/org_chart.py",
    "domain_specialists/registry.py",
    "domain_specialists/timeline.py",
    "entitlements.py",
    "model_objects.py",
    "models.py",
    "product_catalog.py",
    "project_versions.py",
    "security.py",
    "serialization.py",
    "table_contracts.py",
)

_CORE_NATIVE_IDS = (
    "bpmn-2.0.2-capability-04c3f61d101f4b7c7fa8",
    "bpmn-2.0.2-capability-080cd56be97c4212858e",
    "bpmn-2.0.2-capability-1eeb023223691fa91506",
    "bpmn-2.0.2-capability-2a33891375e53a70f73e",
    "bpmn-2.0.2-capability-2a7793354e86f5ef7d77",
    "bpmn-2.0.2-capability-408a411dfb23b6a46d25",
    "bpmn-2.0.2-capability-671c79134c6643cefc26",
    "bpmn-2.0.2-capability-70c2ac530e2f6a5b52f1",
    "bpmn-2.0.2-capability-7f4993f1748c70493b5d",
    "bpmn-2.0.2-capability-817cad6fac0819e1ef3b",
    "bpmn-2.0.2-capability-8234257e4f23d24eb55a",
    "bpmn-2.0.2-capability-8c822784762890c88388",
    "bpmn-2.0.2-capability-ac4b853ad4714bf54d6e",
    "bpmn-2.0.2-capability-b8f60e6dbc3bc7560865",
    "bpmn-2.0.2-capability-cb9859696d1bfa31e3b9",
    "bpmn-2.0.2-capability-d82405f165c76bd93753",
    "bpmn-2.0.2-capability-e09bffa9133942c2b927",
    "bpmn-2.0.2-capability-e9bacb340dd18bf57568",
    "bpmn-2.0.2-capability-eb3a3e638e44bb889d54",
)
_CORE_METADATA_IDS = (
    "bpmn-2.0.2-capability-9b3430cab38f081dbfe8",
    "bpmn-2.0.2-capability-abad474e8635bb1a32cb",
    "bpmn-2.0.2-capability-d34e9daab93f22853c64",
)
# Artifact projections omit only per-run database identity containers.  All
# canonical XML, semantic/DI signatures, exact token multisets, and positive /
# row-derived negative validation diagnostics remain pinned.
_VOLATILE_ARTIFACT_LABELS = frozenset({
    "author:payload",
    "author:version-state",
    "import:version-state",
    "reimport:version-state",
})


@dataclass(frozen=True, slots=True)
class BuiltinRunnerDefinition:
    runner_id: str
    target_evidence_ids: tuple[str, ...]
    expected_closed_evidence_ids: tuple[str, ...]
    expected_invariant_artifact_count: int
    expected_invariant_artifact_sha256: str
    fixture_variants: tuple[str, ...] = ()
    bounded_evidence_limitations: tuple[
        tuple[str, tuple[str, ...]], ...
    ] = ()
    regression_test_nodeid: str = ""


@dataclass(frozen=True, slots=True)
class BuiltinCoverageRegistry:
    activation_state: str
    runtime_consumption_enabled: bool
    capability_manifest_sha256: str
    evidence_registry_sha256: str
    normative_applicability_sha256: str
    stage_runner_source_sha256: str
    extension_free_fixture_sha256: str
    public_author_fixture_sha256: str
    unicode_long_extension_free_fixture_sha256: str
    unicode_long_public_author_fixture_sha256: str
    execution_dependency_sources: tuple[tuple[str, str], ...]
    execution_dependency_closure_sha256: str
    self_verifier_projection_sha256: str
    static_local_import_closure: tuple[str, ...]
    static_local_import_closure_sha256: str
    runners: tuple[BuiltinRunnerDefinition, ...]
    covered_evidence_ids: tuple[str, ...]
    residual_gap_rows_before: int
    build_verified_residual_gap_rows_after: int
    registry_sha256: str


@dataclass(frozen=True, slots=True)
class BuiltinRunnerVerification:
    runner_id: str
    closed_evidence_ids: tuple[str, ...]
    invariant_artifact_count: int
    invariant_artifact_sha256: str
    execution_transcript_sha256: str


@dataclass(frozen=True, slots=True)
class BuiltinCoverageVerification:
    registry_sha256: str
    runtime_consumption_enabled: bool
    verified_runner_executions: tuple[BuiltinRunnerVerification, ...]
    build_verified_evidence_ids: tuple[str, ...]
    residual_gap_rows_before: int
    build_verified_residual_gap_rows_after: int
    verification_sha256: str


def _sha256(value: object) -> str:
    if isinstance(value, bytes):
        encoded = value
    elif isinstance(value, str):
        encoded = value.encode()
    else:
        encoded = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _stage_runner_source_sha256() -> str:
    return _sha256(Path(__file__).with_name("capability_stage_runner.py").read_bytes())


def _normalized_self_verifier_projection_sha256(source: str) -> str:
    """Hash verifier semantics while normalizing only recursive pin values."""

    normalized_assignments = frozenset({
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL",
        "_PINNED_SELF_VERIFIER_PROJECTION_SHA256",
    })

    class Normalizer(ast.NodeTransformer):
        def visit_Assign(self, node: ast.Assign) -> ast.AST:
            node = self.generic_visit(node)
            if any(
                isinstance(target, ast.Name)
                and target.id in normalized_assignments
                for target in node.targets
            ):
                node.value = ast.Constant(value="<normalized-self-verifier-value>")
            return node

        def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
            node = self.generic_visit(node)
            if (
                isinstance(node.target, ast.Name)
                and node.target.id in normalized_assignments
            ):
                node.value = ast.Constant(value="<normalized-self-verifier-value>")
            return node

    tree = ast.parse(source, filename="capability_builtin_coverage.py")
    normalized = Normalizer().visit(tree)
    ast.fix_missing_locations(normalized)
    return _sha256(ast.dump(
        normalized,
        annotate_fields=True,
        include_attributes=False,
    ))


def _self_verifier_projection_sha256() -> str:
    """Hash this verifier's checked-in semantics without recursive values."""

    return _normalized_self_verifier_projection_sha256(Path(__file__).read_text())


def _public_author_fixture_sha256() -> str:
    return _sha256(_author_document())


def _unicode_long_public_author_fixture_sha256() -> str:
    return _sha256(_unicode_long_author_document())


def _execution_dependency_sources() -> tuple[tuple[str, str], ...]:
    app_root = Path(__file__).parent.parent
    return tuple(
        (relative_path, _sha256((app_root / relative_path).read_bytes()))
        for relative_path, _expected_sha256 in _PINNED_EXECUTION_DEPENDENCY_SOURCES
    )


def _conservative_execution_dependency_paths() -> tuple[str, ...]:
    """Cover the whole BPMN package, not only today's observed import graph.

    ``capability_builtin_coverage.py`` is the verifier itself and
    ``capability_stage_runner.py`` has its own source pin. Every other Python
    source in the BPMN and domain-specialist packages is pinned here, together
    with the explicit application/database modules used by the runner pipeline.
    Consequently a newly added package module fails closed until the coverage
    registry is deliberately re-reviewed, even when static import analysis has
    not learned about the new edge yet.
    """

    bpmn_sources = {
        f"bpmn/{path.name}"
        for path in Path(__file__).parent.glob("*.py")
        if path.name not in {
            "capability_builtin_coverage.py",
            "capability_stage_runner.py",
        }
    }
    domain_specialist_sources = {
        f"domain_specialists/{path.name}"
        for path in (Path(__file__).parent.parent / "domain_specialists").glob("*.py")
    }
    return tuple(sorted({
        "__init__.py",
        *bpmn_sources,
        *domain_specialist_sources,
        "ai_model_catalog.py",
        "ai_provider_credentials.py",
        "billing_catalog_seed.py",
        "canvas_placement.py",
        "config.py",
        "content_access.py",
        "database.py",
        "dependencies.py",
        "entitlements.py",
        "model_objects.py",
        "models.py",
        "product_catalog.py",
        "project_versions.py",
        "security.py",
        "serialization.py",
        "table_contracts.py",
    }))


def _static_local_execution_import_closure() -> tuple[str, ...]:
    """Trace local imports including Python's ancestor-package execution.

    Importing ``app.bpmn.capability_stage_runner`` executes ``app/__init__.py``
    and ``app/bpmn/__init__.py`` before the target module.  The latter has its
    own eager imports, so omitting ancestor initializers materially
    under-approximates the code that executes in a clean interpreter.
    """

    app_root = Path(__file__).parent.parent.resolve()

    def module_name(path: Path) -> str:
        parts = path.relative_to(app_root).with_suffix("").parts
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(("app", *parts))

    def module_path(name: str) -> Path | None:
        if not name.startswith("app."):
            return None
        relative = name.removeprefix("app.").replace(".", "/")
        file_path = app_root / f"{relative}.py"
        if file_path.is_file():
            return file_path
        package_path = app_root / relative / "__init__.py"
        return package_path if package_path.is_file() else None

    pending: list[Path] = []
    discovered: set[Path] = set()

    def enqueue(path: Path | None) -> None:
        if path is None or path in discovered or path in pending:
            return
        pending.append(path)
        relative_parent = path.parent.relative_to(app_root)
        cursor = app_root
        package_initializers = [app_root / "__init__.py"]
        for part in relative_parent.parts:
            cursor /= part
            package_initializers.append(cursor / "__init__.py")
        for initializer in package_initializers:
            if (
                initializer.is_file()
                and initializer not in discovered
                and initializer not in pending
            ):
                pending.append(initializer)

    enqueue(app_root / "bpmn" / "capability_stage_runner.py")
    while pending:
        path = pending.pop()
        if path in discovered:
            continue
        discovered.add(path)
        module = module_name(path)
        package = module if path.name == "__init__.py" else module.rsplit(".", 1)[0]
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    package_parts = package.split(".")
                    base = ".".join(
                        package_parts[:len(package_parts) - node.level + 1]
                    )
                    targets.append(".".join(
                        item for item in (base, node.module or "") if item
                    ))
                else:
                    targets.append(node.module or "")
            for target in targets:
                imported_path = module_path(target)
                enqueue(imported_path)
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        enqueue(module_path(".".join((target, alias.name))))
    return tuple(sorted(
        str(path.relative_to(app_root)) for path in discovered
    ))


def _invariant_artifact_projection(
    execution: ExactCapabilityEvidenceExecution,
) -> tuple[int, str]:
    rows = sorted(
        (
            observation.evidence_id,
            observation.stage,
            artifact.label,
            artifact.sha256,
        )
        for observation in execution.observations
        for artifact in observation.artifacts
        if not any(
            artifact.label == label or artifact.label.endswith(f":{label}")
            for label in _VOLATILE_ARTIFACT_LABELS
        )
    )
    return len(rows), _sha256(rows)


def _assert_pin(label: str, observed: object, expected: object) -> None:
    if observed != expected:
        raise BuiltinCoverageDriftError(
            f"Built-in BPMN coverage {label} drifted: "
            f"expected {expected!r}, observed {observed!r}"
        )


@lru_cache(maxsize=1)
def builtin_coverage_registry() -> BuiltinCoverageRegistry:
    """Return the immutable, zero-input, build-only exact coverage registry."""

    manifest = capability_manifest()
    evidence = capability_evidence_registry()
    applicability = normative_applicability_projection()
    source_sha256 = _stage_runner_source_sha256()
    fixture_sha256 = _sha256(EXTENSION_FREE_CORE_NATIVE_XML)
    author_sha256 = _public_author_fixture_sha256()
    unicode_long_fixture_sha256 = _sha256(
        UNICODE_LONG_EXTENSION_FREE_CORE_NATIVE_XML
    )
    unicode_long_author_sha256 = _unicode_long_public_author_fixture_sha256()
    dependency_sources = _execution_dependency_sources()
    dependency_closure_sha256 = _sha256(dependency_sources)
    self_verifier_projection_sha256 = _self_verifier_projection_sha256()
    _assert_pin("manifest", manifest.manifest_sha256, _PINNED_MANIFEST_SHA256)
    _assert_pin(
        "evidence registry", evidence.registry_sha256,
        _PINNED_EVIDENCE_REGISTRY_SHA256,
    )
    _assert_pin(
        "normative applicability", applicability.proof_sha256,
        _PINNED_APPLICABILITY_SHA256,
    )
    _assert_pin("stage-runner source", source_sha256, _PINNED_STAGE_RUNNER_SOURCE_SHA256)
    _assert_pin(
        "extension-free fixture", fixture_sha256,
        _PINNED_EXTENSION_FREE_FIXTURE_SHA256,
    )
    _assert_pin("public-author fixture", author_sha256, _PINNED_PUBLIC_AUTHOR_FIXTURE_SHA256)
    _assert_pin(
        "Unicode/long extension-free fixture",
        unicode_long_fixture_sha256,
        _PINNED_UNICODE_LONG_FIXTURE_SHA256,
    )
    _assert_pin(
        "Unicode/long public-author fixture",
        unicode_long_author_sha256,
        _PINNED_UNICODE_LONG_PUBLIC_AUTHOR_FIXTURE_SHA256,
    )
    _assert_pin(
        "execution dependency source closure",
        dependency_sources,
        _PINNED_EXECUTION_DEPENDENCY_SOURCES,
    )
    _assert_pin(
        "self-verifier projection",
        self_verifier_projection_sha256,
        _PINNED_SELF_VERIFIER_PROJECTION_SHA256,
    )
    _assert_pin(
        "conservative execution dependency path inventory",
        tuple(path for path, _sha256_value in dependency_sources),
        _conservative_execution_dependency_paths(),
    )
    # Reject known drift before scanning the whole application import graph.
    static_import_closure = _static_local_execution_import_closure()
    static_import_closure_sha256 = _sha256(static_import_closure)
    _assert_pin(
        "static local execution import closure",
        static_import_closure,
        _PINNED_STATIC_LOCAL_IMPORT_CLOSURE,
    )
    _assert_pin("core target IDs", core_native_target_evidence_ids(), _CORE_NATIVE_IDS)
    _assert_pin(
        "metadata target IDs",
        core_semantic_metadata_target_evidence_ids(),
        _CORE_METADATA_IDS,
    )

    runners = (
        BuiltinRunnerDefinition(
            runner_id=CORE_NATIVE_RUNNER_ID,
            target_evidence_ids=_CORE_NATIVE_IDS,
            expected_closed_evidence_ids=_CORE_NATIVE_IDS,
            expected_invariant_artifact_count=1_254,
            expected_invariant_artifact_sha256=(
                "26a8de5ebf7046ffbfa8c6e68e12a78ca8d515070f953329e459cf6ce907b71e"
            ),
            fixture_variants=(
                "ascii_explicit_identity",
                "unicode_ncname_over_160_explicit_identity",
            ),
            regression_test_nodeid=(
                "backend/tests/test_bpmn_capability_stage_runner.py::"
                "test_core_native_runner_closes_all_19_exact_identity_bound_rows"
            ),
        ),
        BuiltinRunnerDefinition(
            runner_id=CORE_SEMANTIC_METADATA_RUNNER_ID,
            target_evidence_ids=_CORE_METADATA_IDS,
            expected_closed_evidence_ids=_CORE_METADATA_IDS,
            expected_invariant_artifact_count=95,
            expected_invariant_artifact_sha256=(
                "77c80b800105e4d7a46946b8e96150dafe8ecf93c0b7d7a7d6328b5d3eee60ca"
            ),
            fixture_variants=("ascii_explicit_identity",),
            regression_test_nodeid=(
                "backend/tests/test_bpmn_capability_stage_runner.py::"
                "test_core_semantic_metadata_runner_closes_only_its_three_exact_rows"
            ),
        ),
    )
    covered = tuple(sorted(
        evidence_id
        for definition in runners
        for evidence_id in definition.expected_closed_evidence_ids
    ))
    if len(covered) != len(set(covered)):
        raise BuiltinCoverageDriftError("Built-in runner target sets overlap")
    if not set(covered) <= set(evidence.gap_evidence_ids):
        raise BuiltinCoverageDriftError(
            "Built-in coverage includes rows outside the fail-closed runtime gap set"
        )
    residual_before = len(evidence.gap_evidence_ids)
    payload = {
        "activation_state": "build_only_pending_independent_activation_review",
        "runtime_consumption_enabled": False,
        "capability_manifest_sha256": manifest.manifest_sha256,
        "evidence_registry_sha256": evidence.registry_sha256,
        "normative_applicability_sha256": applicability.proof_sha256,
        "stage_runner_source_sha256": source_sha256,
        "extension_free_fixture_sha256": fixture_sha256,
        "public_author_fixture_sha256": author_sha256,
        "unicode_long_extension_free_fixture_sha256": unicode_long_fixture_sha256,
        "unicode_long_public_author_fixture_sha256": unicode_long_author_sha256,
        "execution_dependency_sources": dependency_sources,
        "execution_dependency_closure_sha256": dependency_closure_sha256,
        "self_verifier_projection_sha256": self_verifier_projection_sha256,
        "static_local_import_closure": static_import_closure,
        "static_local_import_closure_sha256": static_import_closure_sha256,
        "runners": [asdict(item) for item in runners],
        "covered_evidence_ids": covered,
        "residual_gap_rows_before": residual_before,
        "build_verified_residual_gap_rows_after": residual_before - len(covered),
    }
    return BuiltinCoverageRegistry(
        activation_state=str(payload["activation_state"]),
        runtime_consumption_enabled=False,
        capability_manifest_sha256=manifest.manifest_sha256,
        evidence_registry_sha256=evidence.registry_sha256,
        normative_applicability_sha256=applicability.proof_sha256,
        stage_runner_source_sha256=source_sha256,
        extension_free_fixture_sha256=fixture_sha256,
        public_author_fixture_sha256=author_sha256,
        unicode_long_extension_free_fixture_sha256=unicode_long_fixture_sha256,
        unicode_long_public_author_fixture_sha256=unicode_long_author_sha256,
        execution_dependency_sources=dependency_sources,
        execution_dependency_closure_sha256=dependency_closure_sha256,
        self_verifier_projection_sha256=self_verifier_projection_sha256,
        static_local_import_closure=static_import_closure,
        static_local_import_closure_sha256=static_import_closure_sha256,
        runners=runners,
        covered_evidence_ids=covered,
        residual_gap_rows_before=residual_before,
        build_verified_residual_gap_rows_after=residual_before - len(covered),
        registry_sha256=_sha256(payload),
    )


async def verify_builtin_coverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> BuiltinCoverageVerification:
    """Execute only the registry-owned runners and verify every pinned output."""

    registry = builtin_coverage_registry()
    verifications: list[BuiltinRunnerVerification] = []
    for definition in registry.runners:
        if definition.runner_id == CORE_NATIVE_RUNNER_ID:
            execution = await run_core_native_capability_evidence(session_factory)
        elif definition.runner_id == CORE_SEMANTIC_METADATA_RUNNER_ID:
            execution = await run_core_semantic_metadata_capability_evidence(
                session_factory,
            )
        else:  # pragma: no cover - registry construction makes this unreachable.
            raise BuiltinCoverageDriftError(
                f"No registry-owned executor for {definition.runner_id!r}"
            )

        _assert_pin("runner ID", execution.runner_id, definition.runner_id)
        _assert_pin(
            f"{definition.runner_id} manifest",
            execution.capability_manifest_sha256,
            registry.capability_manifest_sha256,
        )
        _assert_pin(
            f"{definition.runner_id} evidence registry",
            execution.evidence_registry_sha256,
            registry.evidence_registry_sha256,
        )
        _assert_pin(
            f"{definition.runner_id} target IDs",
            execution.target_evidence_ids,
            definition.target_evidence_ids,
        )
        _assert_pin(
            f"{definition.runner_id} closed IDs",
            execution.closed_evidence_ids,
            definition.expected_closed_evidence_ids,
        )
        _assert_pin(
            f"{definition.runner_id} incomplete facets",
            dict(execution.incomplete_evidence_facets),
            {},
        )
        _assert_pin(
            f"{definition.runner_id} bounded limitations",
            tuple(sorted(execution.bounded_evidence_limitations.items())),
            definition.bounded_evidence_limitations,
        )
        artifact_count, artifact_sha256 = _invariant_artifact_projection(execution)
        _assert_pin(
            f"{definition.runner_id} invariant artifact count",
            artifact_count,
            definition.expected_invariant_artifact_count,
        )
        _assert_pin(
            f"{definition.runner_id} invariant artifact projection",
            artifact_sha256,
            definition.expected_invariant_artifact_sha256,
        )
        verifications.append(BuiltinRunnerVerification(
            runner_id=definition.runner_id,
            closed_evidence_ids=execution.closed_evidence_ids,
            invariant_artifact_count=artifact_count,
            invariant_artifact_sha256=artifact_sha256,
            execution_transcript_sha256=execution.transcript_sha256,
        ))

    verified_ids = tuple(sorted(
        evidence_id
        for verification in verifications
        for evidence_id in verification.closed_evidence_ids
    ))
    _assert_pin("verified coverage IDs", verified_ids, registry.covered_evidence_ids)
    payload = {
        "registry_sha256": registry.registry_sha256,
        "runtime_consumption_enabled": False,
        "verified_runner_executions": [asdict(item) for item in verifications],
        "build_verified_evidence_ids": verified_ids,
        "residual_gap_rows_before": registry.residual_gap_rows_before,
        "build_verified_residual_gap_rows_after": (
            registry.build_verified_residual_gap_rows_after
        ),
    }
    return BuiltinCoverageVerification(
        registry_sha256=registry.registry_sha256,
        runtime_consumption_enabled=False,
        verified_runner_executions=tuple(verifications),
        build_verified_evidence_ids=verified_ids,
        residual_gap_rows_before=registry.residual_gap_rows_before,
        build_verified_residual_gap_rows_after=(
            registry.build_verified_residual_gap_rows_after
        ),
        verification_sha256=_sha256(payload),
    )


def builtin_coverage_status() -> Mapping[str, object]:
    """Copy-safe build-only status; never presents coverage as runtime proof."""

    registry = builtin_coverage_registry()
    return {
        "activation_state": registry.activation_state,
        "runtime_consumption_enabled": False,
        "registry_sha256": registry.registry_sha256,
        "registered_runner_count": len(registry.runners),
        "registered_build_evidence_rows": len(registry.covered_evidence_ids),
        "runtime_complete_evidence_rows": 0,
        "runtime_residual_gap_rows": registry.residual_gap_rows_before,
        "prospective_build_verified_residual_gap_rows": (
            registry.build_verified_residual_gap_rows_after
        ),
        "bounded_evidence_limitations": {
            evidence_id: list(limitations)
            for definition in registry.runners
            for evidence_id, limitations in definition.bounded_evidence_limitations
        },
    }


@lru_cache(maxsize=1)
def _activated_builtin_coverage_status_json() -> str:
    """Cache an immutable serialization, never a caller-mutable object graph.

    Calling this function has no inputs and performs no database or network
    work.  ``builtin_coverage_registry`` first verifies every checked source,
    fixture, schema/manifest fingerprint, target ID, and invariant artifact
    projection pin.  Any integrity error is deliberately allowed to raise here
    so the public conformance adapter can catch it and fall back to the
    receipt-free 0/1,849 baseline.
    """

    builtin = builtin_coverage_registry()
    expected_approval = (
        builtin.registry_sha256,
        builtin.execution_dependency_closure_sha256,
        builtin.self_verifier_projection_sha256,
    )
    if _PUBLIC_ACTIVATION_AUDIT_APPROVAL != expected_approval:
        raise BuiltinCoverageDriftError(
            "Built-in BPMN coverage approval is not bound to this exact registry"
        )
    baseline = capability_evidence_registry()
    covered = set(builtin.covered_evidence_ids)
    if not covered <= set(baseline.gap_evidence_ids):
        raise BuiltinCoverageDriftError(
            "Activated built-in IDs are no longer an exact subset of baseline gaps"
        )

    counts = baseline.counts()
    counts["complete_evidence_rows"] = len(covered)
    counts["residual_gap_rows"] = len(baseline.gap_evidence_ids) - len(covered)
    stage_counts = {
        stage: dict(values)
        for stage, values in baseline.stage_counts().items()
    }
    row_by_id = {item.evidence_id: item for item in baseline.rows}
    for evidence_id in covered:
        for result in row_by_id[evidence_id].stages:
            if result.state != "missing":
                continue
            stage_counts[result.stage]["missing"] -= 1
            stage_counts[result.stage]["proven"] += 1

    residual_by_classification: dict[str, Counter[str]] = {}
    for row in baseline.rows:
        if (
            row.classification in {"excluded_choreography", "excluded_execution"}
            or not row.normatively_applicable
        ):
            continue
        current = residual_by_classification.setdefault(
            row.classification, Counter(),
        )
        current["rows"] += 1
        is_covered = row.evidence_id in covered
        current["complete_rows"] += int(is_covered)
        if is_covered:
            continue
        for result in row.stages:
            if result.state == "missing":
                current[f"missing_{result.stage}"] += 1

    provenance = {
        "kind": "auditor_approved_checked_in_builtin_execution_evidence",
        "builtin_coverage_registry_sha256": builtin.registry_sha256,
        "approval_bound_registry_sha256": _PUBLIC_ACTIVATION_AUDIT_APPROVAL[0],
        "approval_bound_dependency_closure_sha256": (
            _PUBLIC_ACTIVATION_AUDIT_APPROVAL[1]
        ),
        "approval_bound_self_verifier_projection_sha256": (
            _PUBLIC_ACTIVATION_AUDIT_APPROVAL[2]
        ),
        "execution_dependency_closure_sha256": (
            builtin.execution_dependency_closure_sha256
        ),
        "self_verifier_projection_sha256": (
            builtin.self_verifier_projection_sha256
        ),
        "stage_runner_source_sha256": builtin.stage_runner_source_sha256,
        "extension_free_fixture_sha256": builtin.extension_free_fixture_sha256,
        "unicode_long_extension_free_fixture_sha256": (
            builtin.unicode_long_extension_free_fixture_sha256
        ),
        "runner_ids": [item.runner_id for item in builtin.runners],
        "invariant_artifact_projections": [
            {
                "runner_id": item.runner_id,
                "artifact_count": item.expected_invariant_artifact_count,
                "artifact_sha256": item.expected_invariant_artifact_sha256,
                "regression_test_nodeid": item.regression_test_nodeid,
            }
            for item in builtin.runners
        ],
        "zero_input": True,
        "runtime_receipts_accepted": False,
        "database_or_network_runner_executed_at_runtime": False,
    }
    return json.dumps({
        "ready": False,
        "registry_sha256": baseline.registry_sha256,
        "normative_applicability_sha256": (
            normative_applicability_projection().proof_sha256
        ),
        "capability_manifest_sha256": baseline.capability_manifest_sha256,
        "counts": counts,
        "stage_counts": stage_counts,
        "residual_counts_by_classification_and_stage": {
            classification: dict(sorted(values.items()))
            for classification, values in sorted(
                residual_by_classification.items()
            )
        },
        "gap_evidence_count": counts["residual_gap_rows"],
        "audit_findings": list(baseline.audit_findings),
        "runtime_receipts_accepted": False,
        "builtin_coverage_activation": {
            "state": "active",
            "activated_evidence_count": len(covered),
            "activated_evidence_ids": sorted(covered),
            "provenance": provenance,
        },
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def activated_builtin_coverage_status() -> Mapping[str, object]:
    """Return a fresh copy of the approved runtime evidence overlay.

    Calling this function has no inputs and performs no database or network
    work.  Integrity checks and overlay construction are cached as immutable
    JSON; every caller receives a newly decoded nested object graph.
    """

    value = json.loads(_activated_builtin_coverage_status_json())
    if not isinstance(value, dict):  # pragma: no cover - internal invariant.
        raise BuiltinCoverageDriftError("Activated coverage cache is not an object")
    return value


def clear_activated_builtin_coverage_status_cache() -> None:
    """Test/reload hook for approval or checked-source transitions."""

    _activated_builtin_coverage_status_json.cache_clear()
    # Keep the established reset hook authoritative for the public adapter's
    # success and fail-closed caches without an eager circular import.
    from .conformance import clear_runtime_executable_evidence_status_cache

    clear_runtime_executable_evidence_status_cache()
