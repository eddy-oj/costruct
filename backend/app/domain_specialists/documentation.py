from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .common import StrictDomainModel, canonical_json, clean_text, normalize_multiline


MAX_DOCUMENT_CONTENT = 200_000


class DocumentationState(StrictDomainModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=MAX_DOCUMENT_CONTENT)
    model_object_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        return clean_text(value, label="document title", max_length=200)

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        return normalize_multiline(value, label="document content", max_length=MAX_DOCUMENT_CONTENT)


class DocumentationCreate(DocumentationState):
    project_id: UUID


class DocumentationPatch(StrictDomainModel):
    document_id: UUID
    expected_updated_at: datetime | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=MAX_DOCUMENT_CONTENT)
    content_mode: Literal["replace", "append"] = "replace"
    model_object_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="document title", max_length=200)

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str | None) -> str | None:
        return None if value is None else normalize_multiline(
            value,
            label="document content",
            max_length=MAX_DOCUMENT_CONTENT,
        )

    @model_validator(mode="after")
    def valid_patch(self):
        mutable = {"title", "content", "model_object_id"}
        if not (mutable & self.model_fields_set):
            raise ValueError("at least one document field is required")
        if self.content_mode == "append" and "content" not in self.model_fields_set:
            raise ValueError("append mode requires content")
        return self


class DocumentationDelete(StrictDomainModel):
    document_id: UUID
    expected_updated_at: datetime
    confirmed_user_intent: Literal["delete_document"]
    confirm_delete: Literal[True]
    deletion_reason: str = Field(min_length=3, max_length=1000)

    @field_validator("deletion_reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        return clean_text(value, label="document deletion reason", max_length=1000)


def _append_document_content(current: str, addition: str) -> str:
    if not current:
        return addition
    if not addition:
        return current
    return f"{current.rstrip()}\n\n{addition.lstrip()}"


def apply_documentation_patch(current: DocumentationState, patch: DocumentationPatch) -> DocumentationState:
    values = current.model_dump()
    if "title" in patch.model_fields_set:
        values["title"] = patch.title
    if "content" in patch.model_fields_set:
        values["content"] = (
            _append_document_content(current.content, patch.content or "")
            if patch.content_mode == "append"
            else patch.content
        )
    if "model_object_id" in patch.model_fields_set:
        values["model_object_id"] = patch.model_object_id
    return DocumentationState.model_validate(values)


def serialize_documentation(state: DocumentationState | DocumentationCreate) -> str:
    return canonical_json(DocumentationState.model_validate(state.model_dump(exclude={"project_id"})))
