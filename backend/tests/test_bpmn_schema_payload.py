"""Private schema sharing cannot mask damaged graph values."""
from copy import deepcopy
import json
import warnings
import weakref

from pydantic import ValidationError
import pytest

from app.bpmn import normative_codec as codec
from app.bpmn.normative_document import BpmnNormativeDocumentV1, BpmnAttributeBindingV1
from app.bpmn.saved_schema_cache import SavedSchemaCache, saved_schema_validation_context
from app.bpmn.schema_payload import _SchemaPayload, share_graph_schema_payload
from test_bpmn_normative_authoring_api import BASE_XML


def test_owned_schema_has_stable_strict_bytes_and_no_mutable_input_aliases():
    value={'name': {'local_name': '日本語'}, 'paths': ['first']}
    owned=_SchemaPayload(value)
    encoded=owned._strict_schema_key
    assert owned.canonical_bytes==encoded
    assert json.loads(encoded)==value
    value['paths'].append('later')
    assert owned['paths']==['first']
    for edit in (lambda:owned.update({'new':True}), lambda:owned['paths'].append('changed'),
                 lambda:owned['name'].update({'local_name':'changed'}), lambda:setattr(owned,'_strict_schema_key',b'{}')):
        with pytest.raises(TypeError):edit()
    assert owned._strict_schema_key==encoded


def test_private_payload_shares_schema_only_and_keeps_full_graph_json_unchanged():
    document=codec.parse_bpmn_normative_document(BASE_XML)
    raw=document.model_dump(mode='json');expected=deepcopy(raw)
    share_graph_schema_payload(document,raw)
    assert raw==expected
    flows=[row for row in raw['occurrences'] if row['name']['local_name']=='sequenceFlow']
    assert len(flows)==2 and flows[0]['name'] is flows[1]['name']
    assert flows[0] is not flows[1] and flows[0]['attributes'] is not flows[1]['attributes']
    assert isinstance(flows[0]['name'],_SchemaPayload)
    result=BpmnNormativeDocumentV1.model_validate(raw,context=saved_schema_validation_context())
    assert result.model_dump(mode='json')==expected


def test_same_original_identity_cannot_hide_a_different_serialized_value():
    document=codec.parse_bpmn_normative_document(BASE_XML);raw=document.model_dump(mode='json')
    indices=[i for i,row in enumerate(document.occurrences) if row.name.local_name=='sequenceFlow']
    assert document.occurrences[indices[0]].name is document.occurrences[indices[1]].name
    raw['occurrences'][indices[1]]['name']['local_name']='invalid:name'
    share_graph_schema_payload(document,raw)
    assert raw['occurrences'][indices[1]]['name']['local_name']=='invalid:name'
    with pytest.raises(ValidationError):BpmnNormativeDocumentV1.model_validate(raw,context=saved_schema_validation_context())


@pytest.mark.parametrize('value',[float('nan'),float('inf'),-float('inf')])
def test_nonfinite_metadata_cannot_be_shared_or_hit_a_valid_null_entry(value):
    raw={'schema_bundle_sha256':'a'*64,'registry_inventory_sha256':'b'*64,
         'kind':'foreign_opaque','attribute_name':{'local_name':'name'},'source_line':None}
    context=saved_schema_validation_context(SavedSchemaCache())
    BpmnAttributeBindingV1.model_validate(_SchemaPayload(raw),context=context)
    raw['source_line']=value
    with pytest.raises(ValueError):_SchemaPayload(raw)
    with pytest.raises(ValidationError):BpmnAttributeBindingV1.model_validate(raw,context=context)


def test_oversized_schema_is_not_retained_as_a_shared_payload():
    with pytest.raises(ValueError):_SchemaPayload({'large':'x'*32_000})


def test_validation_cache_does_not_retain_the_request_owned_payload():
    from app.bpmn.normative_document import BpmnExpandedNameV1
    owned=_SchemaPayload({'local_name':'Task'})
    reference=weakref.ref(owned)
    context=saved_schema_validation_context(SavedSchemaCache())
    BpmnExpandedNameV1.model_validate(owned,context=context)
    del owned
    assert reference() is None


@pytest.mark.parametrize('damage',['occurrence','attribute','metadata'])
def test_malformed_mutable_graph_still_uses_the_normal_graph_error(damage):
    document=codec.parse_bpmn_normative_document(BASE_XML)
    activity=next(row for row in document.occurrences if row.xml_id=='Activity')
    if damage=='occurrence':document.occurrences[1]={'bad':'row'}
    elif damage=='attribute':activity.attributes=['bad']
    else:activity.compositor='bad'
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',UserWarning)
        with pytest.raises(codec.BpmnNormativeDocumentError) as error:codec._validated_graph_copy(document)
    assert error.value.code=='normative_graph_invalid'
