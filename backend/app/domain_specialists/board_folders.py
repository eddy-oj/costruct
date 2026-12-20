from __future__ import annotations

from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .common import DomainValidationError, StrictDomainModel, clean_text


class BoardFolderSpec(StrictDomainModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
    name: str = Field(min_length=1, max_length=200)
    existing_folder_id: UUID | None = None
    parent_key: str | None = Field(default=None, min_length=1, max_length=80)
    sort_order: int = Field(default=0, ge=0, le=1_000_000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="board folder name", max_length=200)


class BoardFolderAssignment(StrictDomainModel):
    board_id: UUID
    folder_key: str | None = Field(default=None, min_length=1, max_length=80)


class OrganizeBoardFolders(StrictDomainModel):
    folders: list[BoardFolderSpec] = Field(min_length=1, max_length=100)
    assignments: list[BoardFolderAssignment] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_structure(self):
        keys = [folder.key.casefold() for folder in self.folders]
        if len(keys) != len(set(keys)):
            raise DomainValidationError("board folder keys must be unique")
        names = [folder.name.casefold() for folder in self.folders]
        if len(names) != len(set(names)):
            raise DomainValidationError("board folder names must be unique")
        known = set(keys)
        parents = {
            folder.key.casefold(): folder.parent_key.casefold() if folder.parent_key else None
            for folder in self.folders
        }
        for key, parent in parents.items():
            if parent is not None and parent not in known:
                raise DomainValidationError(f'board folder "{key}" references a missing parent')
            seen = {key}
            cursor = parent
            while cursor is not None:
                if cursor in seen:
                    raise DomainValidationError("board folder hierarchy must be acyclic")
                seen.add(cursor)
                cursor = parents.get(cursor)
        board_ids = [item.board_id for item in self.assignments]
        if len(board_ids) != len(set(board_ids)):
            raise DomainValidationError("each board may be assigned only once")
        for item in self.assignments:
            if item.folder_key is not None and item.folder_key.casefold() not in known:
                raise DomainValidationError("board assignment references a missing folder key")
        return self
