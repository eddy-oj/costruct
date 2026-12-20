from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from app.bpmn import capability_builtin_coverage as builtin
from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.conformance import process_modeling_conformance_status
from app.database import SessionLocal


EXPECTED_BUILTIN_REGISTRY_SHA256 = (
    "0336e08b1eda6b9c2007258a1e1855421ef90343aae3beba1eb4bf7965d0ad00"
)
EXPECTED_EXECUTION_DEPENDENCY_CLOSURE_SHA256 = (
    "222c90b943c0b2b39c54f7d1e3f458d632e922a5c953f97b67c8e727c128dca5"
)
EXPECTED_STATIC_LOCAL_IMPORT_CLOSURE_SHA256 = (
    "51f2fdb4c5b789c7e46c26dad0d8f26e6c96b208b1c0cd76cf7ce4e583b609c6"
)
EXPECTED_SELF_VERIFIER_PROJECTION_SHA256 = (
    "70a7d723fea0ff0c28afdfefedac2d7df596952f0d1639d556321bfcf48ade93"
)


def test_builtin_registry_is_zero_input_exact_and_build_only() -> None:
    assert inspect.signature(builtin.builtin_coverage_registry).parameters == {}
    assert inspect.signature(builtin.builtin_coverage_status).parameters == {}
    assert tuple(inspect.signature(builtin.verify_builtin_coverage).parameters) == (
        "session_factory",
    )

    registry = builtin.builtin_coverage_registry()
    assert registry.registry_sha256 == EXPECTED_BUILTIN_REGISTRY_SHA256
    assert registry.activation_state == (
        "build_only_pending_independent_activation_review"
    )
    assert registry.runtime_consumption_enabled is False
    assert len(registry.runners) == 2
    assert len(registry.covered_evidence_ids) == 22
    assert len(set(registry.covered_evidence_ids)) == 22
    assert registry.residual_gap_rows_before == 1_849
    assert registry.build_verified_residual_gap_rows_after == 1_827
    assert len(registry.execution_dependency_sources) == 69
    assert (
        registry.execution_dependency_closure_sha256
        == EXPECTED_EXECUTION_DEPENDENCY_CLOSURE_SHA256
    )
    assert (
        registry.self_verifier_projection_sha256
        == EXPECTED_SELF_VERIFIER_PROJECTION_SHA256
    )
    assert len(registry.static_local_import_closure) == 63
    assert (
        registry.static_local_import_closure_sha256
        == EXPECTED_STATIC_LOCAL_IMPORT_CLOSURE_SHA256
    )
    pinned_source_paths = {
        path for path, _sha256 in registry.execution_dependency_sources
    }
    assert pinned_source_paths == set(
        builtin._conservative_execution_dependency_paths()
    )
    assert set(registry.static_local_import_closure) <= {
        "bpmn/capability_builtin_coverage.py",
        "bpmn/capability_stage_runner.py",
        *pinned_source_paths,
    }
    assert {
        "__init__.py",
        "bpmn/__init__.py",
        "bpmn/completion.py",
        "bpmn/contract.py",
        "bpmn/rollout.py",
    } <= set(registry.static_local_import_closure)
    assert {
        item.expected_invariant_artifact_count for item in registry.runners
    } == {95, 1_254}
    assert registry.runners[0].fixture_variants == (
        "ascii_explicit_identity",
        "unicode_ncname_over_160_explicit_identity",
    )

    limitations = {
        evidence_id: values
        for runner in registry.runners
        for evidence_id, values in runner.bounded_evidence_limitations
    }
    assert limitations == {}

    status = builtin.builtin_coverage_status()
    assert status["runtime_consumption_enabled"] is False
    assert status["registered_build_evidence_rows"] == 22
    assert status["runtime_complete_evidence_rows"] == 0
    assert status["runtime_residual_gap_rows"] == 1_849
    assert status["prospective_build_verified_residual_gap_rows"] == 1_827
    assert capability_evidence_registry().counts()["residual_gap_rows"] == 1_849

    # Status is a fresh copy and cannot mutate the immutable registry.
    status["bounded_evidence_limitations"].clear()
    assert builtin.builtin_coverage_status()["bounded_evidence_limitations"] == {}


def test_builtin_registry_fails_closed_on_runner_source_pin_drift(monkeypatch) -> None:
    builtin.builtin_coverage_registry.cache_clear()
    monkeypatch.setattr(
        builtin,
        "_PINNED_MANIFEST_SHA256",
        builtin.capability_manifest().manifest_sha256,
    )
    monkeypatch.setattr(
        builtin,
        "_PINNED_EVIDENCE_REGISTRY_SHA256",
        builtin.capability_evidence_registry().registry_sha256,
    )
    monkeypatch.setattr(
        builtin,
        "_PINNED_APPLICABILITY_SHA256",
        builtin.normative_applicability_projection().proof_sha256,
    )
    monkeypatch.setattr(
        builtin,
        "_stage_runner_source_sha256",
        lambda: "0" * 64,
    )
    with pytest.raises(
        builtin.BuiltinCoverageDriftError,
        match="stage-runner source",
    ):
        builtin.builtin_coverage_registry()
    builtin.builtin_coverage_registry.cache_clear()


def test_package_initializer_or_import_edge_drift_fails_closed(monkeypatch) -> None:
    builtin.builtin_coverage_registry.cache_clear()
    original_sources = builtin._execution_dependency_sources()
    monkeypatch.setattr(
        builtin,
        "_execution_dependency_sources",
        lambda: tuple(
            (path, "0" * 64 if path == "bpmn/__init__.py" else sha256)
            for path, sha256 in original_sources
        ),
    )
    with pytest.raises(
        builtin.BuiltinCoverageDriftError,
        match="execution dependency source closure",
    ):
        builtin.builtin_coverage_registry()
    builtin.builtin_coverage_registry.cache_clear()

    monkeypatch.setattr(
        builtin,
        "_execution_dependency_sources",
        lambda: original_sources,
    )
    original_closure = builtin._static_local_execution_import_closure()
    monkeypatch.setattr(
        builtin,
        "_static_local_execution_import_closure",
        lambda: (*original_closure, "bpmn/new_eager_import.py"),
    )
    with pytest.raises(
        builtin.BuiltinCoverageDriftError,
        match="static local execution import closure",
    ):
        builtin.builtin_coverage_registry()
    builtin.builtin_coverage_registry.cache_clear()
    monkeypatch.setattr(
        builtin, "_PINNED_STAGE_RUNNER_SOURCE_SHA256", "0" * 64,
    )
    with pytest.raises(builtin.BuiltinCoverageDriftError, match="stage-runner source"):
        builtin.builtin_coverage_registry()
    builtin.builtin_coverage_registry.cache_clear()


def test_self_verifier_logic_drift_fails_closed(monkeypatch) -> None:
    builtin.builtin_coverage_registry.cache_clear()
    # Isolate the self-verifier assertion from unrelated package-source drift;
    # the separate dependency-closure regressions exercise those pins.
    monkeypatch.setattr(
        builtin,
        "_execution_dependency_sources",
        lambda: builtin._PINNED_EXECUTION_DEPENDENCY_SOURCES,
    )
    source = Path(builtin.__file__).read_text()
    approval_only_source = source.replace(
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL: tuple[str, str, str] | None = None",
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL: tuple[str, str, str] | None = "
        "('0' * 64, '1' * 64, '2' * 64)",
        1,
    )
    assert approval_only_source != source
    assert (
        builtin._normalized_self_verifier_projection_sha256(
            approval_only_source,
        )
        == EXPECTED_SELF_VERIFIER_PROJECTION_SHA256
    )
    tampered_source = source.replace(
        '"state": "active",',
        '"state": "tampered-active",',
        1,
    )
    assert tampered_source != source
    tampered_projection = (
        builtin._normalized_self_verifier_projection_sha256(tampered_source)
    )
    assert tampered_projection != EXPECTED_SELF_VERIFIER_PROJECTION_SHA256
    monkeypatch.setattr(
        builtin,
        "_self_verifier_projection_sha256",
        lambda: tampered_projection,
    )

    with pytest.raises(
        builtin.BuiltinCoverageDriftError,
        match="self-verifier projection",
    ):
        builtin.builtin_coverage_registry()
    builtin.builtin_coverage_registry.cache_clear()


async def test_builtin_verifier_executes_owned_runners_and_accepts_no_report() -> None:
    verification = await builtin.verify_builtin_coverage(SessionLocal)

    assert verification.registry_sha256 == EXPECTED_BUILTIN_REGISTRY_SHA256
    assert verification.runtime_consumption_enabled is False
    assert len(verification.verified_runner_executions) == 2
    assert len(verification.build_verified_evidence_ids) == 22
    assert verification.residual_gap_rows_before == 1_849
    assert verification.build_verified_residual_gap_rows_after == 1_827
    assert len(verification.verification_sha256) == 64
    assert {
        (item.invariant_artifact_count, item.invariant_artifact_sha256)
        for item in verification.verified_runner_executions
    } == {
                (
                    1_254,
                    "26a8de5ebf7046ffbfa8c6e68e12a78ca8d515070f953329e459cf6ce907b71e",
                ),
            (
                95,
                "77c80b800105e4d7a46946b8e96150dafe8ecf93c0b7d7a7d6328b5d3eee60ca",
            ),
    }
    assert all(
        len(item.execution_transcript_sha256) == 64
        for item in verification.verified_runner_executions
    )

    # There is no receipt/report parameter or alternate acceptance path.
    with pytest.raises(TypeError):
        builtin.verify_builtin_coverage(  # type: ignore[call-arg]
            SessionLocal, report=object(),
        )
    assert capability_evidence_registry().counts()["residual_gap_rows"] == 1_849


def test_public_runtime_activates_exact_22_without_executing_build_runners(
    monkeypatch,
) -> None:
    def forbidden_runner(*_args, **_kwargs):
        raise AssertionError("Build DB runner executed in public runtime status")

    monkeypatch.setattr(
        builtin, "run_core_native_capability_evidence", forbidden_runner,
    )
    monkeypatch.setattr(
        builtin, "run_core_semantic_metadata_capability_evidence", forbidden_runner,
    )
    monkeypatch.setattr(
        builtin,
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL",
        (
            EXPECTED_BUILTIN_REGISTRY_SHA256,
            EXPECTED_EXECUTION_DEPENDENCY_CLOSURE_SHA256,
            EXPECTED_SELF_VERIFIER_PROJECTION_SHA256,
        ),
    )
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()
    status = process_modeling_conformance_status()
    evidence = status["executable_evidence"]

    assert status["ready"] is False
    assert status["residual_executable_evidence_count"] == 1_827
    assert evidence["counts"]["complete_evidence_rows"] == 22
    assert evidence["counts"]["residual_gap_rows"] == 1_827
    activation = evidence["builtin_coverage_activation"]
    assert activation["state"] == "active"
    assert activation["activated_evidence_count"] == 22
    assert len(activation["activated_evidence_ids"]) == 22
    assert activation["provenance"][
        "database_or_network_runner_executed_at_runtime"
    ] is False
    assert activation["provenance"]["zero_input"] is True
    assert evidence["runtime_receipts_accepted"] is False
    builtin.clear_activated_builtin_coverage_status_cache()


def test_public_runtime_falls_back_to_zero_1849_on_any_pin_drift(
    monkeypatch,
) -> None:
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()
    monkeypatch.setattr(
        builtin, "_PINNED_STAGE_RUNNER_SOURCE_SHA256", "f" * 64,
    )
    monkeypatch.setattr(
        builtin,
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL",
        (
            EXPECTED_BUILTIN_REGISTRY_SHA256,
            EXPECTED_EXECUTION_DEPENDENCY_CLOSURE_SHA256,
            EXPECTED_SELF_VERIFIER_PROJECTION_SHA256,
        ),
    )

    status = process_modeling_conformance_status()
    evidence = status["executable_evidence"]

    assert status["ready"] is False
    assert status["residual_executable_evidence_count"] == 1_849
    assert evidence["counts"]["complete_evidence_rows"] == 0
    assert evidence["counts"]["residual_gap_rows"] == 1_849
    assert evidence["builtin_coverage_activation"] == {
        "state": "fail_closed_integrity_error",
        "activated_evidence_count": 0,
        "activated_evidence_ids": [],
        "error_type": "BuiltinCoverageDriftError",
        "runtime_receipts_accepted": False,
        "database_or_network_runner_executed_at_runtime": False,
    }
    assert evidence["runtime_receipts_accepted"] is False
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()


def test_public_runtime_caches_fail_closed_activation_drift(monkeypatch) -> None:
    calls = 0

    def drifted_activation():
        nonlocal calls
        calls += 1
        raise builtin.BuiltinCoverageDriftError("changed source")

    builtin.clear_activated_builtin_coverage_status_cache()
    monkeypatch.setattr(
        builtin, "activated_builtin_coverage_status", drifted_activation,
    )

    first = process_modeling_conformance_status()["executable_evidence"]
    second = process_modeling_conformance_status()["executable_evidence"]

    assert calls == 1
    assert first == second
    assert first["builtin_coverage_activation"]["state"] == (
        "fail_closed_integrity_error"
    )
    builtin.clear_activated_builtin_coverage_status_cache()


def test_mutating_activated_status_cannot_poison_direct_or_public_calls(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        builtin,
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL",
        (
            EXPECTED_BUILTIN_REGISTRY_SHA256,
            EXPECTED_EXECUTION_DEPENDENCY_CLOSURE_SHA256,
            EXPECTED_SELF_VERIFIER_PROJECTION_SHA256,
        ),
    )
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()

    first = builtin.activated_builtin_coverage_status()
    first["counts"]["complete_evidence_rows"] = 999
    first["counts"]["residual_gap_rows"] = 0
    first["builtin_coverage_activation"]["activated_evidence_ids"].clear()

    second = builtin.activated_builtin_coverage_status()
    public = process_modeling_conformance_status()["executable_evidence"]
    for value in (second, public):
        assert value["counts"]["complete_evidence_rows"] == 22
        assert value["counts"]["residual_gap_rows"] == 1_827
        assert len(
            value["builtin_coverage_activation"]["activated_evidence_ids"]
        ) == 22
    builtin.clear_activated_builtin_coverage_status_cache()


def test_old_registry_approval_cannot_activate_a_new_registry(monkeypatch) -> None:
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()
    monkeypatch.setattr(
        builtin,
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL",
        (
            "0" * 64,
            EXPECTED_EXECUTION_DEPENDENCY_CLOSURE_SHA256,
            EXPECTED_SELF_VERIFIER_PROJECTION_SHA256,
        ),
    )

    status = process_modeling_conformance_status()
    evidence = status["executable_evidence"]

    assert status["residual_executable_evidence_count"] == 1_849
    assert evidence["counts"]["complete_evidence_rows"] == 0
    assert evidence["counts"]["residual_gap_rows"] == 1_849
    assert evidence["builtin_coverage_activation"]["state"] == (
        "fail_closed_integrity_error"
    )
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()
