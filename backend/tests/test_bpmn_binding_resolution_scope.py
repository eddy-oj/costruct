from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import FrozenInstanceError, replace
from threading import Barrier

import pytest

from app.bpmn import normative_codec as codec
from app.bpmn import normative_content_model as content
from app.bpmn.xsd_registry import BPMN_MODEL_NS, BPMN_DI_NS, OMG_DC_NS, clark

PROCESS = clark(BPMN_MODEL_NS, "tProcess")
TASK = clark(BPMN_MODEL_NS, "task")


def resolve(child=TASK, **kwargs):
    return content.resolve_content_binding(
        parent_type_qname=PROCESS, child_element_qname=child, **kwargs,
    )


def count_matches(monkeypatch):
    original = content._resolve_content_binding
    calls = []

    def counted(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(content, "_resolve_content_binding", counted)
    return calls


def test_scope_reuses_only_immutable_rules_and_ends_after_each_parse(monkeypatch):
    calls = count_matches(monkeypatch)
    with content._binding_resolution_scope():
        first = resolve()
        assert resolve() is first
        with pytest.raises(FrozenInstanceError):
            first.source_line += 1
    with content._binding_resolution_scope():
        second = resolve()
        assert second == first and second is not first
    assert len(calls) == 2
    assert content._SCOPED_BINDINGS.get() is None


@pytest.mark.parametrize(
    "index,siblings",
    [(-1, (TASK,)), (None, (TASK,)), (1, (TASK,)),
     (0, (clark(BPMN_MODEL_NS, "serviceTask"),))],
)
def test_cached_rules_still_check_every_ordered_occurrence(index, siblings):
    with content._binding_resolution_scope():
        assert resolve(sibling_index=0, sibling_element_qnames=(TASK,)) is not None
        with pytest.raises(content.NormativeContentModelError):
            resolve(sibling_index=index, sibling_element_qnames=siblings)


def test_cached_expected_binding_still_rejects_forged_supplied_metadata():
    with content._binding_resolution_scope():
        binding = resolve()
        report = content.validate_content_binding(
            replace(binding, source_line=binding.source_line + 1),
        )
    assert "content_binding_does_not_match_registry" in {x.code for x in report.errors}


def test_hot_rules_do_not_hide_occurrence_counts_or_sequence_errors():
    with content._binding_resolution_scope():
        shape = clark(BPMN_DI_NS, "BPMNShape")
        bounds = clark(OMG_DC_NS, "Bounds")
        assert content.validate_sibling_content(
            parent_type_qname=shape, child_element_qnames=(bounds,),
        ).valid
        duplicate = content.validate_sibling_content(
            parent_type_qname=shape, child_element_qnames=(bounds, bounds),
        )
        definitions = clark(BPMN_MODEL_NS, "tDefinitions")
        process, diagram = clark(BPMN_MODEL_NS, "process"), clark(BPMN_DI_NS, "BPMNDiagram")
        assert content.validate_sibling_content(
            parent_type_qname=definitions, child_element_qnames=(process, diagram),
        ).valid
        reversed_order = content.validate_sibling_content(
            parent_type_qname=definitions, child_element_qnames=(diagram, process),
        )
    assert "particle_max_occurs_exceeded" in {x.code for x in duplicate.errors}
    assert "sequence_branch_order_violation" in {x.code for x in reversed_order.errors}


def test_vendor_wildcards_and_missing_placements_are_not_retained(monkeypatch):
    calls = count_matches(monkeypatch)
    with content._binding_resolution_scope():
        for _ in range(2):
            vendor = content.resolve_content_binding(
                parent_type_qname=clark(BPMN_MODEL_NS, "tExtensionElements"),
                child_element_qname="{urn:private-vendor}opaque",
            )
            assert vendor is not None and vendor.wildcard
            assert resolve("{urn:private-vendor}missing") is None
        assert not content._SCOPED_BINDINGS.get()
    assert len(calls) == 4


def test_scope_capacity_cannot_suppress_uncached_matches(monkeypatch):
    monkeypatch.setattr(content, "_MAX_SCOPED_BINDINGS", 2)
    calls = count_matches(monkeypatch)
    with content._binding_resolution_scope():
        for _ in range(2):
            for name in ("task", "serviceTask", "userTask"):
                assert resolve(clark(BPMN_MODEL_NS, name)) is not None
        assert len(content._SCOPED_BINDINGS.get()) == 2
    assert len(calls) == 4


def test_nested_and_failed_scopes_restore_the_previous_context():
    with content._binding_resolution_scope():
        outer = resolve()
        with pytest.raises(RuntimeError, match="abort"):
            with content._binding_resolution_scope():
                inner = resolve()
                assert inner == outer and inner is not outer
                raise RuntimeError("abort")
        assert resolve() is outer
    assert content._SCOPED_BINDINGS.get() is None


def test_parallel_parse_scopes_do_not_share_request_state():
    resolve()  # Warm the immutable schema registry before starting threads.
    barrier = Barrier(2)

    def worker():
        with content._binding_resolution_scope():
            binding = resolve()
            barrier.wait(timeout=5)
            assert resolve() is binding
        assert content._SCOPED_BINDINGS.get() is None
        return binding

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future, second_future = pool.submit(worker), pool.submit(worker)
        first, second = first_future.result(), second_future.result()
    assert first == second and first is not second
    assert content._SCOPED_BINDINGS.get() is None


def test_strict_parse_output_and_failures_match_without_reuse(monkeypatch):
    tasks = "".join(f'<task id="T{i}" name="Review {i}"/>' for i in range(40))
    xml = f'<definitions xmlns="{BPMN_MODEL_NS}" id="D" targetNamespace="urn:scope"><process id="P">{tasks}</process></definitions>'
    calls = count_matches(monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(codec, "_binding_resolution_scope", nullcontext)
        baseline = codec.parse_bpmn_normative_document(xml).model_dump(mode="json")
        baseline_calls = len(calls)
    calls.clear()
    actual = codec.parse_bpmn_normative_document(xml).model_dump(mode="json")
    assert actual == baseline
    assert len(calls) < baseline_calls // 2
    assert content._SCOPED_BINDINGS.get() is None
    with pytest.raises(codec.BpmnNormativeDocumentError):
        codec.parse_bpmn_normative_document("<invalid/>")
    assert content._SCOPED_BINDINGS.get() is None
