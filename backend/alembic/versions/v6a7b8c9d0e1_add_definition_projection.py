"""Add typed external definition projection and placement pins.

Revision ID: v6a7b8c9d0e1
Revises: u5f6a7b8c9d0
"""

from alembic import op
import sqlalchemy as sa


revision = "v6a7b8c9d0e1"
down_revision = "u5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "process_release_feed_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("definition_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_sequence", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("event_type IN ('released', 'withdrawn')", name="process_release_feed_event_type"),
        sa.CheckConstraint("ordinal > 0", name="process_release_feed_event_positive_ordinal"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["project_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "project_sequence", "ordinal"),
    )
    for column in ("project_id", "version_id", "definition_id", "project_sequence", "event_type", "created_at"):
        op.create_index(op.f(f"ix_process_release_feed_events_{column}"), "process_release_feed_events", [column])

    op.create_table(
        "definition_sources",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("endpoint_url", sa.String(length=1000), nullable=False),
        sa.Column("encrypted_config", sa.Text(), nullable=False),
        sa.Column("trusted_key_id", sa.String(length=200), nullable=False),
        sa.Column("trusted_public_key", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("auto_sync", sa.Boolean(), nullable=False),
        sa.Column("source_instance", sa.String(length=300), nullable=True),
        sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_snapshot_digest", sa.String(length=71), nullable=True),
        sa.Column("last_coverage", sa.JSON(), nullable=False),
        sa.Column("verification_state", sa.String(length=24), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('active', 'retired')", name="definition_source_state"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name"),
    )
    for column in ("project_id", "created_by_id", "deleted_at"):
        op.create_index(op.f(f"ix_definition_sources_{column}"), "definition_sources", [column])

    op.create_table(
        "definition_identities",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("source_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("model_object_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("definition_kind", sa.String(length=32), nullable=False),
        sa.Column("semantic_key", sa.String(length=600), nullable=False),
        sa.Column("canonical_name", sa.String(length=300), nullable=False),
        sa.Column("current_revision_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("successor_identity_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("verification_state", sa.String(length=24), nullable=False),
        sa.Column("source_lifecycle", sa.String(length=24), nullable=False),
        sa.Column("tombstone", sa.Boolean(), nullable=False),
        sa.Column("last_seen_snapshot_digest", sa.String(length=71), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "definition_kind IN ('catalogue_item', 'business_role', 'application_role')",
            name="definition_identity_kind",
        ),
        sa.ForeignKeyConstraint(["model_object_id"], ["model_objects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["definition_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["successor_identity_id"], ["definition_identities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_object_id"),
        sa.UniqueConstraint("project_id", "source_id", "definition_kind", "semantic_key"),
    )
    for column in ("project_id", "source_id", "model_object_id", "definition_kind", "successor_identity_id"):
        op.create_index(op.f(f"ix_definition_identities_{column}"), "definition_identities", [column])

    op.create_table(
        "definition_revisions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("identity_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("source_revision_id", sa.String(length=200), nullable=False),
        sa.Column("source_release_id", sa.String(length=200), nullable=False),
        sa.Column("source_version", sa.String(length=100), nullable=False),
        sa.Column("lifecycle", sa.String(length=24), nullable=False),
        sa.Column("authoritative", sa.Boolean(), nullable=False),
        sa.Column("semantic_digest", sa.String(length=71), nullable=False),
        sa.Column("digest_contract_version", sa.Integer(), nullable=False),
        sa.Column("canonical_name", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("snapshot_digest", sa.String(length=71), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("digest_contract_version >= 1", name="definition_revision_digest_contract"),
        sa.ForeignKeyConstraint(["identity_id"], ["definition_identities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("identity_id", "source_revision_id", "semantic_digest"),
    )
    op.create_index(op.f("ix_definition_revisions_identity_id"), "definition_revisions", ["identity_id"])
    op.create_index(op.f("ix_definition_revisions_snapshot_digest"), "definition_revisions", ["snapshot_digest"])
    with op.batch_alter_table("definition_identities") as batch_op:
        batch_op.create_foreign_key(
            "fk_definition_identity_current_revision",
            "definition_revisions",
            ["current_revision_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    op.create_table(
        "definition_placement_bindings",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("canvas_node_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("identity_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("revision_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("semantic_digest", sa.String(length=71), nullable=False),
        sa.Column("digest_contract_version", sa.Integer(), nullable=False),
        sa.Column("canonical_name_at_pin", sa.String(length=300), nullable=False),
        sa.Column("local_caption", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["canvas_node_id"], ["canvas_nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["identity_id"], ["definition_identities.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["definition_revisions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canvas_node_id"),
    )
    for column in ("project_id", "canvas_node_id", "identity_id", "revision_id"):
        op.create_index(op.f(f"ix_definition_placement_bindings_{column}"), "definition_placement_bindings", [column])

    op.create_table(
        "definition_sync_runs",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("source_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("requested_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("snapshot_digest", sa.String(length=71), nullable=True),
        sa.Column("coverage", sa.JSON(), nullable=False),
        sa.Column("counts", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('succeeded', 'not_modified', 'failed')", name="definition_sync_run_status"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["definition_sources.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("project_id", "source_id", "requested_by_id"):
        op.create_index(op.f(f"ix_definition_sync_runs_{column}"), "definition_sync_runs", [column])


def downgrade() -> None:
    op.drop_table("definition_sync_runs")
    op.drop_table("definition_placement_bindings")
    with op.batch_alter_table("definition_identities") as batch_op:
        batch_op.drop_constraint(
            "fk_definition_identity_current_revision",
            type_="foreignkey",
        )
    op.drop_table("definition_revisions")
    op.drop_table("definition_identities")
    op.drop_table("definition_sources")
    op.drop_table("process_release_feed_events")
