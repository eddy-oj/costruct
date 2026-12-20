from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .mcp_content import write_mcp_mutation
from .models import ModelObject, Project, ProjectDocument

MAX_MANAGED_DOCUMENT_CHARS = 100_000
DOCUMENT_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
DOCUMENT_MARKER_TEMPLATE = "<!-- costruct-managed:mcp-document:v1:{external_key} -->"
DOCUMENT_MARKER_PATTERN = re.compile(
    r"^<!-- costruct-managed:mcp-document:v1:([A-Za-z0-9][A-Za-z0-9._:-]{0,79}) -->"
)


def _marker(external_key: str) -> str:
    return DOCUMENT_MARKER_TEMPLATE.format(external_key=external_key)


def _external_key(value: Any) -> str:
    key = str(value or "").strip()
    if not DOCUMENT_KEY_PATTERN.fullmatch(key):
        raise ValueError(
            "external_key must be 1-80 characters using letters, digits, '.', '_', ':', or '-'"
        )
    return key


def _uuid(value: Any, field: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise ValueError(f"{field} must be a valid UUID") from None


def validate_project_document_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("document payload must be an object")
    external_key = _external_key(payload.get("external_key"))
    title = str(payload.get("title") or "").strip()
    if not title or len(title) > 200:
        raise ValueError("title is required and must be at most 200 characters")
    markdown = str(payload.get("markdown") or "")
    if len(markdown) > MAX_MANAGED_DOCUMENT_CHARS:
        raise ValueError(f"markdown must be at most {MAX_MANAGED_DOCUMENT_CHARS} characters")
    expected = payload.get("expected_content_sha256")
    if expected is not None:
        expected = str(expected).strip().lower()
        if not SHA256_PATTERN.fullmatch(expected):
            raise ValueError("expected_content_sha256 must be a lowercase SHA-256 digest or null")
    return {
        "external_key": external_key,
        "title": title,
        "markdown": markdown,
        "model_object_id": _uuid(payload.get("model_object_id"), "model_object_id"),
        "expected_content_sha256": expected,
    }


def _content_sha256(
    *,
    external_key: str,
    title: str,
    markdown: str,
    model_object_id: UUID | None,
) -> str:
    canonical = json.dumps({
        "external_key": external_key,
        "title": title,
        "markdown": markdown,
        "model_object_id": str(model_object_id) if model_object_id else None,
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def managed_document_sha256(document: ProjectDocument, external_key: str) -> str:
    marker = _marker(external_key)
    if not (document.content or "").startswith(marker):
        raise ValueError("Managed document marker is invalid")
    markdown = (document.content or "")[len(marker):].removeprefix("\n")
    return _content_sha256(
        external_key=external_key,
        title=document.title,
        markdown=markdown,
        model_object_id=document.model_object_id,
    )


def managed_document_external_key(document: ProjectDocument) -> str | None:
    match = DOCUMENT_MARKER_PATTERN.match(document.content or "")
    return match.group(1) if match else None


async def apply_project_document_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:
    data = validate_project_document_payload(payload)
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise ValueError("Project not found")
    marker = _marker(data["external_key"])
    matches = list(await session.scalars(
        select(ProjectDocument)
        .where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
            ProjectDocument.content.startswith(marker, autoescape=True),
        )
        .order_by(ProjectDocument.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ))
    if len(matches) > 1:
        raise ValueError("Multiple managed documents use this external_key")
    document = matches[0] if matches else None
    expected = data["expected_content_sha256"]
    if document is None and expected is not None:
        raise ValueError("Managed document does not exist; expected_content_sha256 must be null")
    if document is not None:
        current_sha256 = managed_document_sha256(document, data["external_key"])
        if expected is None:
            raise ValueError(
                f"Managed document already exists; expected_content_sha256 is required (current {current_sha256})"
            )
        if expected != current_sha256:
            raise ValueError(
                f"Managed document content changed: expected {expected}, current {current_sha256}"
            )

    model_object_id = UUID(data["model_object_id"]) if data["model_object_id"] else None
    if model_object_id is not None:
        linked = await session.scalar(select(ModelObject).where(
            ModelObject.id == model_object_id,
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
        ).with_for_update())
        if linked is None:
            raise ValueError("model_object_id was not found in this project")

    created = document is None
    if document is None:
        document = ProjectDocument(
            project_id=project_id,
            model_object_id=model_object_id,
            title=data["title"],
            content=f"{marker}\n{data['markdown']}",
            created_by_id=user_id,
            updated_by_id=user_id,
        )
        session.add(document)
    else:
        document.model_object_id = model_object_id
        document.title = data["title"]
        document.content = f"{marker}\n{data['markdown']}"
        document.updated_by_id = user_id
    await session.flush()
    content_sha256 = managed_document_sha256(document, data["external_key"])
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type="document.managed_upserted",
        entity_type="document",
        entity_id=document.id,
        source="mcp",
        request_id=request_id[:100],
        data={
            "external_key": data["external_key"],
            "title": document.title,
            "created": created,
            "content_sha256": content_sha256,
            "model_object_id": str(model_object_id) if model_object_id else None,
        },
    )
    return {
        "documentId": str(document.id),
        "externalKey": data["external_key"],
        "title": document.title,
        "modelObjectId": str(model_object_id) if model_object_id else None,
        "contentSha256": content_sha256,
        "created": created,
    }


async def upsert_project_document(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    data = validate_project_document_payload(payload)

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_project_document_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            payload=data,
            request_id=idempotency_key,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="upsert_project_document",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


__all__ = (
    "apply_project_document_in_session",
    "managed_document_sha256",
    "managed_document_external_key",
    "upsert_project_document",
    "validate_project_document_payload",
)
