"""Store signed BPMN draft baselines and durable ordered edits.

Revision ID: k8f9a0b1c2d3
Revises: j7e8f9a0b1c2
"""
from alembic import op
import sqlalchemy as sa

revision = "k8f9a0b1c2d3"
down_revision = "j7e8f9a0b1c2"
branch_labels = None
depends_on = None


def upgrade():
    def identity(name, target, *, nullable=False, ondelete="CASCADE"):
        return sa.Column(name, sa.Uuid(native_uuid=False), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)
    def stamp():
        return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]
    op.create_table("bpmn_draft_bases",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        identity("definition_id", "bpmn_definitions.id"),
        identity("project_id", "projects.id"), identity("board_id", "boards.id"),
        identity("process_id", "canvas_nodes.id"),
        sa.Column("definition_revision", sa.Integer(), nullable=False),
        identity("validated_version_id", "project_versions.id", nullable=True, ondelete="SET NULL"),
        *[sa.Column(name, sa.String(64), nullable=False) for name in (
            "definition_fingerprint", "version_fingerprint", "graph_sha256", "semantic_sha256",
            "diagram_sha256", "projection_sha256", "snapshot_sha256", "signature")],
        sa.Column("snapshot", sa.LargeBinary(), nullable=False), *stamp())
    for column in ("definition_id", "project_id", "board_id", "process_id"):
        op.create_index("ix_bpmn_draft_bases_"+column, "bpmn_draft_bases", [column])
    op.create_table("bpmn_draft_edits",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        identity("base_id", "bpmn_draft_bases.id"), identity("project_id", "projects.id"),
        identity("definition_id", "bpmn_definitions.id"), identity("board_id", "boards.id"),
        identity("process_id", "canvas_nodes.id"),
        identity("actor_id", "users.id", nullable=True, ondelete="SET NULL"),
        sa.Column("actor_name", sa.String(200), nullable=False),
        sa.Column("actor_key", sa.String(36), nullable=False),
        sa.Column("client_request_id", sa.String(100), nullable=False),
        *[sa.Column(name, sa.String(64), nullable=False) for name in (
            "request_sha256", "previous_signature", "signature", "resolution_signature", "projection_sha256")],
        sa.Column("board_revision", sa.Integer(), nullable=False),
        *[sa.Column(name, sa.JSON(), nullable=False) for name in ("operations", "before_rows", "after_rows", "receipt")],
        sa.Column("pending", sa.Boolean(), nullable=False, server_default=sa.true()),
        identity("materialized_version_id", "project_versions.id", nullable=True, ondelete="SET NULL"),
        *stamp(),
        sa.UniqueConstraint("definition_id", "actor_key", "client_request_id", name="uq_bpmn_draft_actor_request"),
        sa.UniqueConstraint("definition_id", "board_revision", name="uq_bpmn_draft_board_revision"),
        sa.CheckConstraint("board_revision > 0", name="bpmn_draft_positive_revision"))
    for column in ("base_id", "project_id", "definition_id", "board_id", "process_id"):
        op.create_index("ix_bpmn_draft_edits_"+column, "bpmn_draft_edits", [column])
    op.create_index("ix_bpmn_draft_pending", "bpmn_draft_edits", ["definition_id", "pending", "board_revision"])


def downgrade():
    op.drop_table("bpmn_draft_edits")
    op.drop_table("bpmn_draft_bases")

