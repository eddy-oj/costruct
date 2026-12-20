"""Convert painted presentation statuses into real canvas badges.

Revision ID: h6d7e8f9a0b1
Revises: g5c6d7e8f9a0
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa
from alembic import op


revision = "h6d7e8f9a0b1"
down_revision = "g5c6d7e8f9a0"
branch_labels = None
depends_on = None

MARKER_KEY = "_costruct_mcp_architecture"
SOURCE_LABEL = "presentation-status"


def _tables():
    nodes = sa.table(
        "canvas_nodes",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("board_id", sa.Uuid(native_uuid=False)),
        sa.column("model_object_id", sa.Uuid(native_uuid=False)),
        sa.column("source_model_object_id", sa.Uuid(native_uuid=False)),
        sa.column("node_type", sa.String()),
        sa.column("x", sa.Float()),
        sa.column("y", sa.Float()),
        sa.column("width", sa.Float()),
        sa.column("height", sa.Float()),
        sa.column("style", sa.JSON()),
        sa.column("label", sa.JSON()),
        sa.column("layer_index", sa.Integer()),
        sa.column("lift", sa.Integer()),
        sa.column("parent_node_id", sa.Uuid(native_uuid=False)),
        sa.column("locked", sa.Boolean()),
        sa.column("hidden", sa.Boolean()),
        sa.column("payload", sa.JSON()),
        sa.column("editor_source", sa.Text()),
        sa.column("sort_order", sa.Integer()),
        sa.column("revision", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        sa.column("deleted_at", sa.DateTime(timezone=True)),
    )
    boards = sa.table(
        "boards",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("revision", sa.Integer()),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    return nodes, boards


def _colour(value: Any, fallback: str) -> str:
    text = str(value or "").strip().lower()
    return text if len(text) == 7 and text.startswith("#") else fallback


def _placement(value: Any) -> str:
    text = str(value or "")
    return text if text in {"top-left", "top-right", "bottom-left", "bottom-right"} else "bottom-left"


def _badge_values(parent: dict[str, Any], status: dict[str, Any], override: Any, badge_id: uuid.UUID, now: datetime) -> dict[str, Any]:
    label = str(status.get("label") or "").strip()[:40]
    font_size = max(14, min(24, int(status.get("fontSize") or 14)))
    placement = _placement(status.get("placement"))
    links = parent["payload"].get("contentLinks")
    link_reserve = 86 if isinstance(links, list) and links else 16
    available_width = max(24.0, float(parent["width"]) - link_reserve)
    width = min(available_width, max(48.0, len(label) * font_size * 0.62 + 18))
    height = max(22.0, font_size + 14.0)
    right_inset = 86 if placement == "bottom-right" and link_reserve == 86 else 8
    x = (
        float(parent["x"]) + max(5.0, float(parent["width"]) - width - right_inset)
        if placement.endswith("right")
        else float(parent["x"]) + 8
    )
    y = (
        float(parent["y"]) + 8
        if placement.startswith("top")
        else float(parent["y"]) + max(5.0, float(parent["height"]) - height - 8)
    )
    managed = status.get("source") == "derived" or isinstance(parent["payload"].get("scenarioProcess"), dict)
    badge_meta: dict[str, Any] = {
        "version": 1,
        "source": "managed" if managed else "manual",
        "anchor": placement,
        "migratedFromPresentationStatus": True,
        "legacyStatus": status,
    }
    if override is not None:
        badge_meta["legacyOverride"] = override
    if managed:
        badge_meta["sourceLabel"] = SOURCE_LABEL
        badge_meta["managedAppearance"] = {
            "style": {
                "fill": _colour(status.get("fill"), "#52606d"),
                "stroke": _colour(status.get("stroke"), "#66717f"),
                "textColor": _colour(status.get("textColor"), "#ffffff"),
                "cornerRadius": "pill",
            },
            "label": {"fontSize": font_size},
            "width": width,
            "height": height,
            "anchor": placement,
        }
    payload: dict[str, Any] = {
        "parentRelation": "visual_attachment",
        "attachmentRole": "badge",
        "badge": badge_meta,
    }
    marker = parent["payload"].get(MARKER_KEY)
    if isinstance(marker, dict) and marker.get("architectureKey"):
        payload[MARKER_KEY] = {
            "version": marker.get("version", 1),
            "architectureKey": marker["architectureKey"],
            "kind": "node",
            "externalKey": f"status.{str(parent['id']).replace('-', '')}",
        }
    return {
        "id": badge_id,
        "board_id": parent["board_id"],
        "model_object_id": None,
        "source_model_object_id": None,
        "node_type": "rect",
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "style": {
            "fill": _colour(status.get("fill"), "#52606d"),
            "fillOpacity": 1,
            "stroke": _colour(status.get("stroke"), "#66717f"),
            "strokeOpacity": 1,
            "strokeWidth": 1.2,
            "textColor": _colour(status.get("textColor"), "#ffffff"),
            "textOpacity": 1,
            "cornerRadius": "pill",
        },
        "label": {
            "text": label,
            "anchor": "inside",
            "fontSize": font_size,
            "wrapText": False,
            "textAlign": "center",
            "verticalAlign": "middle",
        },
        "layer_index": parent["layer_index"],
        "lift": max(1, int(parent["lift"] or 0) + 1),
        "parent_node_id": parent["id"],
        "locked": False,
        "hidden": False,
        "payload": payload,
        "editor_source": None,
        "sort_order": int(parent["sort_order"] or 0) + 1,
        "revision": 1,
        "created_at": now,
        "updated_at": now,
        "deleted_at": None,
    }


def upgrade() -> None:
    nodes, boards = _tables()
    connection = op.get_bind()
    rows = [dict(row) for row in connection.execute(sa.select(nodes)).mappings()]
    existing = {
        row["parent_node_id"]
        for row in rows
        if row["deleted_at"] is None
        and isinstance(row["payload"], dict)
        and isinstance(row["payload"].get("badge"), dict)
        and row["payload"]["badge"].get("sourceLabel") == SOURCE_LABEL
    }
    affected_boards: set[Any] = set()
    now = datetime.now(timezone.utc)
    for parent in rows:
        payload = parent["payload"] if isinstance(parent["payload"], dict) else {}
        status = payload.get("presentationStatus")
        if parent["deleted_at"] is not None or parent["id"] in existing or not isinstance(status, dict):
            continue
        if not str(status.get("label") or "").strip():
            continue
        next_payload = dict(payload)
        override = next_payload.pop("presentationStatusOverride", None)
        next_payload.pop("presentationStatus", None)
        badge_id = uuid.uuid4()
        connection.execute(nodes.insert().values(**_badge_values(parent, status, override, badge_id, now)))
        connection.execute(
            nodes.update().where(nodes.c.id == parent["id"]).values(
                payload=next_payload,
                revision=int(parent["revision"] or 0) + 1,
                updated_at=now,
            )
        )
        affected_boards.add(parent["board_id"])
    for board_id in affected_boards:
        connection.execute(
            boards.update().where(boards.c.id == board_id).values(
                revision=boards.c.revision + 1,
                updated_at=now,
            )
        )


def downgrade() -> None:
    nodes, boards = _tables()
    connection = op.get_bind()
    rows = [dict(row) for row in connection.execute(sa.select(nodes)).mappings()]
    by_id = {row["id"]: row for row in rows}
    affected_boards: set[Any] = set()
    now = datetime.now(timezone.utc)
    for badge in rows:
        payload = badge["payload"] if isinstance(badge["payload"], dict) else {}
        meta = payload.get("badge") if isinstance(payload.get("badge"), dict) else {}
        if badge["deleted_at"] is not None or meta.get("migratedFromPresentationStatus") is not True:
            continue
        parent = by_id.get(badge["parent_node_id"])
        if not parent:
            continue
        parent_payload = dict(parent["payload"] or {})
        parent_payload["presentationStatus"] = meta.get("legacyStatus") or {
            "label": str((badge["label"] or {}).get("text") or ""),
            "fill": (badge["style"] or {}).get("fill", "#52606d"),
            "stroke": (badge["style"] or {}).get("stroke", "#66717f"),
            "textColor": (badge["style"] or {}).get("textColor", "#ffffff"),
            "fontSize": (badge["label"] or {}).get("fontSize", 14),
            "placement": meta.get("anchor", "bottom-left"),
        }
        if "legacyOverride" in meta:
            parent_payload["presentationStatusOverride"] = meta["legacyOverride"]
        connection.execute(
            nodes.update().where(nodes.c.id == parent["id"]).values(
                payload=parent_payload,
                revision=int(parent["revision"] or 0) + 1,
                updated_at=now,
            )
        )
        connection.execute(nodes.delete().where(nodes.c.id == badge["id"]))
        affected_boards.add(parent["board_id"])
    for board_id in affected_boards:
        connection.execute(
            boards.update().where(boards.c.id == board_id).values(
                revision=boards.c.revision + 1,
                updated_at=now,
            )
        )
