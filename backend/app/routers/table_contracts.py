"""Reviewable, atomic authoring of shared DBML table construction."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..content_access import require_content_permission
from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..domain_specialists.common import DomainValidationError
from ..domain_specialists.dbml import DbmlSchemaPatch, DbmlSchemaState, DbmlTable, apply_dbml_schema_patch, serialize_dbml
from ..domain_specialists.operations import _dbml_current, apply_dbml_operation
from ..models import Board, CanvasNode, ModelObject, Project, User
from ..table_contracts import (
    CONTRACT_TYPE, aligned_table, audit, check_enforced_change, contracts, differences, relationship_for,
    table_from_node, table_node,
)

router = APIRouter(prefix="/projects/{project_id}/table-contracts", tags=["table contracts"])


class ContractCreate(BaseModel):
    source_table_id: UUID
    source_data_role: Literal["unspecified", "authoritative", "read_only_copy"] = "unspecified"


class MemberUpdate(BaseModel):
    mode: Literal["enforced", "independent"]
    data_role: Literal["unspecified", "authoritative", "read_only_copy"] = "unspecified"


class CopyTarget(BaseModel):
    database_model_object_id: UUID
    schema_name: str = "public"
    name: str
    mode: Literal["enforced", "independent"] = "enforced"
    data_role: Literal["unspecified", "authoritative", "read_only_copy"] = "unspecified"


class SourceRoleUpdate(BaseModel):
    data_role: Literal["unspecified", "authoritative", "read_only_copy"]


class CheckedRevision(BaseModel):
    board_revision: int = Field(ge=0)
    database_revision: int = Field(ge=0)


class ReviewRequest(BaseModel):
    expected_contract_revision: int = Field(ge=1)
    source_patch: DbmlSchemaPatch | None = None
    align_member_ids: list[UUID] = Field(default_factory=list)
    checked_source: CheckedRevision | None = None
    checked_members: dict[UUID, CheckedRevision] = Field(default_factory=dict)


class SetupTarget(BaseModel):
    table_id: UUID | None = None
    database_model_object_id: UUID | None = None
    schema_name: str = "public"
    name: str = ""
    mode: Literal["enforced", "independent"] = "independent"
    align: bool = False
    data_role: Literal["unspecified", "authoritative", "read_only_copy"] = "unspecified"

    @model_validator(mode="before")
    @classmethod
    def default_copy_mode(cls, value: Any) -> Any:
        if isinstance(value, dict) and "mode" not in value and value.get("database_model_object_id"):
            return {**value, "mode": "enforced"}
        return value


class SetupRequest(BaseModel):
    source_table_id: UUID
    contract_id: UUID | None = None
    expected_contract_revision: int | None = None
    source_data_role: Literal["unspecified", "authoritative", "read_only_copy"] = "unspecified"
    targets: list[SetupTarget] = Field(min_length=1)
    checked_source: CheckedRevision | None = None
    checked_databases: dict[UUID, CheckedRevision] = Field(default_factory=dict)


async def _contract(session: AsyncSession, project_id: UUID, contract_id: UUID, *, lock: bool = False) -> ModelObject:
    statement = select(ModelObject).where(
        ModelObject.id == contract_id, ModelObject.project_id == project_id,
        ModelObject.object_type == CONTRACT_TYPE, ModelObject.deleted_at.is_(None),
    )
    if lock:
        statement = statement.with_for_update()
    item = await session.scalar(statement)
    if item is None:
        raise HTTPException(status_code=404, detail="Shared structure contract not found")
    return item


def _bump(item: ModelObject, metadata: dict[str, Any]) -> None:
    item.metadata_values = {**metadata, "revision": int(metadata.get("revision", 1)) + 1}


async def _view_permission(session: AsyncSession, project_id: UUID, user: User, table_id: UUID) -> None:
    await require_content_permission(session, project_id, user, "model_object", table_id, "view")


async def _edit_permission(session: AsyncSession, project_id: UUID, user: User, table_id: UUID, root: CanvasNode) -> None:
    await require_content_permission(session, project_id, user, "model_object", table_id, "edit")
    if root.model_object_id:
        await require_content_permission(session, project_id, user, "model_object", root.model_object_id, "edit")


def _check_unlocked(table: CanvasNode | None, root: CanvasNode) -> None:
    if root.locked or table is None or table.locked:
        raise HTTPException(status_code=409, detail="A locked database or table cannot be changed by this contract")


@router.get("/background-audit", include_in_schema=False)
@router.get("")
async def read_audit(project_id: UUID, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user)
    report = await audit(session, project_id)
    # Contract IDs and findings are scoped to this project. Per-table content
    # restrictions still apply when a project member has a narrower grant.
    visible = []
    for item in report["contracts"]:
        try:
            await _view_permission(session, project_id, user, UUID(item["source"]["tableId"]))
            for member in item["members"]:
                await _view_permission(session, project_id, user, UUID(member["tableId"]))
        except HTTPException:
            continue
        visible.append(item)
    return {**report, "contracts": visible}


@router.post("", status_code=201)
async def create_contract(project_id: UUID, body: ContractCreate, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await session.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
    node, root, _ = await table_node(session, project_id, body.source_table_id)
    await _edit_permission(session, project_id, user, body.source_table_id, root)
    existing = await contracts(session, project_id, lock=True)
    if relationship_for(existing, body.source_table_id):
        raise HTTPException(status_code=409, detail="This table already belongs to a shared structure contract")
    table = table_from_node(node)
    item = ModelObject(
        project_id=project_id, object_type=CONTRACT_TYPE,
        name=f"Shared structure: {table.qualified_name} ({str(body.source_table_id)[:8]})",
        metadata_values={
            "sourceTableId": str(body.source_table_id),
            "sourceDataRole": body.source_data_role,
            "members": {}, "revision": 1,
        },
    )
    session.add(item)
    await session.commit()
    return {"contractId": str(item.id), "revision": 1}


@router.put("/{contract_id}/members/{table_id}")
async def set_member(project_id: UUID, contract_id: UUID, table_id: UUID, body: MemberUpdate, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await session.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
    item = await _contract(session, project_id, contract_id, lock=True)
    metadata = dict(item.metadata_values or {})
    source_id = UUID(metadata["sourceTableId"])
    if table_id == source_id:
        raise HTTPException(status_code=409, detail="The source cannot also be a target")
    source_node, source_root, _ = await table_node(session, project_id, source_id)
    target_node, target_root, _ = await table_node(session, project_id, table_id)
    await _edit_permission(session, project_id, user, source_id, source_root)
    await _edit_permission(session, project_id, user, table_id, target_root)
    if source_root.model_object_id == target_root.model_object_id:
        raise HTTPException(status_code=409, detail="Choose a table in another database model")
    relationship = relationship_for(await contracts(session, project_id, lock=True), table_id)
    if relationship and relationship[0].id != contract_id:
        raise HTTPException(status_code=409, detail="This table already belongs to another shared structure contract")
    drift = differences(table_from_node(source_node), table_from_node(target_node))
    if body.mode == "enforced" and drift:
        raise HTTPException(status_code=409, detail={"message": "Review and align the table before enforcing", "differences": drift})
    metadata["members"] = {**metadata.get("members", {}), str(table_id): {"mode": body.mode, "dataRole": body.data_role}}
    _bump(item, metadata)
    await session.commit()
    return {"contractId": str(item.id), "revision": item.metadata_values["revision"], "differences": drift}


@router.patch("/{contract_id}")
async def set_source_role(project_id: UUID, contract_id: UUID, body: SourceRoleUpdate, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    item = await _contract(session, project_id, contract_id, lock=True)
    metadata = dict(item.metadata_values or {})
    source_id = UUID(metadata["sourceTableId"])
    _, root, _ = await table_node(session, project_id, source_id)
    await _edit_permission(session, project_id, user, source_id, root)
    metadata["sourceDataRole"] = body.data_role
    _bump(item, metadata)
    await session.commit()
    return {"contractId": str(item.id), "revision": item.metadata_values["revision"]}


@router.post("/{contract_id}/copy", status_code=201)
async def copy_target(project_id: UUID, contract_id: UUID, body: CopyTarget, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    contract = await _contract(session, project_id, contract_id, lock=True)
    metadata = dict(contract.metadata_values or {})
    source_id = UUID(metadata["sourceTableId"])
    source_node, source_root, _ = await table_node(session, project_id, source_id)
    await _edit_permission(session, project_id, user, source_id, source_root)
    target_root = await session.scalar(select(CanvasNode).join(Board, Board.id == CanvasNode.board_id).where(
        Board.project_id == project_id, Board.deleted_at.is_(None),
        CanvasNode.deleted_at.is_(None), CanvasNode.node_type == "dbmlDatabase",
        CanvasNode.model_object_id == body.database_model_object_id,
    ))
    if target_root is None or target_root.model_object_id == source_root.model_object_id:
        raise HTTPException(status_code=409, detail="Choose another existing database model")
    _check_unlocked(source_node, source_root)
    _check_unlocked(target_root, target_root)
    await require_content_permission(session, project_id, user, "model_object", body.database_model_object_id, "edit")
    try:
        state, board, _, _, _, _, _ = await _dbml_current(
            session, project_id=project_id, database_node_id=target_root.id,
            expected_revision=target_root.revision,
        )
        source = table_from_node(source_node)
        columns = [column.model_copy(deep=True) for column in source.columns]
        for column in columns:
            column.note = ""
            column.classification_override = None
            column.retention_policy_override = None
        copy = DbmlTable(
            schema_name=body.schema_name, name=body.name, columns=columns,
            indexes=[index.model_copy(deep=True) for index in source.indexes],
            checks=[check.model_copy(deep=True) for check in source.checks],
        )
        tables = [*state.tables, copy]
        updated = DbmlSchemaState.model_validate({**state.model_dump(mode="python"), "tables": tables})
        raw = str((target_root.payload or {}).get("dbmlAppliedContent") or (target_root.payload or {}).get("dbmlContent") or "")
        canonical = serialize_dbml(updated)
        block = _table_span(canonical, copy.qualified_name)
        if block is None:
            raise DomainValidationError("The new table could not be serialized")
        raw = raw.rstrip() + "\n\n" + canonical[block[0]:block[1]] + "\n"
        patch = DbmlSchemaPatch(
            database_node_id=target_root.id, base_revision=board.revision,
            expected_revision=target_root.revision, tables=tables, source_content=raw,
            version={"title": "Shared structure target copy", "change_reason": "Created a table from a shared structure source"},
        )
        await apply_dbml_operation(
            session, project_id=project_id, user_id=user.id, operation="patch",
            payload=patch.model_dump(mode="json", exclude_unset=True),
            allow_contract_write=True,
        )
        await session.flush()
        created = next((node for node in await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.node_type == "dbmlTable",
            CanvasNode.deleted_at.is_(None),
        )) if (node.payload or {}).get("dbmlQualifiedName") == copy.qualified_name
            and (node.payload or {}).get("dbmlDatabaseId") == str(target_root.id)), None)
        if created is None or created.model_object_id is None:
            raise DomainValidationError("The copied table was not assigned a stable identity")
        metadata["members"] = {**metadata.get("members", {}), str(created.model_object_id): {"mode": body.mode, "dataRole": body.data_role}}
        _bump(contract, metadata)
        await session.commit()
        return {"tableId": str(created.model_object_id), "contractId": str(contract.id), "revision": contract.metadata_values["revision"]}
    except (DomainValidationError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        await session.rollback()
        raise


@router.delete("/{contract_id}/members/{table_id}")
async def detach_member(project_id: UUID, contract_id: UUID, table_id: UUID, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    item = await _contract(session, project_id, contract_id, lock=True)
    metadata = dict(item.metadata_values or {})
    members = dict(metadata.get("members", {}))
    if str(table_id) not in members:
        raise HTTPException(status_code=404, detail="This table is not a contract member")
    source_id = UUID(metadata["sourceTableId"])
    for identifier in (source_id, table_id):
        _, root, _ = await table_node(session, project_id, identifier)
        await _edit_permission(session, project_id, user, identifier, root)
    del members[str(table_id)]
    metadata["members"] = members
    _bump(item, metadata)
    await session.commit()
    return {"contractId": str(item.id), "revision": item.metadata_values["revision"]}


@router.delete("/{contract_id}")
async def detach_contract(project_id: UUID, contract_id: UUID, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    item = await _contract(session, project_id, contract_id, lock=True)
    metadata = item.metadata_values or {}
    for identifier in [metadata["sourceTableId"], *metadata.get("members", {})]:
        _, root, _ = await table_node(session, project_id, identifier)
        await _edit_permission(session, project_id, user, UUID(identifier), root)
    item.deleted_at = datetime.now(timezone.utc)
    await session.commit()
    return {"contractId": str(item.id), "detached": True}


def _table_span(content: str, qualified_name: str) -> tuple[int, int] | None:
    """Find a DBML Table block without consuming neighbouring source tabs."""
    name = qualified_name.split(".", 1)[-1]
    table_re = re.compile(r"(?im)^[ \t]*Table[ \t]+(?:[\w\"`]+\.)?[\w\"`]+[ \t]*(?:\[[^\n]*\])?[ \t]*\{")
    for match in table_re.finditer(content):
        # A commented-out Table must never be selected as the editable block.
        comment_depth = 0
        for marker in re.finditer(r"/\*|\*/", content[:match.start()]):
            comment_depth += 1 if marker.group() == "/*" else -1 if comment_depth else 0
        if comment_depth:
            continue
        heading = match.group().split("{", 1)[0]
        identifier = heading.strip()[6:].split("[", 1)[0].strip().replace('"', "").replace("`", "")
        if identifier.casefold() not in {qualified_name.casefold(), name.casefold()}:
            continue
        depth, quote, escaped = 1, "", False
        line_comment = block_comment = False
        index = match.end()
        while index < len(content):
            character = content[index]
            next_character = content[index + 1] if index + 1 < len(content) else ""
            if line_comment:
                if character == "\n":
                    line_comment = False
            elif block_comment:
                if character == "*" and next_character == "/":
                    block_comment = False
                    index += 1
            elif quote:
                if character == quote and not escaped:
                    quote = ""
                escaped = character == "\\" and not escaped
            elif character == "/" and next_character == "/":
                line_comment = True
                index += 1
            elif character == "/" and next_character == "*":
                block_comment = True
                index += 1
            elif character in "'\"`":
                quote = character
            elif character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
                if depth == 0:
                    return match.start(), index + 1
            index += 1
    return None


def _replace_table_source(original: str, before_name: str, after_name: str, canonical: str) -> str:
    old_span = _table_span(original, before_name)
    new_span = _table_span(canonical, after_name)
    if old_span is None or new_span is None:
        raise DomainValidationError(f"Could not isolate the {before_name} DBML source block without changing unrelated content")
    old_block = original[old_span[0]:old_span[1]]
    new_block = canonical[new_span[0]:new_span[1]]
    # Inline refs belong to the target database, not to its source contract.
    # The semantic serializer emits refs outside Table blocks; keep the
    # target's original inline declarations when replacing only this block.
    inline_refs: dict[str, list[str]] = {}
    column_re = re.compile(r"(?m)^(?P<indent>[ \t]+)(?P<name>[\w\"`]+)[ \t]+(?P<body>[^\n{}]+)$")
    for match in column_re.finditer(old_block):
        settings = re.search(r"\[([^\]]+)\]", match.group("body"))
        if settings:
            refs = re.findall(r"\bref\s*:\s*[^,\]]+", settings.group(1), flags=re.IGNORECASE)
            if refs:
                inline_refs[match.group("name").strip('"`').casefold()] = refs
    if inline_refs:
        restored_keys: set[str] = set()
        def restore_refs(match: re.Match[str]) -> str:
            key = match.group("name").strip('"`').casefold()
            refs = inline_refs.get(key)
            if not refs:
                return match.group(0)
            restored_keys.add(key)
            body = match.group("body")
            settings = re.search(r"\[([^\]]*)\]", body)
            addition = ", ".join(refs)
            if settings:
                at = settings.end() - 1
                body = body[:at] + (", " if settings.group(1).strip() else "") + addition + body[at:]
            else:
                body = body.rstrip() + f" [{addition}]"
            return match.group("indent") + match.group("name") + " " + body
        new_block = column_re.sub(restore_refs, new_block)
        if missing := set(inline_refs) - restored_keys:
            raise DomainValidationError(
                "Cannot remove columns with target-specific inline foreign keys: " + ", ".join(sorted(missing))
            )
    return original[:old_span[0]] + new_block + original[old_span[1]:]


async def _plan(session: AsyncSession, project_id: UUID, user: User, contract: ModelObject, body: ReviewRequest, *, require_reviewed_revisions: bool = False) -> tuple[dict, DbmlSchemaPatch | None, list[tuple[CanvasNode, Board, Any, Any, str]]]:
    metadata = contract.metadata_values or {}
    if int(metadata.get("revision", 1)) != body.expected_contract_revision:
        raise DomainValidationError("Shared structure contract changed; review it again")
    source_id = UUID(metadata["sourceTableId"])
    source_node, source_root, source_board = await table_node(session, project_id, source_id)
    if require_reviewed_revisions and (
        body.checked_source is None
        or body.checked_source.board_revision != source_board.revision
        or body.checked_source.database_revision != source_root.revision
    ):
        raise DomainValidationError("Source database changed since the shared structure preview")
    await _edit_permission(session, project_id, user, source_id, source_root)
    current_source, _, _, _, _, _, _ = await _dbml_current(
        session, project_id=project_id, database_node_id=source_root.id,
        expected_revision=source_root.revision,
    )
    source_table = next((table for table in current_source.tables if table.model_object_id == source_id), None)
    if source_table is None:
        raise DomainValidationError("Source table identity is missing from its database")
    source_patch = body.source_patch
    if source_patch:
        _check_unlocked(source_node, source_root)
        if source_patch.database_node_id != source_root.id or source_patch.base_revision != source_board.revision:
            raise DomainValidationError("Source database revision changed; review it again")
        if source_patch.expected_revision != source_root.revision:
            raise DomainValidationError("Source table model revision changed; review it again")
        if source_patch.tables is not None:
            for table in source_patch.tables:
                if table.model_object_id is None:
                    old = next((candidate for candidate in current_source.tables if candidate.qualified_name.casefold() == (table.rename_from or table.qualified_name).casefold()), None)
                    if old:
                        table.model_object_id = old.model_object_id
        updated_source = apply_dbml_schema_patch(current_source, source_patch)
        before_ids = {str(table.model_object_id): table for table in current_source.tables if table.model_object_id}
        after_ids = {str(table.model_object_id): table for table in updated_source.tables if table.model_object_id}
        check_enforced_change(
            [item for item in await contracts(session, project_id) if item.id != contract.id],
            before_ids, after_ids,
        )
        source_table = next((table for table in updated_source.tables if table.model_object_id == source_id), None)
        if source_table is None:
            raise DomainValidationError("Detach the contract before deleting its source table")
    targets = []
    details = []
    selected = {str(value) for value in body.align_member_ids}
    unknown = selected - set(metadata.get("members", {}))
    if unknown:
        raise DomainValidationError("An alignment target is not a member of this contract")
    for identifier, settings in sorted(metadata.get("members", {}).items()):
        if settings.get("mode") != "enforced" and identifier not in selected:
            continue
        target_node, target_root, target_board = await table_node(session, project_id, identifier)
        if require_reviewed_revisions and (
            (checked := body.checked_members.get(UUID(identifier))) is None
            or checked.board_revision != target_board.revision
            or checked.database_revision != target_root.revision
        ):
            raise DomainValidationError(f"Target {identifier} changed since the shared structure preview")
        await _edit_permission(session, project_id, user, UUID(identifier), target_root)
        current_target, _, _, _, _, _, _ = await _dbml_current(
            session, project_id=project_id, database_node_id=target_root.id,
            expected_revision=target_root.revision,
        )
        old_table = next((table for table in current_target.tables if str(table.model_object_id) == identifier), None)
        if old_table is None:
            raise DomainValidationError(f"Target {identifier} is missing from its database")
        aligned = aligned_table(source_table, old_table)
        drift = differences(source_table, old_table)
        details.append({
            "tableId": identifier, "name": old_table.qualified_name,
            "databaseId": str(target_root.model_object_id),
            "mode": settings.get("mode"), "dataRole": settings.get("dataRole", "unspecified"),
            "differences": drift, "willChange": bool(drift),
            "boardRevision": target_board.revision, "databaseRevision": target_root.revision,
        })
        if drift:
            _check_unlocked(target_node, target_root)
            updated_tables = [aligned if table.model_object_id == old_table.model_object_id else table for table in current_target.tables]
            DbmlSchemaState.model_validate({**current_target.model_dump(mode="python"), "tables": updated_tables})
            targets.append((target_root, target_board, current_target, updated_tables, old_table.qualified_name))
    report = {
        "contractId": str(contract.id), "contractRevision": body.expected_contract_revision,
        "source": {"tableId": str(source_id), "name": source_table.qualified_name,
                   "databaseId": str(source_root.model_object_id),
                   "boardRevision": source_board.revision, "databaseRevision": source_root.revision},
        "members": details,
    }
    return report, source_patch, targets


@router.post("/{contract_id}/preview")
async def preview(project_id: UUID, contract_id: UUID, body: ReviewRequest, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    contract = await _contract(session, project_id, contract_id)
    try:
        report, _, _ = await _plan(session, project_id, user, contract, body)
        return report
    except DomainValidationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{contract_id}/apply")
async def apply(project_id: UUID, contract_id: UUID, body: ReviewRequest, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    contract = await _contract(session, project_id, contract_id, lock=True)
    try:
        report, source_patch, targets = await _plan(session, project_id, user, contract, body, require_reviewed_revisions=True)
        results = []
        if source_patch:
            results.append(await apply_dbml_operation(
                session, project_id=project_id, user_id=user.id, operation="patch",
                payload=source_patch.model_dump(mode="json", exclude_unset=True),
                allow_contract_write=True,
            ))
        # Group every target database into one version, even when it has more
        # than one member of the same contract.
        by_database: dict[UUID, tuple[CanvasNode, Any, dict[UUID, Any], dict[UUID, str]]] = {}
        for root, _, state, updated_tables, old_name in targets:
            if root.id not in by_database:
                by_database[root.id] = (root, state, {}, {})
            member_id = next(table.model_object_id for table in updated_tables if table.qualified_name == old_name)
            replacement = next(table for table in updated_tables if table.model_object_id == member_id)
            by_database[root.id][2][member_id] = replacement
            by_database[root.id][3][member_id] = old_name
        for root_id in sorted(by_database):
            root, state, replacements, old_names = by_database[root_id]
            await session.refresh(root)
            board = await session.get(Board, root.board_id)
            await session.refresh(board)
            tables = [replacements.get(table.model_object_id, table) for table in state.tables]
            updated = state.model_copy(update={"tables": tables})
            canonical = serialize_dbml(updated)
            raw = str((root.payload or {}).get("dbmlAppliedContent") or (root.payload or {}).get("dbmlContent") or "")
            for table_id, replacement in replacements.items():
                raw = _replace_table_source(raw, old_names[table_id], replacement.qualified_name, canonical)
            target_patch = DbmlSchemaPatch(
                database_node_id=root.id, base_revision=board.revision,
                expected_revision=root.revision, tables=tables,
                source_content=raw,
                version={"title": "Shared structure alignment", "change_reason": "Applied shared table construction contract"},
            )
            results.append(await apply_dbml_operation(
                session, project_id=project_id, user_id=user.id, operation="patch",
                payload=target_patch.model_dump(mode="json", exclude_unset=True),
                allow_contract_write=True,
            ))
        await session.commit()
        return {**report, "applied": True, "changedDatabases": [item["data"]["database_model_object_id"] for item in results]}
    except (DomainValidationError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _setup_plan(session: AsyncSession, project_id: UUID, user: User, body: SetupRequest, *, checked: bool) -> tuple[dict, ModelObject | None, dict[UUID, dict[str, Any]]]:
    if len(body.targets) != len({str(target.table_id) if target.table_id else f"copy:{target.database_model_object_id}:{target.schema_name.casefold()}:{target.name.casefold()}" for target in body.targets}):
        raise DomainValidationError("Select each table or copy only once")
    source_node, source_root, source_board = await table_node(session, project_id, body.source_table_id)
    _check_unlocked(source_node, source_root)
    await _edit_permission(session, project_id, user, body.source_table_id, source_root)
    if checked and body.checked_source != CheckedRevision(board_revision=source_board.revision, database_revision=source_root.revision):
        raise DomainValidationError("Source database changed since the setup review")
    source = table_from_node(source_node)
    all_contracts = await contracts(session, project_id, lock=checked)
    relationship = relationship_for(all_contracts, body.source_table_id)
    contract = relationship[0] if relationship else None
    if contract and (relationship[1] != "source" or body.contract_id != contract.id):
        raise DomainValidationError("The source table already belongs to another shared structure")
    if body.contract_id and (contract is None or contract.id != body.contract_id):
        raise DomainValidationError("Shared structure contract changed; review it again")
    if contract and body.expected_contract_revision != int((contract.metadata_values or {}).get("revision", 1)):
        raise DomainValidationError("Shared structure contract changed; review it again")
    if not contract and body.expected_contract_revision is not None:
        raise DomainValidationError("A new shared structure has no existing revision")
    planned: dict[UUID, dict[str, Any]] = {}
    details: list[dict[str, Any]] = []
    for index, target in enumerate(body.targets):
        if bool(target.table_id) == bool(target.database_model_object_id):
            raise DomainValidationError("Choose an existing table or a database for a copy")
        if target.table_id:
            if target.table_id == body.source_table_id:
                raise DomainValidationError("The source cannot also be a target")
            target_node, root, board = await table_node(session, project_id, target.table_id)
            relationship = relationship_for(all_contracts, target.table_id)
            if relationship and (contract is None or relationship[0].id != contract.id or relationship[1] != "member"):
                raise DomainValidationError("A selected table belongs to another shared structure")
            await _edit_permission(session, project_id, user, target.table_id, root)
            _check_unlocked(target_node, root)
            old = table_from_node(target_node)
            drift = differences(source, old)
            changed = (target.mode == "enforced" or target.align) and bool(drift)
        else:
            root = await session.scalar(select(CanvasNode).join(Board, Board.id == CanvasNode.board_id).where(
                Board.project_id == project_id, Board.deleted_at.is_(None), CanvasNode.deleted_at.is_(None),
                CanvasNode.node_type == "dbmlDatabase", CanvasNode.model_object_id == target.database_model_object_id,
            ))
            if root is None:
                raise DomainValidationError("Target database model was not found")
            board = await session.get(Board, root.board_id)
            if board is None or not target.name.strip() or not target.schema_name.strip():
                raise DomainValidationError("A copy needs a database, schema and table name")
            await require_content_permission(session, project_id, user, "model_object", target.database_model_object_id, "edit")
            _check_unlocked(root, root)
            columns = [column.model_copy(deep=True) for column in source.columns]
            for column in columns:
                column.note = ""
                column.classification_override = None
                column.retention_policy_override = None
            old = DbmlTable(schema_name=target.schema_name.strip(), name=target.name.strip(), columns=columns,
                indexes=[item.model_copy(deep=True) for item in source.indexes], checks=[item.model_copy(deep=True) for item in source.checks])
            drift = []
            changed = True
        if root.model_object_id == source_root.model_object_id:
            raise DomainValidationError("Choose a target in another database model")
        if root.id not in planned:
            state, _, _, _, _, _, _ = await _dbml_current(session, project_id=project_id, database_node_id=root.id, expected_revision=root.revision)
            planned[root.id] = {"root": root, "board": board, "state": state, "replacements": {}, "copies": []}
        entry = planned[root.id]
        if target.table_id:
            actual = next((table for table in entry["state"].tables if table.model_object_id == target.table_id), None)
            if actual is None:
                raise DomainValidationError("A selected table is missing from its database")
            if changed:
                entry["replacements"][target.table_id] = (actual.qualified_name, aligned_table(source, actual))
        else:
            if any(table.qualified_name.casefold() == old.qualified_name.casefold() for table in entry["state"].tables) or any(item[1].qualified_name.casefold() == old.qualified_name.casefold() for item in entry["copies"]):
                raise DomainValidationError(f"{old.qualified_name} already exists in the target database")
            entry["copies"].append((index, old))
        if checked and body.checked_databases.get(root.id) != CheckedRevision(board_revision=board.revision, database_revision=root.revision):
            raise DomainValidationError("A target database changed since the setup review")
        details.append({"key": str(target.table_id) if target.table_id else f"copy:{index}",
            "tableId": str(target.table_id) if target.table_id else None,
            "name": old.qualified_name, "databaseId": str(root.model_object_id),
            "databaseNodeId": str(root.id), "mode": target.mode, "dataRole": target.data_role,
            "status": "different" if drift else "in_sync", "differences": drift,
            "willChange": changed, "isCopy": target.table_id is None,
            "boardRevision": board.revision, "databaseRevision": root.revision})
    for entry in planned.values():
        state = entry["state"]
        replacements = entry["replacements"]
        tables = [replacements[table.model_object_id][1] if table.model_object_id in replacements else table for table in state.tables]
        tables.extend(table for _, table in entry["copies"])
        DbmlSchemaState.model_validate({**state.model_dump(mode="python"), "tables": tables})
        entry["tables"] = tables
    return {"contractId": str(contract.id) if contract else None,
        "contractRevision": int((contract.metadata_values or {}).get("revision", 1)) if contract else None,
        "source": {"tableId": str(body.source_table_id), "name": source.qualified_name,
            "databaseId": str(source_root.model_object_id), "boardRevision": source_board.revision,
            "databaseRevision": source_root.revision},
        "targets": details, "affectedDatabases": sorted({detail["databaseId"] for detail in details if detail["willChange"]}),
        "checkedDatabases": {str(item["root"].id): {"board_revision": item["board"].revision,
            "database_revision": item["root"].revision} for item in planned.values()}}, contract, planned


@router.post("/setup-preview")
async def setup_preview(project_id: UUID, body: SetupRequest, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    try:
        report, _, _ = await _setup_plan(session, project_id, user, body, checked=False)
        return report
    except (DomainValidationError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/setup-apply")
async def setup_apply(project_id: UUID, body: SetupRequest, session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await session.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
    try:
        report, contract, planned = await _setup_plan(session, project_id, user, body, checked=True)
        _, source_root, source_board = await table_node(session, project_id, body.source_table_id)
        await session.scalar(select(CanvasNode.id).where(CanvasNode.id == source_root.id).with_for_update())
        await session.scalar(select(Board.id).where(Board.id == source_board.id).with_for_update())
        await session.refresh(source_root)
        await session.refresh(source_board)
        if body.checked_source != CheckedRevision(
            board_revision=source_board.revision,
            database_revision=source_root.revision,
        ):
            raise DomainValidationError("Source database changed while applying the setup")
        changed_databases = []
        created_ids: dict[int, str] = {}
        for root_id in sorted(planned):
            entry = planned[root_id]
            root, board, state, tables = entry["root"], entry["board"], entry["state"], entry["tables"]
            await session.scalar(select(CanvasNode.id).where(CanvasNode.id == root.id).with_for_update())
            await session.scalar(select(Board.id).where(Board.id == board.id).with_for_update())
            await session.refresh(root)
            await session.refresh(board)
            if body.checked_databases.get(root.id) != CheckedRevision(
                board_revision=board.revision,
                database_revision=root.revision,
            ):
                raise DomainValidationError("A target database changed while applying the setup")
            if not entry["replacements"] and not entry["copies"]:
                continue
            canonical = serialize_dbml(state.model_copy(update={"tables": tables}))
            raw = str((root.payload or {}).get("dbmlAppliedContent") or (root.payload or {}).get("dbmlContent") or "")
            for before, replacement in entry["replacements"].values():
                raw = _replace_table_source(raw, before, replacement.qualified_name, canonical)
            for _, copy in entry["copies"]:
                span = _table_span(canonical, copy.qualified_name)
                if span is None:
                    raise DomainValidationError("The copied table could not be serialized")
                raw = raw.rstrip() + "\n\n" + canonical[span[0]:span[1]] + "\n"
            patch = DbmlSchemaPatch(database_node_id=root.id, base_revision=board.revision,
                expected_revision=root.revision, tables=tables, source_content=raw,
                version={"title": "Shared structure setup", "change_reason": "Linked and aligned shared table construction"})
            await apply_dbml_operation(session, project_id=project_id, user_id=user.id, operation="patch",
                payload=patch.model_dump(mode="json", exclude_unset=True), allow_contract_write=True)
            await session.flush()
            changed_databases.append(str(root.model_object_id))
            nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == board.id,
                CanvasNode.node_type == "dbmlTable", CanvasNode.deleted_at.is_(None))))
            for index, copy in entry["copies"]:
                created = next((node for node in nodes if (node.payload or {}).get("dbmlQualifiedName") == copy.qualified_name
                    and (node.payload or {}).get("dbmlDatabaseId") == str(root.id)), None)
                if created is None or created.model_object_id is None:
                    raise DomainValidationError("The copied table was not assigned a stable identity")
                created_ids[index] = str(created.model_object_id)
        if contract is None:
            contract = ModelObject(project_id=project_id, object_type=CONTRACT_TYPE,
                name=f"Shared structure: {report['source']['name']} ({str(body.source_table_id)[:8]})",
                metadata_values={"sourceTableId": str(body.source_table_id), "sourceDataRole": body.source_data_role,
                    "members": {}, "revision": 1})
            session.add(contract)
        metadata = dict(contract.metadata_values or {})
        members = dict(metadata.get("members", {}))
        for index, target in enumerate(body.targets):
            identifier = str(target.table_id) if target.table_id else created_ids[index]
            members[identifier] = {"mode": target.mode, "dataRole": target.data_role}
        metadata["members"] = members
        metadata["sourceDataRole"] = body.source_data_role
        if report["contractId"]:
            _bump(contract, metadata)
        else:
            contract.metadata_values = metadata
        await session.commit()
        return {**report, "contractId": str(contract.id), "applied": True,
            "createdTableIds": created_ids, "changedDatabases": changed_databases}
    except (DomainValidationError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        await session.rollback()
        raise
