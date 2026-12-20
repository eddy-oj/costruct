from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import json
import math
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator, model_validator

from .ai_modes import normalize_ai_mode_alias, normalize_ai_mode_aliases


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class DbmlVersionCreate(ApiModel):
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=100_000)
    change_reason: str = Field(min_length=1, max_length=20_000)
    content: str = Field(max_length=5_000_000)
    schema_snapshot: dict[str, Any] = Field(default_factory=dict)
    examples: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    table_count: int = Field(default=0, ge=0, le=100_000)


class RegisterRequest(ApiModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    display_name: str = Field(min_length=1, max_length=160)


class LoginRequest(ApiModel):
    email: EmailStr
    password: str


class AccountEmailRequest(ApiModel):
    email: EmailStr


class AccountTokenRequest(ApiModel):
    token: str = Field(min_length=20, max_length=256)


class PasswordResetConfirm(AccountTokenRequest):
    password: str = Field(min_length=10, max_length=200)


class AccountMessage(ApiModel):
    message: str
    verification_required: bool = False


class ProductAnalyticsEventCreate(ApiModel):
    model_config = ConfigDict(extra="forbid")
    event_name: Literal[
        "page_view", "register_cta", "sign_in_cta", "pricing_cta", "analytics_enabled"
    ]
    surface: Literal["home", "pricing", "terms", "privacy", "cookies", "login", "register"]
    consent_version: Literal["2026-08-20"]


class SitePageViewCreate(ApiModel):
    model_config = ConfigDict(extra="forbid")
    path: Literal[
        "/", "/pricing", "/technical", "/legal/terms", "/legal/privacy", "/legal/cookies", "/login", "/register",
        "/projects", "/projects/board", "/admin", "/invitation",
    ]
    # Referring host or utm_source for an arrival from outside the site.
    source: str | None = Field(default=None, max_length=253)
    entrance: bool = False
    # The visitor's optional-analytics choice: allowed, essential only, or not yet chosen.
    consent: Literal["granted", "declined", "unset"] = "unset"


class DataRightsRequestCreate(ApiModel):
    request_type: Literal["access", "export", "correction", "restriction", "deletion"]


class DataRightsRequestPatch(ApiModel):
    status: Literal[
        "submitted", "in_review", "waiting_on_requester", "fulfilled", "rejected", "cancelled"
    ] | None = None
    assigned_to_id: UUID | None = None
    resolution_summary: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one data-rights field is required")
        return self


class UserView(ApiModel):
    id: UUID
    email: str
    display_name: str
    is_platform_admin: bool = False
    email_verified: bool = False
    first_run_welcome_status: Literal["pending", "viewed", "dismissed"] = "pending"
    canvas_tour_status: Literal["pending", "viewed", "dismissed"] = "pending"
    canvas_view_mode: Literal["2d", "3d"] = "3d"
    dbml_relationships_visible: bool = False
    mfa_enabled: bool = False


class UserOnboardingPatch(ApiModel):
    first_run_welcome_status: Literal["viewed", "dismissed"] | None = None
    canvas_tour_status: Literal["viewed", "dismissed"] | None = None

    @model_validator(mode="after")
    def require_change(self):
        if self.first_run_welcome_status is None and self.canvas_tour_status is None:
            raise ValueError("At least one onboarding field is required")
        return self


class UserPreferencesPatch(ApiModel):
    canvas_view_mode: Literal["2d", "3d"] | None = None
    dbml_relationships_visible: bool | None = Field(default=None, strict=True)

    @model_validator(mode="after")
    def require_change(self):
        if self.canvas_view_mode is None and self.dbml_relationships_visible is None:
            raise ValueError("At least one preference field is required")
        return self


class PlatformUserPatch(ApiModel):
    is_active: bool | None = None
    is_platform_admin: bool | None = None
    refresh_session_hours_override: int | None = Field(default=None, ge=1, le=168, strict=True)

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set:
            raise ValueError("At least one account change is required")
        if any(getattr(self, name) is None for name in ("is_active", "is_platform_admin") if name in self.model_fields_set):
            raise ValueError("Account status and admin access must be true or false")
        return self


class SuperAdminTransfer(ApiModel):
    user_id: UUID


class AdminDataObjectMutation(ApiModel):
    values: dict[str, Any] = Field(default_factory=dict, max_length=30)


class AuthResponse(ApiModel):
    access_token: str
    token_type: str = "bearer"
    user: UserView


class MFASetupResponse(ApiModel):
    setup_token: str
    secret: str
    provisioning_uri: str


class MFAConfirmRequest(ApiModel):
    setup_token: str = Field(min_length=20, max_length=2048)
    code: str = Field(min_length=6, max_length=32)


class MFAVerifyRequest(ApiModel):
    code: str = Field(min_length=6, max_length=32)


class MFAConfirmation(AuthResponse):
    recovery_codes: list[str] = Field(default_factory=list)


class MFAStatus(ApiModel):
    required: bool
    enabled: bool
    verified: bool
    verified_at: datetime | None = None


class ProjectCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    organization_id: UUID | None = None


class ProjectView(ApiModel):
    id: UUID
    name: str
    description: str
    owner_id: UUID
    organization_id: UUID
    project_role: Literal["viewer", "editor", "administrator", "owner"] | None = None
    member_count: int = 0
    can_open: bool = False
    can_manage_access: bool = False
    model_object_count: int = 0
    model_object_counted_at: datetime | None = None


class OrganizationPatch(ApiModel):
    name: str = Field(min_length=1, max_length=200)


class OrganizationAIPolicyPatch(ApiModel):
    is_enabled: bool | None = None
    allowed_modes: list[Literal["advisor", "plan", "agent", "goal", "guided", "planning"]] | None = Field(
        default=None,
        min_length=1,
        max_length=6,
    )
    max_credit_budget: int | None = Field(default=None, ge=1, le=250)
    allow_file_uploads: bool | None = None
    model_source_policy: Literal["platform_only", "organization_only", "mixed"] | None = None
    default_model_selection_id: str | None = Field(default=None, max_length=260)

    @field_validator("allowed_modes", mode="before")
    @classmethod
    def canonicalize_modes(cls, value):
        return normalize_ai_mode_aliases(value)


class OrganizationMembershipCreate(ApiModel):
    email: EmailStr
    role: Literal["administrator", "member"] = "member"


class OrganizationMembershipPatch(ApiModel):
    role: Literal["administrator", "member"]


class MemberAIAccessPatch(ApiModel):
    ai_access: Literal["allowed", "blocked"]
    goal_access: Literal["allowed", "blocked"]


class PlatformOrganizationPatch(ApiModel):
    plan_key: Literal["free", "pro", "team", "enterprise"]


class EntitlementOverridePut(ApiModel):
    plan_key: Literal["free", "pro", "team", "enterprise"]
    # ``self_hosted`` grants a manual production licence instead of changing
    # the organisation's Costruct-hosted capacity.
    deployment_type: Literal["hosted", "self_hosted"] = "hosted"
    reason: str = Field(min_length=3, max_length=500)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def require_licensable_self_hosted_plan(self):
        if self.deployment_type == "self_hosted" and self.plan_key == "free":
            raise ValueError("Evaluation is not a production licence")
        return self


class EntitlementOverrideClear(ApiModel):
    reason: str = Field(min_length=3, max_length=500)


class AdminCreditAdjustment(ApiModel):
    direction: Literal["add", "deduct"]
    amount_usd: Decimal = Field(gt=0, decimal_places=2, max_digits=12)
    reason: str = Field(min_length=3, max_length=500)


class SupportTicketCreate(ApiModel):
    organization_id: UUID | None = None
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=20_000)
    priority: Literal["normal", "high", "urgent"] = "normal"


class SupportAssistantMessage(ApiModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4_000)


class SupportAssistantRequest(ApiModel):
    message: str = Field(min_length=1, max_length=4_000)
    conversation_history: list[SupportAssistantMessage] = Field(default_factory=list, max_length=10)
    page_context: dict[str, str] = Field(default_factory=dict)


class SupportTicketRefinementRequest(ApiModel):
    intent: Literal["support", "bug_report", "feature_request", "billing", "feedback"] = "support"
    message: str = Field(min_length=1, max_length=4_000)
    conversation_history: list[SupportAssistantMessage] = Field(default_factory=list, max_length=10)
    page_context: dict[str, str] = Field(default_factory=dict)


class SupportTicketComment(ApiModel):
    message: str = Field(min_length=1, max_length=8_000)
    email_requester: bool = False


class SupportTicketPatch(ApiModel):
    status: Literal["open", "in_progress", "waiting_on_requester", "resolved", "closed"] | None = None
    priority: Literal["normal", "high", "urgent"] | None = None
    assigned_to_id: UUID | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set.intersection({"status", "priority", "assigned_to_id"}):
            raise ValueError("A status, priority, or assignment change is required")
        return self


class BillingCheckoutCreate(ApiModel):
    # Enterprise is quoted by contact and never reaches Stripe Checkout.
    plan_key: Literal["pro", "team"] = "team"
    deployment_type: Literal["hosted", "self_hosted"] = "hosted"
    billing_cycle: Literal["monthly", "yearly"] = "monthly"
    # Hosted: defaults to the editors already in use.  Self-hosted: at least 4.
    editor_seats: int | None = Field(default=None, ge=1, le=1000)
    credit_pack_id: UUID | None = None
    return_to: str | None = Field(default=None, min_length=1, max_length=500)


class BillingSeatsUpdate(ApiModel):
    editor_seats: int = Field(ge=1, le=1000)


class BillingCheckoutReconcile(ApiModel):
    checkout_session_id: str | None = Field(default=None, min_length=8, max_length=255, pattern=r"^cs_")
    cancelled: bool = False


class CreditPackCheckoutCreate(ApiModel):
    credit_pack_id: UUID
    return_to: str | None = Field(default=None, min_length=1, max_length=500)


class ProjectPaneLayout(ApiModel):
    pinned: bool = False
    width: int = Field(ge=240, le=1600)


class DbmlPaneLayout(ProjectPaneLayout):
    database_id: UUID | None = None
    table_id: UUID | None = None


class ProjectPaneState(ApiModel):
    explorer: ProjectPaneLayout = Field(default_factory=lambda: ProjectPaneLayout(width=320))
    versions: ProjectPaneLayout = Field(default_factory=lambda: ProjectPaneLayout(width=500))
    dbml: DbmlPaneLayout = Field(default_factory=lambda: DbmlPaneLayout(width=700))


class ProjectPreferenceUpdate(ApiModel):
    pane_state: ProjectPaneState | None = None
    export_settings: dict[str, Any] | None = None
    colour_presets: list[dict[str, Any]] | None = Field(default=None, max_length=64)
    node_colour_defaults: dict[str, Any] | None = None
    project_collaboration: dict[str, bool] | None = None
    user_collaboration: dict[str, bool] | None = None
    user_access_warnings: dict[str, bool] | None = None
    bpmn_spacing_suggestions: bool | None = None


class ProjectVersionCreate(ApiModel):
    label: str | None = Field(default=None, max_length=200)


class ProjectVersionPatch(ApiModel):
    label: str = Field(min_length=1, max_length=200)


class ProjectVersionRestore(ApiModel):
    confirmation: Literal["RESTORE"]


class ProjectVersionRelease(ApiModel):
    confirmation: Literal["RELEASE"]
    release_notes: str = Field(default="", max_length=8000)
    definition_compatibility_decisions: dict[str, str] = Field(default_factory=dict)

    @field_validator("definition_compatibility_decisions")
    @classmethod
    def compatibility_decisions_are_bounded(cls, value: dict[str, str]):
        if len(value) > 500 or any(not decision.strip() or len(decision) > 2000 for decision in value.values()):
            raise ValueError("Definition compatibility decisions must be non-empty and no longer than 2000 characters")
        return value


class ProjectVersionReleaseWithdrawal(ApiModel):
    confirmation: Literal["WITHDRAW"]
    reason: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def require_reason(self):
        if not self.reason.strip():
            raise ValueError("A reason is required when withdrawing a release")
        return self


class ProjectVersionReviewRequest(ApiModel):
    reviewer_id: UUID
    comment: str = Field(default="", max_length=4000)
    is_lead: bool = False


class ProjectVersionReviewDecision(ApiModel):
    status: Literal["approved", "changes_requested"]
    comment: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def explain_requested_changes(self):
        if self.status == "changes_requested" and not self.comment.strip():
            raise ValueError("A comment is required when requesting changes")
        return self


class ReadinessRemediationItem(ApiModel):
    finding_ids: list[str] = Field(alias="findingIds", min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20_000)
    responsible_user_id: UUID = Field(alias="responsibleUserId")
    accountable_user_id: UUID = Field(alias="accountableUserId")
    start_date: date = Field(alias="startDate")
    finish_date: date = Field(alias="finishDate")
    lane_id: UUID | None = Field(default=None, alias="laneId")

    @model_validator(mode="after")
    def valid_dates(self):
        if self.finish_date < self.start_date:
            raise ValueError("finishDate must be on or after startDate")
        self.finding_ids = list(dict.fromkeys(self.finding_ids))
        return self


class ReadinessRemediationPlanRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    dry_run: bool = Field(default=True, alias="dryRun")
    timeline_id: UUID = Field(alias="timelineId")
    base_revision: int = Field(alias="baseRevision", ge=0)
    lane_id: UUID | None = Field(default=None, alias="laneId")
    items: list[ReadinessRemediationItem] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique_findings(self):
        finding_ids = [finding_id for item in self.items for finding_id in item.finding_ids]
        if len(finding_ids) != len(set(finding_ids)):
            raise ValueError("A readiness finding can only appear in one plan item")
        return self


class MCPTokenCreate(ApiModel):
    name: str = Field(min_length=1, max_length=100)
    access_level: Literal["read", "propose", "write"] = "propose"
    expires_in_days: int | None = Field(default=None, ge=1, le=365)
    expires_in_hours: int | None = Field(default=None, ge=1, le=8760)
    never_expires: bool = False
    capabilities: list[str] | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def validate_expiry(self):
        if self.never_expires:
            if self.expires_in_days is not None or self.expires_in_hours is not None:
                raise ValueError("A non-expiring token cannot also have an expiry")
            return self
        if self.expires_in_days is not None and self.expires_in_hours is not None:
            raise ValueError("Choose an expiry in either hours or days, not both")
        if self.expires_in_days is None and self.expires_in_hours is None:
            self.expires_in_days = 90
        return self


class MCPTokenView(ApiModel):
    id: UUID
    project_id: UUID
    created_by_id: UUID
    name: str
    access_level: Literal["read", "propose", "write"]
    capabilities: list[str]
    is_active: bool
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None


class MCPTokenCreated(MCPTokenView):
    raw_token: str


class ChangeProposalDecision(ApiModel):
    decision: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=4000)


class ProjectDocumentCreate(ApiModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=200_000)
    model_object_id: UUID | None = None


class ProjectDocumentPatch(ApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=200_000)
    model_object_id: UUID | None = None


class BoardGuideReference(ApiModel):
    type: Literal["board", "board_node", "model_object", "definition_revision", "project_version", "url"]
    board_id: UUID | None = None
    node_id: UUID | None = None
    model_object_id: UUID | None = None
    definition_id: UUID | None = None
    revision: int | None = Field(default=None, ge=1)
    project_version_id: UUID | None = None
    url: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_target(self):
        target_fields = {
            "board_id": self.board_id,
            "node_id": self.node_id,
            "model_object_id": self.model_object_id,
            "definition_id": self.definition_id,
            "revision": self.revision,
            "project_version_id": self.project_version_id,
            "url": self.url,
        }
        permitted = {
            "board": {"board_id"},
            "board_node": {"board_id", "node_id"},
            "model_object": {"model_object_id"},
            "definition_revision": {"definition_id", "revision"},
            "project_version": {"project_version_id"},
            "url": {"url"},
        }
        expected = {
            "board": bool(self.board_id),
            "board_node": bool(self.board_id and self.node_id),
            "model_object": bool(self.model_object_id),
            "definition_revision": bool(self.definition_id and self.revision),
            "project_version": bool(self.project_version_id),
            "url": bool(self.url and self.url.startswith(("https://", "http://localhost", "/projects/"))),
        }
        if not expected[self.type]:
            raise ValueError(f"A complete {self.type} reference is required")
        if any(value is not None for name, value in target_fields.items() if name not in permitted[self.type]):
            raise ValueError(f"A {self.type} reference cannot include another target type")
        return self


class BoardGuidePut(ApiModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=600)
    content: str = Field(default="", max_length=30_000)
    references: list[BoardGuideReference] = Field(default_factory=list, max_length=20)
    expected_guide_revision: int | None = Field(default=None, ge=1)
    expected_board_revision: int = Field(ge=0)


class BoardGuideDelete(ApiModel):
    expected_guide_revision: int = Field(ge=1)
    expected_board_revision: int = Field(ge=0)


class AgentRunCreate(ApiModel):
    title: str = Field(min_length=1, max_length=200)
    instructions: str = Field(min_length=10, max_length=20_000)
    max_attempts: int = Field(default=3, ge=1, le=10)
    credit_budget: int = Field(default=25, ge=1, le=250)


class AIConversationCreate(ApiModel):
    title: str = Field(default="New conversation", min_length=1, max_length=200)
    mode: Literal["advisor", "plan", "agent", "goal", "guided", "planning"] = "plan"
    active_board_id: UUID | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    selected_skill_ids: list[str] = Field(default_factory=list, max_length=8)
    model_name: str | None = Field(default=None, min_length=1, max_length=120)
    provider: Literal["openai", "anthropic"] | None = None
    model_selection_id: str | None = Field(default=None, min_length=1, max_length=260)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("mode", mode="before")
    @classmethod
    def canonicalize_mode(cls, value):
        return normalize_ai_mode_alias(value)

    @model_validator(mode="after")
    def reject_conflicting_model_inputs(self):
        if self.model_selection_id and (self.provider or self.model_name):
            raise ValueError("Use model_selection_id or legacy provider/model fields, not both")
        return self


class AIConversationPatch(ApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    mode: Literal["advisor", "plan", "agent", "goal", "guided", "planning"] | None = None
    active_board_id: UUID | None = None
    context: dict[str, Any] | None = None
    selected_skill_ids: list[str] | None = Field(default=None, max_length=8)
    model_name: str | None = Field(default=None, min_length=1, max_length=120)
    provider: Literal["openai", "anthropic"] | None = None
    model_selection_id: str | None = Field(default=None, min_length=1, max_length=260)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("mode", mode="before")
    @classmethod
    def canonicalize_mode(cls, value):
        return None if value is None else normalize_ai_mode_alias(value)

    @model_validator(mode="after")
    def require_conversation_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one conversation field is required")
        if "model_selection_id" in self.model_fields_set and self.model_fields_set.intersection({"provider", "model_name"}):
            raise ValueError("Use model_selection_id or legacy provider/model fields, not both")
        return self


class AIChatSend(ApiModel):
    content: str = Field(min_length=1, max_length=20_000)
    attachment_ids: list[UUID] = Field(default_factory=list, max_length=10)
    context: dict[str, Any] = Field(default_factory=dict)
    credit_budget: int = Field(default=25, ge=1, le=250)
    active_board_id: UUID | None = None


class AIContextUploadCreate(ApiModel):
    filename: str = Field(min_length=1, max_length=240)
    mime_type: str = Field(default="application/octet-stream", max_length=120)
    content_base64: str = Field(min_length=1, max_length=14_000_000)


class AIPlatformConfigurationPatch(ApiModel):
    is_enabled: bool | None = None
    provider: Literal["openai"] | None = None
    model_name: str | None = Field(default=None, min_length=1, max_length=120)
    support_model_name: str | None = Field(default=None, min_length=1, max_length=120)
    reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] | None = None
    max_credit_budget: int | None = Field(default=None, ge=1, le=250)
    allow_file_uploads: bool | None = None
    system_instructions: str | None = Field(default=None, max_length=20_000)
    organization_byok_enabled: bool | None = None
    organization_byok_provider_types: list[Literal[
        "openai", "anthropic", "google_gemini", "azure_openai", "custom_openai_compatible"
    ]] | None = Field(default=None, max_length=5)
    custom_ai_endpoints_enabled: bool | None = None
    organization_ai_allowed_hosts: list[str] | None = Field(default=None, max_length=100)
    organization_ai_allowed_cidrs: list[str] | None = Field(default=None, max_length=100)
    monthly_ai_budget_usd: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100000000"))
    ai_cost_variance_tolerance_usd: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1000000"))
    ai_cost_variance_tolerance_percent: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))


class OrganizationAIProviderPut(ApiModel):
    api_key: SecretStr | None = None
    endpoint_url: str = Field(default="", max_length=500)
    is_active: bool = False


class OrganizationAIProviderTest(ApiModel):
    model_id: str | None = Field(default=None, min_length=1, max_length=120)


class OrganizationAIModelCreate(ApiModel):
    model_id: str = Field(min_length=1, max_length=120)
    display_name: str = Field(default="", max_length=200)


class OrganizationAIModelPatch(ApiModel):
    display_name: str | None = Field(default=None, max_length=200)
    is_enabled: bool | None = None
    is_default: bool | None = None
    reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max", "ultra"] | None = None

    @model_validator(mode="after")
    def require_model_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one model field is required")
        return self


class AIProviderConfigurationPut(ApiModel):
    api_key: SecretStr | None = None
    is_active: bool
    is_default: bool
    default_model_name: str = Field(default="", max_length=160)
    support_model_name: str = Field(default="", max_length=160)


class AIProviderCostMonitoringPut(ApiModel):
    is_enabled: bool
    admin_api_key: SecretStr | None = None
    clear_admin_api_key: bool = False
    scope_id: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def validate_credential_change(self):
        if self.admin_api_key and self.clear_admin_api_key:
            raise ValueError("Provide a replacement cost key or clear it, not both")
        self.scope_id = self.scope_id.strip()
        return self


class AIModelCatalogPatch(ApiModel):
    status: Literal["approved", "disabled"]


class AIOrchestrationOverridePut(ApiModel):
    is_enabled: bool
    selection_id: str = Field(default="", max_length=260)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=32)

    @model_validator(mode="after")
    def require_selection_when_enabled(self):
        self.selection_id = self.selection_id.strip()
        if self.is_enabled and ":" not in self.selection_id:
            raise ValueError("An enabled orchestration override requires provider:model")
        if not self.is_enabled:
            self.selection_id = ""
            self.reasoning_effort = None
        return self


class ProjectAIConfigurationPatch(ApiModel):
    is_enabled: bool | None = None
    default_mode: Literal["advisor", "plan", "agent", "goal", "guided", "planning"] | None = None
    allowed_modes: list[Literal["advisor", "plan", "agent", "goal", "guided", "planning"]] | None = Field(default=None, min_length=1, max_length=6)
    max_credit_budget: int | None = Field(default=None, ge=1, le=250)
    system_instructions: str | None = Field(default=None, max_length=20_000)
    allowed_model_names: list[str] | None = Field(default=None, max_length=20)
    allowed_model_ids: list[str] | None = Field(default=None, max_length=50)
    allowed_skill_ids: list[str] | None = Field(default=None, max_length=100)
    context_policy: Literal["project_and_selection", "project_only", "selection_only"] | None = None
    write_policy: Literal["governed_review", "read_only"] | None = None

    @field_validator("default_mode", mode="before")
    @classmethod
    def canonicalize_default_mode(cls, value):
        return None if value is None else normalize_ai_mode_alias(value)

    @field_validator("allowed_modes", mode="before")
    @classmethod
    def canonicalize_allowed_modes(cls, value):
        return None if value is None else normalize_ai_mode_aliases(value)


class AIGoalCreate(ApiModel):
    objective: str = Field(min_length=1, max_length=20_000)
    user_credit_cap: int | None = Field(default=None, ge=1, le=250)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=32)
    active_board_id: UUID | None = None


class AIGoalResume(ApiModel):
    user_credit_cap: int | None = Field(default=None, ge=1, le=250)


class AIGoalUndo(ApiModel):
    confirmation: Literal["UNDO"]
    acknowledge_intervening_changes: bool = False


class AgentPlanUndo(ApiModel):
    confirmation: Literal["UNDO"]
    acknowledge_intervening_changes: bool = False


class AISkillCreate(ApiModel):
    scope: Literal["project", "user"]
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    instructions: str = Field(min_length=10, max_length=20_000)


class AISkillPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    instructions: str | None = Field(default=None, min_length=10, max_length=20_000)
    is_active: bool | None = None


class AgentWorkerLease(ApiModel):
    worker_id: str = Field(min_length=1, max_length=160)
    lease_seconds: int = Field(default=120, ge=30, le=600)


class AgentWorkerHeartbeat(ApiModel):
    lease_token: str = Field(min_length=32, max_length=256)
    progress: int = Field(ge=0, le=99)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    message: str = Field(default="", max_length=1000)
    lease_seconds: int = Field(default=120, ge=30, le=600)
    provider: str = Field(default="", max_length=80)
    model_name: str = Field(default="", max_length=120)


class OperationalWorkerHeartbeat(ApiModel):
    worker_id: str = Field(min_length=1, max_length=160)
    kind: Literal["agent", "scheduler"] = "agent"
    status: Literal["online", "stopping", "error"] = "online"
    capacity: int = Field(default=1, ge=1, le=64)
    active_jobs: int = Field(default=0, ge=0, le=64)
    provider: str = Field(default="", max_length=80)
    model_name: str = Field(default="", max_length=120)
    version: str = Field(default="", max_length=80)
    started_at: datetime
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def active_jobs_fit_capacity(self):
        self.worker_id = self.worker_id.strip()
        if not self.worker_id:
            raise ValueError("Worker ID must not be blank")
        if self.active_jobs > self.capacity:
            raise ValueError("Active jobs cannot exceed worker capacity")
        if len(json.dumps(self.details, default=str)) > 4000:
            raise ValueError("Worker details must be at most 4000 characters")
        return self


class AgentWorkerProposal(ApiModel):
    operation: Literal[
        "create_board", "create_model_object", "place_model_object", "create_canvas_node", "connect_nodes",
        "create_bpmn_process",
    ]
    summary: str = Field(min_length=1, max_length=300)
    payload: dict[str, Any]
    idempotency_key: str = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_operation_payload(self):
        defaults: dict[str, dict[str, Any]] = {
            "create_board": {},
            "create_model_object": {"object_type": "item", "metadata": {}},
            "place_model_object": {
                "width": 150, "height": 100, "label": None, "style": {},
            },
            "create_canvas_node": {
                "width": 160, "height": 80, "style": {}, "payload": {},
            },
            "connect_nodes": {
                "label": "", "directed": True, "routing": "smoothstep", "style": {},
            },
            "create_bpmn_process": {"x": 120, "y": 120, "width": 900, "height": 480},
        }
        required = {
            "create_board": {"name"},
            "create_model_object": {"name"},
            "place_model_object": {"board_id", "model_object_id", "x", "y"},
            "create_canvas_node": {"board_id", "node_type", "label", "x", "y"},
            "connect_nodes": {"board_id", "source_node_id", "target_node_id"},
            "create_bpmn_process": {
                "board_id", "name", "primary_participant_name", "nodes", "edges",
            },
        }
        allowed = {operation: required[operation] | set(values) for operation, values in defaults.items()}
        missing = required[self.operation] - set(self.payload)
        unknown = set(self.payload) - allowed[self.operation]
        if missing:
            raise ValueError(f"Proposal payload is missing: {', '.join(sorted(missing))}")
        if unknown:
            raise ValueError(f"Proposal payload contains unsupported fields: {', '.join(sorted(unknown))}")
        values = {**defaults[self.operation], **self.payload}

        for key in ("board_id", "model_object_id", "source_node_id", "target_node_id"):
            if key in values:
                try:
                    UUID(str(values[key]))
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a valid UUID") from None
                values[key] = str(values[key])
        for key in ("x", "y", "width", "height"):
            if key in values:
                value = values[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f"{key} must be a finite number")
                if key in {"width", "height"} and not 1 <= value <= 100_000:
                    raise ValueError(f"{key} must be between 1 and 100000")
                if key in {"x", "y"} and abs(value) > 10_000_000:
                    raise ValueError(f"{key} is outside the supported canvas range")
        for key in ("style", "metadata", "payload"):
            if key in values and values[key] is not None and not isinstance(values[key], dict):
                raise ValueError(f"{key} must be a JSON object")
        for key, maximum in (("name", 300), ("label", 500), ("object_type", 32)):
            if key in values and values[key] is not None:
                if not isinstance(values[key], str) or (key == "name" and not values[key].strip()):
                    raise ValueError(f"{key} must be a non-empty string")
                if len(values[key]) > maximum:
                    raise ValueError(f"{key} must be at most {maximum} characters")
        if self.operation == "create_canvas_node" and values["node_type"] not in {
            "rect", "circle", "icon", "image", "text", "code", "container",
        }:
            raise ValueError("Unsupported canvas node_type")
        if self.operation == "connect_nodes":
            if values["routing"] not in {"straight", "smoothstep", "curved"}:
                raise ValueError("Unsupported connector routing")
            if not isinstance(values["directed"], bool):
                raise ValueError("directed must be a boolean")
        if self.operation == "create_bpmn_process":
            nodes = values.get("nodes")
            edges = values.get("edges")
            if not isinstance(nodes, list) or not 2 <= len(nodes) <= 50:
                raise ValueError("BPMN process nodes must contain between 2 and 50 entries")
            if not isinstance(edges, list) or len(edges) > 80:
                raise ValueError("BPMN process edges must be a list with at most 80 entries")
            node_types = {
                "bpmnStartEvent", "bpmnTask", "bpmnIntermediateEvent", "bpmnEndEvent",
                "bpmnGateway", "bpmnDataObject", "bpmnAnnotation",
            }
            keys: set[str] = set()
            normalized_nodes: list[dict[str, Any]] = []
            for node in nodes:
                if not isinstance(node, dict) or set(node) != {"key", "node_type", "label", "x", "y"}:
                    raise ValueError("Each BPMN node requires only key, node_type, label, x, and y")
                key = str(node.get("key") or "").strip()
                label = str(node.get("label") or "").strip()
                node_type = str(node.get("node_type") or "").strip()
                if not key or len(key) > 80 or key in keys:
                    raise ValueError("BPMN node keys must be unique and at most 80 characters")
                if not label or len(label) > 300 or node_type not in node_types:
                    raise ValueError("BPMN node label or node_type is invalid")
                coordinates = [node.get("x"), node.get("y")]
                if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 100_000 for value in coordinates):
                    raise ValueError("BPMN node coordinates must be finite numbers")
                keys.add(key)
                normalized_nodes.append({
                    "key": key, "node_type": node_type, "label": label,
                    "x": float(coordinates[0]), "y": float(coordinates[1]),
                })
            normalized_edges: list[dict[str, str]] = []
            for edge in edges:
                if not isinstance(edge, dict) or not {"source_key", "target_key"} <= set(edge) or set(edge) - {"source_key", "target_key", "label"}:
                    raise ValueError("Each BPMN edge requires source_key and target_key and may include label")
                source_key = str(edge.get("source_key") or "").strip()
                target_key = str(edge.get("target_key") or "").strip()
                label = str(edge.get("label") or "").strip()
                if source_key not in keys or target_key not in keys or source_key == target_key:
                    raise ValueError("BPMN edge endpoints must reference distinct node keys")
                if len(label) > 500:
                    raise ValueError("BPMN edge label must be at most 500 characters")
                normalized_edges.append({"source_key": source_key, "target_key": target_key, "label": label})
            values["nodes"] = normalized_nodes
            values["edges"] = normalized_edges
        if len(json.dumps(values, default=str)) > 100_000:
            raise ValueError("Proposal payload must be at most 100000 characters")
        self.payload = values
        return self


class AgentWorkerOperation(ApiModel):
    domain: Literal["bpmn", "org_chart", "dbml", "timeline", "docs", "generic_canvas"]
    operation: Literal[
        "create_board", "create_model_object", "place_model_object", "create_canvas_node",
        "connect_nodes", "create_bpmn_process", "create_bpmn_process_v2",
        "patch_bpmn_process", "create_org_chart", "patch_org_chart",
        "create_dbml_database", "apply_dbml_schema_patch",
        "create_timeline", "patch_timeline", "delete_timeline",
        "create_document", "patch_document", "delete_document",
        "create_generic_canvas", "patch_generic_canvas", "organize_board_folders",
        "organize_item_folders",
    ]
    payload: dict[str, Any]
    summary: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def validate_domain_operation(self):
        allowed = {
            "bpmn": {"create_bpmn_process", "create_bpmn_process_v2", "patch_bpmn_process"},
            "org_chart": {"create_org_chart", "patch_org_chart"},
            "dbml": {"create_dbml_database", "apply_dbml_schema_patch"},
            "timeline": {"create_timeline", "patch_timeline", "delete_timeline"},
            "docs": {"create_document", "patch_document", "delete_document"},
            "generic_canvas": {
                "create_board", "create_model_object", "place_model_object", "create_canvas_node",
                "connect_nodes", "create_generic_canvas", "patch_generic_canvas",
                "organize_board_folders", "organize_item_folders",
            },
        }
        if self.operation not in allowed[self.domain]:
            raise ValueError(f"{self.operation} is not allowed for {self.domain}")
        if len(json.dumps(self.payload, default=str)) > 100_000:
            raise ValueError("Operation payload must be at most 100000 characters")
        return self


class AgentWorkerChangeSet(ApiModel):
    summary: str = Field(min_length=1, max_length=300)
    operations: list[AgentWorkerOperation] = Field(min_length=1, max_length=20)
    idempotency_key: str = Field(min_length=1, max_length=100)
    validation_reports: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    review_sections: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    diagnostics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def bound_change_set(self):
        if len(json.dumps({
            "validation_reports": self.validation_reports,
            "review_sections": self.review_sections,
            "diagnostics": self.diagnostics,
        }, default=str)) > 150_000:
            raise ValueError("Change-set evidence must be at most 150000 characters")
        return self


class AgentWorkerStepCheckpoint(ApiModel):
    lease_token: str = Field(min_length=32, max_length=256)
    sequence: int = Field(default=0, ge=0, le=100)
    role: Literal[
        "intent_router", "advisor", "bpmn", "org_chart", "dbml", "timeline", "docs",
        "generic_canvas", "compose",
    ]
    domain: str = Field(default="", max_length=32)
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    attempt: int = Field(default=0, ge=0, le=10)
    provider: str = Field(default="", max_length=80)
    model_name: str = Field(default="", max_length=160)
    reasoning_effort: str | None = Field(default=None, max_length=32)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    validation_report: dict[str, Any] = Field(default_factory=dict)
    error: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def bound_checkpoint(self):
        for name in ("checkpoint", "result", "validation_report"):
            if len(json.dumps(getattr(self, name), default=str)) > 100_000:
                raise ValueError(f"{name} must be at most 100000 characters")
        return self


class AgentProviderCallPreflight(ApiModel):
    lease_token: str = Field(min_length=32, max_length=256)
    role: Literal[
        "intent_router", "advisor", "bpmn", "org_chart", "dbml", "timeline", "docs",
        "generic_canvas",
    ]
    step_key: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_.:-]+$")
    credit_envelope: int = Field(default=2, ge=1, le=10)
    stage: Literal["resolve", "admit"] = "admit"
    will_count_input: bool = True
    preparation_token: str = Field(default="", max_length=256)
    expected_provider: str = Field(default="", max_length=80)
    expected_model_name: str = Field(default="", max_length=160)
    input_tokens: int | None = Field(default=None, ge=1, le=2_000_000)
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000)

    @field_validator("expected_provider", "expected_model_name")
    @classmethod
    def normalize_expected_provider_identity(cls, value: str) -> str:
        return value.strip()


class AgentProviderUsageIngest(ApiModel):
    lease_token: str = Field(min_length=32, max_length=256)
    usage_reports: list[AgentUsageReport] = Field(min_length=1, max_length=20)


class AgentUsageReport(ApiModel):
    step_key: str = Field(default="", max_length=96)
    provider: str = Field(min_length=1, max_length=80)
    model_name: str = Field(min_length=1, max_length=120)
    provider_request_id: str = Field(min_length=1, max_length=200)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    cache_creation_input_tokens: int = Field(default=0, ge=0)
    cache_creation_5m_input_tokens: int = Field(default=0, ge=0)
    cache_creation_1h_input_tokens: int = Field(default=0, ge=0)

    @field_validator("provider", "model_name", "provider_request_id")
    @classmethod
    def require_provider_identity(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Provider usage identity fields cannot be blank")
        return value

    @model_validator(mode="after")
    def require_billable_tokens(self):
        if self.input_tokens + self.output_tokens <= 0:
            raise ValueError("A usage report must contain input or output tokens")
        if self.cached_input_tokens + self.cache_creation_input_tokens > self.input_tokens:
            raise ValueError("Cached and cache-creation input tokens cannot exceed input tokens")
        if self.cache_creation_5m_input_tokens + self.cache_creation_1h_input_tokens > self.cache_creation_input_tokens:
            raise ValueError("Cache-creation duration components cannot exceed cache-creation input tokens")
        return self


class AIBillingReconciliationResolve(ApiModel):
    action: Literal["record_usage", "confirm_no_charge"]
    usage_reports: list[AgentUsageReport] = Field(default_factory=list, max_length=100)
    note: str = Field(min_length=8, max_length=1000)

    @model_validator(mode="after")
    def require_action_evidence(self):
        if self.action == "record_usage" and not self.usage_reports:
            raise ValueError("Usage reports are required to reconcile provider charges")
        if self.action == "confirm_no_charge" and self.usage_reports:
            raise ValueError("No usage reports may be supplied when confirming no provider charge")
        return self


class AgentWorkerComplete(ApiModel):
    lease_token: str = Field(min_length=32, max_length=256)
    outcome: Literal["completed", "failed"]
    result: dict[str, Any] = Field(default_factory=dict)
    error: str = Field(default="", max_length=8000)
    retryable: bool = True
    proposal: AgentWorkerProposal | None = None
    change_set: AgentWorkerChangeSet | None = None
    usage_reports: list[AgentUsageReport] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def bound_result(self):
        if self.proposal is not None and self.change_set is not None:
            raise ValueError("Return either a legacy proposal or a change set, not both")
        if len(json.dumps(self.result, default=str)) > 100_000:
            raise ValueError("Agent result must be at most 100000 characters")
        return self


class AgentRunRetry(ApiModel):
    reason: str = Field(default="", max_length=1000)


class MembershipCreate(ApiModel):
    email: EmailStr
    role: Literal["viewer", "editor", "administrator"] = "viewer"


class ProjectInvitationCreate(ApiModel):
    email: EmailStr
    role: Literal["viewer", "editor", "administrator"] = "viewer"


class MembershipPatch(ApiModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="forbid")
    role: Literal["viewer", "editor", "administrator"] | None = None

    @model_validator(mode="after")
    def require_change(self):
        if self.role is None:
            raise ValueError("A project membership role is required")
        return self


class PendingProjectUserClaim(ApiModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="forbid")
    email: EmailStr
    role: Literal["viewer", "editor", "administrator"]


class ModelObjectFolderCreate(ApiModel):
    root_group: Literal["bpmn"] | None = None
    name: str = Field(min_length=1, max_length=200)
    parent_folder_id: UUID | None = None


class ModelObjectFolderPatch(ApiModel):
    root_group: Literal["bpmn"] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_folder_id: UUID | None = None


class ModelObjectCreate(ApiModel):
    name: str = Field(min_length=1, max_length=300)
    object_type: Literal["item", "role"] = "item"
    icon: str = Field(default="◆", min_length=1, max_length=12)
    node_shape: Literal["rounded_rectangle", "rectangle", "circle", "pill", "diamond"] = "rounded_rectangle"
    fill_color: str = Field(default="#101c2d", pattern=r"^#[0-9A-Fa-f]{6}$")
    border_color: str = Field(default="#67e8f9", pattern=r"^#[0-9A-Fa-f]{6}$")
    text_color: str = Field(default="#e2e8f0", pattern=r"^#[0-9A-Fa-f]{6}$")


class ModelObjectPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    folder_id: UUID | None = None
    icon: str | None = Field(default=None, min_length=1, max_length=12)
    node_shape: Literal["rounded_rectangle", "rectangle", "circle", "pill", "diamond"] | None = None
    fill_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    border_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    text_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")

    font_family: Literal["Archivo", "Arial", "Georgia", "Times New Roman", "Courier New"] | None = None
    font_size: float | None = Field(default=None, ge=8, le=400)
    fill_opacity: float | None = Field(default=None, ge=0, le=1)
    border_opacity: float | None = Field(default=None, ge=0, le=1)
    text_opacity: float | None = Field(default=None, ge=0, le=1)
    text_align: Literal["left", "center", "right"] | None = None
    vertical_align: Literal["top", "middle", "bottom"] | None = None
    corner_radius: float | Literal["pill"] | None = None
    appearance_propagation: Literal["preserve_custom", "all"] | None = None


DatabaseEngine = Literal["postgresql", "mysql", "sqlite", "sqlserver"]
DatabaseEnvironment = Literal["local", "development", "test", "staging", "production"]


class DatabaseConnectionConfig(ApiModel):
    host: str = Field(default="localhost", max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = Field(default="", max_length=255)
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=1024)
    ssl: bool = False
    file_path: str = Field(default="", max_length=2048)
    driver: str = Field(default="ODBC Driver 18 for SQL Server", max_length=255)
    trust_server_certificate: bool = False


class DatabaseInstanceTest(ApiModel):
    engine: DatabaseEngine
    config: DatabaseConnectionConfig


class DatabaseImportPreview(DatabaseInstanceTest):
    model_name: str = Field(default="Imported database", min_length=1, max_length=200)
    selected_tables: list[str] | None = Field(default=None, max_length=5000)


class DatabaseRoleTableMapping(ApiModel):
    schema_name: str = Field(default="", max_length=255)
    table_name: str = Field(min_length=1, max_length=255)
    role_kind: Literal["business_role", "application_role"]
    display_name_column: str = Field(min_length=1, max_length=255)


class DatabaseInstanceCreate(DatabaseInstanceTest):
    database_model_object_id: UUID
    name: str = Field(min_length=1, max_length=200)
    environment: DatabaseEnvironment = "development"
    record_browsing_enabled: bool = False
    record_browsing_policy: dict[str, list[str]] = Field(default_factory=dict, max_length=500)
    role_table_mappings: list[DatabaseRoleTableMapping] = Field(default_factory=list, max_length=100)


class DatabaseInstancePatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    environment: DatabaseEnvironment | None = None
    engine: DatabaseEngine | None = None
    config: DatabaseConnectionConfig | None = None
    record_browsing_enabled: bool | None = None
    record_browsing_policy: dict[str, list[str]] | None = Field(default=None, max_length=500)
    role_table_mappings: list[DatabaseRoleTableMapping] | None = Field(default=None, max_length=100)


class LinkedRecordCreate(ApiModel):
    schema_name: str = Field(default="", max_length=255)
    table_name: str = Field(min_length=1, max_length=255)
    primary_key: dict[str, Any] = Field(min_length=1)
    snapshot: dict[str, Any]
    display_name: str = Field(min_length=1, max_length=300)
    model_table_model_object_id: UUID | None = None
    role_kind: Literal["business_role", "application_role"] | None = None


class BoardCreate(ApiModel):
    project_id: UUID
    name: str = Field(default="Untitled board", min_length=1, max_length=200)


class BoardDuplicate(ApiModel):
    bpmn_mode: Literal["independent", "linked", "exclude"] = "independent"


class BoardPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    camera: dict[str, Any] | None = None
    layers: list[dict[str, Any]] | None = None
    folder_id: UUID | None = None


class BoardFolderCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    parent_folder_id: UUID | None = None


class BoardFolderPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_folder_id: UUID | None = None


class ContentAccessGrantInput(ApiModel):
    user_id: UUID
    permission: Literal["view", "edit", "none"]


class ContentAccessPolicyUpdate(ApiModel):
    mode: Literal["inherit", "restricted"]
    grants: list[ContentAccessGrantInput] = Field(default_factory=list, max_length=1000)


class MixedVisibilityPreview(ApiModel):
    board_id: UUID
    model_object_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    target_board_ids: list[UUID] = Field(default_factory=list, max_length=1000)


class CanvasOperation(ApiModel):
    entity: Literal["node", "edge"]
    action: Literal["create", "update", "delete"]
    id: UUID | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class CanvasOperationRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    operations: list[CanvasOperation] = Field(min_length=1, max_length=1000)


class TimelinePlacementCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    x: float = 80
    y: float = 80
    width: float = Field(default=720, ge=400, le=10000)
    height: float = Field(default=320, ge=180, le=10000)
    layer_index: int = Field(default=0, ge=0, le=1000)
    range_start: date | None = None
    range_end: date | None = None
    include_demo_items: bool = False


class TimelineReferencePlacementCreate(ApiModel):
    x: float = 80
    y: float = 80
    width: float = Field(default=1120, ge=400, le=10000)
    height: float = Field(default=680, ge=180, le=10000)
    layer_index: int = Field(default=0, ge=0, le=1000)


class TimelineCreate(ApiModel):
    project_id: UUID
    name: str = Field(min_length=1, max_length=200)
    range_start: date | None = None
    range_end: date | None = None
    display_config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_range(self):
        if self.range_start and self.range_end and self.range_end < self.range_start:
            raise ValueError("range_end must be on or after range_start")
        return self


class CombinedTimelineViewCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    source_timeline_ids: list[UUID] = Field(alias="sourceTimelineIds", min_length=2, max_length=50)
    mode: Literal["live", "copy"] = "live"
    grouping: Literal["source", "none"] = "source"
    x: float = 80
    y: float = 80
    width: float = Field(default=1120, ge=640, le=10000)
    height: float = Field(default=620, ge=300, le=10000)
    layer_index: int = Field(default=0, alias="layerIndex", ge=0, le=1000)

    @model_validator(mode="after")
    def unique_sources(self):
        if len(set(self.source_timeline_ids)) < 2:
            raise ValueError("At least two different source timelines are required")
        return self


class CombinedTimelineViewPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    mode: Literal["live", "copy"] | None = None
    source_timeline_ids: list[UUID] | None = Field(default=None, alias="sourceTimelineIds", min_length=1, max_length=50)
    base_revision: int = Field(alias="baseRevision", ge=0)

    @model_validator(mode="after")
    def unique_sources(self):
        if self.source_timeline_ids is not None and len(set(self.source_timeline_ids)) != len(self.source_timeline_ids):
            raise ValueError("Source timelines must be unique")
        return self


class CombinedTimelinePreferenceUpdate(ApiModel):
    scope: Literal["personal", "project"] = "personal"
    setting: Literal["hierarchy", "grid", "date_range"]
    value: str | None = None
    start: date | None = None
    finish: date | None = None
    reset: bool = False
    base_revision: int | None = Field(default=None, alias="baseRevision", ge=0)

    @model_validator(mode="after")
    def valid_setting(self):
        if self.scope == "project" and self.base_revision is None:
            raise ValueError("baseRevision is required for shared changes")
        if self.reset:
            return self
        if self.setting == "hierarchy":
            if self.value != "all" and not (
                self.value and self.value.startswith("level:") and self.value[6:].isdigit() and int(self.value[6:]) > 0
            ):
                raise ValueError("value must be all or level:N")
        elif self.setting == "grid":
            if self.value not in {"auto", "daily", "weekly", "fortnightly", "monthly"}:
                raise ValueError("invalid grid frequency")
        elif self.start is None or self.finish is None or self.finish < self.start:
            raise ValueError("finish must be on or after start")
        return self


class CombinedTimelineActivityPatch(ApiModel):
    scope: Literal["view_only", "view_and_source"]
    base_revision: int = Field(alias="baseRevision", ge=0)
    source_revision: int | None = Field(default=None, alias="sourceRevision", ge=0)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = None
    status: str | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    is_milestone: bool | None = Field(default=None, alias="isMilestone")
    start_date: date | None = Field(default=None, alias="startDate")
    finish_date: date | None = Field(default=None, alias="finishDate")
    lane_id: UUID | None = Field(default=None, alias="laneId")

    @model_validator(mode="after")
    def valid_dates(self):
        if self.start_date and self.finish_date and self.finish_date < self.start_date:
            raise ValueError("finishDate must be on or after startDate")
        return self


class TimelinePatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    range_start: date | None = None
    range_end: date | None = None
    display_config: dict[str, Any] | None = None


class LaneCreate(ApiModel):
    label: str = Field(min_length=1, max_length=200)
    sort_order: int | None = Field(default=None, ge=0)
    parent_id: UUID | None = None
    collapsed: bool = False
    base_height: int = Field(default=56, ge=24, le=500)


class LanePatch(ApiModel):
    label: str | None = Field(default=None, min_length=1, max_length=200)
    collapsed: bool | None = None
    base_height: int | None = Field(default=None, ge=24, le=500)


class LaneReorderRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    lane_id: UUID = Field(alias="laneId")
    target_lane_id: UUID = Field(alias="targetLaneId")
    position: Literal["before", "after", "inside"]


class LaneRemovalRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    impact_token: str = Field(alias="impactToken", min_length=64, max_length=64)


class TaskCreate(ApiModel):
    project_id: UUID
    model_object_id: UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    description: str = ""
    status: str = "not_started"
    progress: int = Field(default=0, ge=0, le=100)
    is_milestone: bool = False
    metadata_values: dict[str, Any] = Field(default_factory=dict)


class TaskPatch(ApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = None
    status: str | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    is_milestone: bool | None = None
    metadata_values: dict[str, Any] | None = None


class TimelineTaskCreate(ApiModel):
    task_id: UUID
    parent_id: UUID | None = None
    sibling_order: int = Field(default=0, ge=0)
    lane_id: UUID
    stack_index: int = Field(default=0, ge=0)
    start_date: date
    finish_date: date
    relative_to_timeline_task_id: UUID | None = Field(default=None, alias="relativeToTimelineTaskId")
    relative_position: Literal["before", "after"] | None = Field(default=None, alias="relativePosition")

    @model_validator(mode="after")
    def valid_dates(self):
        if self.finish_date < self.start_date:
            raise ValueError("finish_date must be on or after start_date")
        if (self.relative_to_timeline_task_id is None) != (self.relative_position is None):
            raise ValueError("relativeToTimelineTaskId and relativePosition must be supplied together")
        return self


class ScheduleChange(ApiModel):
    timeline_task_id: UUID
    start_date: date
    finish_date: date
    lane_id: UUID | None = None
    stack_index: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def valid_dates(self):
        if self.finish_date < self.start_date:
            raise ValueError("finish_date must be on or after start_date")
        return self


class BulkScheduleRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    changes: list[ScheduleChange] = Field(min_length=1, max_length=500)
    range_resolution: Literal["reject", "expand_ancestors"] = Field(
        default="reject", alias="rangeResolution"
    )


class MoveSubtreeRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    timeline_task_id: UUID
    day_delta: int
    lane_id: UUID | None = None
    stack_delta: int = 0
    range_resolution: Literal["reject", "expand_ancestors"] = Field(
        default="reject", alias="rangeResolution"
    )


class DeleteTimelineTaskRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)


class DeleteTimelineTasksRequest(DeleteTimelineTaskRequest):
    timeline_task_ids: list[UUID] = Field(min_length=1, max_length=500)


class DependencyCreateRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    predecessor_id: UUID
    successor_id: UUID
    dependency_type: Literal["finish_to_start", "start_to_start", "finish_to_finish", "start_to_finish"] = "finish_to_start"
    lag_days: int = Field(default=0, ge=-3650, le=3650)


class DependencyDeleteRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)


class WbsMoveRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    timeline_task_id: UUID
    target_timeline_task_id: UUID
    position: Literal["before", "after", "indent", "outdent", "reparent", "root_before", "root_after"]
    sync_stack_order: bool = Field(default=False, alias="syncStackOrder")
    range_resolution: Literal["reject", "clip_child", "expand_parent"] = Field(
        default="reject", alias="rangeResolution"
    )


class WbsBulkMoveRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    timeline_task_ids: list[UUID] = Field(min_length=1, max_length=500)
    target_timeline_task_id: UUID
    position: Literal["before", "after", "root_before", "root_after"]


class AdjustParentRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    timeline_task_id: UUID
    start_date: date
    finish_date: date
    range_resolution: Literal["reject", "expand_ancestors"] = Field(
        default="reject", alias="rangeResolution"
    )


class TimelineHistoryTimeline(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    range_start: date | None = None
    range_end: date | None = None
    display_config: dict[str, Any] = Field(default_factory=dict)


class TimelineHistoryLane(ApiModel):
    id: UUID
    parent_id: UUID | None = None
    label: str = Field(min_length=1, max_length=200)
    sort_order: int = Field(ge=0)
    sibling_order: int = Field(default=0, ge=0)
    collapsed: bool = False
    base_height: int = Field(default=56, ge=24, le=500)


class TimelineHistoryTask(ApiModel):
    id: UUID
    title: str = Field(min_length=1, max_length=300)
    description: str = ""
    status: str = "not_started"
    progress: int = Field(default=0, ge=0, le=100)
    is_milestone: bool = False
    metadata_values: dict[str, Any] = Field(default_factory=dict)


class TimelineHistorySchedule(ApiModel):
    id: UUID
    task_id: UUID
    parent_id: UUID | None = None
    sibling_order: int = Field(ge=0)
    lane_id: UUID
    stack_index: int = Field(ge=0)
    start_date: date
    finish_date: date

    @model_validator(mode="after")
    def valid_dates(self):
        if self.finish_date < self.start_date:
            raise ValueError("finish_date must be on or after start_date")
        return self


class TimelineHistoryDependency(ApiModel):
    id: UUID
    predecessor_id: UUID
    successor_id: UUID
    dependency_type: Literal["finish_to_start", "start_to_start", "finish_to_finish", "start_to_finish"] = "finish_to_start"
    lag_days: int = Field(default=0, ge=-3650, le=3650)


class TimelineHistoryAssignment(ApiModel):
    id: UUID
    task_id: UUID
    user_id: UUID | None = None
    subject_key: str = Field(min_length=1, max_length=200)
    subject_label: str = Field(min_length=1, max_length=200)
    responsibility: Literal["responsible", "accountable", "consulted", "informed"] = "responsible"


class TimelineHistoryState(ApiModel):
    timeline: TimelineHistoryTimeline
    lanes: list[TimelineHistoryLane]
    tasks: list[TimelineHistoryTask]
    timeline_tasks: list[TimelineHistorySchedule] = Field(alias="timelineTasks")
    dependencies: list[TimelineHistoryDependency]
    assignments: list[TimelineHistoryAssignment]


class TimelineHistoryRestoreRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    state: TimelineHistoryState


class AssignmentCreate(ApiModel):
    user_id: UUID | None = None
    subject_key: str = Field(min_length=1, max_length=200)
    subject_label: str = Field(min_length=1, max_length=200)
    responsibility: Literal["responsible", "accountable", "consulted", "informed"] = "responsible"


class PreferenceUpdate(ApiModel):
    hierarchy_filter: str | None = None
    lane_hierarchy_filter: str | None = None
    expanded_branches: list[str] = Field(default_factory=list)
    table_preferences: dict[str, Any] = Field(default_factory=dict)
    user_filter_ids: list[UUID] = Field(default_factory=list)
    sort_mode: Literal["outline", "start_asc", "start_desc"] = "outline"
    grid_frequency: Literal["auto", "daily", "weekly", "fortnightly", "monthly"] | None = None
    visible_range_start: date | None = None
    visible_range_end: date | None = None

    @model_validator(mode="after")
    def valid_visible_range(self):
        if (self.visible_range_start is None) != (self.visible_range_end is None):
            raise ValueError("visible_range_start and visible_range_end must be set together")
        if (
            self.visible_range_start is not None
            and self.visible_range_end is not None
            and self.visible_range_end < self.visible_range_start
        ):
            raise ValueError("visible_range_end must be on or after visible_range_start")
        return self


class TimelineDisplayPreferenceUpdate(ApiModel):
    scope: Literal["personal", "project"] = "personal"
    setting: Literal["hierarchy", "lane_hierarchy", "grid"]
    value: str | None = None
    reset: bool = False
    base_revision: int | None = Field(default=None, alias="baseRevision", ge=0)

    @model_validator(mode="after")
    def valid_setting(self):
        if self.scope == "project" and self.base_revision is None:
            raise ValueError("baseRevision is required for shared changes")
        if self.reset:
            return self
        if self.setting in {"hierarchy", "lane_hierarchy"}:
            if self.value != "all" and not (
                self.value
                and self.value.startswith("level:")
                and self.value[6:].lstrip("-").isdigit()
                and int(self.value[6:]) != 0
            ):
                raise ValueError("value must be all or a non-zero level:N")
        elif self.value not in {"auto", "daily", "weekly", "fortnightly", "monthly"}:
            raise ValueError("invalid grid frequency")
        return self


class TimelineVisibleRangeUpdate(ApiModel):
    scope: Literal["personal", "project"] = "personal"
    start: date
    finish: date

    @model_validator(mode="after")
    def valid_range(self):
        if self.finish < self.start:
            raise ValueError("finish must be on or after start")
        return self


class TaskDeliverableInput(ApiModel):
    id: UUID | None = None
    external_key: str = Field(alias="externalKey", min_length=1, max_length=80)
    kind: Literal[
        "project_document", "board", "bpmn_definition", "project_version",
        "repository_file", "ci_run", "external_url",
    ]
    title: str = Field(min_length=1, max_length=300)
    status: Literal["planned", "available", "verified", "superseded"] = "planned"
    sort_order: int = Field(alias="sortOrder", ge=0, le=1_000_000)
    project_document_id: UUID | None = Field(default=None, alias="projectDocumentId")
    board_id: UUID | None = Field(default=None, alias="boardId")
    bpmn_definition_id: UUID | None = Field(default=None, alias="bpmnDefinitionId")
    project_version_id: UUID | None = Field(default=None, alias="projectVersionId")
    repository: str | None = Field(default=None, max_length=200)
    source_revision: str | None = Field(default=None, alias="sourceRevision", max_length=40)
    repository_path: str | None = Field(default=None, alias="repositoryPath", max_length=1000)
    sha256: str | None = Field(default=None, max_length=64)
    external_url: str | None = Field(default=None, alias="externalUrl", max_length=2048)
    notes: str | None = Field(default=None, max_length=4000)


class TaskDeliverablesReconcile(ApiModel):
    base_revision: int = Field(alias="baseRevision", ge=0)
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    deliverables: list[TaskDeliverableInput]


class TimelineImportRow(ApiModel):
    row_number: int = Field(alias="rowNumber", ge=2)
    outline: str = ""
    activity: str = ""
    lane: str = ""
    start: str = ""
    finish: str = ""
    status: str = ""
    notes: str | None = Field(default=None, max_length=20_000)
    progress: str = ""
    assignments: str = ""
    dependencies: str = ""
    deliverables: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class TimelineDeliverableImportRow(ApiModel):
    row_number: int = Field(alias="rowNumber", ge=2)
    activity_id: str = Field(default="", alias="activityId", max_length=100)
    outline: str = Field(default="", max_length=100)
    activity: str = Field(default="", max_length=300)
    external_key: str = Field(alias="externalKey", min_length=1, max_length=80)
    kind: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=300)
    status: str = Field(min_length=1, max_length=24)
    resource_id: str = Field(default="", alias="resourceId", max_length=100)
    repository: str = Field(default="", max_length=200)
    source_revision: str = Field(default="", alias="sourceRevision", max_length=40)
    repository_path: str = Field(default="", alias="repositoryPath", max_length=1000)
    sha256: str = Field(default="", max_length=64)
    url: str = Field(default="", max_length=2048)
    notes: str = Field(default="", max_length=4000)
    sort_order: str = Field(default="", alias="sortOrder", max_length=20)


class TimelineImportRequest(ApiModel):
    client_request_id: str = Field(alias="clientRequestId", min_length=1, max_length=100)
    base_revision: int = Field(alias="baseRevision", ge=0)
    dry_run: bool = Field(default=True, alias="dryRun")
    missing_date_strategy: Literal["closest_parent", "timeline_fallback", "skip_row"] = Field(default="closest_parent", alias="missingDateStrategy")
    rows: list[TimelineImportRow] = Field(min_length=1, max_length=2000)
    deliverables: list[TimelineDeliverableImportRow] | None = Field(default=None, max_length=4000)
    deliverables_mode: Literal["merge", "replace"] = Field(default="merge", alias="deliverablesMode")
    workbook_project_id: UUID | None = Field(default=None, alias="workbookProjectId")
    workbook_timeline_id: UUID | None = Field(default=None, alias="workbookTimelineId")
