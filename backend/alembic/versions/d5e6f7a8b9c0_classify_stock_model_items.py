"""classify stock canvas objects in the model catalogue

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-08-15 21:40:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, None] = "c4d5e6f7a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _stock_rows(connection):
    metadata = sa.MetaData()
    nodes = sa.Table("canvas_nodes", metadata, autoload_with=connection)
    for row in connection.execute(sa.select(nodes.c.model_object_id, nodes.c.payload)).mappings():
        payload = row["payload"] or {}
        if isinstance(payload, dict) and payload.get("canvasStockItem") is True:
            yield row["model_object_id"], payload


def upgrade() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    model_objects = sa.Table("model_objects", metadata, autoload_with=connection)
    for model_object_id, payload in _stock_rows(connection):
        connection.execute(model_objects.update().where(model_objects.c.id == model_object_id).values(
            object_type="item",
            metadata_values={
                "stock_item_key": payload.get("stockItemKey"),
                "stock_item_category": payload.get("stockItemCategory"),
                "glyph": payload.get("icon"),
            },
        ))


def downgrade() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    model_objects = sa.Table("model_objects", metadata, autoload_with=connection)
    for model_object_id, _payload in _stock_rows(connection):
        connection.execute(model_objects.update().where(model_objects.c.id == model_object_id).values(
            object_type="icon", metadata_values={},
        ))
