from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import ModelObject, Project
from .serialization import model_dict

AESTHETIC_MODEL_OBJECT_TYPES = (
    "line", "arrow",
    "rect", "circle", "text", "code", "container", "image", "icon", "ink", "combinedTimelineView",
)


def display_name(object_type: str, value: Any = None) -> str:
    text = str(value or "").strip()
    if text:
        return text.splitlines()[0][:300]
    return object_type.replace("_", " ").title()


def model_object_view(item: ModelObject) -> dict[str, Any]:
    return model_dict(
        item,
        "id",
        "project_id",
        "folder_id",
        "object_type",
        "name",
        "metadata_values",
        "created_at",
        "updated_at",
    )


async def unique_model_object_name(
    session: AsyncSession,
    *,
    project_id: UUID,
    object_type: str,
    name: Any = None,
    exclude_model_object_id: UUID | None = None,
) -> str:
    """Choose a project-unique catalogue name for a newly-created object."""
    requested_name = display_name(object_type, name)
    # DBML tables are canonical only inside their owning database container.
    # Their schema-qualified names may legitimately repeat in another database.
    if object_type in AESTHETIC_MODEL_OBJECT_TYPES or object_type in {"dbmlTable", "dbmlTableGroup"}:
        return requested_name

    # Serialize catalogue-name allocation per project so concurrent creators do
    # not both choose the same available suffix.
    await session.execute(
        select(Project.id).where(Project.id == project_id).with_for_update()
    )
    existing_names = {
        existing_name.casefold()
        for existing_name in await session.scalars(
            select(ModelObject.name).where(
                ModelObject.project_id == project_id,
                ModelObject.deleted_at.is_(None),
                ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
                *(
                    (ModelObject.id != exclude_model_object_id,)
                    if exclude_model_object_id is not None
                    else ()
                ),
            )
        )
    }
    if requested_name.casefold() not in existing_names:
        return requested_name

    suffix_number = 1
    while True:
        suffix = f" ({suffix_number})"
        candidate = f"{requested_name[:300 - len(suffix)].rstrip()}{suffix}"
        if candidate.casefold() not in existing_names:
            return candidate
        suffix_number += 1


class ProjectModelObjectNames:
    """A transaction-local name index; the caller keeps the project lock."""
    def __init__(self, rows):
        from collections import Counter
        self.names = {key:name.casefold() for key,name in rows}
        self.counts = Counter(self.names.values())

    def available(self, object_type, name=None, exclude_model_object_id=None):
        requested = display_name(object_type, name)
        if object_type in AESTHETIC_MODEL_OBJECT_TYPES or object_type in {"dbmlTable", "dbmlTableGroup"}:
            return requested
        excluded = self.names.get(exclude_model_object_id)
        def occupied(candidate):
            folded = candidate.casefold()
            return self.counts[folded] > int(excluded == folded)
        if not occupied(requested):
            return requested
        suffix_number = 1
        while True:
            suffix = f" ({suffix_number})"
            candidate = f"{requested[:300-len(suffix)].rstrip()}{suffix}"
            if not occupied(candidate):
                return candidate
            suffix_number += 1

    def rename(self, model_object_id, object_type, name):
        chosen = self.available(object_type, name, model_object_id)
        previous = self.names.get(model_object_id)
        if previous is not None:
            self.counts[previous] -= 1
        if object_type in AESTHETIC_MODEL_OBJECT_TYPES:
            self.names.pop(model_object_id,None)
            return chosen
        self.names[model_object_id] = chosen.casefold()
        self.counts[chosen.casefold()] += 1
        return chosen


async def load_project_model_object_names(session: AsyncSession, *, project_id: UUID) -> ProjectModelObjectNames:
    # Match the single-name allocator's lock and global catalogue scope. This
    # index is local to one compiler/writer call, never a cross-request cache.
    await session.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    rows = (await session.execute(select(ModelObject.id, ModelObject.name).where(
        ModelObject.project_id == project_id, ModelObject.deleted_at.is_(None),
        ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
    ))).all()
    return ProjectModelObjectNames(rows)


async def create_model_object(
    session: AsyncSession,
    *,
    project_id: UUID,
    object_type: str,
    name: Any = None,
    metadata_values: dict[str, Any] | None = None,
) -> ModelObject:
    unique_name = await unique_model_object_name(
        session,
        project_id=project_id,
        object_type=object_type,
        name=name,
    )
    item = ModelObject(
        project_id=project_id,
        object_type=object_type,
        name=unique_name,
        metadata_values=metadata_values or {},
    )
    session.add(item)
    await session.flush()
    return item
