from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select

from .board_guide_sections import guide_sections, matched_guide_sections
from .content_access import effective_permission
from .database import SessionLocal
from .models import Board, ProjectDocument, User
from .routers.board_guides import guide_view


async def read_board_guide(
    project_id: UUID,
    board_id: str,
    user_id: UUID,
    *,
    query: str = "",
    include_full: bool = False,
) -> dict[str, Any]:
    try:
        parsed_board_id = UUID(board_id)
    except ValueError as error:
        raise ValueError("board_id must be a valid UUID") from error
    async with SessionLocal() as session:
        user = await session.get(User, user_id)
        board = await session.scalar(select(Board).where(
            Board.id == parsed_board_id,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ))
        if (
            user is None
            or board is None
            or await effective_permission(
                session, project_id, user_id, "board", parsed_board_id
            ) == "none"
        ):
            return {"boardId": board_id, "found": False}
        guide = await session.scalar(select(ProjectDocument).where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.board_id == parsed_board_id,
            ProjectDocument.document_kind == "board_guide",
            ProjectDocument.deleted_at.is_(None),
        ))
        if guide is None:
            return {"boardId": board_id, "found": False}
        view = await guide_view(session, guide, board, user, include_content=False)
        candidates = (
            guide_sections(guide.content or "")
            if include_full else
            matched_guide_sections(guide.content or "", query, limit=3)
        )
        remaining = 30_000 if include_full else max(0, 8_000 - len(guide.summary or ""))
        citation_base = f"guide:{guide.id}:r{guide.revision}:{guide.content_digest}"
        sections: list[dict[str, str]] = []
        for section_id, heading, body in candidates:
            if remaining <= 0:
                break
            block = f"## {heading}\n{body}".strip()[:remaining]
            remaining -= len(block)
            slug = re.sub(r"[^a-z0-9]+", "-", heading.casefold()).strip("-")[:60] or "section"
            sections.append({
                "id": section_id,
                "heading": heading,
                "content": block,
                "citation": f"{citation_base}:section:{section_id}:title:{slug}",
            })
        return {
            "boardId": board_id,
            "found": True,
            "guide": {
                key: view[key]
                for key in (
                    "id", "title", "summary", "revision", "content_digest",
                    "source_board_revision", "current_board_revision", "freshness",
                    "references", "updated_at",
                )
            },
            "summaryCitation": f"{citation_base}:section:summary:title:summary",
            "sections": sections,
            "fullGuide": include_full,
        }
