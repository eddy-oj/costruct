from __future__ import annotations

from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .common import DomainValidationError, StrictDomainModel, clean_text


class ItemFolderSpec(StrictDomainModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    name: str = Field(min_length=1, max_length=200)
    existing_folder_id: UUID | None = None
    parent_key: str | None = Field(default=None, min_length=1, max_length=80)
    sort_order: int = Field(default=0, ge=0, le=1_000_000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="item folder name", max_length=200)


class ItemFolderAssignment(StrictDomainModel):
    item_id: UUID
    folder_key: str | None = Field(default=None, min_length=1, max_length=80)


class OrganizeItemFolders(StrictDomainModel):
    folders: list[ItemFolderSpec] = Field(min_length=1, max_length=100)
    assignments: list[ItemFolderAssignment] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_structure(self):
        keys = [folder.key.casefold() for folder in self.folders]
        if len(keys) != len(set(keys)):
            raise DomainValidationError("item folder keys must be unique")
        names = [folder.name.casefold() for folder in self.folders]
        if len(names) != len(set(names)):
            raise DomainValidationError("item folder names must be unique")
        existing_ids = [folder.existing_folder_id for folder in self.folders if folder.existing_folder_id]
        if len(existing_ids) != len(set(existing_ids)):
            raise DomainValidationError("an existing item folder may be referenced only once")
        known = set(keys)
        parents = {
            folder.key.casefold(): folder.parent_key.casefold() if folder.parent_key else None
            for folder in self.folders
        }
        for key, parent in parents.items():
            if parent is not None and parent not in known:
                raise DomainValidationError(f'item folder "{key}" references a missing parent')
            seen = {key}
            cursor = parent
            while cursor is not None:
                if cursor in seen:
                    raise DomainValidationError("item folder hierarchy must be acyclic")
                seen.add(cursor)
                cursor = parents.get(cursor)
        item_ids = [assignment.item_id for assignment in self.assignments]
        if len(item_ids) != len(set(item_ids)):
            raise DomainValidationError("each item may be assigned only once")
        for assignment in self.assignments:
            if assignment.folder_key is not None and assignment.folder_key.casefold() not in known:
                raise DomainValidationError("item assignment references a missing folder key")
        return self
