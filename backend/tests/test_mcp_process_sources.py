"""Exact immutable source reads; no review, release or execution is performed."""

import asyncio
import hashlib
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest
import pytest_asyncio
from mcp import ClientSession
from sse_starlette.sse import AppStatus
from test_mcp_bpmn import (
    VALID_BPMN,
    create_project,
    create_token,
    import_args,
    mcp_session,
    preview,
)

from app.bpmn.io_service import preview_bpmn_xml_import
from app.mcp_bpmn import MCP_BPMN_MARKER_KEY, bounded_bpmn_preview
from app.mcp_process_sources import _digest, version_process_source
from app.process_release_feed import process_release_entries


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


def source_xml(task_name="Review setup source"):
    root = ET.fromstring(VALID_BPMN)
    for node in root.iter():
        if node.get("id") == "Task":
            node.set("name", task_name)
        if node.get("id") == "Process_MCP":
            node.set("name", "Setup source")
    return ET.tostring(root, encoding="unicode")


def source_state():
    project, board, definition, model, placement = [uuid4() for _ in range(5)]
    version = SimpleNamespace(
        id=uuid4(), project_id=project, sequence=4, release_status="unreleased"
    )
    xml = source_xml()
    parsed = preview_bpmn_xml_import(
        xml,
        selected_process_xml_id="Process_MCP",
        selected_diagram_xml_id="Diagram_MCP",
    )
    summary = bounded_bpmn_preview(
        parsed,
        source_bytes=len(xml.encode()),
        source_sha256=hashlib.sha256(xml.encode()).hexdigest(),
    )
    assert summary["supported"]
    state = {
        "sections": {
            "boards": {
                str(board): {
                    "id": str(board),
                    "project_id": str(project),
                    "revision": 3,
                }
            },
            "bpmn_definitions": {
                str(definition): {
                    "project_id": str(project),
                    "process_model_object_id": str(model),
                    "revision": 2,
                    "canonical_xml": xml,
                    "semantic_document": parsed["semantic_document"],
                    "validation_report": {"valid": True},
                }
            },
            "model_objects": {
                str(model): {
                    "metadata_values": {
                        MCP_BPMN_MARKER_KEY: {
                            "definitionId": str(definition),
                            "boardId": str(board),
                            "processXmlId": "Process_MCP",
                            "diagramXmlId": "Diagram_MCP",
                            "semanticSha256": summary["semanticSha256"],
                            "diagramSha256": summary["diagramSha256"],
                        }
                    }
                }
            },
            "canvas_nodes": {
                str(placement): {
                    "board_id": str(board),
                    "model_object_id": str(model),
                    "node_type": "bpmnContainer",
                }
            },
        }
    }
    return version, state, board, definition


def test_source_export_binds_exact_bytes_version_board_revision_and_digests():
    version, state, board, definition = source_state()
    result = version_process_source(version, state, board, definition)
    assert result["project_version_id"] == str(version.id)
    assert result["definition_revision"] == 2 and result["board_revision"] == 3
    assert result["release_status"] == "unreleased"
    assert result["source_digest"] == _digest(result["canonical_xml"].encode())
    assert result["content_digest"] == _digest(
        {k: v for k, v in result.items() if k != "content_digest"}
    )


def test_saved_canonical_di_after_placement_is_distinct_from_imported_di():
    version, state, board, definition = source_state()
    expected = version_process_source(version, state, board, definition)
    report = state["sections"]["bpmn_definitions"][str(definition)]["validation_report"]
    report["di_validation"] = {"passed": True, "sha256": expected["diagram_digest"][7:]}
    marker = next(iter(state["sections"]["model_objects"].values()))["metadata_values"][
        MCP_BPMN_MARKER_KEY
    ]
    marker["diagramSha256"] = "0" * 64
    result = version_process_source(version, state, board, definition)
    assert result["diagram_digest"] == expected["diagram_digest"]
    report["di_validation"]["sha256"] = "1" * 64
    with pytest.raises(ValueError, match="saved diagram identity"):
        version_process_source(version, state, board, definition)


def test_new_release_events_include_canonical_reports_without_changing_legacy_cursor_projection():
    version, state, _board, definition = source_state()
    version.release_notes = "Synthetic source compatibility check"
    version.released_at = None
    report = {
        "post_validation": {"valid": True, "validator_version": "1.0.0"},
        "xml_validation": {"valid": True},
        "semantic_round_trip": {"passed": True},
        "di_validation": {"passed": True},
        "xsd_validation": {"performed": True},
    }
    state["sections"]["bpmn_definitions"][str(definition)]["validation_report"] = report
    assert process_release_entries(version, state) == []
    published = process_release_entries(version, state, include_canonical_reports=True)
    assert len(published) == 1 and published[0]["validator_version"] == "1.0.0"
    for section, flag in (
        ("post_validation", "valid"),
        ("xml_validation", "valid"),
        ("semantic_round_trip", "passed"),
        ("di_validation", "passed"),
        ("xsd_validation", "performed"),
    ):
        failed = deepcopy(state)
        failed["sections"]["bpmn_definitions"][str(definition)]["validation_report"][
            section
        ][flag] = False
        assert (
            process_release_entries(version, failed, include_canonical_reports=True)
            == []
        )


@pytest.mark.parametrize(
    "change",
    ["board", "definition", "object", "placement", "project", "semantic", "xml"],
)
def test_missing_or_mismatched_saved_source_never_uses_current_content(change):
    version, state, board, definition = source_state()
    sections = deepcopy(state["sections"])
    if change == "board":
        sections["boards"] = {}
    elif change == "definition":
        sections["bpmn_definitions"] = {}
    elif change == "object":
        sections["model_objects"] = {}
    elif change == "placement":
        sections["canvas_nodes"] = {}
    elif change == "project":
        sections["boards"][str(board)]["project_id"] = str(uuid4())
    elif change == "semantic":
        next(iter(sections["model_objects"].values()))["metadata_values"][
            MCP_BPMN_MARKER_KEY
        ]["semanticSha256"] = "0" * 64
    else:
        sections["bpmn_definitions"][str(definition)]["canonical_xml"] = source_xml(
            "Changed task"
        )
    with pytest.raises(ValueError):
        version_process_source(version, {"sections": sections}, board, definition)


async def test_mcp_exact_version_read_survives_a_real_successor_and_rejects_foreign_version(
    client, auth
):
    project = await create_project(client, auth, "Immutable setup source test")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write", "versions.read"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                xml = source_xml()
                imported = await session.call_tool(
                    "import_canonical_bpmn",
                    {
                        **import_args(await preview(session, xml)),
                        "xml": xml,
                    },
                )
                assert not imported.isError, imported.content
                saved = imported.structuredContent
                operand = {
                    "project_version_id": saved["projectVersionId"],
                    "board_id": saved["boardId"],
                    "definition_id": saved["definitionId"],
                }
                first = await session.call_tool("read_project_version_bpmn", operand)
                assert not first.isError, first.content
                assert first.structuredContent["release_status"] == "unreleased"
                successor_xml = source_xml("Review updated setup source")
                selected = (await preview(session, successor_xml))["selectedView"]
                changed = await session.call_tool(
                    "revise_canonical_bpmn",
                    {
                        "external_key": saved["externalKey"],
                        "board_name": saved["boardName"],
                        "process_xml_id": saved["processXmlId"],
                        "diagram_xml_id": saved["diagramXmlId"],
                        "view_token": selected["viewToken"],
                        "xml": successor_xml,
                        "expected_definition_revision": saved["definitionRevision"],
                        "expected_predecessor_semantic_sha256": saved["semanticSha256"],
                        "successor_version": "1.1.0",
                        "idempotency_key": "immutable-source-successor",
                    },
                )
                assert not changed.isError, changed.content
                retained = await session.call_tool("read_project_version_bpmn", operand)
                assert not retained.isError, retained.content
                assert retained.structuredContent == first.structuredContent
                absent = await session.call_tool(
                    "read_project_version_bpmn",
                    {
                        **operand,
                        "project_version_id": str(uuid4()),
                    },
                )
                assert absent.isError


@pytest.mark.parametrize("capabilities", [["versions.read"], ["bpmn.read"]])
async def test_exact_process_source_needs_both_read_capabilities(
    client, auth, capabilities
):
    project = await create_project(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="read", capabilities=capabilities
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert "read_project_version_bpmn" not in {
                    tool.name for tool in (await session.list_tools()).tools
                }
