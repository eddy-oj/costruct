"""A cached schema description must never cache editable document content."""
from copy import deepcopy
import weakref
import pytest
from app.bpmn import normative_codec as codec
from app.bpmn.saved_schema_cache import SavedSchemaCache,saved_schema_validation_context
from test_bpmn_normative_authoring_api import BASE_XML


def graph_with_private_cache(monkeypatch):
    cache=SavedSchemaCache();context=saved_schema_validation_context(cache)
    monkeypatch.setattr(codec,'saved_schema_validation_context',lambda:context)
    return codec.parse_bpmn_normative_document(BASE_XML),cache


def test_graph_copy_reuses_frozen_metadata_but_keeps_occurrences_values_and_namespaces_independent(monkeypatch):
    original,cache=graph_with_private_cache(monkeypatch)
    first=codec._validated_graph_copy(original);second=codec._validated_graph_copy(original)
    assert first.model_dump(mode='json')==second.model_dump(mode='json')==original.model_dump(mode='json')
    first_task=next(n for n in first.occurrences if n.xml_id=='Activity')
    second_task=next(n for n in second.occurrences if n.xml_id=='Activity')
    original_task=next(n for n in original.occurrences if n.xml_id=='Activity')
    assert first_task is not second_task and first_task.name is second_task.name
    assert first_task.compositor is second_task.compositor
    assert first_task.attributes[0].binding is second_task.attributes[0].binding
    assert first_task.attributes[0].value is not second_task.attributes[0].value
    first_name=next(a for a in first_task.attributes if a.name.local_name=='name')
    first_name.value.lexical='Another editor title'
    assert next(a for a in second_task.attributes if a.name.local_name=='name').value.lexical=='Do work'
    assert next(a for a in original_task.attributes if a.name.local_name=='name').value.lexical=='Do work'
    first.occurrences[0].namespace_declarations[0].namespace='urn:edited-prefix'
    assert second.occurrences[0].namespace_declarations[0].namespace!='urn:edited-prefix'
    assert cache.entries and cache.byte_count<=cache.max_bytes
    reference=weakref.ref(first);del first
    assert reference() is None


@pytest.mark.parametrize('damage',['missing_child','duplicate_id','lexical_id','reference_target','expanded_name','binding','namespace','unresolved'])
def test_warm_metadata_cache_still_rejects_damaged_mutable_graph_and_nested_schema_metadata(monkeypatch,damage):
    original,cache=graph_with_private_cache(monkeypatch)
    codec._validated_graph_copy(original);candidate=deepcopy(original)
    task=next(n for n in candidate.occurrences if n.xml_id=='Activity')
    if damage=='missing_child':candidate.occurrences[0].child_keys.append('occ_99999999')
    elif damage=='duplicate_id':
        task.xml_id='Start';value=next(a for a in task.attributes if a.value.kind=='ID').value;value.lexical='Start';value.normalized='Start'
    elif damage=='lexical_id':
        value=next(a for a in task.attributes if a.value.kind=='ID').value;value.lexical='invalid:id';value.normalized=None
    elif damage=='reference_target':
        flow=next(n for n in candidate.occurrences if n.xml_id=='Flow_1')
        next(a for a in flow.attributes if a.name.local_name=='targetRef').value.resolved_occurrence_keys=['occ_99999999']
    elif damage=='expanded_name':task.name=task.name.model_copy(update={'local_name':'invalid:name'})
    elif damage=='binding':task.compositor=task.compositor.model_copy(update={'source_line':0})
    elif damage=='namespace':candidate.occurrences[0].namespace_declarations[0].prefix='invalid:prefix'
    else:
        flow=next(n for n in candidate.occurrences if n.xml_id=='Flow_1')
        next(a for a in flow.attributes if a.name.local_name=='targetRef').value.targets_resolved=False
    with pytest.raises(codec.BpmnNormativeDocumentError) as error:codec._validated_graph_copy(candidate)
    assert error.value.code=='normative_graph_invalid'
    assert codec._validated_graph_copy(original).model_dump(mode='json')==original.model_dump(mode='json')


def test_graph_copy_checks_full_expanded_size_even_when_all_metadata_is_cached(monkeypatch):
    original,_cache=graph_with_private_cache(monkeypatch);codec._validated_graph_copy(original)
    monkeypatch.setattr(codec,'MAX_NORMATIVE_PERSISTED_BYTES',100)
    with pytest.raises(codec.BpmnNormativeDocumentError) as error:codec._validated_graph_copy(original)
    assert error.value.code=='normative_graph_storage_limit_exceeded'


def test_expanded_xml_names_reuse_only_validated_frozen_values_and_keep_changed_names_separate(monkeypatch):
    _graph,cache=graph_with_private_cache(monkeypatch)
    first=codec._expanded('{urn:日本語}Task')
    assert codec._expanded('{urn:日本語}Task') is first
    assert codec._expanded('{urn:other}Task') is not first
    from pydantic import ValidationError
    with pytest.raises(ValidationError):first.local_name='Changed'
    for _ in range(2):
        with pytest.raises(ValidationError):codec._expanded('{urn:日本語}invalid:name')
    assert codec._expanded('{urn:日本語}Task') is first
    assert cache.byte_count<=cache.max_bytes
