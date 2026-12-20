from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from ..schemas import BoardGuideReference
from .common import StrictDomainModel, clean_text, normalize_multiline


class BoardGuideCreate(StrictDomainModel):
    board_id: UUID
    expected_board_revision: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=600)
    content: str = Field(default="", max_length=30_000)
    references: list[BoardGuideReference] = Field(default_factory=list, max_length=20)

    @field_validator("title", "summary")
    @classmethod
    def clean_short_text(cls, value: str) -> str:
        return clean_text(value, label="board guide text", max_length=600)

    @field_validator("content")
    @classmethod
    def clean_content(cls, value: str) -> str:
        return normalize_multiline(value, label="board guide content", max_length=30_000)


class BoardGuideRevise(BoardGuideCreate):
    guide_id: UUID
    expected_guide_revision: int = Field(ge=1)


BoardGuideOperation = Literal["create", "revise"]
