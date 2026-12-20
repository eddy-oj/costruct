from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint, Uuid, text as sql_text
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from .compressed_types import CompressedJSON, CompressedText
from .bpmn_json import BpmnSemanticJSON
from .database import Base


def new_id() -> uuid.UUID:
    return uuid.uuid4()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class ModelObjectFolder(Base, TimestampMixin):
    """A user-created grouping inside Explorer -> Items."""

    root_group: Mapped[str | None] = mapped_column(String(20), nullable=True)

    __tablename__ = "model_object_folders"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    parent_folder_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_object_folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class BoardFolder(Base, TimestampMixin):
    """A user- or agent-created grouping inside Explorer -> Boards."""

    __tablename__ = "board_folders"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    parent_folder_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("board_folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class ModelObject(Base, TimestampMixin, SoftDeleteMixin):
    """Project-wide identity shared by every user-created model item.

    Concrete records (canvas nodes, connectors, timelines, and activities) keep
    their specialised data in their own tables and inherit this identity through
    ``ModelObjectMember``.  This gives the explorer one canonical catalogue
    without flattening the specialised domain models.
    """

    __tablename__ = "model_objects"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    folder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("model_object_folders.id", ondelete="SET NULL"), nullable=True, index=True)
    object_type: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(300))
    metadata_values: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class DefinitionSource(Base, TimestampMixin, SoftDeleteMixin):
    """Operational connection to one read-only external definition authority."""

    __tablename__ = "definition_sources"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        CheckConstraint("state IN ('active', 'retired')", name="definition_source_state"),
        CheckConstraint(
            "role_binding_policy IN ('catalogue_optional', 'catalogue_required')",
            name="definition_source_role_binding_policy",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    endpoint_url: Mapped[str] = mapped_column(String(1000))
    encrypted_config: Mapped[str] = mapped_column(Text)
    trusted_key_id: Mapped[str] = mapped_column(String(200))
    trusted_public_key: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20), default="active")
    auto_sync: Mapped[bool] = mapped_column(Boolean, default=True)
    role_binding_policy: Mapped[str] = mapped_column(
        String(24), default="catalogue_optional"
    )
    source_instance: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_snapshot_digest: Mapped[str | None] = mapped_column(String(71), nullable=True)
    last_snapshot_sequence: Mapped[int] = mapped_column(BigInteger, default=0)
    last_coverage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verification_state: Mapped[str] = mapped_column(String(24), default="cannot_verify")
    last_error: Mapped[str] = mapped_column(Text, default="")


class DefinitionIdentity(Base, TimestampMixin):
    """Stable semantic identity projected into one reusable ModelObject."""

    __tablename__ = "definition_identities"
    __table_args__ = (
        UniqueConstraint("project_id", "source_id", "definition_kind", "semantic_key"),
        UniqueConstraint("model_object_id"),
        CheckConstraint(
            "definition_kind IN ('catalogue_item', 'business_role', 'application_role', "
            "'process_role_permission_manifest')",
            name="definition_identity_kind",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("definition_sources.id", ondelete="RESTRICT"), index=True)
    model_object_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_objects.id", ondelete="RESTRICT"), index=True)
    definition_kind: Mapped[str] = mapped_column(String(32), index=True)
    semantic_key: Mapped[str] = mapped_column(String(600))
    canonical_name: Mapped[str] = mapped_column(String(300))
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("definition_revisions.id", ondelete="RESTRICT", use_alter=True),
        nullable=True,
    )
    successor_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("definition_identities.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    verification_state: Mapped[str] = mapped_column(String(24), default="verified")
    source_lifecycle: Mapped[str] = mapped_column(String(24), default="unrecognised")
    tombstone: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen_snapshot_digest: Mapped[str | None] = mapped_column(String(71), nullable=True)


class DefinitionRevision(Base, TimestampMixin):
    """Immutable observed or released revision of an external definition."""

    __tablename__ = "definition_revisions"
    __table_args__ = (
        UniqueConstraint("identity_id", "source_revision_id", "semantic_digest"),
        CheckConstraint("digest_contract_version >= 1", name="definition_revision_digest_contract"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("definition_identities.id", ondelete="RESTRICT"), index=True)
    source_revision_id: Mapped[str] = mapped_column(String(200))
    source_release_id: Mapped[str] = mapped_column(String(200))
    source_version: Mapped[str] = mapped_column(String(100))
    lifecycle: Mapped[str] = mapped_column(String(24))
    authoritative: Mapped[bool] = mapped_column(Boolean, default=False)
    semantic_digest: Mapped[str] = mapped_column(String(71))
    digest_contract_version: Mapped[int] = mapped_column(Integer, default=1)
    canonical_name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    snapshot_digest: Mapped[str] = mapped_column(String(71), index=True)


class DefinitionPlacementBinding(Base, TimestampMixin):
    """Exact source revision pinned by one current canvas placement."""

    __tablename__ = "definition_placement_bindings"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    canvas_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("canvas_nodes.id", ondelete="CASCADE"), unique=True, index=True)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("definition_identities.id", ondelete="RESTRICT"), index=True)
    revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("definition_revisions.id", ondelete="RESTRICT"), index=True)
    semantic_digest: Mapped[str] = mapped_column(String(71))
    digest_contract_version: Mapped[int] = mapped_column(Integer)
    canonical_name_at_pin: Mapped[str] = mapped_column(String(300))
    local_caption: Mapped[str | None] = mapped_column(String(500), nullable=True)


class DefinitionSyncRun(Base):
    """Immutable receipt for one attempted snapshot promotion."""

    __tablename__ = "definition_sync_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('succeeded', 'not_modified', 'failed')",
            name="definition_sync_run_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("definition_sources.id", ondelete="RESTRICT"), index=True)
    requested_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(24))
    snapshot_digest: Mapped[str | None] = mapped_column(String(71), nullable=True)
    coverage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    counts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class DatabaseInstance(Base, TimestampMixin):
    """A read-only live database attached to a canonical DBML database model."""

    __tablename__ = "database_instances"
    __table_args__ = (
        UniqueConstraint("database_model_object_id", "name"),
        CheckConstraint(
            "engine IN ('postgresql', 'mysql', 'sqlite', 'sqlserver')",
            name="database_instance_engine",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    database_model_object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_objects.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    environment: Mapped[str] = mapped_column(String(32), default="development")
    engine: Mapped[str] = mapped_column(String(24))
    encrypted_config: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="not_checked")
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    schema_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    record_browsing_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sql_text("false"))
    record_browsing_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, server_default=sql_text("'{}'"))
    role_table_mappings: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, server_default=sql_text("'[]'"))


class DbmlVersion(Base, TimestampMixin):
    """Immutable database-scoped DBML source, semantics, and example-data snapshot."""

    __tablename__ = "dbml_versions"
    __table_args__ = (
        UniqueConstraint("database_model_object_id", "sequence"),
        CheckConstraint("sequence > 0", name="dbml_version_positive_sequence"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    database_model_object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_objects.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    version_label: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    change_reason: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(CompressedText())
    schema_snapshot: Mapped[dict[str, Any]] = mapped_column(CompressedJSON(), default=dict)
    examples: Mapped[dict[str, Any]] = mapped_column(CompressedJSON(), default=dict)
    table_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)


class ModelObjectMember:
    """Superclass for specialised records backed by a ModelObject."""

    @declared_attr
    def model_object_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(ForeignKey("model_objects.id", ondelete="CASCADE"), index=True)


class OptionalModelObjectMember:
    """Superclass for board-local records that may reference a reusable object."""

    @declared_attr
    def model_object_id(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(
            ForeignKey("model_objects.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        )


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("canvas_view_mode IN ('2d', '3d')", name="valid_canvas_view_mode"),
        CheckConstraint(
            "refresh_session_hours_override IS NULL OR refresh_session_hours_override BETWEEN 1 AND 168",
            name="valid_refresh_session_hours_override",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    display_name: Mapped[str] = mapped_column(String(160))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    refresh_session_hours_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_run_welcome_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="viewed")
    canvas_tour_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="viewed")
    canvas_view_mode: Mapped[str] = mapped_column(String(2), default="3d", server_default="3d")
    dbml_relationships_visible: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sql_text("false"))
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    mfa_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mfa_recovery_codes: Mapped[list[str]] = mapped_column(JSON, default=list, server_default=sql_text("'[]'"))

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def mfa_enabled(self) -> bool:
        return bool(self.mfa_secret_encrypted and self.mfa_enabled_at)


class SocialIdentity(Base, TimestampMixin):
    """A verified external login linked to one local Costruct account."""

    __tablename__ = "social_identities"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "subject",
            name="uq_social_identities_provider_subject",
        ),
        UniqueConstraint(
            "provider",
            "user_id",
            name="uq_social_identities_provider_user",
        ),
        CheckConstraint(
            "provider IN ('google', 'microsoft', 'github')",
            name="social_identity_provider",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(24), index=True)
    subject: Mapped[str] = mapped_column(String(320))
    email: Mapped[str] = mapped_column(String(320))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)


class AccountActionToken(Base, TimestampMixin):
    """Hashed, expiring, single-use proof for an account lifecycle action."""

    __tablename__ = "account_action_tokens"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('email_verification', 'password_reset')",
            name="account_action_token_purpose",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(32), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RefreshSession(Base, TimestampMixin):
    __tablename__ = "refresh_sessions"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), default=new_id, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mfa_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthRateLimitBucket(Base, TimestampMixin):
    """Privacy-minimised shared abuse state; never account or project content."""

    __tablename__ = "auth_rate_limit_buckets"
    __table_args__ = (
        UniqueConstraint("scope_hash", "operation_class"),
        CheckConstraint("request_count >= 0", name="auth_rate_request_count"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    scope_hash: Mapped[str] = mapped_column(String(64), index=True)
    operation_class: Mapped[str] = mapped_column(String(48), index=True)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    request_count: Mapped[int] = mapped_column(Integer, default=0)


class Organization(Base, TimestampMixin):
    """Billing and administration boundary; never part of project content or versions."""

    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint(
            "plan_key IN ('free', 'pro', 'team', 'enterprise')",
            name="organization_plan_key",
        ),
        CheckConstraint(
            "plan_source IN ('system', 'manual', 'stripe')",
            name="organization_plan_source",
        ),
        CheckConstraint(
            "entitlement_override_plan_key IS NULL OR "
            "entitlement_override_plan_key IN ('free', 'pro', 'team', 'enterprise')",
            name="organization_entitlement_override_plan_key",
        ),
        CheckConstraint(
            "entitlement_override_deployment_type IN ('hosted', 'self_hosted')",
            name="organization_entitlement_override_deployment_type",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    plan_key: Mapped[str] = mapped_column(String(32), default="free", index=True)
    plan_source: Mapped[str] = mapped_column(String(16), default="system", index=True)
    entitlement_override_plan_key: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    entitlement_override_reason: Mapped[str] = mapped_column(Text, default="")
    entitlement_override_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    entitlement_override_actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    entitlement_override_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A hosted override changes this workspace's Costruct-hosted entitlement.
    # A self-hosted override is a manual production licence and never unlocks
    # hosted capacity.
    entitlement_override_deployment_type: Mapped[str] = mapped_column(
        String(16), default="hosted", server_default="hosted"
    )
    ai_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=lambda: {
        "is_enabled": True,
        "allowed_modes": ["advisor", "plan", "agent", "goal"],
        "max_credit_budget": 250,
        "allow_file_uploads": True,
    })


class OrganizationMembership(Base, TimestampMixin):
    """Who may administer an organisation or create projects inside it."""

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id"),
        CheckConstraint(
            "role IN ('owner', 'administrator', 'member')",
            name="organization_membership_role",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(24), default="member")
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    goal_enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class SubscriptionTier(Base, TimestampMixin):
    """Database-backed Costruct subscription tier for one Stripe mode."""

    __tablename__ = "subscription_tiers"
    __table_args__ = (
        UniqueConstraint("ref_name", "mode"),
        CheckConstraint("mode IN ('test', 'live')", name="subscription_tier_mode"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    ref_name: Mapped[str] = mapped_column(String(32), index=True)
    mode: Mapped[str] = mapped_column(String(8), index=True)
    name: Mapped[str] = mapped_column(String(100))
    duration_months: Mapped[int] = mapped_column(Integer, default=1)
    max_users: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_historical_model_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_historical_time_period: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_monthly_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0"))
    price_yearly_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0"))
    max_projects: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_viewers_per_project: Mapped[int | None] = mapped_column(Integer, nullable=True)
    included_editor_seats: Mapped[int] = mapped_column(Integer, default=0)
    per_seat_price_monthly_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    stripe_product_id: Mapped[str] = mapped_column(String(255), default="")
    stripe_monthly_price_id: Mapped[str] = mapped_column(String(255), default="")
    stripe_yearly_price_id: Mapped[str] = mapped_column(String(255), default="")
    stripe_per_seat_price_id: Mapped[str] = mapped_column(String(255), default="")
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class SubscriptionPrice(Base, TimestampMixin):
    """One immutable Stripe recurring price for a plan, deployment and period.

    Stripe price amounts cannot change, so a new public price is a new row in a
    new catalogue version.  Older rows stay recognisable so existing
    subscriptions keep reconciling against the price they were sold on.
    """

    __tablename__ = "subscription_prices"
    __table_args__ = (
        UniqueConstraint(
            "mode", "catalog_version", "plan_key", "deployment_type", "billing_cycle",
            name="uq_subscription_prices_catalog_selection",
        ),
        CheckConstraint("mode IN ('test', 'live')", name="subscription_price_mode"),
        CheckConstraint(
            "plan_key IN ('pro', 'team')",
            name="subscription_price_plan_key",
        ),
        CheckConstraint(
            "deployment_type IN ('hosted', 'self_hosted')",
            name="subscription_price_deployment_type",
        ),
        CheckConstraint(
            "billing_cycle IN ('monthly', 'yearly')",
            name="subscription_price_billing_cycle",
        ),
        CheckConstraint("currency = 'usd'", name="subscription_price_currency"),
        CheckConstraint("amount_usd > 0", name="subscription_price_amount_positive"),
        CheckConstraint(
            "pricing_unit IN ('workspace', 'editor')",
            name="subscription_price_pricing_unit",
        ),
        Index(
            "uq_subscription_prices_mode_stripe_price",
            "mode", "stripe_price_id",
            unique=True,
            sqlite_where=sql_text("stripe_price_id <> ''"),
            postgresql_where=sql_text("stripe_price_id <> ''"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    mode: Mapped[str] = mapped_column(String(8), index=True)
    catalog_version: Mapped[str] = mapped_column(String(40), index=True)
    plan_key: Mapped[str] = mapped_column(String(32), index=True)
    deployment_type: Mapped[str] = mapped_column(String(16), index=True)
    billing_cycle: Mapped[str] = mapped_column(String(10))
    # ``editor`` prices are charged per editor seat (Stripe quantity);
    # ``workspace`` prices are one flat amount for the workspace.
    pricing_unit: Mapped[str] = mapped_column(String(16), default="workspace", server_default="workspace")
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    currency: Mapped[str] = mapped_column(String(3), default="usd")
    stripe_product_id: Mapped[str] = mapped_column(String(255), default="")
    stripe_price_id: Mapped[str] = mapped_column(String(255), default="")
    # Offered to new customers.  Legacy rows stay false but still reconcile.
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class CreditPack(Base, TimestampMixin):
    """One-time Stripe product that adds USD AI credit to an organisation."""

    __tablename__ = "credit_packs"
    __table_args__ = (
        UniqueConstraint("name", "mode"),
        CheckConstraint("mode IN ('test', 'live')", name="credit_pack_mode"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    mode: Mapped[str] = mapped_column(String(8), index=True)
    credit_amount_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    price_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    stripe_product_id: Mapped[str] = mapped_column(String(255), default="")
    stripe_price_id: Mapped[str] = mapped_column(String(255), default="")


class CreditBalance(Base, TimestampMixin):
    """Authoritative organisation AI-credit balance, denominated in USD."""

    __tablename__ = "credit_balances"
    __table_args__ = (CheckConstraint("reserved >= 0", name="credit_balance_reserved_non_negative"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), unique=True, index=True
    )
    balance: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    reserved: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    lifetime_purchased: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    lifetime_consumed: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))


class CreditTransaction(Base):
    """Immutable ledger entry for each AI-credit movement."""

    __tablename__ = "credit_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('purchase', 'promotional_credit', 'tier_refill', 'ai_usage', 'refund', 'admin_adjustment', 'expiry')",
            name="credit_transaction_type",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    transaction_type: Mapped[str] = mapped_column(String(24), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    balance_after: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    description: Mapped[str] = mapped_column(Text, default="")
    reference_id: Mapped[str] = mapped_column(String(255), default="", index=True)
    metadata_values: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class CreditReservation(Base, TimestampMixin):
    """Short-lived hold that serializes paid AI turns for an organisation."""

    __tablename__ = "credit_reservations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('reserved', 'settled', 'released', 'expired')",
            name="credit_reservation_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reference_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    reserved_amount: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    settled_amount: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="reserved", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    settled_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("credit_transactions.id", ondelete="SET NULL"), nullable=True
    )
    metadata_values: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class AIModelPricing(Base, TimestampMixin):
    """Effective-dated USD rates for canonical provider usage components."""

    __tablename__ = "ai_model_pricing"
    __table_args__ = (
        UniqueConstraint("provider", "model_id", "service_tier", "effective_from"),
        CheckConstraint("currency = 'USD'", name="ai_model_pricing_currency"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(20), index=True)
    model_id: Mapped[str] = mapped_column(String(160), index=True)
    service_tier: Mapped[str] = mapped_column(String(40), default="standard", index=True)
    rates: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    source: Mapped[str] = mapped_column(String(80), default="admin")
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")


class OrganizationSubscription(Base, TimestampMixin):
    """Normalized Stripe lifecycle for one organisation, outside project content and versions."""

    __tablename__ = "organization_subscriptions"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            name="uq_organization_subscriptions_organization_id",
        ),
        UniqueConstraint(
            "mode",
            "stripe_customer_id",
            name="uq_organization_subscriptions_mode_customer",
        ),
        UniqueConstraint(
            "mode",
            "stripe_subscription_id",
            name="uq_organization_subscriptions_mode_subscription",
        ),
        UniqueConstraint(
            "mode",
            "stripe_checkout_session_id",
            name="uq_organization_subscriptions_mode_checkout_session",
        ),
        CheckConstraint("mode IN ('test', 'live')", name="organization_subscription_mode"),
        CheckConstraint(
            "plan_key IN ('pro', 'team')",
            name="organization_subscription_plan_key",
        ),
        CheckConstraint(
            "deployment_type IN ('hosted', 'self_hosted')",
            name="organization_subscription_deployment_type",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(8), index=True)
    plan_key: Mapped[str] = mapped_column(String(32), default="pro")
    deployment_type: Mapped[str] = mapped_column(String(16), default="hosted", server_default="hosted", index=True)
    catalog_version: Mapped[str] = mapped_column(String(40), default="", server_default="")
    # Paid editor seats for a per-editor price; ``None`` for flat prices.
    seat_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    billing_cycle: Mapped[str] = mapped_column(String(10), default="monthly")
    status: Mapped[str] = mapped_column(String(40), default="checkout_pending", index=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    stripe_price_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_checkout_session_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    checkout_idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    checkout_cart_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkout_attempt_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    checkout_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checkout_return_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_event_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SelfHostedLicence(Base, TimestampMixin):
    """Durable production-licence entitlement for one self-hosted deployment.

    A paid self-hosted subscription (or a manual Enterprise grant) creates
    exactly one row per subscription.  ``updates_covered_until`` is the
    version boundary: the licensee may keep running, in production, any
    Costruct release first published on or before that instant, even after the
    subscription ends.  Later releases, updates, and paid support require the
    licence to be active again.
    """

    __tablename__ = "self_hosted_licences"
    __table_args__ = (
        UniqueConstraint("mode", "stripe_subscription_id", name="uq_self_hosted_licences_mode_subscription"),
        CheckConstraint("mode IN ('test', 'live')", name="self_hosted_licence_mode"),
        CheckConstraint("source IN ('stripe', 'manual')", name="self_hosted_licence_source"),
        CheckConstraint(
            "plan_key IN ('pro', 'team', 'enterprise')",
            name="self_hosted_licence_plan_key",
        ),
        CheckConstraint(
            "status IN ('active', 'lapsed')",
            name="self_hosted_licence_status",
        ),
        Index(
            "uq_self_hosted_licences_manual_organization",
            "organization_id",
            unique=True,
            sqlite_where=sql_text("source = 'manual'"),
            postgresql_where=sql_text("source = 'manual'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(8), index=True)
    source: Mapped[str] = mapped_column(String(16), default="stripe")
    plan_key: Mapped[str] = mapped_column(String(32))
    billing_cycle: Mapped[str] = mapped_column(String(10), default="")
    # Null for custom Enterprise allowances.
    editor_allowance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    update_channel: Mapped[str] = mapped_column(String(32), default="stable")
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_price_id: Mapped[str] = mapped_column(String(255), default="")
    catalog_version: Mapped[str] = mapped_column(String(40), default="")
    paid_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Releases first published on or before this instant are covered forever.
    updates_covered_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Most recent Costruct release recorded while the licence was paid.
    last_covered_release: Mapped[str] = mapped_column(String(64), default="")
    lapsed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CreditCheckoutAttempt(Base, TimestampMixin):
    """Durable Stripe idempotency state for a standalone credit-pack cart."""

    __tablename__ = "credit_checkout_attempts"
    __table_args__ = (
        UniqueConstraint(
            "idempotency_key",
            name="uq_credit_checkout_attempts_idempotency_key",
        ),
        UniqueConstraint(
            "mode",
            "stripe_checkout_session_id",
            name="uq_credit_checkout_attempts_mode_checkout_session",
        ),
        CheckConstraint("mode IN ('test', 'live')", name="credit_checkout_attempt_mode"),
        CheckConstraint(
            "status IN ('checkout_pending', 'checkout_payment_pending', "
            "'checkout_completed', 'checkout_failed', 'checkout_expired', "
            "'checkout_cancelled')",
            name="credit_checkout_attempt_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    credit_pack_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("credit_packs.id", ondelete="RESTRICT"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mode: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(40), default="checkout_pending", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120))
    cart_fingerprint: Mapped[str] = mapped_column(String(64))
    stripe_checkout_session_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    checkout_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checkout_return_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_event_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BillingWebhookEvent(Base, TimestampMixin):
    """Minimal idempotency and diagnostics ledger; raw Stripe payloads are not retained."""

    __tablename__ = "billing_webhook_events"
    __table_args__ = (
        UniqueConstraint(
            "livemode",
            "provider_event_id",
            name="uq_billing_webhook_events_livemode_provider_event",
        ),
        CheckConstraint(
            "status IN ('processing', 'succeeded', 'ignored', 'failed', 'rejected')",
            name="billing_webhook_event_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    provider_event_id: Mapped[str] = mapped_column(String(255), index=True)
    event_type: Mapped[str] = mapped_column(String(120), index=True)
    object_id: Mapped[str] = mapped_column(String(255), default="")
    livemode: Mapped[bool] = mapped_column(Boolean, index=True)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    event_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(24), default="processing", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=1)
    last_error: Mapped[str] = mapped_column(Text, default="")
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Project(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    colour_presets: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    node_colour_defaults: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, server_default=sql_text("'{}'"))
    collaboration_settings: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=sql_text("'{}'")
    )
    model_object_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    model_object_counted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProjectDocument(Base, TimestampMixin, SoftDeleteMixin):
    """Project documentation or one explanatory guide attached to a board."""

    __tablename__ = "project_documents"
    __table_args__ = (
        CheckConstraint(
            "document_kind IN ('ordinary', 'board_guide')",
            name="project_document_kind",
        ),
        CheckConstraint(
            "NOT (model_object_id IS NOT NULL AND board_id IS NOT NULL)",
            name="project_document_attachment_exclusive",
        ),
        CheckConstraint(
            "(document_kind = 'ordinary' AND board_id IS NULL) OR "
            "(document_kind = 'board_guide' AND board_id IS NOT NULL AND model_object_id IS NULL)",
            name="project_document_kind_attachment",
        ),
        Index(
            "uq_project_documents_active_board_guide",
            "board_id",
            unique=True,
            postgresql_where=sql_text("deleted_at IS NULL AND document_kind = 'board_guide'"),
            sqlite_where=sql_text("deleted_at IS NULL AND document_kind = 'board_guide'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    document_kind: Mapped[str] = mapped_column(String(24), default="ordinary", server_default="ordinary", index=True)
    model_object_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_objects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    board_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("boards.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(String(600), default="", server_default="")
    content: Mapped[str] = mapped_column(Text, default="")
    references: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, server_default=sql_text("'[]'"))
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    content_digest: Mapped[str] = mapped_column(String(64), default="", server_default="")
    source_board_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_board_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    updated_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)


class ProjectMembership(Base, TimestampMixin):
    __tablename__ = "project_memberships"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(24), default="viewer")
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    goal_enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ContentAccessPolicy(Base, TimestampMixin):
    """A restricted-access boundary attached to an Explorer resource."""

    __tablename__ = "content_access_policies"
    __table_args__ = (
        UniqueConstraint("project_id", "resource_type", "resource_id"),
        CheckConstraint(
            "resource_type IN ('board', 'board_folder', 'model_object_folder', 'model_object')",
            name="content_access_policy_resource_type",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    resource_type: Mapped[str] = mapped_column(String(32), index=True)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    updated_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )


class ContentAccessGrant(Base, TimestampMixin):
    """A project user's explicit permission at a restricted boundary."""

    __tablename__ = "content_access_grants"
    __table_args__ = (
        UniqueConstraint("policy_id", "user_id"),
        CheckConstraint("permission IN ('view', 'edit')", name="content_access_grant_permission"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_access_policies.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    permission: Mapped[str] = mapped_column(String(8))


class ProjectInvitation(Base, TimestampMixin):
    """Expiring access offer that becomes an ordinary ProjectMembership."""

    __tablename__ = "project_invitations"
    __table_args__ = (
        CheckConstraint(
            "role IN ('viewer', 'editor', 'administrator')",
            name="project_invitation_role",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    claim_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "project_memberships.id",
            name="fk_project_invitations_claim_membership",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    invited_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(24), default="viewer")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProjectMCPToken(Base, TimestampMixin):
    """Revocable, project-bound credential for local MCP clients.

    Only the SHA-256 digest is persisted. The raw token is returned exactly
    once when it is created, matching the handling used for refresh tokens.
    """

    __tablename__ = "project_mcp_tokens"
    __table_args__ = (CheckConstraint("access_level IN ('read', 'propose', 'write')", name="mcp_token_access_level"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    access_level: Mapped[str] = mapped_column(String(16), default="read")
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MCPBoardExportArtifact(Base, TimestampMixin):
    """Short-lived MCP export bytes and idempotency/status metadata.

    This operational record is deliberately outside canonical project snapshots
    and project versions. The expiry keeps storage bounded and permits status
    and resource reads to move between API workers.
    """

    __tablename__ = "mcp_board_export_artifacts"
    __table_args__ = (
        UniqueConstraint("token_id", "idempotency_key"),
        CheckConstraint("status IN ('queued', 'rendering', 'complete', 'failed', 'expired')", name="mcp_board_export_status"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    token_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("project_mcp_tokens.id", ondelete="CASCADE"), index=True)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    board_revision: Mapped[int] = mapped_column(Integer)
    request_sha256: Mapped[str] = mapped_column(String(64))
    request_settings: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    format: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(300), nullable=True)
    byte_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    renderer_version: Mapped[str] = mapped_column(String(80))
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class MCPRateLimitBucket(Base, TimestampMixin):
    """Constant-size shared rate state; never project content."""

    __tablename__ = "mcp_rate_limit_buckets"
    __table_args__ = (
        UniqueConstraint("token_id", "operation_class"),
        CheckConstraint("request_count >= 0", name="mcp_rate_request_count"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_mcp_tokens.id", ondelete="CASCADE"), index=True
    )
    operation_class: Mapped[str] = mapped_column(String(24), index=True)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    request_count: Mapped[int] = mapped_column(Integer, default=0)


class MCPRequestLease(Base):
    """Expiring cross-worker concurrency lease for one MCP HTTP request."""

    __tablename__ = "mcp_request_leases"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_mcp_tokens.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class ProjectChangeProposal(Base, TimestampMixin):
    """A reviewable, idempotent project mutation proposed by an MCP client."""

    __tablename__ = "project_change_proposals"
    __table_args__ = (
        UniqueConstraint("mcp_token_id", "idempotency_key"),
        CheckConstraint(
            "status IN ('pending', 'applying', 'applied', 'rejected', 'failed')",
            name="project_change_proposal_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mcp_token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_mcp_tokens.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, unique=True, index=True
    )
    goal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_goals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    goal_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    operation: Mapped[str] = mapped_column(String(48), index=True)
    summary: Mapped[str] = mapped_column(String(300))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    decision_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    decision_comment: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    domains: Mapped[list[str]] = mapped_column(JSON, default=list)
    validation_reports: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class ProjectChangeOperation(Base, TimestampMixin):
    """One ordered, validated operation inside an atomic project change set."""

    __tablename__ = "project_change_operations"
    __table_args__ = (
        UniqueConstraint("proposal_id", "sequence"),
        CheckConstraint("sequence >= 0", name="project_change_operation_sequence"),
        CheckConstraint(
            "status IN ('pending', 'applied', 'failed', 'rolled_back')",
            name="project_change_operation_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_change_proposals.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    domain: Mapped[str] = mapped_column(String(32), index=True)
    operation: Mapped[str] = mapped_column(String(64), index=True)
    summary: Mapped[str] = mapped_column(String(300), default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class AIConversation(Base, TimestampMixin):
    """User-owned project chat state; project content remains in its native models."""

    __tablename__ = "ai_conversations"
    __table_args__ = (CheckConstraint(
        "mode IN ('advisor', 'plan', 'agent', 'goal')", name="ai_conversation_mode"
    ),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    active_board_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("boards.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    mode: Mapped[str] = mapped_column(String(24), default="plan")
    provider: Mapped[str] = mapped_column(String(80), default="")
    model_name: Mapped[str] = mapped_column(String(160), default="")
    model_selection_id: Mapped[str] = mapped_column(String(260), default="", index=True)
    credential_source: Mapped[str] = mapped_column(String(24), default="platform", index=True)
    organization_ai_provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_ai_provider_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    selected_skill_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class AIMessage(Base, TimestampMixin):
    __tablename__ = "ai_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ai_message_role"),
        CheckConstraint(
            "status IN ('queued', 'running', 'waiting_review', 'complete', 'failed', 'cancelled')",
            name="ai_message_status",
        ),
        UniqueConstraint("agent_run_id", name="uq_ai_messages_agent_run_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="complete")
    attachment_ids: Mapped[list[str]] = mapped_column(JSON, default=list)


class AIContextUpload(Base, TimestampMixin):
    __tablename__ = "ai_context_uploads"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(240))
    mime_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    byte_size: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    vision_image_base64: Mapped[str] = mapped_column(Text, default="")
    vision_media_type: Mapped[str] = mapped_column(String(120), default="")
    scan_status: Mapped[str] = mapped_column(String(24), default="clean")
    extraction_status: Mapped[str] = mapped_column(String(24), default="text")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AIPlatformConfiguration(Base, TimestampMixin):
    """Non-secret legacy platform policy; provider credentials live in encrypted provider rows."""

    __tablename__ = "ai_platform_configurations"
    __table_args__ = (
        UniqueConstraint("singleton_key"),
        CheckConstraint("reasoning_effort IN ('none', 'low', 'medium', 'high', 'xhigh', 'max')", name="ai_platform_reasoning_effort"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    singleton_key: Mapped[str] = mapped_column(String(16), default="platform")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    provider: Mapped[str] = mapped_column(String(80), default="openai")
    model_name: Mapped[str] = mapped_column(String(120), default="gpt-5.6-terra")
    support_model_name: Mapped[str] = mapped_column(String(120), default="gpt-5.6-luna")
    reasoning_effort: Mapped[str] = mapped_column(String(16), default="medium")
    max_credit_budget: Mapped[int] = mapped_column(Integer, default=250)
    allow_file_uploads: Mapped[bool] = mapped_column(Boolean, default=True)
    system_instructions: Mapped[str] = mapped_column(Text, default="")
    organization_byok_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    organization_byok_provider_types: Mapped[list[str]] = mapped_column(
        JSON,
        default=lambda: ["openai", "anthropic", "google_gemini", "azure_openai"],
    )
    custom_ai_endpoints_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    organization_ai_allowed_hosts: Mapped[list[str]] = mapped_column(JSON, default=list)
    organization_ai_allowed_cidrs: Mapped[list[str]] = mapped_column(JSON, default=list)
    monthly_ai_budget_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    ai_cost_variance_tolerance_usd: Mapped[Decimal] = mapped_column(
        Numeric(14, 6), default=Decimal("0.01")
    )
    ai_cost_variance_tolerance_percent: Mapped[Decimal] = mapped_column(
        Numeric(7, 4), default=Decimal("1.0")
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ProjectAIConfiguration(Base, TimestampMixin):
    __tablename__ = "project_ai_configurations"
    __table_args__ = (
        UniqueConstraint("project_id"),
        CheckConstraint("default_mode IN ('advisor', 'plan', 'agent', 'goal')", name="project_ai_default_mode"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    default_mode: Mapped[str] = mapped_column(String(24), default="plan")
    allowed_modes: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["advisor", "plan", "agent", "goal"])
    max_credit_budget: Mapped[int] = mapped_column(Integer, default=25)
    system_instructions: Mapped[str] = mapped_column(Text, default="")
    allowed_model_names: Mapped[list[str]] = mapped_column(JSON, default=list)
    allowed_model_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    allowed_skill_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    context_policy: Mapped[str] = mapped_column(String(32), default="project_and_selection")
    write_policy: Mapped[str] = mapped_column(String(32), default="governed_review")
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class AISkill(Base, TimestampMixin):
    """Optional user/project playbook; built-ins stay in code and are not canonical project data."""

    __tablename__ = "ai_skills"
    __table_args__ = (CheckConstraint("scope IN ('project', 'user')", name="ai_skill_scope"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    instructions: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class AIProviderConfiguration(Base, TimestampMixin):
    """Encrypted credentials and runtime defaults for one administered provider."""

    __tablename__ = "ai_provider_configurations"
    __table_args__ = (
        UniqueConstraint("provider"),
        CheckConstraint("provider IN ('openai', 'anthropic')", name="ai_provider_configuration_provider"),
        CheckConstraint(
            "last_test_status IN ('untested', 'healthy', 'failed')",
            name="ai_provider_configuration_test_status",
        ),
        CheckConstraint(
            "cost_sync_status IN ('unconfigured', 'queued', 'syncing', 'healthy', 'failed')",
            name="ai_provider_configuration_cost_sync_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(80), index=True)
    encrypted_api_key: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    default_model_name: Mapped[str] = mapped_column(String(160), default="")
    support_model_name: Mapped[str] = mapped_column(String(160), default="")
    last_test_status: Mapped[str] = mapped_column(String(20), default="untested")
    last_test_error: Mapped[str] = mapped_column(Text, default="")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    encrypted_cost_admin_key: Mapped[str] = mapped_column(Text, default="")
    cost_sync_enabled: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    cost_scope_id: Mapped[str] = mapped_column(String(200), default="")
    cost_sync_status: Mapped[str] = mapped_column(String(20), default="unconfigured", index=True)
    cost_sync_error: Mapped[str] = mapped_column(Text, default="")
    cost_sync_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_sync_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_sync_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_sync_through: Mapped[date | None] = mapped_column(Date, nullable=True)
    cost_backfill_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class AIProviderCostSnapshot(Base, TimestampMixin):
    """Latest provider-reported daily cost for one administered billing scope."""

    __tablename__ = "ai_provider_cost_snapshots"
    __table_args__ = (
        UniqueConstraint("provider", "scope_id", "bucket_start"),
        CheckConstraint("currency = 'USD'", name="ai_provider_cost_snapshot_currency"),
        Index(
            "ix_ai_provider_cost_snapshots_provider_scope_bucket",
            "provider",
            "scope_id",
            "bucket_start",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(80), index=True)
    scope_id: Mapped[str] = mapped_column(String(200), default="")
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    bucket_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reported_cost_usd: Mapped[Decimal] = mapped_column(Numeric(14, 6), default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    components: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(80))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class OrganizationAIProviderConnection(Base, TimestampMixin):
    """Encrypted organisation-owned provider credentials and endpoint metadata."""

    __tablename__ = "organization_ai_provider_connections"
    __table_args__ = (
        UniqueConstraint("organization_id", "provider"),
        CheckConstraint(
            "provider IN ('openai', 'anthropic', 'google_gemini', 'azure_openai', 'custom_openai_compatible')",
            name="organization_ai_provider_connection_provider",
        ),
        CheckConstraint(
            "last_test_status IN ('untested', 'healthy', 'failed')",
            name="organization_ai_provider_connection_test_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(80), index=True)
    encrypted_api_key: Mapped[str] = mapped_column(Text, default="")
    endpoint_url: Mapped[str] = mapped_column(String(500), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_test_status: Mapped[str] = mapped_column(String(20), default="untested")
    last_test_error: Mapped[str] = mapped_column(Text, default="")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class OrganizationAIModel(Base, TimestampMixin):
    """One discovered or manually configured model on an organisation connection."""

    __tablename__ = "organization_ai_models"
    __table_args__ = (
        UniqueConstraint("connection_id", "model_id"),
        CheckConstraint(
            "last_test_status IN ('untested', 'healthy', 'failed')",
            name="organization_ai_model_test_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_ai_provider_connections.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    model_id: Mapped[str] = mapped_column(String(200), index=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(40), default="manual")
    raw_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    supported_reasoning_efforts: Mapped[list[str]] = mapped_column(JSON, default=list)
    default_reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    capability_source: Mapped[str] = mapped_column(String(80), default="connection_test")
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_test_status: Mapped[str] = mapped_column(String(20), default="untested")
    last_test_error: Mapped[str] = mapped_column(Text, default="")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class AIModelCatalogEntry(Base, TimestampMixin):
    """Administrator-governed model discovery, pricing gate, and capabilities."""

    __tablename__ = "ai_model_catalog_entries"
    __table_args__ = (
        UniqueConstraint("provider", "model_id"),
        CheckConstraint("provider IN ('openai', 'anthropic')", name="ai_model_catalog_provider"),
        CheckConstraint(
            "status IN ('discovered', 'approved', 'disabled')",
            name="ai_model_catalog_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(80), index=True)
    model_id: Mapped[str] = mapped_column(String(160), index=True)
    display_name: Mapped[str] = mapped_column(String(160), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="discovered", index=True)
    source: Mapped[str] = mapped_column(String(80), default="provider_refresh")
    raw_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    is_available: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    supported_reasoning_efforts: Mapped[list[str]] = mapped_column(JSON, default=list)
    default_reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    capability_source: Mapped[str] = mapped_column(String(80), default="unknown")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class AIOrchestrationOverride(Base, TimestampMixin):
    """Optional administrator model/Depth override for one orchestration role."""

    __tablename__ = "ai_orchestration_overrides"
    __table_args__ = (
        UniqueConstraint("role_key"),
        CheckConstraint(
            "role_key IN ('intent_router', 'advisor', 'bpmn', 'org_chart', 'dbml', "
            "'timeline', 'docs', 'generic_canvas')",
            name="ai_orchestration_override_role",
        ),
        CheckConstraint(
            "provider IN ('', 'openai', 'anthropic')",
            name="ai_orchestration_override_provider",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    role_key: Mapped[str] = mapped_column(String(32), index=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    provider: Mapped[str] = mapped_column(String(80), default="")
    model_name: Mapped[str] = mapped_column(String(160), default="")
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class AgentRun(Base, TimestampMixin):
    """Durable, provider-neutral execution state for one governed AI task."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'leased', 'running', 'waiting_review', 'completed', 'rejected', 'failed', 'cancelled')",
            name="agent_run_status",
        ),
        CheckConstraint("progress >= 0 AND progress <= 100", name="agent_run_progress"),
        CheckConstraint("credit_budget > 0 AND credit_budget <= 250", name="agent_run_credit_budget"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_conversations.id", ondelete="SET NULL"), nullable=True, index=True)
    goal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_goals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    goal_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_versions.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    provider: Mapped[str] = mapped_column(String(80), default="")
    model_name: Mapped[str] = mapped_column(String(120), default="")
    model_selection_id: Mapped[str] = mapped_column(String(260), default="", index=True)
    credential_source: Mapped[str] = mapped_column(String(24), default="platform", index=True)
    organization_ai_provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_ai_provider_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    worker_id: Mapped[str] = mapped_column(String(160), default="")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    credit_budget: Mapped[int] = mapped_column(Integer, default=25)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    lease_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentRunStep(Base, TimestampMixin):
    """API-owned durable checkpoint for one router or specialist graph node."""

    __tablename__ = "agent_run_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "step_key"),
        CheckConstraint("sequence >= 0", name="agent_run_step_sequence"),
        CheckConstraint("attempt >= 0", name="agent_run_step_attempt"),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="agent_run_step_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    step_key: Mapped[str] = mapped_column(String(96))
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    role: Mapped[str] = mapped_column(String(32), index=True)
    domain: Mapped[str] = mapped_column(String(32), default="", index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(80), default="")
    model_name: Mapped[str] = mapped_column(String(160), default="")
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIGoal(Base, TimestampMixin):
    """Persistent project objective advanced through bounded, durable agent turns."""

    __tablename__ = "ai_goals"
    __table_args__ = (
        UniqueConstraint("project_id", "active_slot", name="uq_ai_goal_active_project_slot"),
        CheckConstraint(
            "status IN ('active', 'paused', 'budget_limited', 'awaiting_review', 'completed', 'failed', 'cancelled', 'undone')",
            name="ai_goal_status",
        ),
        CheckConstraint("effective_credit_cap > 0 AND effective_credit_cap <= 250", name="ai_goal_credit_cap"),
        CheckConstraint("credits_consumed >= 0", name="ai_goal_credits_consumed"),
        CheckConstraint("step_count >= 0", name="ai_goal_step_count"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    objective: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    active_slot: Mapped[bool | None] = mapped_column(Boolean, default=True, nullable=True)
    provider: Mapped[str] = mapped_column(String(80))
    model_name: Mapped[str] = mapped_column(String(160))
    model_selection_id: Mapped[str] = mapped_column(String(260), default="", index=True)
    credential_source: Mapped[str] = mapped_column(String(24), default="platform", index=True)
    organization_ai_provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_ai_provider_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    user_credit_cap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effective_credit_cap: Mapped[int] = mapped_column(Integer)
    credits_consumed: Mapped[int] = mapped_column(Integer, default=0)
    pre_goal_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_versions.id", ondelete="RESTRICT"), index=True
    )
    last_project_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_versions.id", ondelete="RESTRICT"), index=True
    )
    final_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(native_uuid=False), nullable=True, index=True
    )
    review_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(native_uuid=False), nullable=True, index=True
    )
    step_count: Mapped[int] = mapped_column(Integer, default=0)
    latest_evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    pause_reason: Mapped[str] = mapped_column(Text, default="")
    no_progress_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIGoalEvent(Base):
    """Append-only lifecycle and evidence history for a durable Goal."""

    __tablename__ = "ai_goal_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    goal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_goals.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class AgentRunEvent(Base):
    """Append-only progress and lifecycle history for an agent run."""

    __tablename__ = "agent_run_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class OperationalWorker(Base):
    """Ephemeral service heartbeat state, independent of project content."""

    __tablename__ = "operational_workers"
    __table_args__ = (
        CheckConstraint("kind IN ('agent', 'scheduler')", name="operational_worker_kind"),
        CheckConstraint("status IN ('online', 'stopping', 'error')", name="operational_worker_status"),
        CheckConstraint("capacity >= 1 AND capacity <= 64", name="operational_worker_capacity"),
        CheckConstraint(
            "active_jobs >= 0 AND active_jobs <= capacity",
            name="operational_worker_active_jobs",
        ),
    )
    worker_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    status: Mapped[str] = mapped_column(String(24), default="online", index=True)
    capacity: Mapped[int] = mapped_column(Integer, default=1)
    active_jobs: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(80), default="")
    model_name: Mapped[str] = mapped_column(String(120), default="")
    version: Mapped[str] = mapped_column(String(80), default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ProductAnalyticsEvent(Base):
    """Short-lived consented product signal with no person, device, URL, or project identity."""

    __tablename__ = "product_analytics_events"
    __table_args__ = (
        CheckConstraint(
            "event_name IN ('page_view', 'register_cta', 'sign_in_cta', 'pricing_cta', 'analytics_enabled')",
            name="product_analytics_event_name",
        ),
        CheckConstraint(
            "surface IN ('home', 'pricing', 'terms', 'privacy', 'cookies', 'login', 'register')",
            name="product_analytics_surface",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    event_name: Mapped[str] = mapped_column(String(40), index=True)
    surface: Mapped[str] = mapped_column(String(24), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


# Public pages, plus app sections normalised so no project or board IDs are
# kept.  Every visit is logged for traffic monitoring and security under
# legitimate interests, independently of the optional analytics choice.
PUBLIC_PAGE_VIEW_PATHS = (
    "/", "/pricing", "/technical", "/legal/terms", "/legal/privacy", "/legal/cookies", "/login", "/register",
)
APP_PAGE_VIEW_PATHS = ("/projects", "/projects/board", "/admin", "/invitation")
SITE_PAGE_VIEW_PATHS = PUBLIC_PAGE_VIEW_PATHS + APP_PAGE_VIEW_PATHS
PAGE_VIEW_CONSENT_STATES = ("granted", "declined", "unset")


class SitePageView(Base):
    """One page view with the visitor's IP address, browser and consent choice.

    Kept for 90 days.  ``consent`` records the visitor's optional-analytics
    choice at the time (null for views logged before it was recorded).
    """

    __tablename__ = "site_page_views"
    __table_args__ = (
        CheckConstraint(
            "path IN (" + ", ".join(f"'{path}'" for path in SITE_PAGE_VIEW_PATHS) + ")",
            name="site_page_view_path",
        ),
        CheckConstraint("device IN ('desktop', 'mobile')", name="site_page_view_device"),
        CheckConstraint(
            "consent IS NULL OR consent IN ('granted', 'declined', 'unset')",
            name="site_page_view_consent",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    path: Mapped[str] = mapped_column(String(32), index=True)
    # Referring site or campaign tag for an arrival from outside; null is direct.
    source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # True for the first page of a visit, i.e. the visitor arrived from outside.
    entrance: Mapped[bool] = mapped_column(Boolean, default=False)
    device: Mapped[str] = mapped_column(String(8))
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True, index=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    consent: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class AIUsageEvent(Base):
    """Append-only organization billing evidence emitted at the provider boundary."""

    __tablename__ = "ai_usage_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('reservation', 'consumption', 'release')",
            name="ai_usage_event_type",
        ),
        CheckConstraint("consumed_credits >= 0", name="ai_usage_consumed_credits"),
        CheckConstraint("execution_units >= 0", name="ai_usage_execution_units"),
        CheckConstraint(
            "credential_source IN ('platform', 'organization')",
            name="ai_usage_credential_source",
        ),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND cached_input_tokens >= 0 "
            "AND cache_creation_input_tokens >= 0 AND cache_creation_5m_input_tokens >= 0 "
            "AND cache_creation_1h_input_tokens >= 0 "
            "AND cached_input_tokens + cache_creation_input_tokens <= input_tokens "
            "AND cache_creation_5m_input_tokens + cache_creation_1h_input_tokens <= cache_creation_input_tokens",
            name="ai_usage_token_counts",
        ),
        CheckConstraint(
            "(event_type = 'reservation' AND credential_source = 'platform' AND reservation_delta > 0 AND consumed_credits = 0) OR "
            "(event_type = 'consumption' AND reservation_delta <= 0 AND provider != '' AND provider_request_id IS NOT NULL "
            "AND ((credential_source = 'platform' AND consumed_credits > 0) OR "
            "(credential_source = 'organization' AND consumed_credits = 0))) OR "
            "(event_type = 'release' AND credential_source = 'platform' AND reservation_delta < 0 AND consumed_credits = 0)",
            name="ai_usage_event_shape",
        ),
        UniqueConstraint("organization_id", "provider", "provider_request_id"),
        Index(
            "ix_ai_usage_dashboard",
            "credential_source",
            "event_type",
            "created_at",
            "provider",
            "model_name",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agent_run_step_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_run_steps.id", ondelete="SET NULL"), nullable=True, index=True
    )
    organization_ai_provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_ai_provider_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(16), index=True)
    period_start: Mapped[date] = mapped_column(Date, index=True)
    reservation_delta: Mapped[int] = mapped_column(Integer, default=0)
    consumed_credits: Mapped[int] = mapped_column(Integer, default=0)
    execution_units: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_5m_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_1h_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    actual_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    provider: Mapped[str] = mapped_column(String(80), default="")
    model_name: Mapped[str] = mapped_column(String(120), default="")
    provider_request_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    credential_source: Mapped[str] = mapped_column(String(24), default="platform", index=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class BpmnDraftBase(Base, TimestampMixin):
    """A signed, self-contained baseline for durable canvas draft edits."""

    __tablename__ = "bpmn_draft_bases"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    definition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bpmn_definitions.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    process_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("canvas_nodes.id", ondelete="CASCADE"), index=True)
    definition_revision: Mapped[int] = mapped_column(Integer)
    validated_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True)
    definition_fingerprint: Mapped[str] = mapped_column(String(64))
    version_fingerprint: Mapped[str] = mapped_column(String(64))
    graph_sha256: Mapped[str] = mapped_column(String(64))
    semantic_sha256: Mapped[str] = mapped_column(String(64))
    diagram_sha256: Mapped[str] = mapped_column(String(64))
    projection_sha256: Mapped[str] = mapped_column(String(64))
    snapshot_sha256: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    signature: Mapped[str] = mapped_column(String(64))


class BpmnDraftEdit(Base, TimestampMixin):
    """Ordered, recoverable canvas edits; canonical materialization is separate."""

    __tablename__ = "bpmn_draft_edits"
    __table_args__ = (
        UniqueConstraint("definition_id", "actor_key", "client_request_id", name="uq_bpmn_draft_actor_request"),
        UniqueConstraint("definition_id", "board_revision", name="uq_bpmn_draft_board_revision"),
        CheckConstraint("board_revision > 0", name="bpmn_draft_positive_revision"),
        Index("ix_bpmn_draft_pending", "definition_id", "pending", "board_revision"),
        Index("ix_bpmn_draft_project_heads", "project_id", "definition_id", "board_revision"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    base_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bpmn_draft_bases.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    definition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bpmn_definitions.id", ondelete="CASCADE"), index=True)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    process_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("canvas_nodes.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(200))
    actor_key: Mapped[str] = mapped_column(String(36))
    client_request_id: Mapped[str] = mapped_column(String(100))
    request_sha256: Mapped[str] = mapped_column(String(64))
    board_revision: Mapped[int] = mapped_column(Integer)
    previous_signature: Mapped[str] = mapped_column(String(64), default="")
    signature: Mapped[str] = mapped_column(String(64))
    resolution_signature: Mapped[str] = mapped_column(String(64))
    operations: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    before_rows: Mapped[dict[str, Any]] = mapped_column(JSON)
    after_rows: Mapped[dict[str, Any]] = mapped_column(JSON)
    projection_sha256: Mapped[str] = mapped_column(String(64))
    receipt: Mapped[dict[str, Any]] = mapped_column(JSON)
    pending: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sql_text("true"))
    materialized_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True)



class BpmnDefinition(Base, TimestampMixin):
    """Canonical BPMN semantics and XML/DI for one reusable process model."""

    __tablename__ = "bpmn_definitions"
    __table_args__ = (
        UniqueConstraint("process_model_object_id"),
        CheckConstraint("revision >= 0", name="bpmn_definition_revision"),
        CheckConstraint(
            "conformance_class IN ('process_modeling')",
            name="bpmn_definition_conformance_class",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    process_model_object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_objects.id", ondelete="CASCADE"), index=True
    )
    standard_version: Mapped[str] = mapped_column(String(16), default="2.0.2")
    conformance_class: Mapped[str] = mapped_column(String(32), default="process_modeling")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    semantic_document: Mapped[dict[str, Any]] = mapped_column(BpmnSemanticJSON(), default=dict)
    canonical_xml: Mapped[str] = mapped_column(CompressedText(), default="")
    validation_report: Mapped[dict[str, Any]] = mapped_column(CompressedJSON(), default=dict)
    validated_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class SupportTicket(Base, TimestampMixin):
    """User-to-platform support case, deliberately outside project content."""

    __tablename__ = "support_tickets"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'in_progress', 'waiting_on_requester', 'resolved', 'closed')",
            name="support_ticket_status",
        ),
        CheckConstraint(
            "priority IN ('normal', 'high', 'urgent')",
            name="support_ticket_priority",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requester_email: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="open", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="normal", index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SupportTicketEvent(Base):
    """Append-only conversation and status evidence for one support case."""

    __tablename__ = "support_ticket_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('created', 'comment', 'status_changed', 'priority_changed', 'assignment_changed')",
            name="support_ticket_event_type",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("support_tickets.id", ondelete="CASCADE"), index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class DataRightsRequest(Base, TimestampMixin):
    """Auditable personal-data request lifecycle, independent of project content."""

    __tablename__ = "data_rights_requests"
    __table_args__ = (
        CheckConstraint(
            "request_type IN ('access', 'export', 'correction', 'restriction', 'deletion')",
            name="data_rights_request_type",
        ),
        CheckConstraint(
            "status IN ('submitted', 'in_review', 'waiting_on_requester', 'fulfilled', 'rejected', 'cancelled')",
            name="data_rights_request_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requester_email: Mapped[str] = mapped_column(String(320), index=True)
    request_type: Mapped[str] = mapped_column(String(24), index=True)
    status: Mapped[str] = mapped_column(String(32), default="submitted", index=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_summary: Mapped[str] = mapped_column(Text, default="")


class ProjectVersion(Base, TimestampMixin):
    """An immutable project snapshot/diff with optional governed release metadata."""

    __tablename__ = "project_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "sequence"),
        CheckConstraint("artifact_kind IN ('snapshot', 'diff')", name="project_version_artifact_kind"),
        CheckConstraint(
            "release_status IN ('unreleased', 'released', 'withdrawn')",
            name="project_version_release_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(200))
    artifact_kind: Mapped[str] = mapped_column(String(16))
    trigger_reason: Mapped[str] = mapped_column(String(40))
    chain_length: Mapped[int] = mapped_column(Integer, default=0)
    accumulated_diff_bytes: Mapped[int] = mapped_column(Integer, default=0)
    full_state_bytes: Mapped[int] = mapped_column(Integer, default=0)
    diff_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    release_status: Mapped[str] = mapped_column(String(16), default="unreleased", index=True)
    release_notes: Mapped[str] = mapped_column(Text, default="")
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    goal_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(native_uuid=False), nullable=True, index=True
    )
    ai_provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ProjectVersionArtifact(Base):
    """Compressed, checksummed canonical state or diff for one project version."""

    __tablename__ = "project_version_artifacts"
    __table_args__ = (
        CheckConstraint("payload_type IN ('state', 'diff')", name="project_version_payload_type"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_versions.id", ondelete="CASCADE"), unique=True, index=True
    )
    payload_type: Mapped[str] = mapped_column(String(16))
    checksum: Mapped[str] = mapped_column(String(64))
    raw_byte_count: Mapped[int] = mapped_column(Integer)
    compressed_byte_count: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary)


class ProjectVersionBlob(Base):
    """Immutable, project-scoped content-addressed data shared by versions."""

    __tablename__ = "project_version_blobs"
    __table_args__ = (
        UniqueConstraint("project_id", "checksum"),
        CheckConstraint("schema_version = 1", name="project_version_blob_schema_version"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    checksum: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    raw_byte_count: Mapped[int] = mapped_column(Integer)
    compressed_byte_count: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ProjectVersionSubject(Base, TimestampMixin):
    """Searchable, immutable subject metadata for one project version."""

    __tablename__ = "project_version_subjects"
    __table_args__ = (
        UniqueConstraint("version_id", "subject_type", "subject_id"),
        CheckConstraint(
            "subject_type IN ('project', 'board', 'bpmn', 'database', 'timeline', 'document', 'activity', 'other')",
            name="project_version_subject_type",
        ),
        CheckConstraint("change_kind IN ('added', 'changed', 'removed')", name="project_version_subject_change_kind"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("project_versions.id", ondelete="CASCADE"), index=True)
    subject_type: Mapped[str] = mapped_column(String(24), index=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), index=True)
    subject_name: Mapped[str] = mapped_column(String(300))
    subject_sequence: Mapped[int] = mapped_column(Integer)
    change_kind: Mapped[str] = mapped_column(String(16))
    access_resource_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    access_resource_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(native_uuid=False), nullable=True, index=True)


class VersionSignoffPolicy(Base, TimestampMixin):
    """A current required signer for future versions of one governed subject."""

    __tablename__ = "version_signoff_policies"
    __table_args__ = (UniqueConstraint("project_id", "subject_type", "subject_id", "signer_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    subject_type: Mapped[str] = mapped_column(String(24), index=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), index=True)
    signer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    assigned_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class VersionSubjectSignoff(Base, TimestampMixin):
    """One signer's decision against one immutable version subject."""

    __tablename__ = "version_subject_signoffs"
    __table_args__ = (
        UniqueConstraint("version_subject_id", "signer_id"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'changes_requested')",
            name="version_subject_signoff_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    version_subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_version_subjects.id", ondelete="CASCADE"), index=True
    )
    signer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    comment: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProjectVersionReview(Base, TimestampMixin):
    """A review decision made against one immutable project version."""

    __tablename__ = "project_version_reviews"
    __table_args__ = (
        UniqueConstraint("version_id", "reviewer_id"),
        Index(
            "uq_project_version_reviews_goal_lead",
            "goal_id",
            unique=True,
            sqlite_where=sql_text("is_lead = 1"),
            postgresql_where=sql_text("is_lead"),
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'changes_requested', 'cancelled')",
            name="project_version_review_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_versions.id", ondelete="CASCADE"), index=True
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    requested_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    goal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_goals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_lead: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    comment: Mapped[str] = mapped_column(Text, default="")


class ProcessReleaseFeedEvent(Base):
    """Append-only released or withdrawn BPMN feed event."""

    __tablename__ = "process_release_feed_events"
    __table_args__ = (
        UniqueConstraint("project_id", "project_sequence", "ordinal"),
        CheckConstraint("event_type IN ('released', 'withdrawn')", name="process_release_feed_event_type"),
        CheckConstraint("ordinal > 0", name="process_release_feed_event_positive_ordinal"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("project_versions.id", ondelete="RESTRICT"), index=True)
    definition_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), index=True)
    project_sequence: Mapped[int] = mapped_column(Integer, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(16), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class ProjectAuditEvent(Base):
    """Append-only record of governed changes and security-relevant actions."""

    __tablename__ = "project_audit_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="project")
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(native_uuid=False), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="user")
    request_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class PlatformAuditEvent(Base):
    """Append-only audit event for account and platform administration."""

    __tablename__ = "platform_audit_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(native_uuid=False), nullable=True, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class Board(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "boards"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    folder_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("board_folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), default="Untitled board")
    camera: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    layers: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    revision: Mapped[int] = mapped_column(Integer, default=0)


class CanvasNode(Base, OptionalModelObjectMember, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "canvas_nodes"
    __table_args__ = (
        Index(
            "uq_canvas_nodes_live_bpmn_container_model_object",
            "model_object_id",
            unique=True,
            sqlite_where=sql_text(
                "deleted_at IS NULL AND node_type = 'bpmnContainer' "
                "AND model_object_id IS NOT NULL"
            ),
            postgresql_where=sql_text(
                "deleted_at IS NULL AND node_type = 'bpmnContainer' "
                "AND model_object_id IS NOT NULL"
            ),
        ),
        Index("ix_canvas_nodes_board_x", "board_id", "x"),
        Index("ix_canvas_nodes_board_y", "board_id", "y"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    source_model_object_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_objects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    node_type: Mapped[str] = mapped_column(String(32))
    x: Mapped[float] = mapped_column(default=0)
    y: Mapped[float] = mapped_column(default=0)
    width: Mapped[float] = mapped_column(default=160)
    height: Mapped[float] = mapped_column(default=80)
    style: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    label: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    layer_index: Mapped[int] = mapped_column(Integer, default=0)
    lift: Mapped[int] = mapped_column(Integer, default=0)
    parent_node_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("canvas_nodes.id"), nullable=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    editor_source: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=0)


class CanvasEdge(Base, OptionalModelObjectMember, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "canvas_edges"
    __table_args__ = (
        Index("ix_canvas_edges_board_source", "board_id", "source_node_id"),
        Index("ix_canvas_edges_board_target", "board_id", "target_node_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    source_node_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("canvas_nodes.id"), nullable=True)
    target_node_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("canvas_nodes.id"), nullable=True)
    source: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    target: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    waypoints: Mapped[list[dict[str, float]]] = mapped_column(JSON, default=list)
    routing: Mapped[str] = mapped_column(String(24), default="smoothstep")
    style: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    label: Mapped[str] = mapped_column(String(500), default="")
    directed: Mapped[bool] = mapped_column(Boolean, default=False)
    rewirable: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=0)


class Timeline(Base, ModelObjectMember, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "timelines"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    range_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    range_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    display_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (CheckConstraint("range_end IS NULL OR range_start IS NULL OR range_end >= range_start", name="range_order"),)


class TimelinePlacement(Base, TimestampMixin):
    __tablename__ = "timeline_placements"
    __table_args__ = (UniqueConstraint("board_id", "timeline_id"), UniqueConstraint("canvas_node_id"))
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    canvas_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("canvas_nodes.id", ondelete="CASCADE"))


class TimelineLane(Base, TimestampMixin):
    __tablename__ = "timeline_lanes"
    __table_args__ = (UniqueConstraint("timeline_id", "sort_order"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    timeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("timeline_lanes.id", ondelete="RESTRICT"), nullable=True, index=True)
    label: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    sibling_order: Mapped[int] = mapped_column(Integer, default=0)
    collapsed: Mapped[bool] = mapped_column(Boolean, default=False)
    base_height: Mapped[int] = mapped_column(Integer, default=56)


class Task(Base, ModelObjectMember, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "tasks"
    __table_args__ = (CheckConstraint("progress >= 0 AND progress <= 100", name="progress_range"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="not_started")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    is_milestone: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_values: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    deliverables_revision: Mapped[int] = mapped_column(Integer, default=0)


class TimelineTask(Base, TimestampMixin):
    __tablename__ = "timeline_tasks"
    __table_args__ = (
        UniqueConstraint("timeline_id", "task_id"),
        CheckConstraint("finish_date >= start_date", name="schedule_order"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    timeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("timeline_tasks.id"), nullable=True)
    sibling_order: Mapped[int] = mapped_column(Integer, default=0)
    lane_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timeline_lanes.id"), index=True)
    stack_index: Mapped[int] = mapped_column(Integer, default=0)
    start_date: Mapped[date] = mapped_column(Date)
    finish_date: Mapped[date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer, default=0)


class CombinedTimelineView(Base, TimestampMixin):
    __tablename__ = "combined_timeline_views"
    __table_args__ = (
        UniqueConstraint("canvas_node_id", name="uq_combined_timeline_views_canvas_node"),
        CheckConstraint("mode IN ('live', 'copy')", name="combined_timeline_view_mode"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    board_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    canvas_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("canvas_nodes.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    mode: Mapped[str] = mapped_column(String(16), default="live")
    hierarchy_filter: Mapped[str] = mapped_column(String(32), default="level:1", server_default="level:1")
    grid_frequency: Mapped[str] = mapped_column(String(16), default="auto", server_default="auto")
    range_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    range_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    working_timeline_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("timelines.id", ondelete="SET NULL"), nullable=True, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=0)


class UserCombinedTimelinePreference(Base, TimestampMixin):
    __tablename__ = "user_combined_timeline_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "view_id"),
        CheckConstraint(
            "grid_frequency IS NULL OR grid_frequency IN ('auto', 'daily', 'weekly', 'fortnightly', 'monthly')",
            name="user_combined_timeline_preference_grid_frequency",
        ),
        CheckConstraint(
            "(range_start IS NULL AND range_end IS NULL) OR "
            "(range_start IS NOT NULL AND range_end IS NOT NULL AND range_end >= range_start)",
            name="user_combined_timeline_preference_range",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    view_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("combined_timeline_views.id", ondelete="CASCADE"), index=True)
    hierarchy_filter: Mapped[str | None] = mapped_column(String(32), nullable=True)
    grid_frequency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    range_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    range_end: Mapped[date | None] = mapped_column(Date, nullable=True)


class CombinedTimelineSource(Base, TimestampMixin):
    __tablename__ = "combined_timeline_sources"
    __table_args__ = (
        UniqueConstraint("view_id", "timeline_id", name="uq_combined_timeline_sources_view_timeline"),
        UniqueConstraint("view_id", "sort_order", name="uq_combined_timeline_sources_view_sort"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    view_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("combined_timeline_views.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("timelines.id", ondelete="SET NULL"), nullable=True, index=True
    )
    timeline_name: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class CombinedTimelineActivityLink(Base, TimestampMixin):
    __tablename__ = "combined_timeline_activity_links"
    __table_args__ = (
        UniqueConstraint("view_id", "source_timeline_task_id", name="uq_combined_timeline_links_view_source_task"),
        UniqueConstraint("view_id", "copy_timeline_task_id", name="uq_combined_timeline_links_view_copy_task"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    view_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("combined_timeline_views.id", ondelete="CASCADE"), index=True)
    source_timeline_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("timelines.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_timeline_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("timeline_tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    copy_timeline_task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("timeline_tasks.id", ondelete="CASCADE"), index=True
    )
    source_timeline_name: Mapped[str] = mapped_column(String(200))
    source_lane_label: Mapped[str] = mapped_column(String(200), default="Work")
    source_task_revision: Mapped[int] = mapped_column(Integer, default=0)


class TimelineDependency(Base, TimestampMixin):
    __tablename__ = "timeline_dependencies"
    __table_args__ = (
        UniqueConstraint("timeline_id", "predecessor_id", "successor_id"),
        CheckConstraint("predecessor_id != successor_id", name="different_endpoints"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    timeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    predecessor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timeline_tasks.id", ondelete="CASCADE"), index=True)
    successor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timeline_tasks.id", ondelete="CASCADE"), index=True)
    dependency_type: Mapped[str] = mapped_column(String(32), default="finish_to_start")
    lag_days: Mapped[int] = mapped_column(Integer, default=0)


class TaskAssignment(Base, TimestampMixin):
    __tablename__ = "task_assignments"
    __table_args__ = (UniqueConstraint("task_id", "subject_key", "responsibility"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    subject_key: Mapped[str] = mapped_column(String(200))
    subject_label: Mapped[str] = mapped_column(String(200))
    responsibility: Mapped[str] = mapped_column(String(16), default="responsible")


class TaskDeliverable(Base, TimestampMixin):
    """A structured output attached to one project activity."""

    __tablename__ = "task_deliverables"
    __table_args__ = (
        UniqueConstraint("task_id", "external_key"),
        CheckConstraint(
            "kind IN ('project_document', 'board', 'bpmn_definition', 'project_version', "
            "'repository_file', 'ci_run', 'external_url')",
            name="task_deliverable_kind",
        ),
        CheckConstraint(
            "status IN ('planned', 'available', 'verified', 'superseded')",
            name="task_deliverable_status",
        ),
        CheckConstraint("sort_order >= 0", name="task_deliverable_sort_order"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    external_key: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(24), default="planned", index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    project_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    board_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("boards.id", ondelete="SET NULL"), nullable=True, index=True
    )
    bpmn_definition_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bpmn_definitions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )

    repository: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_revision: Mapped[str | None] = mapped_column(String(40), nullable=True)
    repository_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    updated_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)


class UserTimelinePreference(Base, TimestampMixin):
    __tablename__ = "user_timeline_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "timeline_id"),
        CheckConstraint(
            "grid_frequency IS NULL OR grid_frequency IN ('auto', 'daily', 'weekly', 'fortnightly', 'monthly')",
            name="user_timeline_preference_grid_frequency",
        ),
        CheckConstraint(
            "(visible_range_start IS NULL AND visible_range_end IS NULL) OR "
            "(visible_range_start IS NOT NULL AND visible_range_end IS NOT NULL AND visible_range_end >= visible_range_start)",
            name="user_timeline_preference_visible_range",
        ),
        CheckConstraint(
            "sort_mode IN ('outline', 'start_asc', 'start_desc')",
            name="user_timeline_preference_sort_mode",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    hierarchy_filter: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lane_hierarchy_filter: Mapped[str | None] = mapped_column(String(32), nullable=True)
    expanded_branches: Mapped[list[str]] = mapped_column(JSON, default=list)
    table_preferences: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    user_filter_ids: Mapped[list[str]] = mapped_column(JSON, default=list, server_default=sql_text("'[]'"))
    sort_mode: Mapped[str] = mapped_column(String(16), default="outline", server_default="outline")
    grid_frequency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    visible_range_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    visible_range_end: Mapped[date | None] = mapped_column(Date, nullable=True)


class UserProjectPreference(Base, TimestampMixin):
    __tablename__ = "user_project_preferences"
    __table_args__ = (UniqueConstraint("user_id", "project_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    pane_state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    export_settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    collaboration_settings: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=sql_text("'{}'")
    )


class ProjectPresenceLease(Base):
    """Short-lived connection metadata; cursor coordinates are never stored."""

    __tablename__ = "project_presence_leases"
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    board_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("boards.id", ondelete="SET NULL"), nullable=True, index=True
    )
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class IdempotencyRecord(Base, TimestampMixin):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("user_id", "request_id", "operation_type"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[str] = mapped_column(String(100))
    operation_type: Mapped[str] = mapped_column(String(100))
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ProjectEventSequence(Base):
    __tablename__ = "project_event_sequences"
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, default=0)


Index("ix_canvas_nodes_board_active", CanvasNode.board_id, CanvasNode.deleted_at)
Index("ix_canvas_nodes_parent_board_active", CanvasNode.parent_node_id, CanvasNode.board_id, CanvasNode.deleted_at)
Index("ix_canvas_edges_board_active", CanvasEdge.board_id, CanvasEdge.deleted_at)
Index("ix_tasks_project_active", Task.project_id, Task.deleted_at)
Index("ix_project_documents_project_active", ProjectDocument.project_id, ProjectDocument.deleted_at)
