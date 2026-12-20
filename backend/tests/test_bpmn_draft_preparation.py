import asyncio
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from collections import OrderedDict
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, event

from app.database import SessionLocal, engine
from app.models import BpmnDraftEdit, BpmnDefinition, Board, CanvasNode, ProjectMembership
from app.bpmn import draft_preparation as preparation
from test_bpmn_draft_api import ready, title_request


async def pending(client, auth, second_editor=False):
    project, board, imported, actor, headers, url, status = await ready(
        client, auth, second_editor=second_editor,
    )
    saved = await client.post(url + "/operations", headers=headers,
                              json=title_request(status, name="Prepared title"))
    assert saved.status_code == 200, saved.text
    payload = {
        "base_id": status["base_id"], "board_id": board["id"],
        "process_id": imported["process_id"],
        "expected_board_revision": saved.json()["board_revision"],
    }
    return project, board, imported, actor, headers, url, status, saved.json(), payload


def observe_reuse(monkeypatch, damage=None):
    original = preparation.PreparedDraftBuild.reuse
    results = []

    def reuse(self, materialization, state):
        if damage == "xml":
            object.__setattr__(self, "xml", self.xml + " ")
        elif damage == "graph":
            self.parsed.document.source_bytes += 1
        elif damage == "fingerprint":
            object.__setattr__(self, "input_sha256", "0" * 64)
        result = original(self, materialization, state)
        results.append(result is not None)
        return result

    monkeypatch.setattr(preparation.PreparedDraftBuild, "reuse", reuse)
    return results


def gate_calculation(monkeypatch):
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    original = preparation._calculate

    def calculate(*args, **kwargs):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=10)
        return original(*args, **kwargs)

    monkeypatch.setattr(preparation, "_calculate", calculate)
    return started, release


async def test_valid_prepared_build_is_used_only_after_reader_transaction_ends(client, auth, monkeypatch):
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.prepare_draft_build
    prepared = []
    async def capture(session, **kwargs):
        statements = []
        def observe(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement.lstrip().upper())
        event.listen(engine.sync_engine, "before_cursor_execute", observe)
        try:
            result = await original(session, **kwargs)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", observe)
        assert not session.in_transaction()
        assert not any(sql.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN IMMEDIATE")) for sql in statements)
        assert result is not None
        prepared.append(result)
        return result
    monkeypatch.setattr(preparation, "prepare_draft_build", capture)
    reused = observe_reuse(monkeypatch)
    result = await client.post(url + "/validate", headers=headers, json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["validated"]
    assert len(prepared) == 1 and reused == [True]


@pytest.mark.parametrize("damage", ["xml", "graph", "fingerprint"])
async def test_changed_prepared_output_uses_full_authoritative_build(client, auth, monkeypatch, damage):
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    reused = observe_reuse(monkeypatch, damage)
    result = await client.post(url + "/validate", headers=headers, json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["validated"] and reused == [False]
    assert any(row["label"]["text"] == "Prepared title" for row in result.json()["changed_nodes"])


async def test_other_board_can_save_during_preparation_and_keeps_its_pending_edit(client, auth, monkeypatch):
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth, second_editor=True)
    other = await ready(client, auth)
    started, release = gate_calculation(monkeypatch)
    validate_task = asyncio.create_task(client.post(url + "/validate", headers=headers, json=payload))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        saved = await client.post(other[5] + "/operations", headers=other[4],
            json=title_request(other[6], name="Other board edit", request_id="during-preparation"))
        assert saved.status_code == 200, saved.text
    finally:
        release.set()
    validated = await validate_task
    assert validated.status_code == 200 and validated.json()["validated"], validated.text
    async with SessionLocal() as session:
        edit = await session.get(BpmnDraftEdit, UUID(saved.json()["draft_id"]))
        assert edit.pending
        node = await session.get(CanvasNode, UUID(saved.json()["changed_node_ids"][0]))
        assert node.label["text"] == "Other board edit"


async def test_new_same_board_edit_invalidates_prepared_validation_without_reverting_it(client, auth, monkeypatch):
    _p, board, _i, _actor, headers, url, status, first, payload = await pending(client, auth)
    started, release = gate_calculation(monkeypatch)
    validate_task = asyncio.create_task(client.post(url + "/validate", headers=headers, json=payload))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        newer = await client.post(url + "/operations", headers=headers,
            json=title_request({**status, "board_revision": first["board_revision"]},
                name="Newer human edit", request_id="newer-during-preparation"))
        assert newer.status_code == 200, newer.text
    finally:
        release.set()
    response = await validate_task
    assert response.status_code == 409, response.text
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, UUID(newer.json()["changed_node_ids"][0]))
        assert node.label["text"] == "Newer human edit"
        assert (await session.get(Board, UUID(board["id"]))).revision == newer.json()["board_revision"]
        assert (await session.get(BpmnDraftEdit, UUID(newer.json()["draft_id"]))).pending


async def test_permission_revocation_during_preparation_is_rechecked_before_commit(client, auth, monkeypatch):
    project, board, _i, actor, headers, url, _status, saved, payload = await pending(
        client, auth, second_editor=True,
    )
    started, release = gate_calculation(monkeypatch)
    validate_task = asyncio.create_task(client.post(url + "/validate", headers=headers, json=payload))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        async with SessionLocal() as session:
            membership = await session.scalar(select(ProjectMembership).where(
                ProjectMembership.project_id == UUID(project["id"]),
                ProjectMembership.user_id == actor,
            ))
            membership.role = "viewer"
            await session.commit()
    finally:
        release.set()
    response = await validate_task
    assert response.status_code == 403, response.text
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(board["id"]))).revision == saved["board_revision"]
        assert (await session.get(BpmnDraftEdit, UUID(saved["draft_id"]))).pending
        node = await session.get(CanvasNode, UUID(saved["changed_node_ids"][0]))
        assert node.label["text"] == "Prepared title"


@pytest.mark.parametrize("anchor", ["actor_id", "base_id", "expected_board_revision", "base_signature", "head_signature"])
async def test_prepared_build_for_other_authority_is_not_consumed(client, auth, monkeypatch, anchor):
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.prepare_draft_build

    async def changed(session, **kwargs):
        result = await original(session, **kwargs)
        assert result is not None
        value = uuid4() if anchor in {"actor_id", "base_id"} else (result.expected_board_revision + 1 if anchor == "expected_board_revision" else "different-authority")
        object.__setattr__(result, anchor, value)
        return result

    monkeypatch.setattr(preparation, "prepare_draft_build", changed)
    reused = observe_reuse(monkeypatch)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert reused == []


async def test_checked_document_and_native_payload_caches_remain_exact_during_parallel_eviction(client, auth, monkeypatch):
    from app.bpmn import service, verified_persistence
    from app.bpmn.schemas import BpmnProcessDocument
    from app.immutable_json import canonical_json_bytes
    from uuid import uuid5
    _p, _b, imported, _actor, _headers, _url, _status = await ready(client, auth)
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        payload = definition.semantic_document
    raw = canonical_json_bytes(payload)
    expected = BpmnProcessDocument.model_validate_json(raw)
    expected_json = expected.model_dump(mode="json")
    expected_native = expected.model_dump(mode="json", exclude={"normative_document"})
    monkeypatch.setattr(service, "_PERSISTED_DOCUMENT_CACHE", OrderedDict())
    monkeypatch.setattr(verified_persistence, "_NATIVE_PAYLOADS", OrderedDict())

    def work(worker):
        namespace = uuid4()
        for index in range(15):
            info = SimpleNamespace(id=uuid5(namespace, str(index)), revision=1, semantic_document=payload)
            document = service._cached_persisted_document(info)
            assert document.model_dump(mode="json") == expected_json
            assert verified_persistence._previous_native_payload(document) == expected_native

    def concurrently():
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(work, range(4)))
    await asyncio.to_thread(concurrently)
    assert len(service._PERSISTED_DOCUMENT_CACHE) <= service._PERSISTED_DOCUMENT_CACHE_MAX
    assert len(verified_persistence._NATIVE_PAYLOADS) <= 8


async def test_catalogue_business_change_during_preparation_is_preserved_and_rechecked(client, auth, monkeypatch):
    from app.models import ModelObject
    _p, _b, _i, _actor, headers, url, _status, saved, payload = await pending(client, auth)
    model_id = UUID(saved["changed_nodes"][0]["model_object_id"])
    started, release = gate_calculation(monkeypatch)
    reused = observe_reuse(monkeypatch)
    validate_task = asyncio.create_task(client.post(url + "/validate", headers=headers, json=payload))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        async with SessionLocal() as session:
            model = await session.get(ModelObject, model_id)
            model.metadata_values = {**(model.metadata_values or {}), "review_note": "Edited during preparation"}
            await session.commit()
    finally:
        release.set()
    response = await validate_task
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert reused == [False]
    async with SessionLocal() as session:
        model = await session.get(ModelObject, model_id)
        assert model.metadata_values["review_note"] == "Edited during preparation"


async def test_prepared_checks_are_reused_without_whole_document_work_under_writer(client, auth, monkeypatch):
    from app.bpmn import normative_authoring_service as authority
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.PreparedDraftBuild.reuse_checked
    reused = []
    def observe(self, *args):
        result = original(self, *args)
        reused.append(result is not None and result[3] is not None)
        return result
    monkeypatch.setattr(preparation.PreparedDraftBuild, "reuse_checked", observe)
    # These aliases are called by the authoritative writer only. Preparation
    # uses the ordinary pure functions directly, after its read rollback.
    def unexpected(*args, **kwargs):
        raise AssertionError("Full-document calculation repeated under writer ownership")
    for name in ("project_bpmn_normative_document", "validate_document", "layout_document",
                 "validate_bpmn_xml", "_canonical_validation_evidence"):
        monkeypatch.setattr(authority, name, unexpected)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert reused == [True]


@pytest.mark.parametrize("damage", ["projected", "report", "layout", "canonical", "xml_report",
                                    "evidence", "output_hash", "document_identity", "wrong_type"])
async def test_mutated_prepared_checks_are_recomputed_before_commit(client, auth, monkeypatch, damage):
    from dataclasses import replace
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.PreparedDraftBuild.reuse_checked
    reused = []
    def altered(self, *args):
        checked = self.validation
        if damage == "projected":
            checked.projected.process.name = "Tampered prepared process"
        elif damage == "report":
            checked.raw_pre_report.error_count += 1
        elif damage == "layout":
            key = next(iter(checked.layout.nodes))
            geometry = checked.layout.nodes[key]
            checked.layout.nodes[key] = replace(geometry, x=geometry.x + 999)
        elif damage == "canonical":
            object.__setattr__(checked.canonical, "semantic_sha256", "0" * 64)
        elif damage == "xml_report":
            checked.xml_result.parsed_element_count += 1
        elif damage == "evidence":
            checked.evidence["semantic_round_trip"]["native_projection_sha256"] = "0" * 64
        elif damage == "output_hash":
            object.__setattr__(checked, "output_sha256", "0" * 64)
        elif damage == "document_identity":
            object.__setattr__(checked.canonical, "document", checked.projected.model_copy(deep=True))
        else:
            object.__setattr__(self, "validation", SimpleNamespace(**{
                key: getattr(checked, key) for key in checked.__slots__}))
        result = original(self, *args)
        reused.append(result is not None and result[3] is not None)
        return result
    monkeypatch.setattr(preparation.PreparedDraftBuild, "reuse_checked", altered)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert reused == [False]
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(response.json()["definition_id"]))
        assert "Tampered prepared process" not in definition.canonical_xml
        assert "Prepared title" in definition.canonical_xml
        assert definition.validation_report["semantic_round_trip"]["passed"]
        assert definition.validation_report["pre_validation"]["error_count"] == 0


async def test_prepared_and_fresh_validation_calculations_have_identical_complete_results(client, auth, monkeypatch):
    from app.bpmn.draft_prepared_validation import calculate_draft_validation
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.PreparedDraftBuild.reuse_checked
    comparisons = []
    def compare(self, materialization, state):
        result = original(self, materialization, state)
        assert result is not None and result[3] is not None
        candidate, xml, parsed, checked = result
        fresh = calculate_draft_validation(state, materialization, candidate, xml, parsed)
        # Complete native document, reports, layout, canonical XML/IDs/digests
        # and roundtrip evidence must match when calculated from writer state.
        comparisons.append(fresh._digest() == checked._digest())
        return result
    monkeypatch.setattr(preparation.PreparedDraftBuild, "reuse_checked", compare)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert comparisons == [True]


async def test_authoritative_prepared_reuse_checks_complete_input_and_output_once(client, auth, monkeypatch):
    from app.bpmn.draft_prepared_validation import PreparedDraftValidation
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    fingerprint = preparation._build_fingerprint
    matches = PreparedDraftValidation._matches_verified_parse
    source_checks, output_checks = [], []
    def source(materialization, state):
        if materialization._prepared_build is not None:
            source_checks.append(True)
        return fingerprint(materialization, state)
    def output(self, xml, *, parsed):
        output_checks.append(True)
        return matches(self, xml, parsed=parsed)
    monkeypatch.setattr(preparation, "_build_fingerprint", source)
    monkeypatch.setattr(PreparedDraftValidation, "_matches_verified_parse", output)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert source_checks == [True] and output_checks == [True]


async def test_a_checked_source_is_not_cached_for_a_later_changed_materialization(client, auth, monkeypatch):
    from dataclasses import replace
    from copy import deepcopy
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.PreparedDraftBuild.reuse_checked
    observed = []
    def check_again(self, materialization, state):
        first = original(self, materialization, state)
        assert first is not None and first[3] is not None
        changed_rows = deepcopy(materialization.final_rows)
        key = next(iter(changed_rows["nodes"]))
        changed_rows["nodes"][key]["label"] = {"text": "Unverified later input"}
        later = replace(materialization, final_rows=changed_rows)
        observed.append(original(self, later, state) is None)
        return first
    monkeypatch.setattr(preparation.PreparedDraftBuild, "reuse_checked", check_again)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert observed == [True]
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(response.json()["definition_id"]))
        assert "Unverified later input" not in definition.canonical_xml
        assert "Prepared title" in definition.canonical_xml


@pytest.mark.parametrize("damage", ["foreign_projected_graph", "foreign_parse", "fake_parse",
                                    "mutated_bound_graph", "mutated_occurrence_content", "missing_stamp_and_identity", "projection_impostor"])
async def test_exact_graph_binding_rejects_substituted_or_changed_outputs(client, auth, monkeypatch, damage):
    from app.bpmn.verified_xml import VerifiedNormativeXml
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.PreparedDraftBuild.reuse_checked
    reused = []
    def substitute(self, *args):
        checked = self.validation
        if damage == "foreign_projected_graph":
            checked.projected.normative_document = checked.projected.normative_document.model_copy(deep=True)
        elif damage == "foreign_parse":
            object.__setattr__(checked, "parsed", VerifiedNormativeXml.parse(checked.canonical.xml))
        elif damage == "fake_parse":
            object.__setattr__(checked, "parsed", SimpleNamespace(document=checked.parsed.document,
                graph_sha256=checked.parsed.graph_sha256))
        elif damage == "mutated_bound_graph":
            checked.projected.normative_document.source_bytes += 1
        elif damage == "mutated_occurrence_content":
            checked.projected.normative_document.occurrences[0].xml_id = "UnverifiedGraphOccurrence"
        elif damage == "missing_stamp_and_identity":
            object.__setattr__(checked.canonical, "document", checked.projected.model_copy(deep=True))
            object.__setattr__(checked, "output_sha256", None)
        else:
            def unsafe_dump(**kwargs):
                raise AssertionError("A substituted Python object must not serialize the checked output")
            impostor = SimpleNamespace(normative_document=checked.parsed.document, model_dump=unsafe_dump)
            object.__setattr__(checked, "projected", impostor)
            object.__setattr__(checked.canonical, "document", impostor)
            object.__setattr__(checked.canonical, "semantic_document", impostor)
        result = original(self, *args)
        reused.append(result is not None and result[3] is not None)
        return result
    monkeypatch.setattr(preparation.PreparedDraftBuild, "reuse_checked", substitute)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert reused == [False]
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(response.json()["definition_id"]))
        assert "Prepared title" in definition.canonical_xml
        assert "UnverifiedGraphOccurrence" not in definition.canonical_xml
        assert definition.validation_report["semantic_round_trip"]["passed"]


async def test_standalone_output_match_rechecks_graph_after_a_previous_success(client, auth, monkeypatch):
    _p, _b, _i, _actor, headers, url, _status, _saved, payload = await pending(client, auth)
    original = preparation.prepare_draft_build
    observations = []
    async def inspect(session, **kwargs):
        result = await original(session, **kwargs)
        assert result is not None and result.validation.parsed is result.parsed
        checked = result.validation
        observations.append(checked.matches(result.xml))
        before = checked.parsed.document.source_bytes
        try:
            checked.parsed.document.source_bytes += 1
            observations.append(checked.matches(result.xml))
        finally:
            checked.parsed.document.source_bytes = before
        return result
    monkeypatch.setattr(preparation, "prepare_draft_build", inspect)
    response = await client.post(url + "/validate", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["validated"], response.text
    assert observations == [True, False]
