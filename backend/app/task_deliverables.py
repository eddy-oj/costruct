from __future__ import annotations

import posixpath
import re
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    Board,
    BpmnDefinition,
    ProjectDocument,
    ProjectVersion,
    TaskDeliverable,
)
from .serialization import model_dict

DELIVERABLE_KINDS = frozenset({
    "project_document", "board", "bpmn_definition", "project_version",
    "repository_file", "ci_run", "external_url",
})
DELIVERABLE_STATUSES = frozenset({"planned", "available", "verified", "superseded"})
EXTERNAL_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
GIT_REVISION_PATTERN = re.compile(r"^[0-9a-f]{40}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MAX_DELIVERABLES_PER_TASK = 20

DELIVERABLE_FIELDS = (
    "id", "project_id", "task_id", "external_key", "kind", "title", "status", "sort_order",
    "project_document_id", "board_id", "bpmn_definition_id", "project_version_id",
    "repository", "source_revision", "repository_path", "sha256", "external_url", "notes",
    "created_by_id", "updated_by_id", "created_at", "updated_at",
)
MUTABLE_DELIVERABLE_FIELDS = DELIVERABLE_FIELDS[3:18]


class DeliverableValidationError(ValueError):
    def __init__(self, code: str, message: str, *, index: int | None = None):
        super().__init__(message)
        self.detail: dict[str, Any] = {"code": code, "message": message}
        if index is not None:
            self.detail["index"] = index


def deliverable_view(item: TaskDeliverable) -> dict[str, Any]:
    return model_dict(item, *DELIVERABLE_FIELDS)


def _clean_optional(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _safe_repository_path(value: Any, *, index: int) -> str | None:
    path = _clean_optional(value)
    if path is None:
        return None
    if "\\" in path or path.startswith("/") or path.endswith("/") or "\x00" in path:
        raise DeliverableValidationError("unsafe_repository_path", "Repository paths must be relative normalized POSIX paths.", index=index)
    normalized = posixpath.normpath(path)
    if normalized != path or normalized in {".", ".."} or any(part in {"", ".", ".."} for part in path.split("/")):
        raise DeliverableValidationError("unsafe_repository_path", "Repository paths must be relative, normalized, and traversal-free.", index=index)
    return path


def _safe_url(value: Any, *, required: bool, index: int) -> str | None:
    url = _clean_optional(value)
    if url is None:
        if required:
            raise DeliverableValidationError("invalid_external_url", "This deliverable kind requires an http or https URL.", index=index)
        return None
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise DeliverableValidationError("invalid_external_url", "URLs must use http or https and cannot contain embedded credentials.", index=index)
    return url


def canonicalize_deliverable_items(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list) or any(not isinstance(item, dict) for item in raw_items):
        raise DeliverableValidationError("invalid_deliverables", "Deliverables must be an array of objects.")
    if len(raw_items) > MAX_DELIVERABLES_PER_TASK:
        raise DeliverableValidationError("deliverable_limit", f"Activities support at most {MAX_DELIVERABLES_PER_TASK} deliverables.")
    canonical: list[dict[str, Any]] = []
    external_keys: set[str] = set()
    native_ids: dict[str, set[UUID]] = {
        "project_document_id": set(), "board_id": set(), "bpmn_definition_id": set(), "project_version_id": set(),
    }
    expected_ref = {
        "project_document": "project_document_id", "board": "board_id",
        "bpmn_definition": "bpmn_definition_id", "project_version": "project_version_id",
    }
    for index, raw in enumerate(raw_items):
        external_key = str(raw.get("external_key") or raw.get("externalKey") or "").strip()
        if not EXTERNAL_KEY_PATTERN.fullmatch(external_key):
            raise DeliverableValidationError("invalid_external_key", "Deliverable keys must use 1-80 letters, digits, '.', '_', ':', or '-'.", index=index)
        if external_key in external_keys:
            raise DeliverableValidationError("duplicate_external_key", "Deliverable keys must be unique within an activity.", index=index)
        external_keys.add(external_key)
        kind = str(raw.get("kind") or "").strip()
        status = str(raw.get("status") or "planned").strip()
        title = str(raw.get("title") or "").strip()
        if kind not in DELIVERABLE_KINDS:
            raise DeliverableValidationError("invalid_kind", "Unsupported deliverable kind.", index=index)
        if status not in DELIVERABLE_STATUSES:
            raise DeliverableValidationError("invalid_status", "Unsupported deliverable status.", index=index)
        if not title or len(title) > 300:
            raise DeliverableValidationError("invalid_title", "Deliverable titles must contain 1-300 characters.", index=index)

        item: dict[str, Any] = {
            "external_key": external_key,
            "kind": kind,
            "title": title,
            "status": status,
            "sort_order": int(raw.get("sort_order", raw.get("sortOrder", index))),
            "repository": _clean_optional(raw.get("repository")),
            "source_revision": _clean_optional(raw.get("source_revision", raw.get("sourceRevision"))),
            "repository_path": _safe_repository_path(raw.get("repository_path", raw.get("repositoryPath")), index=index),
            "sha256": _clean_optional(raw.get("sha256")),
            "external_url": _safe_url(raw.get("external_url", raw.get("externalUrl")), required=kind in {"ci_run", "external_url"}, index=index),
            "notes": _clean_optional(raw.get("notes")),
        }
        if item["sort_order"] < 0:
            raise DeliverableValidationError("invalid_sort_order", "Deliverable sort order cannot be negative.", index=index)
        if item["source_revision"] and not GIT_REVISION_PATTERN.fullmatch(item["source_revision"]):
            raise DeliverableValidationError("invalid_source_revision", "Source revisions must be lowercase 40-character Git commit hashes.", index=index)
        if item["sha256"] and not SHA256_PATTERN.fullmatch(item["sha256"]):
            raise DeliverableValidationError("invalid_sha256", "SHA-256 values must be lowercase 64-character hexadecimal strings.", index=index)
        if item["repository_path"] and not item["repository"]:
            raise DeliverableValidationError("repository_required", "Repository is required when repository_path is provided.", index=index)
        if kind == "repository_file" and (not item["repository"] or not item["repository_path"] or not item["source_revision"]):
            raise DeliverableValidationError("repository_evidence_incomplete", "Repository files require repository, source revision, and repository path.", index=index)

        for field, field_ids in native_ids.items():
            raw_id = raw.get(field)
            if raw_id is None:
                camel = field.split("_")[0] + "".join(part.title() for part in field.split("_")[1:])
                raw_id = raw.get(camel)
            try:
                value = UUID(str(raw_id)) if raw_id else None
            except ValueError:
                raise DeliverableValidationError(
                    "invalid_native_reference",
                    "Native deliverable references must be valid UUIDs.",
                    index=index,
                ) from None
            item[field] = value
            if value:
                field_ids.add(value)
        required_ref = expected_ref.get(kind)
        supplied_refs = [field for field in native_ids if item[field] is not None]
        if required_ref and item[required_ref] is None:
            raise DeliverableValidationError("native_reference_required", f"{kind} deliverables require {required_ref}.", index=index)
        if (required_ref and supplied_refs != [required_ref]) or (not required_ref and supplied_refs):
            raise DeliverableValidationError("native_reference_mismatch", "Native resource IDs must match the deliverable kind.", index=index)
        canonical.append(item)

    return canonical


async def validate_deliverable_items(
    session: AsyncSession,
    project_id: UUID,
    raw_items: list[dict[str, Any]],
    *,
    validate_native: bool = True,
) -> list[dict[str, Any]]:
    canonical = canonicalize_deliverable_items(raw_items)
    if validate_native:
        await validate_native_references(session, project_id, canonical)
    return canonical


async def validate_native_references(
    session: AsyncSession,
    project_id: UUID,
    canonical: list[dict[str, Any]],
) -> None:
    native_ids = {
        field: {item[field] for item in canonical if item.get(field)}
        for field in ("project_document_id", "board_id", "bpmn_definition_id", "project_version_id")
    }
    models = {
        "project_document_id": (ProjectDocument, ProjectDocument.deleted_at.is_(None)),
        "board_id": (Board, Board.deleted_at.is_(None)),
        "bpmn_definition_id": (BpmnDefinition, True),
        "project_version_id": (ProjectVersion, True),
    }
    for field, ids in native_ids.items():
        if not ids:
            continue
        model, live_condition = models[field]
        found = set(await session.scalars(select(model.id).where(model.id.in_(ids), model.project_id == project_id, live_condition)))
        if found != ids:
            raise DeliverableValidationError("invalid_native_reference", "Native deliverable references must exist in the same project.")


async def validate_deliverable_batches(
    session: AsyncSession,
    project_id: UUID,
    batches: dict[UUID, list[dict[str, Any]]],
) -> dict[UUID, list[dict[str, Any]]]:
    canonical = {
        task_id: await validate_deliverable_items(session, project_id, items, validate_native=False)
        for task_id, items in batches.items()
    }
    await validate_native_references(session, project_id, [item for items in canonical.values() for item in items])
    return canonical


async def reconcile_task_deliverables(
    session: AsyncSession,
    *,
    project_id: UUID,
    task_id: UUID,
    user_id: UUID,
    items: list[dict[str, Any]],
) -> list[TaskDeliverable]:
    canonical = await validate_deliverable_items(session, project_id, items)
    existing = list(await session.scalars(
        select(TaskDeliverable).where(TaskDeliverable.task_id == task_id).order_by(TaskDeliverable.sort_order, TaskDeliverable.id)
    ))
    by_key = {item.external_key: item for item in existing}
    desired_keys = {item["external_key"] for item in canonical}
    for obsolete in existing:
        if obsolete.external_key not in desired_keys:
            await session.delete(obsolete)
    result: list[TaskDeliverable] = []
    for values in canonical:
        deliverable = by_key.get(values["external_key"])
        if deliverable is None:
            deliverable = TaskDeliverable(
                project_id=project_id, task_id=task_id, created_by_id=user_id, updated_by_id=user_id,
                **values,
            )
            session.add(deliverable)
        else:
            for field, value in values.items():
                setattr(deliverable, field, value)
            deliverable.updated_by_id = user_id
        result.append(deliverable)
    await session.flush()
    return result
