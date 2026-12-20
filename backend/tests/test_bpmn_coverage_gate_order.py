"""Reject known source drift before doing an unrelated full import scan.

The aligned inputs below are test-only stage fixtures. They neither update
production evidence pins nor qualify the current application source.
"""
from types import SimpleNamespace

import pytest

from app.bpmn import capability_builtin_coverage as builtin
from app.bpmn.conformance import process_modeling_conformance_status


@pytest.fixture(autouse=True)
def reset_registry():
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()
    yield
    builtin.builtin_coverage_registry.cache_clear()
    builtin.clear_activated_builtin_coverage_status_cache()


def aligned_stage_inputs(monkeypatch):
    # Keep the real registry construction and all assertions, using explicit
    # isolated inputs to reach each stage despite unrelated worktree changes.
    monkeypatch.setattr(builtin, 'capability_manifest', lambda: SimpleNamespace(manifest_sha256='manifest'))
    monkeypatch.setattr(builtin, 'capability_evidence_registry', lambda: SimpleNamespace(
        registry_sha256='evidence', gap_evidence_ids=(*builtin._CORE_NATIVE_IDS,*builtin._CORE_METADATA_IDS)))
    monkeypatch.setattr(builtin, 'normative_applicability_projection', lambda: SimpleNamespace(proof_sha256='applicability'))
    monkeypatch.setattr(builtin, '_PINNED_MANIFEST_SHA256', 'manifest')
    monkeypatch.setattr(builtin, '_PINNED_EVIDENCE_REGISTRY_SHA256', 'evidence')
    monkeypatch.setattr(builtin, '_PINNED_APPLICABILITY_SHA256', 'applicability')
    for function, pin, value in [
        ('_stage_runner_source_sha256','_PINNED_STAGE_RUNNER_SOURCE_SHA256','runner'),
        ('_public_author_fixture_sha256','_PINNED_PUBLIC_AUTHOR_FIXTURE_SHA256','author'),
        ('_unicode_long_public_author_fixture_sha256','_PINNED_UNICODE_LONG_PUBLIC_AUTHOR_FIXTURE_SHA256','unicode'),
        ('_self_verifier_projection_sha256','_PINNED_SELF_VERIFIER_PROJECTION_SHA256','verifier'),
    ]:
        monkeypatch.setattr(builtin, function, lambda value=value: value)
        monkeypatch.setattr(builtin, pin, value)
    monkeypatch.setattr(builtin, '_PINNED_EXTENSION_FREE_FIXTURE_SHA256', builtin._sha256(builtin.EXTENSION_FREE_CORE_NATIVE_XML))
    monkeypatch.setattr(builtin, '_PINNED_UNICODE_LONG_FIXTURE_SHA256', builtin._sha256(builtin.UNICODE_LONG_EXTENSION_FREE_CORE_NATIVE_XML))
    sources=(('__init__.py','source'),)
    monkeypatch.setattr(builtin, '_execution_dependency_sources', lambda: sources)
    monkeypatch.setattr(builtin, '_PINNED_EXECUTION_DEPENDENCY_SOURCES', sources)
    monkeypatch.setattr(builtin, '_conservative_execution_dependency_paths', lambda: ('__init__.py',))
    monkeypatch.setattr(builtin, '_PINNED_STATIC_LOCAL_IMPORT_CLOSURE', ('__init__.py',))
    monkeypatch.setattr(builtin, 'core_native_target_evidence_ids', lambda: builtin._CORE_NATIVE_IDS)
    monkeypatch.setattr(builtin, 'core_semantic_metadata_target_evidence_ids', lambda: builtin._CORE_METADATA_IDS)


@pytest.mark.parametrize('gate,expected', [
    ('manifest','manifest'), ('runner','stage-runner source'),
    ('dependency','execution dependency source closure'), ('verifier','self-verifier projection'),
    ('inventory','conservative execution dependency path inventory'),
])
def test_known_earlier_failure_does_not_scan_the_application_import_graph(monkeypatch, gate, expected):
    aligned_stage_inputs(monkeypatch)
    if gate=='manifest': monkeypatch.setattr(builtin,'_PINNED_MANIFEST_SHA256','changed')
    elif gate=='runner': monkeypatch.setattr(builtin,'_PINNED_STAGE_RUNNER_SOURCE_SHA256','changed')
    elif gate=='dependency': monkeypatch.setattr(builtin,'_execution_dependency_sources',lambda: (('__init__.py','changed'),))
    elif gate=='verifier': monkeypatch.setattr(builtin,'_self_verifier_projection_sha256',lambda: 'changed')
    else: monkeypatch.setattr(builtin,'_conservative_execution_dependency_paths',lambda: ('new_module.py',))
    def scan_must_not_run():
        raise AssertionError('A failed earlier gate must not scan every application module')
    monkeypatch.setattr(builtin,'_static_local_execution_import_closure',scan_must_not_run)
    with pytest.raises(builtin.BuiltinCoverageDriftError,match=expected):
        builtin.builtin_coverage_registry()


def test_passing_earlier_gates_still_scans_and_checks_the_import_graph(monkeypatch):
    aligned_stage_inputs(monkeypatch)
    calls=[]
    def changed_import_graph():
        calls.append(True)
        return ('__init__.py','new_module.py')
    monkeypatch.setattr(builtin,'_static_local_execution_import_closure',changed_import_graph)
    with pytest.raises(builtin.BuiltinCoverageDriftError,match='static local execution import closure'):
        builtin.builtin_coverage_registry()
    assert calls==[True]


def test_matching_import_graph_preserves_the_same_build_only_registry(monkeypatch):
    aligned_stage_inputs(monkeypatch)
    calls=[]
    def matching_import_graph():
        calls.append(True)
        return ('__init__.py',)
    monkeypatch.setattr(builtin,'_static_local_execution_import_closure',matching_import_graph)
    registry=builtin.builtin_coverage_registry()
    assert calls==[True]
    assert registry.static_local_import_closure==('__init__.py',)
    assert registry.runtime_consumption_enabled is False
    assert registry.activation_state=='build_only_pending_independent_activation_review'


def test_early_failure_remains_cached_and_publicly_unqualified(monkeypatch):
    aligned_stage_inputs(monkeypatch)
    monkeypatch.setattr(builtin,'_PINNED_MANIFEST_SHA256','changed')
    def scan_must_not_run():
        raise AssertionError('Known drift must be rejected before the source scan')
    monkeypatch.setattr(builtin,'_static_local_execution_import_closure',scan_must_not_run)
    first=process_modeling_conformance_status()
    second=process_modeling_conformance_status()
    assert first==second and first['ready'] is False
    assert first['executable_evidence']['builtin_coverage_activation']['state']=='fail_closed_integrity_error'
    assert first['executable_evidence']['builtin_coverage_activation']['error_type']=='BuiltinCoverageDriftError'
