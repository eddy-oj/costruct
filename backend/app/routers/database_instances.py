from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..database import get_session
from ..content_access import effective_permission, require_content_permission
from ..database_connections import (
    DatabaseConnectionError,
    browse_records,
    decrypt_config,
    encrypt_config,
    inspect_tables,
    inspected_tables_to_dbml,
    record_exists,
    test_connection,
)
from ..config import settings
from ..dependencies import get_current_user, require_project_role
from ..events import next_project_sequence
from ..model_objects import create_model_object, model_object_view
from ..models import Board, CanvasNode, DatabaseInstance, ModelObject, Project, User
from ..schemas import DatabaseImportPreview, DatabaseInstanceCreate, DatabaseInstancePatch, DatabaseInstanceTest, LinkedRecordCreate
from ..websocket_manager import connections

router = APIRouter(prefix="/projects", tags=["database instances"])


def instance_view(instance: DatabaseInstance) -> dict:
    config = decrypt_config(instance.encrypted_config)
    location = Path(str(config.get("file_path") or "")).name if instance.engine == "sqlite" else str(config.get("host") or "localhost")
    return {
        "id": instance.id,
        "project_id": instance.project_id,
        "database_model_object_id": instance.database_model_object_id,
        "name": instance.name,
        "environment": instance.environment,
        "engine": instance.engine,
        "status": instance.status,
        "last_error": instance.last_error,
        "last_checked_at": instance.last_checked_at,
        "schema_summary": instance.schema_summary or {},
        "record_browsing_enabled": instance.record_browsing_enabled,
        "record_browsing_policy": instance.record_browsing_policy or {},
        "role_table_mappings": instance.role_table_mappings or [],
        "location": location,
        "database_name": str(config.get("database") or config.get("file_path") or ""),
        "created_at": instance.created_at,
        "updated_at": instance.updated_at,
    }


def _qualified_table_name(schema_name: str, table_name: str) -> str:
    return f"{schema_name}.{table_name}" if schema_name and schema_name != "main" else table_name


def _mapping_values(mappings: list) -> list[dict]:
    return [mapping.model_dump() if hasattr(mapping, "model_dump") else dict(mapping) for mapping in mappings]


def _validate_role_table_mappings(mappings: list[dict], tables: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
    available = {
        (str(table.get("schema_name") or "main"), str(table.get("table_name") or "")): table
        for table in tables
    }
    seen: set[tuple[str, str]] = set()
    required_policy: dict[str, list[str]] = {}
    normalized: list[dict] = []
    for mapping in mappings:
        schema_name = str(mapping.get("schema_name") or "main")
        table_name = str(mapping.get("table_name") or "").strip()
        key = (schema_name, table_name)
        if key in seen:
            raise HTTPException(status_code=422, detail={
                "code": "duplicate_role_table_mapping",
                "message": f"{_qualified_table_name(schema_name, table_name)} is already configured as a role table.",
            })
        seen.add(key)
        table = available.get(key)
        if table is None:
            raise HTTPException(status_code=422, detail={
                "code": "role_table_not_found",
                "message": f"{_qualified_table_name(schema_name, table_name)} is no longer available.",
            })
        columns = {str(column.get("name") or "") for column in table.get("columns") or []}
        display_column = str(mapping.get("display_name_column") or "").strip()
        if display_column not in columns:
            raise HTTPException(status_code=422, detail={
                "code": "role_display_column_not_found",
                "message": f"{display_column or 'The display column'} is not available in {_qualified_table_name(schema_name, table_name)}.",
            })
        primary_key = [str(value) for value in table.get("primary_key") or []]
        if not primary_key:
            raise HTTPException(status_code=422, detail={
                "code": "role_table_primary_key_required",
                "message": f"{_qualified_table_name(schema_name, table_name)} needs a primary key before its rows can be reusable roles.",
            })
        qualified_name = _qualified_table_name(schema_name, table_name)
        required_policy[qualified_name] = list(dict.fromkeys([display_column, *primary_key]))
        normalized.append({
            "schema_name": schema_name,
            "table_name": table_name,
            "role_kind": mapping["role_kind"],
            "display_name_column": display_column,
        })
    return normalized, required_policy


async def accessible_instance(session: AsyncSession, project_id: UUID, instance_id: UUID, user: User | None = None, minimum: str = "view") -> DatabaseInstance:
    instance = await session.get(DatabaseInstance, instance_id)
    if not instance or instance.project_id != project_id:
        raise HTTPException(status_code=404, detail="Database instance not found")
    if user is not None:
        await require_content_permission(session, project_id, user, "model_object", instance.database_model_object_id, "edit" if minimum == "edit" else "view")
    return instance


async def canonical_database(session: AsyncSession, project_id: UUID, object_id: UUID) -> ModelObject:
    database = await session.get(ModelObject, object_id)
    if not database or database.project_id != project_id or database.deleted_at or database.object_type != "dbmlDatabase":
        raise HTTPException(status_code=404, detail="Database not found")
    return database


def normalized_data_type(value: object) -> str:
    normalized = " ".join(str(value or "").strip().casefold().replace("`", "").split())
    aliases = {
        "integer": "int", "int4": "int", "serial": "int", "bigserial": "bigint", "int8": "bigint",
        "character varying": "varchar", "varying character": "varchar", "string": "varchar",
        "boolean": "bool", "timestamp without time zone": "timestamp", "double precision": "double",
        "numeric": "decimal",
    }
    base, separator, suffix = normalized.partition("(")
    canonical = aliases.get(base.strip(), base.strip())
    return f"{canonical}({suffix}" if separator else canonical


async def model_table_schema(session: AsyncSession, project_id: UUID, database_model_object_id: UUID) -> dict[str, dict[str, dict]]:
    database_node_ids = list(await session.scalars(
        select(CanvasNode.id)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type == "dbmlDatabase",
            CanvasNode.model_object_id == database_model_object_id,
        )
    ))
    if not database_node_ids:
        return {}
    group_node_ids = list(await session.scalars(select(CanvasNode.id).where(
        CanvasNode.deleted_at.is_(None),
        CanvasNode.node_type == "dbmlTableGroup",
        CanvasNode.parent_node_id.in_(database_node_ids),
    )))
    table_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.deleted_at.is_(None),
        CanvasNode.node_type == "dbmlTable",
        CanvasNode.parent_node_id.in_([*database_node_ids, *group_node_ids]),
    )))
    result: dict[str, dict[str, dict]] = {}
    for node in table_nodes:
        payload = node.payload or {}
        name = str(payload.get("dbmlQualifiedName") or (node.label or {}).get("text") or "").casefold()
        if not name:
            continue
        columns = payload.get("dbmlColumns") if isinstance(payload.get("dbmlColumns"), list) else []
        result[name] = {
            str(column.get("name") or "").casefold(): {
                "data_type": normalized_data_type(column.get("dataType")),
                "nullable": not bool(column.get("notNull")) if "notNull" in column else None,
                "primary_key": bool(column.get("primaryKey")) if "primaryKey" in column else None,
            }
            for column in columns
            if isinstance(column, dict) and column.get("name")
        }
    return result


def table_drift(model_columns: dict[str, dict], instance_columns: dict[str, dict]) -> dict:
    shared = model_columns.keys() & instance_columns.keys()
    changed_columns = []
    for name in sorted(shared):
        model = model_columns[name]
        physical = instance_columns[name]
        changes = []
        if model.get("data_type") and model["data_type"] != physical.get("data_type"):
            changes.append({"field": "data_type", "model": model["data_type"], "instance": physical.get("data_type", "")})
        if model.get("nullable") is not None and model["nullable"] != physical.get("nullable"):
            changes.append({"field": "nullable", "model": model["nullable"], "instance": physical.get("nullable")})
        if model.get("primary_key") is not None and model["primary_key"] != physical.get("primary_key"):
            changes.append({"field": "primary_key", "model": model["primary_key"], "instance": physical.get("primary_key")})
        if changes:
            changed_columns.append({"column": name, "changes": changes})
    return {
        "missing_columns": sorted(model_columns.keys() - instance_columns.keys()),
        "additional_columns": sorted(instance_columns.keys() - model_columns.keys()),
        "changed_columns": changed_columns,
    }


def dbml_import_view(
    tables: list[dict],
    name: str,
    engine: str,
    *,
    instance: DatabaseInstance | None = None,
    available_tables: list[str] | None = None,
) -> dict:
    source = {"name": name, "engine": engine}
    if instance:
        source.update({"instance_id": str(instance.id), "environment": instance.environment})
    return {
        "content": inspected_tables_to_dbml(tables, name),
        "table_count": len(tables),
        "available_tables": available_tables or [str(table["qualified_name"]) for table in tables],
        "selected_tables": [str(table["qualified_name"]) for table in tables],
        "capabilities": ["tables", "schemas", "columns", "nullability", "primary_keys", "unique_constraints", "indexes", "foreign_keys"],
        "limitations": [
            "Views, triggers, stored procedures, functions, users, roles, and permissions are not imported.",
            "Vendor-specific partitioning, storage options, computed expressions, and some defaults may require manual review.",
        ],
        "source": source,
    }


def selected_import_tables(tables: list[dict], selected: list[str] | None) -> list[dict]:
    """Return a relationship-safe subset without mutating reflected metadata."""
    if selected is None:
        return tables
    requested = {value.strip() for value in selected if value.strip()}
    available = {str(table["qualified_name"]) for table in tables}
    unknown = sorted(requested - available)
    if unknown:
        raise HTTPException(status_code=422, detail={
            "code": "database_table_selection_invalid",
            "message": f"Selected table is no longer available: {unknown[0]}",
        })
    chosen = [deepcopy(table) for table in tables if str(table["qualified_name"]) in requested]
    identities = {
        identity
        for table in chosen
        for identity in {
            str(table["qualified_name"]),
            f"{table.get('schema_name') or 'main'}.{table['table_name']}",
        }
    }
    for table in chosen:
        schema_name = str(table.get("schema_name") or "main")
        table["foreign_keys"] = [
            key for key in table.get("foreign_keys") or []
            if f"{key.get('referred_schema') or schema_name}.{key.get('referred_table') or ''}" in identities
            or str(key.get("referred_table") or "") in identities
        ]
    return chosen


@router.get("/{project_id}/database-instances")
async def list_database_instances(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    instances = list(await session.scalars(
        select(DatabaseInstance)
        .where(DatabaseInstance.project_id == project_id)
        .order_by(DatabaseInstance.database_model_object_id, DatabaseInstance.name)
    ))
    return [instance_view(instance) for instance in instances if await effective_permission(session, project_id, user.id, "model_object", instance.database_model_object_id) != "none"]


@router.get("/{project_id}/database-instances/capabilities")
async def database_instance_capabilities(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    engines = ["postgresql", "mysql", "sqlserver"]
    if settings.allow_sqlite_connections:
        engines.append("sqlite")
    return {"allowed_engines": engines, "sqlite_read_only": True}


@router.post("/{project_id}/database-instances/test")
async def test_database_instance(
    project_id: UUID,
    payload: DatabaseInstanceTest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    try:
        return await test_connection(payload.engine, payload.config.model_dump())
    except DatabaseConnectionError as error:
        raise HTTPException(status_code=422, detail={"code": "database_connection_failed", "message": str(error)}) from error


@router.post("/{project_id}/database-instances/import-preview")
async def preview_database_import(
    project_id: UUID,
    payload: DatabaseImportPreview,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Inspect credentials without saving them and return reviewable canonical-model DBML."""
    await require_project_role(session, project_id, user, "editor")
    try:
        all_tables = await inspect_tables(payload.engine, payload.config.model_dump())
    except DatabaseConnectionError as error:
        raise HTTPException(status_code=422, detail={"code": "database_import_failed", "message": str(error)}) from error
    tables = selected_import_tables(all_tables, payload.selected_tables)
    return dbml_import_view(
        tables,
        payload.model_name.strip(),
        payload.engine,
        available_tables=[str(table["qualified_name"]) for table in all_tables],
    )


@router.post("/{project_id}/database-instances", status_code=201)
async def create_database_instance(
    project_id: UUID,
    payload: DatabaseInstanceCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    if payload.environment == "production" or payload.record_browsing_enabled or payload.record_browsing_policy or payload.role_table_mappings:
        await require_project_role(session, project_id, user, "administrator")
    await require_content_permission(session, project_id, user, "model_object", payload.database_model_object_id, "edit")
    await canonical_database(session, project_id, payload.database_model_object_id)
    name = payload.name.strip()
    duplicate = await session.scalar(select(DatabaseInstance).where(
        DatabaseInstance.database_model_object_id == payload.database_model_object_id,
        DatabaseInstance.name == name,
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail={"code": "database_instance_name_exists"})
    config = payload.config.model_dump()
    try:
        await test_connection(payload.engine, config)
    except DatabaseConnectionError as error:
        raise HTTPException(status_code=422, detail={"code": "database_connection_failed", "message": str(error)}) from error
    role_table_mappings: list[dict] = []
    browsing_policy = dict(payload.record_browsing_policy)
    if payload.role_table_mappings:
        try:
            tables = await inspect_tables(payload.engine, config)
        except DatabaseConnectionError as error:
            raise HTTPException(status_code=422, detail={"code": "database_connection_failed", "message": str(error)}) from error
        role_table_mappings, required_policy = _validate_role_table_mappings(
            _mapping_values(payload.role_table_mappings), tables
        )
        for table_name, columns in required_policy.items():
            browsing_policy[table_name] = list(dict.fromkeys([*(browsing_policy.get(table_name) or []), *columns]))
    instance = DatabaseInstance(
        project_id=project_id,
        database_model_object_id=payload.database_model_object_id,
        created_by_id=user.id,
        name=name,
        environment=payload.environment,
        engine=payload.engine,
        encrypted_config=encrypt_config(config),
        status="connected",
        last_checked_at=datetime.now(timezone.utc),
        last_error="",
        schema_summary={},
        record_browsing_enabled=payload.record_browsing_enabled or bool(role_table_mappings),
        record_browsing_policy=browsing_policy,
        role_table_mappings=role_table_mappings,
    )
    session.add(instance)
    await session.commit()
    await session.refresh(instance)
    return instance_view(instance)


@router.patch("/{project_id}/database-instances/{instance_id}")
async def patch_database_instance(
    project_id: UUID,
    instance_id: UUID,
    payload: DatabaseInstancePatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    instance = await accessible_instance(session, project_id, instance_id, user, "edit")
    target_environment = payload.environment or instance.environment
    if (
        target_environment == "production"
        or payload.record_browsing_enabled is not None
        or payload.record_browsing_policy is not None
        or payload.role_table_mappings is not None
    ):
        await require_project_role(session, project_id, user, "administrator")
    engine = payload.engine or instance.engine
    config = payload.config.model_dump() if payload.config else decrypt_config(instance.encrypted_config)
    if payload.config and not config.get("password"):
        config["password"] = decrypt_config(instance.encrypted_config).get("password", "")
    if payload.config or payload.engine:
        try:
            await test_connection(engine, config)
        except DatabaseConnectionError as error:
            raise HTTPException(status_code=422, detail={"code": "database_connection_failed", "message": str(error)}) from error
        instance.engine = engine
        instance.encrypted_config = encrypt_config(config)
        instance.status = "connected"
        instance.last_error = ""
        instance.last_checked_at = datetime.now(timezone.utc)
    if payload.name is not None:
        instance.name = payload.name.strip()
    if payload.environment is not None:
        instance.environment = payload.environment
    if payload.record_browsing_enabled is not None:
        instance.record_browsing_enabled = payload.record_browsing_enabled
    if payload.record_browsing_policy is not None:
        instance.record_browsing_policy = payload.record_browsing_policy
    if payload.role_table_mappings is not None:
        try:
            tables = await inspect_tables(engine, config)
        except DatabaseConnectionError as error:
            raise HTTPException(status_code=422, detail={"code": "database_unavailable", "message": str(error)}) from error
        mappings, required_policy = _validate_role_table_mappings(
            _mapping_values(payload.role_table_mappings), tables
        )
        browsing_policy = dict(instance.record_browsing_policy or {})
        for table_name, columns in required_policy.items():
            browsing_policy[table_name] = list(dict.fromkeys([*(browsing_policy.get(table_name) or []), *columns]))
        instance.role_table_mappings = mappings
        instance.record_browsing_policy = browsing_policy
        if mappings:
            instance.record_browsing_enabled = True
    await session.commit()
    await session.refresh(instance)
    return instance_view(instance)


@router.get("/{project_id}/database-instances/{instance_id}/config")
async def database_instance_config(
    project_id: UUID,
    instance_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Return editable connection fields to editors without disclosing secrets."""
    await require_project_role(session, project_id, user, "editor")
    instance = await accessible_instance(session, project_id, instance_id, user, "edit")
    if instance.environment == "production":
        await require_project_role(session, project_id, user, "administrator")
    config = decrypt_config(instance.encrypted_config)
    config["password"] = ""
    return {
        "engine": instance.engine,
        "config": config,
        "record_browsing_enabled": instance.record_browsing_enabled,
        "record_browsing_policy": instance.record_browsing_policy or {},
        "role_table_mappings": instance.role_table_mappings or [],
    }


@router.delete("/{project_id}/database-instances/{instance_id}", status_code=204)
async def delete_database_instance(
    project_id: UUID,
    instance_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    await require_project_role(session, project_id, user, "editor")
    instance = await accessible_instance(session, project_id, instance_id, user, "edit")
    if instance.environment == "production":
        await require_project_role(session, project_id, user, "administrator")
    await session.delete(instance)
    await session.commit()


@router.get("/{project_id}/database-instances/{instance_id}/tables")
async def database_instance_tables(
    project_id: UUID,
    instance_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    instance = await accessible_instance(session, project_id, instance_id, user, "view")
    try:
        tables = await inspect_tables(instance.engine, decrypt_config(instance.encrypted_config))
    except DatabaseConnectionError as error:
        instance.status = "unavailable"
        instance.last_error = str(error)
        instance.last_checked_at = datetime.now(timezone.utc)
        await session.commit()
        raise HTTPException(status_code=503, detail={"code": "database_unavailable", "message": str(error)}) from error
    canonical_schema = await model_table_schema(session, project_id, instance.database_model_object_id)
    physical_schema = {
        str(table["qualified_name"]).casefold(): {
            str(column["name"]).casefold(): {
                "data_type": normalized_data_type(column.get("data_type")),
                "nullable": bool(column.get("nullable", True)),
                "primary_key": bool(column.get("primary_key", False)),
            }
            for column in table["columns"]
        }
        for table in tables
    }
    # Permit the common default-schema difference (public.users vs users/main.users).
    canonical_short = {name.rsplit(".", 1)[-1]: columns for name, columns in canonical_schema.items()}
    physical_short = {name.rsplit(".", 1)[-1]: columns for name, columns in physical_schema.items()}
    shared = canonical_short.keys() & physical_short.keys()
    table_details = {
        name: table_drift(canonical_short[name], physical_short[name])
        for name in sorted(shared)
    }
    table_details = {
        name: detail for name, detail in table_details.items()
        if detail["missing_columns"] or detail["additional_columns"] or detail["changed_columns"]
    }
    changed_tables = sorted(table_details)
    summary = {
        "model_table_count": len(canonical_short),
        "instance_table_count": len(physical_short),
        "matching_table_count": len(shared) - len(changed_tables),
        "changed_table_count": len(changed_tables),
        "missing_table_count": len(canonical_short.keys() - physical_short.keys()),
        "additional_table_count": len(physical_short.keys() - canonical_short.keys()),
        "drift": canonical_short.keys() != physical_short.keys() or bool(changed_tables),
        "differences": {
            "changed_tables": changed_tables,
            "missing_tables": sorted(canonical_short.keys() - physical_short.keys()),
            "additional_tables": sorted(physical_short.keys() - canonical_short.keys()),
            "table_details": table_details,
        },
    }
    instance.status = "drift" if summary["drift"] else "connected"
    instance.schema_summary = summary
    instance.last_error = ""
    instance.last_checked_at = datetime.now(timezone.utc)
    await session.commit()
    return {"tables": tables, "schema_summary": summary, "status": instance.status}


@router.get("/{project_id}/database-instances/{instance_id}/dbml")
async def database_instance_dbml(
    project_id: UUID,
    instance_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Inspect a live instance and return reviewable DBML without mutating the canonical model."""
    await require_project_role(session, project_id, user)
    instance = await accessible_instance(session, project_id, instance_id, user, "view")
    try:
        tables = await inspect_tables(instance.engine, decrypt_config(instance.encrypted_config))
    except DatabaseConnectionError as error:
        raise HTTPException(status_code=503, detail={"code": "database_unavailable", "message": str(error)}) from error
    result = dbml_import_view(tables, instance.name, instance.engine, instance=instance)
    result["limitations"].append("The imported DBML is a draft; review and apply it before the canonical canvas changes.")
    return result


@router.get("/{project_id}/database-instances/{instance_id}/records")
async def database_instance_records(
    project_id: UUID,
    instance_id: UUID,
    schema_name: str = Query(default="", max_length=255),
    table_name: str = Query(min_length=1, max_length=255),
    query: str = Query(default="", max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "administrator")
    instance = await accessible_instance(session, project_id, instance_id, user, "view")
    if not instance.record_browsing_enabled:
        raise HTTPException(status_code=403, detail={"code": "database_record_browsing_disabled"})
    qualified_name = f"{schema_name}.{table_name}" if schema_name and schema_name != "main" else table_name
    policy = instance.record_browsing_policy or {}
    allowed_columns = policy.get(qualified_name)
    if not isinstance(allowed_columns, list):
        raise HTTPException(status_code=403, detail={"code": "database_table_browsing_forbidden"})
    try:
        result = await browse_records(
            instance.engine,
            decrypt_config(instance.encrypted_config),
            schema_name,
            table_name,
            query,
            offset,
            limit,
            [str(column) for column in allowed_columns],
        )
    except DatabaseConnectionError as error:
        raise HTTPException(status_code=503, detail={"code": "database_unavailable", "message": str(error)}) from error
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="database.records_browsed",
        entity_type="database_instance",
        entity_id=instance.id,
        data={
            "schema_name": schema_name,
            "table_name": table_name,
            "offset": offset,
            "limit": limit,
            "returned_rows": len(result.get("rows") or []),
            "filtered": bool(query.strip()),
        },
    )
    await session.commit()
    return result


@router.post("/{project_id}/database-instances/{instance_id}/linked-records", status_code=201)
async def create_linked_record(
    project_id: UUID,
    instance_id: UUID,
    payload: LinkedRecordCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    instance = await session.scalar(
        select(DatabaseInstance)
        .where(DatabaseInstance.id == instance_id, DatabaseInstance.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if instance is None:
        raise HTTPException(status_code=404, detail="Database instance not found")
    database = await session.scalar(
        select(ModelObject)
        .where(
            ModelObject.id == instance.database_model_object_id,
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type == "dbmlDatabase",
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")
    await require_content_permission(session, project_id, user, "model_object", database.id, "edit")
    qualified_name = _qualified_table_name(payload.schema_name, payload.table_name)
    role_mapping = next((
        mapping for mapping in instance.role_table_mappings or []
        if isinstance(mapping, dict)
        and _qualified_table_name(
            str(mapping.get("schema_name") or "main"),
            str(mapping.get("table_name") or ""),
        ) == qualified_name
    ), None)
    if payload.role_kind is not None and (
        role_mapping is None or role_mapping.get("role_kind") != payload.role_kind
    ):
        raise HTTPException(status_code=422, detail={
            "code": "linked_role_table_mismatch",
            "message": "This table is not configured for the selected role type.",
        })
    role_kind = str(role_mapping.get("role_kind")) if role_mapping is not None else None
    display_name = payload.display_name.strip()
    if role_mapping is not None:
        display_name = str(payload.snapshot.get(str(role_mapping.get("display_name_column") or "")) or "").strip()
        if not display_name:
            raise HTTPException(status_code=422, detail={
                "code": "linked_role_name_missing",
                "message": "The selected role row has no display name.",
            })
    record_identity = {
        "instance_id": str(instance.id),
        "schema_name": payload.schema_name,
        "table_name": payload.table_name,
        "primary_key": payload.primary_key,
    }
    item = None
    for candidate in list(await session.scalars(select(ModelObject).where(
        ModelObject.project_id == project_id,
        ModelObject.object_type == "linkedRecord",
        ModelObject.deleted_at.is_(None),
    ))):
        link = (candidate.metadata_values or {}).get("linked_record")
        if not isinstance(link, dict) or any(link.get(key) != value for key, value in record_identity.items()):
            continue
        if await effective_permission(session, project_id, user.id, "model_object", candidate.id) == "edit":
            item = candidate
            break
    identity_json = json.dumps(record_identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    identity_digest = hashlib.sha256(identity_json.encode("utf-8")).hexdigest()
    snapshot_json = json.dumps(payload.snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    snapshot_digest = "sha256:" + hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()
    table_digest = hashlib.sha256(f"{instance.id}:{qualified_name}".encode("utf-8")).hexdigest()
    linked_record_metadata = {
        "glyph": "BR" if role_kind == "business_role" else "AR" if role_kind == "application_role" else "⇄",
        "node_shape": "rounded_rectangle",
        "node_fill_color": "#101c2d",
        "node_border_color": "#27abaa",
        "node_text_color": "#e2e8f0",
        "linked_record": {
            "database_id": str(database.id),
            "database_name": database.name,
            "instance_id": str(instance.id),
            "instance_name": instance.name,
            "environment": instance.environment,
            "schema_name": payload.schema_name,
            "table_name": payload.table_name,
            "model_table_model_object_id": str(payload.model_table_model_object_id) if payload.model_table_model_object_id else None,
            "primary_key": payload.primary_key,
            "snapshot": payload.snapshot,
            "snapshot_digest": snapshot_digest,
            "role_kind": role_kind,
            "role_key": f"role-{identity_digest[:24]}" if role_kind else None,
            "role_release_key": f"db-role-{table_digest[:24]}" if role_kind else None,
            "application_key": f"db-app-{table_digest[:24]}" if role_kind == "application_role" else None,
            "display_name_column": role_mapping.get("display_name_column") if role_mapping is not None else None,
            "status": "linked",
            "last_verified_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    reused = item is not None
    if item is None:
        item = await create_model_object(
            session, project_id=project_id, object_type="linkedRecord",
            name=display_name, metadata_values=linked_record_metadata,
        )
    else:
        item.name = display_name
        item.metadata_values = linked_record_metadata
        item.updated_at = datetime.now(timezone.utc)
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="linked_record.reused" if reused else "linked_record.created",
        entity_type="linked_record",
        entity_id=item.id,
        data={
            "database_instance_id": str(instance.id),
            "database_model_object_id": str(database.id),
            "schema_name": payload.schema_name,
            "table_name": payload.table_name,
            "role_kind": role_kind,
        },
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(item)
    await connections.broadcast(project_id, {
        "type": "linked_record.reused" if reused else "linked_record.created",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "linked_record",
        "entityId": str(item.id),
    })
    return model_object_view(item)


@router.post("/{project_id}/linked-records/{object_id}/verify")
async def verify_linked_record(
    project_id: UUID,
    object_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    item = await session.scalar(
        select(ModelObject)
        .where(ModelObject.id == object_id, ModelObject.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not item or item.project_id != project_id or item.deleted_at or item.object_type != "linkedRecord":
        raise HTTPException(status_code=404, detail="Linked record not found")
    await require_content_permission(session, project_id, user, "model_object", item.id, "view")
    metadata = dict(item.metadata_values or {})
    link = dict(metadata.get("linked_record") or {})
    previous_status = str(link.get("status") or "")
    try:
        instance_id = UUID(str(link.get("instance_id")))
    except ValueError:
        instance_id = None
    instance = await session.scalar(
        select(DatabaseInstance)
        .where(DatabaseInstance.id == instance_id, DatabaseInstance.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ) if instance_id else None
    now_value = datetime.now(timezone.utc)
    now = now_value.isoformat()
    verified_label = now_value.strftime("%d %b %Y, %H:%M UTC")
    if not instance or instance.project_id != project_id:
        status, message = "cannot_verify", "The source database instance is no longer configured."
    else:
        try:
            exists = await record_exists(
                instance.engine,
                decrypt_config(instance.encrypted_config),
                str(link.get("schema_name") or ""),
                str(link.get("table_name") or ""),
                dict(link.get("primary_key") or {}),
            )
            status, message = ("linked", "Source record found.") if exists else ("source_missing", f"Source record could not be found. It may have been deleted or moved. Last verified {verified_label}.")
        except DatabaseConnectionError as error:
            status, message = "cannot_verify", str(error)
    link.update({"status": status, "status_message": message, "last_verified_at": now})
    item.metadata_values = {**metadata, "linked_record": link}
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="linked_record.verified",
        entity_type="linked_record",
        entity_id=item.id,
        data={
            "database_instance_id": str(instance.id) if instance else str(instance_id) if instance_id else None,
            "previous_status": previous_status,
            "status": status,
            "schema_name": str(link.get("schema_name") or ""),
            "table_name": str(link.get("table_name") or ""),
        },
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(item)
    await connections.broadcast(project_id, {
        "type": "linked_record.verified",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "linked_record",
        "entityId": str(item.id),
    })
    return model_object_view(item)
