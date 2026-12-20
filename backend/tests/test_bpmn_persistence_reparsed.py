"""Reparsed equal rows share only verified normalized JSON, without data loss."""
import orjson
import pytest
from uuid import UUID
from sqlalchemy import select

from app.database import SessionLocal
from app.models import BpmnDefinition
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.bpmn import verified_persistence as persistence
from test_normative_name_edit import DI_XML
from test_bpmn_draft_api import ready, title_request


def encoded(value):
    return orjson.dumps(value, option=orjson.OPT_SORT_KEYS)


def test_equal_reparsed_occurrences_reuse_complete_normalized_json_byte_exactly():
    previous = parse_standard_bpmn_document(DI_XML)
    raw = previous.model_dump(mode='json')
    before = encoded(raw)
    current = parse_standard_bpmn_document(DI_XML.replace('name="Review"', 'name="Updated"'))
    assert all(new is not old for new, old in zip(current.normative_document.occurrences, previous.normative_document.occurrences))
    payload = persistence.verified_process_document_payload(current, previous_document=previous,
        previous_payload=raw, _normalized_previous=True)
    assert encoded(payload) == encoded(current.model_dump(mode='json'))
    assert encoded(raw) == before
    old_json = {row['key']: row for row in raw['normative_document']['occurrences']}
    new_json = {row['key']: row for row in payload['normative_document']['occurrences']}
    old_rows = {row.key: row for row in previous.normative_document.occurrences}
    for row in current.normative_document.occurrences:
        assert (new_json[row.key] is old_json[row.key]) == (row == old_rows[row.key])
    task = next(row for row in current.normative_document.occurrences if row.xml_id == 'Task')
    assert new_json[task.key] is not old_json[task.key]


@pytest.mark.parametrize('change', ['namespace', 'child_order', 'source_line', 'reference_resolution', 'lexical', 'mixed_tail'])
def test_changed_nested_authority_is_serialized_instead_of_reusing_the_old_row(change):
    previous = parse_standard_bpmn_document(DI_XML)
    raw = previous.model_dump(mode='json')
    before = encoded(raw)
    current = previous.model_copy(deep=True)
    rows = current.normative_document.occurrences
    target = rows[0]
    if change == 'namespace':
        target.namespace_declarations[0].namespace += '/changed'
    elif change == 'child_order':
        assert len(target.child_keys) >= 2
        target.child_keys.reverse()
    elif change == 'source_line':
        target.source_line = (target.source_line or 0) + 1
    elif change == 'reference_resolution':
        target = next(row for row in rows if any(a.value.resolved_occurrence_keys for a in row.attributes))
        value = next(a.value for a in target.attributes if a.value.resolved_occurrence_keys)
        value.resolved_occurrence_keys = ['occ_99999999']
    elif change == 'lexical':
        target = next(row for row in rows if row.xml_id == 'Task')
        value = next(a.value for a in target.attributes if a.name.local_name == 'name')
        value.lexical = '  日本語 & "text"\n  '
    else:
        target = next(row for row in rows if row.xml_id == 'Task')
        target.tail = ' preserve this tail '
    payload = persistence.verified_process_document_payload(current, previous_document=previous,
        previous_payload=raw, _normalized_previous=True)
    assert encoded(payload) == encoded(current.model_dump(mode='json'))
    assert encoded(raw) == before
    old = next(row for row in raw['normative_document']['occurrences'] if row['key'] == target.key)
    changed = next(row for row in payload['normative_document']['occurrences'] if row['key'] == target.key)
    assert changed is not old and changed != old


@pytest.mark.parametrize('fresh_copy', [False, True])
def test_legacy_normative_defaults_are_normalized_before_the_storage_marker(fresh_copy):
    raw = parse_standard_bpmn_document(DI_XML).model_dump(mode='json')
    records = raw['normative_document']['occurrences']
    records[0].pop('tail')
    attribute = next(row['attributes'][0] for row in records if row['attributes'])
    attribute['value'].pop('external_targets')
    original = encoded(raw)
    previous = BpmnProcessDocument.model_validate(raw)
    current = previous.model_copy(deep=True) if fresh_copy else previous
    payload = persistence.verified_process_document_payload(current, previous_document=previous,
        previous_payload=raw, _normalized_previous=False)
    assert encoded(payload) == encoded(current.model_dump(mode='json'))
    assert encoded(raw) == original
    assert 'tail' in payload['normative_document']['occurrences'][0]


async def test_canonical_writer_establishes_and_uses_the_normalized_storage_contract(client, auth, monkeypatch):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth)
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported['definition_id']))
        assert definition.validation_report['normative_json_encoding'] == persistence.NORMALIZED_OCCURRENCE_JSON
    observed = []
    original = persistence.verified_process_document_payload
    def capture(document, **kwargs):
        observed.append(kwargs['_normalized_previous'])
        payload = original(document, **kwargs)
        assert encoded(payload) == encoded(document.model_dump(mode='json'))
        return payload
    monkeypatch.setattr(persistence, 'verified_process_document_payload', capture)
    saved = await client.post(url + '/operations', headers=headers, json=title_request(status))
    assert saved.status_code == 200, saved.text
    response = await client.post(url + '/validate', headers=headers, json={
        'base_id': status['base_id'], 'board_id': board['id'], 'process_id': imported['process_id'],
        'expected_board_revision': saved.json()['board_revision']})
    assert response.status_code == 200 and response.json()['validated'], response.text
    assert observed == [True]
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported['definition_id']))
        assert definition.validation_report['normative_json_encoding'] == persistence.NORMALIZED_OCCURRENCE_JSON
