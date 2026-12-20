"""add persistent combined timeline views

Revision ID: q1b2c3d4e5f6
Revises: 9d4b6f8a0c2e
"""

import json
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "q1b2c3d4e5f6"
down_revision: Union[str, None] = "9d4b6f8a0c2e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "combined_timeline_views",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("canvas_node_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("working_timeline_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('live', 'copy')", name="combined_timeline_view_mode"),
        sa.ForeignKeyConstraint(["board_id"], ["boards.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["canvas_node_id"], ["canvas_nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["working_timeline_id"], ["timelines.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canvas_node_id", name="uq_combined_timeline_views_canvas_node"),
    )
    op.create_index(op.f("ix_combined_timeline_views_board_id"), "combined_timeline_views", ["board_id"])
    op.create_index(op.f("ix_combined_timeline_views_canvas_node_id"), "combined_timeline_views", ["canvas_node_id"])
    op.create_index(op.f("ix_combined_timeline_views_project_id"), "combined_timeline_views", ["project_id"])
    op.create_index(op.f("ix_combined_timeline_views_working_timeline_id"), "combined_timeline_views", ["working_timeline_id"])

    op.create_table(
        "combined_timeline_sources",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("view_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("timeline_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("timeline_name", sa.String(length=200), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["timeline_id"], ["timelines.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["view_id"], ["combined_timeline_views.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("view_id", "sort_order", name="uq_combined_timeline_sources_view_sort"),
        sa.UniqueConstraint("view_id", "timeline_id", name="uq_combined_timeline_sources_view_timeline"),
    )
    op.create_index(op.f("ix_combined_timeline_sources_timeline_id"), "combined_timeline_sources", ["timeline_id"])
    op.create_index(op.f("ix_combined_timeline_sources_view_id"), "combined_timeline_sources", ["view_id"])

    op.create_table(
        "combined_timeline_activity_links",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("view_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("source_timeline_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("source_timeline_task_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("copy_timeline_task_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("source_timeline_name", sa.String(length=200), nullable=False),
        sa.Column("source_lane_label", sa.String(length=200), nullable=False),
        sa.Column("source_task_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["copy_timeline_task_id"], ["timeline_tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_timeline_id"], ["timelines.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_timeline_task_id"], ["timeline_tasks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["view_id"], ["combined_timeline_views.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("view_id", "copy_timeline_task_id", name="uq_combined_timeline_links_view_copy_task"),
        sa.UniqueConstraint("view_id", "source_timeline_task_id", name="uq_combined_timeline_links_view_source_task"),
    )
    op.create_index(op.f("ix_combined_timeline_activity_links_copy_timeline_task_id"), "combined_timeline_activity_links", ["copy_timeline_task_id"])
    op.create_index(op.f("ix_combined_timeline_activity_links_source_timeline_id"), "combined_timeline_activity_links", ["source_timeline_id"])
    op.create_index(op.f("ix_combined_timeline_activity_links_source_timeline_task_id"), "combined_timeline_activity_links", ["source_timeline_task_id"])
    op.create_index(op.f("ix_combined_timeline_activity_links_view_id"), "combined_timeline_activity_links", ["view_id"])

    bind = op.get_bind()
    view_table = sa.table(
        "combined_timeline_views",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("project_id", sa.Uuid(native_uuid=False)),
        sa.column("board_id", sa.Uuid(native_uuid=False)),
        sa.column("canvas_node_id", sa.Uuid(native_uuid=False)),
        sa.column("name", sa.String()),
        sa.column("mode", sa.String()),
        sa.column("working_timeline_id", sa.Uuid(native_uuid=False)),
        sa.column("revision", sa.Integer()),
    )
    source_table = sa.table(
        "combined_timeline_sources",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("view_id", sa.Uuid(native_uuid=False)),
        sa.column("timeline_id", sa.Uuid(native_uuid=False)),
        sa.column("timeline_name", sa.String()),
        sa.column("sort_order", sa.Integer()),
    )
    canvas_table = sa.table(
        "canvas_nodes",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("payload", sa.JSON()),
    )
    existing = bind.execute(sa.text(
        "SELECT n.id, n.board_id, b.project_id, n.label, n.payload "
        "FROM canvas_nodes n JOIN boards b ON b.id = n.board_id "
        "WHERE n.node_type = 'combinedTimelineView' AND n.deleted_at IS NULL"
    )).mappings()
    for row in existing:
        payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"] or "{}")
        label = row["label"] if isinstance(row["label"], dict) else json.loads(row["label"] or "{}")
        source_ids = list(dict.fromkeys(
            value for value in payload.get("combinedTimelineIds", []) if isinstance(value, str) and value
        ))
        view_id = uuid.uuid4()
        bind.execute(view_table.insert().values(
            id=view_id,
            project_id=row["project_id"],
            board_id=row["board_id"],
            canvas_node_id=row["id"],
            name=str(label.get("text") or "Combined timeline")[:200],
            mode="live",
            working_timeline_id=None,
            revision=0,
        ))
        for index, timeline_id in enumerate(source_ids):
            timeline = bind.execute(
                sa.text("SELECT id, name FROM timelines WHERE id = :timeline_id AND deleted_at IS NULL"),
                {"timeline_id": timeline_id.replace("-", "") if bind.dialect.name == "sqlite" else timeline_id},
            ).mappings().first()
            if not timeline:
                continue
            bind.execute(source_table.insert().values(
                id=uuid.uuid4(), view_id=view_id, timeline_id=timeline["id"],
                timeline_name=timeline["name"], sort_order=index,
            ))
        bind.execute(canvas_table.update().where(canvas_table.c.id == row["id"]).values(payload={
            **payload,
            "combinedViewId": str(view_id),
            "viewVersion": 2,
            "mode": "live",
        }))


def downgrade() -> None:
    op.drop_table("combined_timeline_activity_links")
    op.drop_table("combined_timeline_sources")
    op.drop_table("combined_timeline_views")
