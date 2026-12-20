"""Sharing saved schema metadata never shares editable document state."""
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.bpmn.normative_document import BpmnExpandedNameV1, BpmnAttributeBindingV1, BpmnCompositorBindingV1
from app.bpmn.saved_schema_cache import SavedSchemaCache, saved_schema_validation_context


def attribute():
    return {"schema_bundle_sha256": "a"*64, "registry_inventory_sha256": "b"*64,
            "kind": "foreign_opaque", "attribute_name": {"namespace": "", "local_name": "name"},
            "enum_values": ["first", "second"], "source_line": None}


def compositor():
    return {"schema_bundle_sha256": "a"*64, "registry_inventory_sha256": "b"*64,
            "owner_type": {"local_name": "tProcess"}, "declaring_owner_type": {"local_name": "tProcess"},
            "particle_element": {"local_name": "task"}, "source_schema": "Semantic.xsd", "source_line": 1,
            "compositor_path": ["sequence:0"], "ordered_sequence_positions": ["0"]}


@pytest.mark.parametrize(("model", "raw"), [
    (BpmnExpandedNameV1, {"namespace": "urn:日本語", "local_name": "Task"}),
    (BpmnAttributeBindingV1, attribute()), (BpmnCompositorBindingV1, compositor()),
])
def test_equal_metadata_is_shared_only_with_saved_context_and_keeps_all_values(model, raw):
    cache = SavedSchemaCache()
    context = saved_schema_validation_context(cache)
    expected = model.model_validate(deepcopy(raw))
    first = model.model_validate(deepcopy(raw), context=context)
    second = model.model_validate(deepcopy(raw), context=context)
    assert first is second
    assert first.model_dump(mode="json") == expected.model_dump(mode="json")
    assert model.model_validate(deepcopy(raw)) is not first
    with pytest.raises(ValidationError):
        first.source_line = 999
    for field in ("enum_values", "compositor_path", "ordered_sequence_positions"):
        if hasattr(first, field):
            with pytest.raises(TypeError):
                getattr(first, field).append("changed")


def test_changed_input_is_validated_in_full_and_never_poisoned_by_mutable_identity():
    cache = SavedSchemaCache()
    context = saved_schema_validation_context(cache)
    raw = attribute()
    original = BpmnAttributeBindingV1.model_validate(raw, context=context)
    raw["schema_fixed"] = "changed"
    changed = BpmnAttributeBindingV1.model_validate(raw, context=context)
    assert changed is not original and changed.schema_fixed == "changed"
    assert original.schema_fixed is None
    raw["unexpected"] = "forbidden"
    with pytest.raises(ValidationError):
        BpmnAttributeBindingV1.model_validate(raw, context=context)
    assert BpmnAttributeBindingV1.model_validate(attribute(), context=context) is original


def test_failed_model_validators_never_seed_a_cache_entry():
    cache = SavedSchemaCache()
    context = saved_schema_validation_context(cache)
    invalid = attribute()
    invalid["kind"] = "declared"  # Missing schema owners; rejected after fields validate.
    for _ in range(2):
        with pytest.raises(ValidationError):
            BpmnAttributeBindingV1.model_validate(deepcopy(invalid), context=context)
    assert all(key[0] is not BpmnAttributeBindingV1 for key in cache.entries)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_input_cannot_hit_a_valid_null_cache_entry(value):
    context = saved_schema_validation_context(SavedSchemaCache())
    BpmnAttributeBindingV1.model_validate(attribute(), context=context)
    invalid = attribute()
    invalid["source_line"] = value
    with pytest.raises(ValidationError):
        BpmnAttributeBindingV1.model_validate(invalid, context=context)


def test_cache_bounds_and_mutable_models_do_not_expand_the_cache():
    cache = SavedSchemaCache(max_bytes=160, max_entries=2, max_value_bytes=100)
    context = saved_schema_validation_context(cache)
    for index in range(20):
        BpmnExpandedNameV1.model_validate({"namespace": "urn:test", "local_name": f"Name{index}"}, context=context)
        assert cache.byte_count <= cache.max_bytes and len(cache.entries) <= cache.max_entries
    before = (cache.byte_count, len(cache.entries))
    BpmnExpandedNameV1.model_validate({"namespace": "x"*500, "local_name": "Large"}, context=context)
    assert (cache.byte_count, len(cache.entries)) == before
    from app.bpmn.normative_document import BpmnNamespaceDeclarationV1
    first = BpmnNamespaceDeclarationV1.model_validate({"prefix": "x", "namespace": "urn:test"}, context=context)
    second = BpmnNamespaceDeclarationV1.model_validate({"prefix": "x", "namespace": "urn:test"}, context=context)
    first.namespace = "urn:changed"
    assert second.namespace == "urn:test"
    assert (cache.byte_count, len(cache.entries)) == before


def test_metadata_cache_does_not_retain_a_completed_document():
    import weakref
    from app.bpmn.normative_codec import parse_bpmn_normative_document
    from app.bpmn.normative_document import BpmnNormativeDocumentV1
    xml = '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="D" targetNamespace="urn:lifetime"><process id="P"><task id="T"/></process></definitions>'
    encoded = parse_bpmn_normative_document(xml).model_dump_json()
    cache = SavedSchemaCache()
    document = BpmnNormativeDocumentV1.model_validate_json(encoded, context=saved_schema_validation_context(cache))
    reference = weakref.ref(document)
    assert cache.entries
    del document
    assert reference() is None

