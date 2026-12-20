"""cache BPMN authoring graph hashes

Revision ID: t4e5f6a7b8c9
Revises: s3d4e5f6a7b8
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.bpmn.normative_document import BpmnNormativeDocumentV1
from app.bpmn.normative_operations import normative_authoring_graph_sha256


revision: str = "t4e5f6a7b8c9"
down_revision: Union[str, None] = "s3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


definitions = sa.table(
    "bpmn_definitions",
    sa.column("id"),
    sa.column("semantic_document", sa.JSON()),
    sa.column("validation_report", sa.JSON()),
)


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(sa.select(
        definitions.c.id,
        definitions.c.semantic_document,
        definitions.c.validation_report,
    )).mappings()
    for row in rows:
        semantic_document = row["semantic_document"] or {}
        normative_document = semantic_document.get("normative_document")
        if not isinstance(normative_document, dict):
            continue
        validation_report = dict(row["validation_report"] or {})
        if validation_report.get("normative_authoring_graph_sha256"):
            continue
        try:
            graph_sha256 = normative_authoring_graph_sha256(
                BpmnNormativeDocumentV1.model_validate(normative_document)
            )
        except (TypeError, ValueError):
            continue
        validation_report["normative_authoring_graph_sha256"] = graph_sha256
        connection.execute(
            definitions.update()
            .where(definitions.c.id == row["id"])
            .values(validation_report=validation_report)
        )


def downgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(sa.select(
        definitions.c.id,
        definitions.c.validation_report,
    )).mappings()
    for row in rows:
        validation_report = dict(row["validation_report"] or {})
        if "normative_authoring_graph_sha256" not in validation_report:
            continue
        validation_report.pop("normative_authoring_graph_sha256", None)
        connection.execute(
            definitions.update()
            .where(definitions.c.id == row["id"])
            .values(validation_report=validation_report)
        )
