from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.content_links import (
    MAX_CONTENT_LINKS,
    canonicalize_content_links,
    validate_content_link_targets,
)


def test_canonicalizes_internal_and_web_links() -> None:
    board_id = uuid4()
    node_id = uuid4()
    links = canonicalize_content_links([
        {
            "id": str(uuid4()),
            "kind": "process",
            "label": "  Fulfil order  ",
            "boardId": str(board_id),
            "nodeId": str(node_id),
            "ignored": True,
        },
        {
            "id": str(uuid4()),
            "kind": "url",
            "label": "",
            "url": "https://docs.example.com/runbook?q=1",
        },
    ])

    assert links[0] == {
        "id": links[0]["id"],
        "kind": "process",
        "label": "Fulfil order",
        "boardId": str(board_id),
        "nodeId": str(node_id),
    }
    assert links[1]["label"] == "docs.example.com"
    assert links[1]["url"] == "https://docs.example.com/runbook?q=1"


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://user:secret@example.com/private",
        "https://",
    ],
)
def test_rejects_unsafe_web_links(url: str) -> None:
    with pytest.raises(ValueError, match="HTTP or HTTPS"):
        canonicalize_content_links([{
            "id": str(uuid4()), "kind": "url", "label": "Unsafe", "url": url,
        }])


def test_rejects_duplicate_ids_and_too_many_links() -> None:
    link_id = str(uuid4())
    with pytest.raises(ValueError, match="unique"):
        canonicalize_content_links([
            {"id": link_id, "kind": "url", "label": "One", "url": "https://one.example"},
            {"id": link_id, "kind": "url", "label": "Two", "url": "https://two.example"},
        ])
    with pytest.raises(ValueError, match=f"at most {MAX_CONTENT_LINKS}"):
        canonicalize_content_links([
            {"id": str(uuid4()), "kind": "url", "label": str(index), "url": f"https://example.com/{index}"}
            for index in range(MAX_CONTENT_LINKS + 1)
        ])


def test_internal_link_kinds_require_their_exact_target_shape() -> None:
    common = {"id": str(uuid4()), "label": "Destination", "boardId": str(uuid4())}
    with pytest.raises(ValueError, match="BPMN process root"):
        canonicalize_content_links([{**common, "kind": "process"}])
    with pytest.raises(ValueError, match="Board links cannot"):
        canonicalize_content_links([{**common, "kind": "board", "nodeId": str(uuid4())}])


@pytest.mark.asyncio
async def test_process_link_target_must_be_a_bpmn_process_root() -> None:
    project_id, board_id, node_id = uuid4(), uuid4(), uuid4()
    board = SimpleNamespace(id=board_id, project_id=project_id, deleted_at=None)
    node = SimpleNamespace(
        id=node_id,
        board_id=board_id,
        deleted_at=None,
        node_type="rect",
        payload={},
    )
    link = canonicalize_content_links([{
        "id": str(uuid4()),
        "kind": "process",
        "label": "Process",
        "boardId": str(board_id),
        "nodeId": str(node_id),
    }])

    with pytest.raises(ValueError, match="BPMN process root"):
        await validate_content_link_targets(
            SimpleNamespace(),
            project_id=project_id,
            user_id=None,
            links=link,
            boards_by_id={board_id: board},
            nodes_by_id={node_id: node},
        )
