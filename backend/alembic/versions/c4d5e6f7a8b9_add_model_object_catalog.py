"""add canonical model object catalogue

Revision ID: c4d5e6f7a8b9
Revises: a9c1f2e3d4b5
Create Date: 2026-08-15 12:00:00.000000
"""

from datetime import datetime, timezone
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision: str = "c4d5e6f7a8b9"
down_revision: Union[str, None] = "a9c1f2e3d4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "model_objects",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("object_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("metadata_values", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["board_id"], ["boards.id"], name=op.f("fk_model_objects_board_id_boards"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name=op.f("fk_model_objects_project_id_projects"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_objects")),
    )
    op.create_index(op.f("ix_model_objects_board_id"), "model_objects", ["board_id"], unique=False)
    op.create_index(op.f("ix_model_objects_deleted_at"), "model_objects", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_model_objects_object_type"), "model_objects", ["object_type"], unique=False)
    op.create_index(op.f("ix_model_objects_project_id"), "model_objects", ["project_id"], unique=False)

    for table_name in ("canvas_nodes", "canvas_edges", "timelines", "tasks"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.add_column(sa.Column("model_object_id", sa.Uuid(native_uuid=False), nullable=True))

    connection = op.get_bind()
    metadata = sa.MetaData()
    model_objects = sa.Table("model_objects", metadata, autoload_with=connection)
    boards = sa.Table("boards", metadata, autoload_with=connection)
    nodes = sa.Table("canvas_nodes", metadata, autoload_with=connection)
    edges = sa.Table("canvas_edges", metadata, autoload_with=connection)
    timelines = sa.Table("timelines", metadata, autoload_with=connection)
    placements = sa.Table("timeline_placements", metadata, autoload_with=connection)
    tasks = sa.Table("tasks", metadata, autoload_with=connection)
    now = datetime.now(timezone.utc)

    board_projects = dict(connection.execute(sa.select(boards.c.id, boards.c.project_id)).all())
    placement_boards = dict(connection.execute(sa.select(placements.c.timeline_id, placements.c.board_id)).all())
    placement_nodes = dict(connection.execute(sa.select(placements.c.canvas_node_id, placements.c.timeline_id)).all())
    timeline_objects: dict[object, object] = {}

    def add_object(project_id, object_type: str, name: str, board_id=None):
        # Reflected SQLite CHAR columns do not retain SQLAlchemy's UUID bind
        # processor, so use the same 32-character representation as existing ids.
        object_id = uuid4().hex
        connection.execute(model_objects.insert().values(
            id=object_id, project_id=project_id, board_id=board_id,
            object_type=object_type, name=(name.strip() or object_type.replace("_", " ").title())[:300],
            metadata_values={}, created_at=now, updated_at=now, deleted_at=None,
        ))
        return object_id

    for row in connection.execute(sa.select(timelines)).mappings():
        object_id = add_object(row["project_id"], "timeline", row["name"], placement_boards.get(row["id"]))
        timeline_objects[row["id"]] = object_id
        connection.execute(timelines.update().where(timelines.c.id == row["id"]).values(model_object_id=object_id))

    for row in connection.execute(sa.select(tasks)).mappings():
        object_id = add_object(row["project_id"], "activity", row["title"])
        connection.execute(tasks.update().where(tasks.c.id == row["id"]).values(model_object_id=object_id))

    for row in connection.execute(sa.select(nodes)).mappings():
        timeline_id = placement_nodes.get(row["id"])
        label = row["label"] or {}
        name = label.get("text") if isinstance(label, dict) else ""
        object_id = timeline_objects.get(timeline_id) or add_object(
            board_projects[row["board_id"]], row["node_type"], name or row["node_type"], row["board_id"],
        )
        connection.execute(nodes.update().where(nodes.c.id == row["id"]).values(model_object_id=object_id))

    for row in connection.execute(sa.select(edges)).mappings():
        object_type = "arrow" if row["directed"] else "line"
        object_id = add_object(board_projects[row["board_id"]], object_type, row["label"] or object_type, row["board_id"])
        connection.execute(edges.update().where(edges.c.id == row["id"]).values(model_object_id=object_id))

    for table_name in ("canvas_nodes", "canvas_edges", "timelines", "tasks"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column("model_object_id", existing_type=sa.Uuid(native_uuid=False), nullable=False)
            batch_op.create_foreign_key(
                f"fk_{table_name}_model_object_id_model_objects",
                "model_objects", ["model_object_id"], ["id"], ondelete="CASCADE",
            )
            batch_op.create_index(f"ix_{table_name}_model_object_id", ["model_object_id"], unique=False)


def downgrade() -> None:
    for table_name in ("tasks", "timelines", "canvas_edges", "canvas_nodes"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_index(f"ix_{table_name}_model_object_id")
            batch_op.drop_constraint(f"fk_{table_name}_model_object_id_model_objects", type_="foreignkey")
            batch_op.drop_column("model_object_id")
    op.drop_index(op.f("ix_model_objects_project_id"), table_name="model_objects")
    op.drop_index(op.f("ix_model_objects_object_type"), table_name="model_objects")
    op.drop_index(op.f("ix_model_objects_deleted_at"), table_name="model_objects")
    op.drop_index(op.f("ix_model_objects_board_id"), table_name="model_objects")
    op.drop_table("model_objects")
