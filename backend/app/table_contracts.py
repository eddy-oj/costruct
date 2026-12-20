"""Project-wide, opt-in contracts for the effective structure of DBML tables.

The canonical member identities are ModelObject IDs.  Contract records are
ModelObjects as well, so project versions capture both membership and modes.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .domain_specialists.common import DomainValidationError
from .domain_specialists.dbml import DbmlTable
from .domain_specialists.operations import (
    _dbml_check_from_payload,
    _dbml_column_from_payload,
    _dbml_index_from_payload,
)
from .models import Board, CanvasNode, ModelObject

CONTRACT_TYPE = "dbmlTableContract"


def table_from_node(node: CanvasNode) -> DbmlTable:
    payload = node.payload or {}
    return DbmlTable(
        schema_name=str(payload.get("dbmlSchemaName") or "public"),
        name=str(payload.get("dbmlTableName") or (node.label or {}).get("text") or "table").split(".")[-1],
        model_object_id=node.model_object_id,
        note=str(payload.get("dbmlNote") or ""),
        header_color=str(payload.get("dbmlHeaderColor") or ""),
        governance=payload.get("dbmlGovernance"),
        columns=[_dbml_column_from_payload(value) for value in payload.get("dbmlColumns") or []],
        indexes=[_dbml_index_from_payload(value) for value in payload.get("dbmlIndexes") or []],
        checks=[_dbml_check_from_payload(value) for value in payload.get("dbmlChecks") or []],
    )


def structure(table: DbmlTable) -> dict[str, Any]:
    """A stable, name-independent comparison of effective DBML construction."""
    columns = {}
    for column in table.columns:
        columns[column.name.casefold()] = {
            "name": column.name,
            "type": column.data_type,
            "default": column.default_value,
            "primaryKey": column.primary_key,
            "notNull": column.not_null,
            "unique": column.unique,
            "increment": column.increment,
            "checks": sorted(
                ({"name": check.name, "expression": check.expression} for check in column.checks),
                key=lambda value: (value["name"].casefold(), value["expression"]),
            ),
        }
    indexes = [{
        "name": index.name,
        "type": index.type,
        "unique": index.unique,
        "primaryKey": index.primary_key,
        "columns": [entry.model_dump(mode="json") for entry in index.columns],
    } for index in table.indexes]
    return {
        "columns": {name: columns[name] for name in sorted(columns)},
        "indexes": sorted(indexes, key=lambda item: (item["name"].casefold(), str(item["columns"]))),
        "checks": sorted(
            (check.model_dump(mode="json") for check in table.checks),
            key=lambda item: (item["name"].casefold(), item["expression"]),
        ),
    }


def differences(source: DbmlTable, target: DbmlTable) -> list[dict[str, Any]]:
    left, right = structure(source), structure(target)
    findings = []
    for name in sorted(set(left["columns"]) | set(right["columns"])):
        before, after = left["columns"].get(name), right["columns"].get(name)
        if before != after:
            findings.append({"path": f"columns.{name}", "source": before, "target": after})
    for key in ("indexes", "checks"):
        if left[key] != right[key]:
            findings.append({"path": key, "source": left[key], "target": right[key]})
    return findings


def aligned_table(source: DbmlTable, target: DbmlTable) -> DbmlTable:
    """Copy construction, preserving target-specific labels and governance."""
    current_columns = {item.name.casefold(): item for item in target.columns}
    columns = []
    for source_column in source.columns:
        column = source_column.model_copy(deep=True)
        existing = current_columns.get(column.name.casefold())
        if existing:
            column.note = existing.note
            column.classification_override = existing.classification_override
            column.retention_policy_override = existing.retention_policy_override
        else:
            column.note = ""
            column.classification_override = None
            column.retention_policy_override = None
        columns.append(column)
    target_indexes = {(item.name.casefold(), tuple((entry.type, entry.value) for entry in item.columns)): item for item in target.indexes}
    indexes = []
    for source_index in source.indexes:
        index = source_index.model_copy(deep=True)
        previous = target_indexes.get((index.name.casefold(), tuple((entry.type, entry.value) for entry in index.columns)))
        index.note = previous.note if previous else ""
        indexes.append(index)
    return DbmlTable(
        schema_name=target.schema_name,
        name=target.name,
        model_object_id=target.model_object_id,
        note=target.note,
        header_color=target.header_color,
        governance=target.governance,
        columns=columns,
        indexes=indexes,
        checks=[check.model_copy(deep=True) for check in source.checks],
    )


async def contracts(session: AsyncSession, project_id: UUID, *, lock: bool = False) -> list[ModelObject]:
    statement = select(ModelObject).where(
        ModelObject.project_id == project_id,
        ModelObject.object_type == CONTRACT_TYPE,
        ModelObject.deleted_at.is_(None),
    ).order_by(ModelObject.name, ModelObject.id)
    if lock:
        statement = statement.with_for_update()
    return list(await session.scalars(statement))


def relationship_for(items: list[ModelObject], table_id: UUID | str) -> tuple[ModelObject, str] | None:
    identifier = str(table_id)
    for contract in items:
        metadata = contract.metadata_values or {}
        if metadata.get("sourceTableId") == identifier:
            return contract, "source"
        if identifier in metadata.get("members", {}):
            return contract, "member"
    return None


async def table_node(session: AsyncSession, project_id: UUID, table_id: UUID | str) -> tuple[CanvasNode, CanvasNode, Board]:
    identifier = UUID(str(table_id))
    node = await session.scalar(select(CanvasNode).join(Board, Board.id == CanvasNode.board_id).where(
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
        CanvasNode.deleted_at.is_(None),
        CanvasNode.node_type == "dbmlTable",
        CanvasNode.model_object_id == identifier,
    ))
    if node is None:
        raise DomainValidationError(f"DBML table {identifier} was not found")
    database_id = (node.payload or {}).get("dbmlDatabaseId")
    root = await session.get(CanvasNode, UUID(str(database_id))) if database_id else None
    board = await session.get(Board, node.board_id)
    if root is None or root.deleted_at is not None or root.node_type != "dbmlDatabase" or root.board_id != node.board_id or board is None:
        raise DomainValidationError(f"DBML table {identifier} has no valid database model")
    return node, root, board


async def audit(session: AsyncSession, project_id: UUID) -> dict[str, Any]:
    report: list[dict[str, Any]] = []
    for contract in await contracts(session, project_id):
        metadata = contract.metadata_values or {}
        source_id = metadata.get("sourceTableId")
        try:
            source_node, source_root, source_board = await table_node(session, project_id, source_id)
            source_table = table_from_node(source_node)
            source_info = {
                "tableId": source_id, "name": source_table.qualified_name,
                "databaseId": str(source_root.model_object_id),
                "boardRevision": source_board.revision, "databaseRevision": source_root.revision,
                "structure": structure(source_table),
            }
        except (DomainValidationError, ValueError, TypeError):
            source_table = None
            source_info = {"tableId": source_id, "status": "missing"}
        members = []
        for target_id, settings in sorted(metadata.get("members", {}).items()):
            mode = settings.get("mode", "independent")
            role = settings.get("dataRole", "unspecified")
            try:
                target_node, target_root, target_board = await table_node(session, project_id, target_id)
                target_table = table_from_node(target_node)
                drift = differences(source_table, target_table) if source_table else []
                members.append({
                    "tableId": target_id, "name": target_table.qualified_name,
                    "databaseId": str(target_root.model_object_id),
                    "mode": mode, "dataRole": role,
                    "status": "drift" if drift else "aligned",
                    "differences": drift,
                    "boardRevision": target_board.revision,
                    "databaseRevision": target_root.revision,
                    "structure": structure(target_table),
                })
            except (DomainValidationError, ValueError, TypeError):
                members.append({"tableId": target_id, "mode": mode, "dataRole": role, "status": "missing", "differences": []})
        report.append({
            "contractId": str(contract.id), "revision": int(metadata.get("revision", 1)),
            "source": source_info, "sourceDataRole": metadata.get("sourceDataRole", "unspecified"),
            "members": members,
        })
    return {"projectId": str(project_id), "contracts": report}


def check_enforced_change(items: list[ModelObject], before: dict[str, DbmlTable], after: dict[str, DbmlTable]) -> None:
    for contract in items:
        metadata = contract.metadata_values or {}
        protected = [metadata.get("sourceTableId"), *metadata.get("members", {}).keys()]
        for table_id in protected:
            if not table_id or table_id not in before:
                continue
            if table_id not in after:
                raise DomainValidationError("Detach the shared structure relationship before deleting a linked table")
            member_mode = metadata.get("members", {}).get(table_id, {}).get("mode")
            if member_mode != "independent" and structure(before[table_id]) != structure(after[table_id]):
                raise DomainValidationError("Use Shared structure → Review & apply to change an enforced table or its source")
