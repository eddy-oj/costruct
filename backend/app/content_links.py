from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .content_access import effective_permission
from .models import Board, CanvasNode

CONTENT_LINKS_KEY = "contentLinks"
MAX_CONTENT_LINKS = 8


def _uuid_text(value: Any, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a UUID") from None


def canonicalize_content_links(value: Any) -> list[dict[str, Any]]:
    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise ValueError("contentLinks must be an array")
    if len(value) > MAX_CONTENT_LINKS:
        raise ValueError(f"An element can have at most {MAX_CONTENT_LINKS} links")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, dict):
            raise ValueError("Each content link must be an object")
        link_id = _uuid_text(raw.get("id"), "contentLinks.id")
        if link_id in seen:
            raise ValueError("contentLinks ids must be unique")
        seen.add(link_id)
        kind = str(raw.get("kind") or "")
        if kind not in {"board", "process", "url"}:
            raise ValueError("contentLinks.kind must be board, process, or url")
        label = str(raw.get("label") or "").strip()
        if len(label) > 200:
            raise ValueError("contentLinks.label must be at most 200 characters")
        if kind == "url":
            url = str(raw.get("url") or "").strip()
            parsed = urlsplit(url)
            if len(url) > 2048 or parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None or any(ord(character) < 32 for character in url):
                raise ValueError("Web links must use HTTP or HTTPS and cannot contain embedded credentials")
            result.append({"id": link_id, "label": label or parsed.hostname, "kind": kind, "url": url})
            continue
        board_id = _uuid_text(raw.get("boardId"), "contentLinks.boardId")
        item = {"id": link_id, "label": label or ("Linked process" if kind == "process" else "Linked board"), "kind": kind, "boardId": board_id}
        node_id = raw.get("nodeId")
        if kind == "process":
            if node_id in (None, ""):
                raise ValueError("Process links must identify a BPMN process root")
            item["nodeId"] = _uuid_text(node_id, "contentLinks.nodeId")
        elif node_id not in (None, ""):
            raise ValueError("Board links cannot identify a canvas element")
        result.append(item)
    return result


def readable_content_links(value: Any) -> list[dict[str, Any]]:
    """Read stored links one at a time, keeping every link that is still usable.

    Writes stay strict (see canonicalize_content_links). Stored data can predate a
    rule, so reading never lets one bad entry hide the rest of a node's links: a
    board link saved with an element target keeps working without that target,
    and any other unreadable entry is skipped. The next save of the node's links
    writes the canonical list back.
    """
    if not isinstance(value, list):
        return []
    links: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in value:
        candidate = raw
        if isinstance(raw, dict) and raw.get("kind") == "board" and raw.get("nodeId") not in (None, ""):
            candidate = {key: item for key, item in raw.items() if key != "nodeId"}
        try:
            link = canonicalize_content_links([candidate])[0]
        except ValueError:
            continue
        if link["id"] in seen:
            continue
        seen.add(link["id"])
        links.append(link)
        if len(links) == MAX_CONTENT_LINKS:
            break
    return links


async def validate_content_link_targets(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID | None,
    links: list[dict[str, Any]],
    boards_by_id: dict[UUID, Board] | None = None,
    nodes_by_id: dict[UUID, CanvasNode] | None = None,
    board_permissions: dict[UUID, str] | None = None,
) -> None:
    for link in links:
        if link["kind"] == "url":
            continue
        board_id = UUID(link["boardId"])
        board = (
            boards_by_id.get(board_id)
            if boards_by_id is not None
            else await session.get(Board, board_id)
        )
        if board is None or board.deleted_at is not None or board.project_id != project_id:
            raise ValueError("A linked board was not found in this project")
        if user_id is not None:
            permission = (
                board_permissions.get(board.id, "none")
                if board_permissions is not None
                else await effective_permission(
                    session, project_id, user_id, "board", board.id,
                )
            )
            if permission == "none":
                raise ValueError("A linked board is unavailable")
        if link.get("nodeId"):
            node_id = UUID(link["nodeId"])
            node = (
                nodes_by_id.get(node_id)
                if nodes_by_id is not None
                else await session.get(CanvasNode, node_id)
            )
            if node is None or node.deleted_at is not None or node.board_id != board.id:
                raise ValueError("A linked canvas element was not found on the target board")
            if link["kind"] == "process" and (
                node.node_type != "bpmnContainer"
                or not isinstance(node.payload, dict)
                or node.payload.get("bpmn_kind") != "container"
            ):
                raise ValueError("A process link must target a BPMN process root")


async def visible_content_links(session: AsyncSession, *, project_id: UUID, user_id: UUID | None, value: Any) -> list[dict[str, Any]]:
    links = readable_content_links(value)
    visible: list[dict[str, Any]] = []
    for link in links:
        if link["kind"] == "url":
            visible.append(link)
            continue
        if link["kind"] == "process" and link.get("nodeId"):
            node = await session.get(CanvasNode, UUID(link["nodeId"]))
            if (
                node is None
                or node.deleted_at is not None
                or node.node_type != "bpmnContainer"
                or not isinstance(node.payload, dict)
                or node.payload.get("bpmn_kind") != "container"
            ):
                continue
            board = await session.get(Board, node.board_id)
            if board is None or board.deleted_at is not None or board.project_id != project_id:
                continue
            if user_id is not None and await effective_permission(
                session, project_id, user_id, "board", board.id
            ) == "none":
                continue
            # Process links follow the stable root-container identity when a
            # specialist operation relocates that process to another board.
            visible.append({**link, "boardId": str(board.id)})
            continue
        board = await session.get(Board, UUID(link["boardId"]))
        if board is None or board.deleted_at is not None or board.project_id != project_id:
            continue
        if user_id is not None and await effective_permission(session, project_id, user_id, "board", board.id) == "none":
            continue
        if link.get("nodeId"):
            node = await session.get(CanvasNode, UUID(link["nodeId"]))
            if node is None or node.deleted_at is not None or node.board_id != board.id:
                continue
        visible.append(link)
    return visible
