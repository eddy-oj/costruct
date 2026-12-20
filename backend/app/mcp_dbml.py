from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select

from .database import SessionLocal
from .domain_specialists import apply_specialist_operation
from .domain_specialists.dbml import (
    DbmlExampleRow,
    DbmlSchemaCreate,
    DbmlSchemaPatch,
    DbmlSchemaState,
    DbmlVersionMetadata,
    build_dbml_graph,
    dbml_governance_findings,
    normalize_dbml_examples,
    serialize_dbml,
    serialize_dbml_semantic_json,
)
from .mcp_content import write_mcp_mutation
from .models import Board, CanvasNode, DbmlVersion, ModelObject


def _schema_payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("schema must be an object")
    return dict(value)


def _parsed_examples(value: Any) -> dict[str, list[DbmlExampleRow]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("examples must be an object keyed by exact schema-qualified table name")
    parsed: dict[str, list[DbmlExampleRow]] = {}
    for table_name, rows in value.items():
        if not isinstance(table_name, str) or not isinstance(rows, list):
            raise ValueError("examples must map table names to arrays of rows")
        parsed[table_name] = [DbmlExampleRow.model_validate(row) for row in rows]
    return parsed


def _native_examples(value: Any) -> dict[str, list[dict[str, object]]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[dict[str, object]]] = {}
    for table_name, rows in sorted(value.items()):
        if not isinstance(table_name, str) or not isinstance(rows, list):
            continue
        result[table_name] = [
            {"id": str(row.get("id") or ""), "values": dict(row.get("values") or {})}
            for row in rows
            if isinstance(row, dict) and row.get("id")
        ]
    return result


def _mcp_examples(value: Any) -> dict[str, list[dict[str, object]]]:
    return {
        table_name: [
            {"key": str(row["id"]), "values": dict(row.get("values") or {})}
            for row in rows
        ]
        for table_name, rows in _native_examples(value).items()
    }


def _examples_sha(value: Any) -> str:
    encoded = json.dumps(
        _native_examples(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def preview_canonical_dbml_schema(
    schema: dict[str, Any],
    examples: dict[str, Any] | None = None,
    version: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate semantic DBML input without trusting or executing source text."""

    semantic = DbmlSchemaState.model_validate(_schema_payload(schema))
    graph = build_dbml_graph(semantic)
    content = serialize_dbml(semantic)
    semantic_json = serialize_dbml_semantic_json(semantic)
    parsed_examples = _parsed_examples(examples)
    normalized_examples = normalize_dbml_examples(semantic, parsed_examples)
    governance_findings = dbml_governance_findings(semantic.tables)
    version_metadata = DbmlVersionMetadata.model_validate(version) if version is not None else None
    document_payload = {
        "schema": semantic.model_dump(mode="json"),
        "examples": normalized_examples,
        "version": version_metadata.model_dump(mode="json") if version_metadata else None,
    }
    document_json = json.dumps(
        document_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    if len(document_json) > 5_000_000:
        raise ValueError("DBML schema, examples, and version metadata must be at most 5000000 encoded bytes")
    return {
        "valid": True,
        "name": semantic.name,
        "dialect": semantic.dialect,
        "tableCount": len(semantic.tables),
        "relationshipCount": len(semantic.relationships),
        "enumCount": len(semantic.enums),
        "tableGroupCount": len(semantic.table_groups),
        "nodeCount": len(graph.nodes),
        "edgeCount": len(graph.edges),
        "canonicalDbml": content,
        "semanticSha256": "sha256:" + hashlib.sha256(semantic_json.encode()).hexdigest(),
        "examples": _mcp_examples(normalized_examples),
        "exampleCount": sum(len(rows) for rows in normalized_examples.values()),
        "examplesSha256": _examples_sha(normalized_examples),
        "version": version_metadata.model_dump(mode="json") if version_metadata else None,
        "documentSha256": "sha256:" + hashlib.sha256(document_json).hexdigest(),
        "sourceByteCount": len(content.encode()),
        "governance": {
            "classifiedTableCount": len(semantic.tables) - len(governance_findings),
            "unclassifiedTableCount": len(governance_findings),
            "findings": governance_findings,
        },
    }


def validate_dbml_create_payload(payload: dict[str, Any]) -> dict[str, Any]:
    semantic = DbmlSchemaCreate.model_validate(payload)
    build_dbml_graph(semantic)
    return semantic.model_dump(mode="json")


def validate_dbml_patch_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return DbmlSchemaPatch.model_validate(payload).model_dump(mode="json", exclude_unset=True)


async def create_canonical_dbml_database(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    validated = validate_dbml_create_payload(payload)

    async def mutation(session: Any) -> dict[str, Any]:
        return await apply_specialist_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_dbml_database",
            payload=validated,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="create_canonical_dbml_database",
        idempotency_key=idempotency_key,
        payload=validated,
        mutation=mutation,
    )


async def update_canonical_dbml_database(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    validated = validate_dbml_patch_payload(payload)

    async def mutation(session: Any) -> dict[str, Any]:
        return await apply_specialist_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="apply_dbml_schema_patch",
            payload=validated,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="update_canonical_dbml_database",
        idempotency_key=idempotency_key,
        payload=validated,
        mutation=mutation,
    )


async def read_canonical_dbml_database(
    project_id: UUID,
    database_model_object_id: UUID,
) -> dict[str, Any]:
    async with SessionLocal() as session:
        database = await session.scalar(
            select(ModelObject).where(
                ModelObject.id == database_model_object_id,
                ModelObject.project_id == project_id,
                ModelObject.object_type == "dbmlDatabase",
                ModelObject.deleted_at.is_(None),
            )
        )
        if database is None:
            raise ValueError("DBML database was not found in this project")
        version = await session.scalar(
            select(DbmlVersion)
            .where(
                DbmlVersion.project_id == project_id,
                DbmlVersion.database_model_object_id == database.id,
            )
            .order_by(DbmlVersion.sequence.desc())
            .limit(1)
        )
        placement = await session.scalar(
            select(CanvasNode)
            .join(Board, Board.id == CanvasNode.board_id)
            .where(
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
                CanvasNode.model_object_id == database.id,
                CanvasNode.node_type == "dbmlDatabase",
                CanvasNode.deleted_at.is_(None),
            )
            .order_by(CanvasNode.created_at.desc())
            .limit(1)
        )
        if version is None or placement is None:
            raise ValueError("DBML database has no current canonical placement or version")
        board = await session.get(Board, placement.board_id)
        if board is None or board.project_id != project_id or board.deleted_at is not None:
            raise ValueError("DBML database board is unavailable")
        group_nodes = list(await session.scalars(
            select(CanvasNode).where(
                CanvasNode.board_id == board.id,
                CanvasNode.node_type == "dbmlTableGroup",
                CanvasNode.deleted_at.is_(None),
            ).order_by(CanvasNode.sort_order, CanvasNode.id)
        ))
        table_groups = [
            {
                "schema_name": str(node.payload.get("dbmlSchemaName") or "public"),
                "name": str(node.payload.get("dbmlGroupName") or node.label.get("text") or "group"),
                "model_object_id": str(node.model_object_id),
                "note": str(node.payload.get("dbmlGroupNote") or ""),
                "color": str(node.payload.get("dbmlGroupColor") or ""),
                "table_names": list(node.payload.get("dbmlTableNames") or []),
            }
            for node in group_nodes
            if node.model_object_id is not None and (
                node.parent_node_id == placement.id
                or str(node.payload.get("dbmlDatabaseId") or "") == str(placement.id)
            )
        ]
        return {
            "databaseModelObjectId": str(database.id),
            "databaseNodeId": str(placement.id),
            "name": database.name,
            "boardId": str(board.id),
            "boardRevision": board.revision,
            "databaseRevision": placement.revision,
            "versionId": str(version.id),
            "versionSequence": version.sequence,
            "versionLabel": version.version_label,
            "versionTitle": version.title,
            "versionDescription": version.description,
            "versionChangeReason": version.change_reason,
            "tableCount": version.table_count,
            "examples": _mcp_examples(version.examples),
            "exampleCount": sum(len(rows) for rows in _native_examples(version.examples).values()),
            "examplesSha256": _examples_sha(version.examples),
            "canonicalDbml": version.content,
            "schema": version.schema_snapshot,
            "tableGroups": table_groups,
            "governance": _governance_summary(version.schema_snapshot),
        }


def _governance_rows(schema_snapshot: Any) -> list[dict[str, Any]]:
    if not isinstance(schema_snapshot, dict):
        return []
    tables = schema_snapshot.get("tables")
    if not isinstance(tables, list):
        return []
    rows: list[dict[str, Any]] = []
    for table in tables:
        if not isinstance(table, dict):
            continue
        governance = table.get("governance")
        rows.append({
            "qualifiedName": str(table.get("qualifiedName") or ""),
            "tableName": str(table.get("name") or ""),
            "schemaName": str(table.get("schemaName") or "public"),
            "effectiveClassification": str(table.get("effectiveClassification") or "unclassified"),
            "governance": dict(governance) if isinstance(governance, dict) else None,
        })
    return sorted(rows, key=lambda row: row["qualifiedName"].casefold())


def _governance_summary(schema_snapshot: Any) -> dict[str, Any]:
    rows = _governance_rows(schema_snapshot)
    unclassified = sum(row["governance"] is None for row in rows)
    return {
        "classifiedTableCount": len(rows) - unclassified,
        "unclassifiedTableCount": unclassified,
    }


async def list_dbml_table_governance(
    project_id: UUID,
    database_model_object_id: UUID,
    *,
    cursor: int = 0,
    limit: int = 50,
    data_category: str | None = None,
    system_of_record: str | None = None,
    cell_placement: str | None = None,
    synchronization_to_others: str | None = None,
    classification: str | None = None,
) -> dict[str, Any]:
    if cursor < 0:
        raise ValueError("cursor must be zero or greater")
    if limit < 1 or limit > 200:
        raise ValueError("limit must be between 1 and 200")
    database = await read_canonical_dbml_database(project_id, database_model_object_id)
    rows = _governance_rows(database["schema"])
    filters = {
        "data_category": data_category,
        "system_of_record": system_of_record,
        "cell_placement": cell_placement,
        "synchronization_to_others": synchronization_to_others,
    }
    for key, expected in filters.items():
        if expected is not None:
            rows = [row for row in rows if (row["governance"] or {}).get(key) == expected]
    if classification is not None:
        rows = [row for row in rows if row["effectiveClassification"] == classification]
    page = rows[cursor:cursor + limit]
    return {
        "databaseModelObjectId": str(database_model_object_id),
        "versionId": database["versionId"],
        "versionLabel": database["versionLabel"],
        "items": page,
        "page": {
            "cursor": cursor,
            "limit": limit,
            "returned": len(page),
            "total": len(rows),
            "nextCursor": cursor + len(page) if cursor + len(page) < len(rows) else None,
        },
    }
