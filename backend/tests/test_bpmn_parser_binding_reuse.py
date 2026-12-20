"""Repeated schema definitions can be shared; editable document data cannot."""
from dataclasses import replace
import weakref

from lxml import etree
from pydantic import ValidationError
import pytest

from app.bpmn import normative_codec as codec
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark, normative_xsd_registry
from test_bpmn_normative_authoring_api import BASE_XML


def task(document):
    return next(row for row in document.occurrences if row.xml_id=='Activity')


def test_repeated_parses_share_schema_definitions_without_sharing_live_document_values():
    first=codec.parse_bpmn_normative_document(BASE_XML)
    second=codec.parse_bpmn_normative_document(BASE_XML)
    a,b=task(first),task(second)
    assert a is not b and a.compositor is b.compositor
    assert first.model_dump(mode='json')==second.model_dump(mode='json')
    by_name={attribute.name.clark_name:attribute for attribute in b.attributes}
    for attribute in a.attributes:
        other=by_name[attribute.name.clark_name]
        assert attribute is not other and attribute.value is not other.value
        assert attribute.binding is other.binding
        assert attribute.value.resolved_occurrence_keys is not other.value.resolved_occurrence_keys
    a.attributes[0].value.lexical='A private newer edit'
    assert b.attributes[0].value.lexical!='A private newer edit'
    with pytest.raises(ValidationError):a.compositor.source_line=0
    with pytest.raises(TypeError):a.compositor.compositor_path.append('changed')
    with pytest.raises(TypeError):a.attributes[0].binding.enum_values.append('changed')
    reference=weakref.ref(first);row_reference=weakref.ref(a)
    del first,a,attribute
    assert reference() is None and row_reference() is None


def test_attribute_binding_reuse_is_separate_for_each_effective_xsd_type():
    element=etree.fromstring(f'<b:task xmlns:b="{BPMN_MODEL_NS}" id="First"/>')
    ordinary=codec._attribute(element,'id','First',effective_type_qname=clark(BPMN_MODEL_NS,'tTask'))
    second=codec._attribute(element,'id','Second',effective_type_qname=clark(BPMN_MODEL_NS,'tTask'))
    specialized=codec._attribute(element,'id','Specialized',effective_type_qname=clark(BPMN_MODEL_NS,'tUserTask'))
    assert ordinary.binding is second.binding
    assert specialized.binding is not ordinary.binding
    assert specialized.binding.owner_type.local_name=='tUserTask'
    assert ordinary.binding.owner_type.local_name=='tTask'
    assert ordinary.value.lexical=='First' and second.value.lexical=='Second'


def test_declared_binding_cache_includes_full_rule_and_schema_checksums():
    registry=normative_xsd_registry()
    placement=next(item for item in registry.effective_attribute_placements(clark(BPMN_MODEL_NS,'tTask')) if item.attribute_qname=='id')
    first=codec._declared_attribute_binding(placement,registry.bundle_sha256,registry.inventory_sha256)
    changed=codec._declared_attribute_binding(replace(placement,rule=replace(placement.rule,source_line=placement.rule.source_line+1)),registry.bundle_sha256,registry.inventory_sha256)
    assert changed is not first and changed.source_line==first.source_line+1
    other_schema=codec._declared_attribute_binding(placement,'a'*64,registry.inventory_sha256)
    assert other_schema is not first and other_schema.schema_bundle_sha256=='a'*64
    bad=replace(placement,rule=replace(placement.rule,source_line=0))
    for _ in range(2):
        with pytest.raises(ValidationError):codec._declared_attribute_binding(bad,registry.bundle_sha256,registry.inventory_sha256)
    assert codec._declared_attribute_binding(placement,registry.bundle_sha256,registry.inventory_sha256) is first


def test_foreign_attributes_keep_fresh_bindings_and_do_not_enter_the_declared_cache():
    element=etree.fromstring('<v:item xmlns:v="urn:vendor" v:status="first"/>')
    before=codec._declared_attribute_binding.cache_info().currsize
    first=codec._attribute(element,'{urn:vendor}status','first',effective_type_qname=None,foreign_opaque=True)
    second=codec._attribute(element,'{urn:vendor}status','second',effective_type_qname=None,foreign_opaque=True)
    assert first.binding is not second.binding and first.value is not second.value
    assert first.binding.kind==second.binding.kind=='foreign_opaque'
    assert codec._declared_attribute_binding.cache_info().currsize==before


def test_metadata_caches_have_finite_capacity():
    for cache in (codec._declared_attribute_binding,codec._pinned_binding_model):
        assert 0 < cache.cache_info().maxsize <= 2048
        assert cache.cache_info().currsize <= cache.cache_info().maxsize


def test_vendor_wildcard_context_does_not_enter_the_fixed_placement_cache():
    from app.bpmn.normative_content_model import resolve_content_binding
    key='{urn:private-vendor}Review'
    binding=resolve_content_binding(parent_element_qname=clark(BPMN_MODEL_NS,'extensionElements'),
        parent_type_qname=clark(BPMN_MODEL_NS,'tExtensionElements'),child_element_qname=key,
        sibling_index=0,sibling_element_qnames=(key,))
    assert binding.wildcard
    before=codec._pinned_binding_model.cache_info().currsize
    first=codec._binding_model(binding);second=codec._binding_model(binding)
    assert first is not second and first.model_dump(mode='json')==second.model_dump(mode='json')
    assert codec._pinned_binding_model.cache_info().currsize==before


def test_attribute_prefixes_keep_exact_namespaced_aliases_and_plain_names():
    element=etree.fromstring(b'<v:item xmlns:v="urn:vendor" xmlns:a="urn:status" xmlns:b="urn:status" id="Plain" b:status="pending"/>')
    plain=codec._attribute(element,'id','Plain',effective_type_qname=None,foreign_opaque=True)
    status=codec._attribute(element,'{urn:status}status','pending',effective_type_qname=None,foreign_opaque=True)
    assert plain.preferred_prefix=='' and plain.name.clark_name=='id' and plain.value.lexical=='Plain'
    assert status.preferred_prefix=='b' and status.name.clark_name=='{urn:status}status' and status.value.lexical=='pending'
