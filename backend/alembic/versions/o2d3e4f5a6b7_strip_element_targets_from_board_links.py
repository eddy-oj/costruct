"""strip element targets from board links

Revision ID: o2d3e4f5a6b7
Revises: n1c2d3e4f5a6

Board links once accepted a ``nodeId``. Current rules reject a board link that
names a canvas element, so cards still carrying one could not have their links
re-saved. Readers already ignore the stale target; this removes it from storage
and bumps revisions so open clients and paint caches pick up the change.
"""

import json
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "o2d3e4f5a6b7"
down_revision: Union[str, None] = "n1c2d3e4f5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONTENT_LINKS_KEY = "contentLinks"


def strip_board_link_targets(payload: Any) -> dict[str, Any] | None:
    """Return the payload without element targets on board links, or None when unchanged."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return None
    if not isinstance(payload, dict):
        return None
    links = payload.get(CONTENT_LINKS_KEY)
    if not isinstance(links, list):
        return None
    changed = False
    cleaned: list[Any] = []
    for link in links:
        if isinstance(link, dict) and link.get("kind") == "board" and "nodeId" in link:
            link = {key: value for key, value in link.items() if key != "nodeId"}
            changed = True
        cleaned.append(link)
    if not changed:
        return None
    return {**payload, CONTENT_LINKS_KEY: cleaned}


nodes = sa.table(
    "canvas_nodes",
    sa.column("id", sa.String),
    sa.column("board_id", sa.String),
    sa.column("payload", sa.JSON),
    sa.column("revision", sa.Integer),
)
boards = sa.table("boards", sa.column("id", sa.String), sa.column("revision", sa.Integer))


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(nodes.c.id, nodes.c.board_id, nodes.c.payload).where(
            sa.cast(nodes.c.payload, sa.Text).like('%"nodeId"%')
        )
    ).all()
    touched_boards: set[str] = set()
    for node_id, board_id, payload in rows:
        cleaned = strip_board_link_targets(payload)
        if cleaned is None:
            continue
        bind.execute(
            nodes.update()
            .where(nodes.c.id == node_id)
            .values(payload=cleaned, revision=nodes.c.revision + 1)
        )
        touched_boards.add(board_id)
    for board_id in touched_boards:
        bind.execute(boards.update().where(boards.c.id == board_id).values(revision=boards.c.revision + 1))


def downgrade() -> None:
    # The removed targets were invalid under current rules; nothing to restore.
    pass
