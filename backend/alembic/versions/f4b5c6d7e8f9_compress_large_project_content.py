"""Compress large immutable DBML and BPMN content.

Revision ID: f4b5c6d7e8f9
Revises: e3f4a5b6c7d8
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import orjson
import sqlalchemy as sa
from alembic import op

from app.compressed_types import compress_bytes, decompress_bytes


revision = "f4b5c6d7e8f9"
down_revision = "e3f4a5b6c7d8"
branch_labels = None
depends_on = None


def _json_bytes(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        # Preserve valid legacy JSON without expanding it in migration memory.
        orjson.loads(value)
        return value.encode("utf-8")
    return orjson.dumps(value, option=orjson.OPT_SORT_KEYS)


def _text_bytes(value: Any) -> bytes:
    return value if isinstance(value, bytes) else str(value or "").encode("utf-8")


def _backfill(
    table: str,
    columns: dict[str, Callable[[Any], bytes]],
) -> None:
    connection = op.get_bind()
    source_names = list(columns)
    result = connection.execute(sa.text(
        f"SELECT id, {', '.join(source_names)} FROM {table} ORDER BY id"
    )).mappings()
    while batch := result.fetchmany(25):
        for row in batch:
            assignments = {f"{name}_compressed": compress_bytes(encoder(row[name])) for name, encoder in columns.items()}
            assignments["row_id"] = row["id"]
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET "
                    + ", ".join(f"{name} = :{name}" for name in assignments if name != "row_id")
                    + " WHERE id = :row_id"
                ),
                assignments,
            )


def _replace_with_binary(table: str, columns: dict[str, sa.types.TypeEngine[Any]]) -> None:
    with op.batch_alter_table(table) as batch:
        for name in columns:
            batch.drop_column(name)
        for name in columns:
            batch.alter_column(
                f"{name}_compressed",
                new_column_name=name,
                existing_type=sa.LargeBinary(),
                nullable=False,
            )


def upgrade() -> None:
    dbml = {"content": _text_bytes, "schema_snapshot": _json_bytes, "examples": _json_bytes}
    bpmn = {"semantic_document": _json_bytes, "canonical_xml": _text_bytes, "validation_report": _json_bytes}
    for table, columns in (("dbml_versions", dbml), ("bpmn_definitions", bpmn)):
        with op.batch_alter_table(table) as batch:
            for name in columns:
                batch.add_column(sa.Column(f"{name}_compressed", sa.LargeBinary(), nullable=True))
        _backfill(table, columns)
        _replace_with_binary(table, columns)

    # SQLite can retain a pre-default physical row after an ADD COLUMN. Rewriting
    # this singleton removes the false NOT NULL warning seen by integrity_check.
    op.execute(sa.text(
        "UPDATE ai_platform_configurations "
        "SET ai_cost_variance_tolerance_usd = ai_cost_variance_tolerance_usd, "
        "ai_cost_variance_tolerance_percent = ai_cost_variance_tolerance_percent"
    ))


def _restore_columns(
    table: str,
    columns: dict[str, sa.types.TypeEngine[Any]],
    json_columns: set[str],
) -> None:
    with op.batch_alter_table(table) as batch:
        for name, column_type in columns.items():
            batch.add_column(sa.Column(f"{name}_plain", column_type, nullable=True))
    connection = op.get_bind()
    result = connection.execute(sa.text(
        f"SELECT id, {', '.join(columns)} FROM {table} ORDER BY id"
    )).mappings()
    while batch_rows := result.fetchmany(25):
        for row in batch_rows:
            values: dict[str, Any] = {"row_id": row["id"]}
            for name in columns:
                raw = decompress_bytes(bytes(row[name]))
                values[f"{name}_plain"] = orjson.loads(raw) if name in json_columns else raw.decode("utf-8")
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET "
                    + ", ".join(f"{name} = :{name}" for name in values if name != "row_id")
                    + " WHERE id = :row_id"
                ).bindparams(*[
                    sa.bindparam(f"{name}_plain", type_=columns[name]) for name in columns
                ]),
                values,
            )
    with op.batch_alter_table(table) as batch:
        for name in columns:
            batch.drop_column(name)
        for name, column_type in columns.items():
            batch.alter_column(
                f"{name}_plain", new_column_name=name,
                existing_type=column_type, nullable=False,
            )


def downgrade() -> None:
    _restore_columns(
        "dbml_versions",
        {"content": sa.Text(), "schema_snapshot": sa.JSON(), "examples": sa.JSON()},
        {"schema_snapshot", "examples"},
    )
    _restore_columns(
        "bpmn_definitions",
        {"semantic_document": sa.JSON(), "canonical_xml": sa.Text(), "validation_report": sa.JSON()},
        {"semantic_document", "validation_report"},
    )
