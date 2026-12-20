from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..content_access import effective_permission, require_content_permission
from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..events import next_project_sequence
from ..models import ModelObject, Project, ProjectDocument, User
from ..schemas import ProjectDocumentCreate, ProjectDocumentPatch
from ..websocket_manager import connections

router = APIRouter(prefix="/projects", tags=["documents"])


async def require_linked_object(
    session: AsyncSession,
    project_id: UUID,
    model_object_id: UUID | None,
    user: User | None = None,
    minimum: str = "view",
) -> ModelObject | None:
    if model_object_id is None:
        return None
    item = await session.scalar(select(ModelObject).where(
        ModelObject.id == model_object_id,
        ModelObject.project_id == project_id,
        ModelObject.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True))
    if not item:
        raise HTTPException(status_code=422, detail="Linked project item was not found")
    if user is not None:
        await require_content_permission(session, project_id, user, "model_object", item.id, "edit" if minimum == "edit" else "view")
    return item


def document_view(document: ProjectDocument, linked_name: str | None = None, *, include_content: bool) -> dict[str, Any]:
    content = document.content or ""
    result: dict[str, Any] = {
        "id": str(document.id),
        "project_id": str(document.project_id),
        "model_object_id": str(document.model_object_id) if document.model_object_id else None,
        "linked_object_name": linked_name,
        "title": document.title,
        "content_preview": content[:240],
        "created_by_id": str(document.created_by_id),
        "updated_by_id": str(document.updated_by_id),
        "created_at": document.created_at.isoformat(),
        "updated_at": document.updated_at.isoformat(),
    }
    if include_content:
        result["content"] = content
    return result


@router.get("/{project_id}/documents")
async def list_documents(
    project_id: UUID,
    query: str = Query(default="", max_length=200),
    model_object_id: UUID | None = None,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await require_project_role(session, project_id, user)
    statement = (
        select(ProjectDocument, ModelObject.name)
        .outerjoin(ModelObject, ModelObject.id == ProjectDocument.model_object_id)
        .where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
        )
    )
    clean_query = query.strip()
    if clean_query:
        statement = statement.where(or_(
            ProjectDocument.title.icontains(clean_query, autoescape=True),
            ProjectDocument.content.icontains(clean_query, autoescape=True),
        ))
    if model_object_id is not None:
        statement = statement.where(ProjectDocument.model_object_id == model_object_id)
    rows = (await session.execute(statement.order_by(ProjectDocument.updated_at.desc()).limit(100))).all()
    result = []
    for document, linked_name in rows:
        if document.model_object_id and await effective_permission(session, project_id, user.id, "model_object", document.model_object_id) == "none":
            continue
        result.append(document_view(document, linked_name, include_content=False))
    return result


@router.post("/{project_id}/documents", status_code=201)
async def create_document(
    project_id: UUID,
    payload: ProjectDocumentCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "editor")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    linked = await require_linked_object(session, project_id, payload.model_object_id, user, "edit")
    document = ProjectDocument(
        project_id=project_id,
        model_object_id=linked.id if linked else None,
        title=payload.title.strip(),
        content=payload.content,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    session.add(document)
    await session.flush()
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="document.created", entity_type="document", entity_id=document.id,
        data={"title": document.title, "model_object_id": str(linked.id) if linked else None},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(document)
    await connections.broadcast(project_id, {
        "type": "document.created",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "document",
        "entityId": str(document.id),
    })
    return document_view(document, linked.name if linked else None, include_content=True)


@router.get("/{project_id}/documents/{document_id}")
async def get_document(
    project_id: UUID,
    document_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user)
    row = (await session.execute(
        select(ProjectDocument, ModelObject.name)
        .outerjoin(ModelObject, ModelObject.id == ProjectDocument.model_object_id)
        .where(
            ProjectDocument.id == document_id,
            ProjectDocument.project_id == project_id,
            ProjectDocument.deleted_at.is_(None),
        )
    )).one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    if row[0].document_kind != "ordinary":
        raise HTTPException(status_code=404, detail="Document not found")
    if row[0].model_object_id:
        await require_content_permission(session, project_id, user, "model_object", row[0].model_object_id, "view")
    return document_view(row[0], row[1], include_content=True)


@router.patch("/{project_id}/documents/{document_id}")
async def update_document(
    project_id: UUID,
    document_id: UUID,
    payload: ProjectDocumentPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "editor")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    document = await session.scalar(
        select(ProjectDocument)
        .where(
            ProjectDocument.id == document_id,
            ProjectDocument.project_id == project_id,
            ProjectDocument.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.document_kind != "ordinary":
        raise HTTPException(status_code=404, detail="Document not found")
    if document.model_object_id:
        await require_content_permission(session, project_id, user, "model_object", document.model_object_id, "edit")

    changed_fields: list[str] = []
    if payload.title is not None:
        document.title = payload.title.strip()
        changed_fields.append("title")
    if payload.content is not None:
        document.content = payload.content
        changed_fields.append("content")
    if "model_object_id" in payload.model_fields_set:
        linked = await require_linked_object(session, project_id, payload.model_object_id, user, "edit")
        document.model_object_id = linked.id if linked else None
        changed_fields.append("model_object_id")
    else:
        linked = await session.get(ModelObject, document.model_object_id) if document.model_object_id else None
    if not changed_fields:
        raise HTTPException(status_code=422, detail="At least one document field is required")

    document.updated_by_id = user.id
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="document.updated", entity_type="document", entity_id=document.id,
        data={"fields": changed_fields},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(document)
    await connections.broadcast(project_id, {
        "type": "document.updated",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "document",
        "entityId": str(document.id),
    })
    return document_view(document, linked.name if linked else None, include_content=True)


@router.delete("/{project_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    project_id: UUID,
    document_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    await require_project_role(session, project_id, user, "editor")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    document = await session.scalar(
        select(ProjectDocument)
        .where(
            ProjectDocument.id == document_id,
            ProjectDocument.project_id == project_id,
            ProjectDocument.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.document_kind != "ordinary":
        raise HTTPException(status_code=404, detail="Document not found")
    if document.model_object_id:
        await require_content_permission(session, project_id, user, "model_object", document.model_object_id, "edit")
    document.deleted_at = datetime.now(timezone.utc)
    document.updated_by_id = user.id
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="document.deleted", entity_type="document", entity_id=document.id,
        data={"title": document.title},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "document.deleted",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "document",
        "entityId": str(document.id),
    })
    return Response(status_code=status.HTTP_204_NO_CONTENT)
