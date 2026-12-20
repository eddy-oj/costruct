from decimal import Decimal
from ipaddress import ip_network
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Costruct API"
    environment: Literal["development", "test", "production"] = "development"
    service_role: Literal["api", "agent_worker", "scheduler"] = "api"
    database_url: str = "sqlite+aiosqlite:///./costruct2.db"
    jwt_secret: str = "development-secret-change-me-before-production"
    access_token_minutes: int = 15
    refresh_session_hours: int = Field(default=3, ge=1, le=168)
    frontend_origin: str = "http://localhost:5173"
    api_public_origin: str = "http://localhost:8010"
    secure_cookies: bool = False
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    microsoft_oauth_client_id: str | None = None
    microsoft_oauth_client_secret: SecretStr | None = None
    github_oauth_client_id: str | None = None
    github_oauth_client_secret: SecretStr | None = None
    # Dedicated secret used to encrypt database-instance credentials at rest.
    # Development falls back to the JWT secret so existing local setups keep
    # working, but production deployments should provide a separate value.
    database_connection_secret: str | None = None
    # Separate encryption boundary for TOTP seeds. Development falls back to
    # JWT_SECRET; production must configure a distinct secret.
    mfa_credential_secret: str | None = None
    # Temporary operational switch for the platform-administration step-up.
    # Keep the secure default so deployments must explicitly opt out.
    platform_admin_mfa_required: bool = True
    # Dedicated encryption boundary for platform-managed LLM credentials.
    # Development may fall back to JWT_SECRET, but production must configure a
    # distinct value shared only by the API and agent worker.
    ai_provider_credential_secret: str | None = None
    database_outbound_policy: Literal["allow_all", "public_only", "allowlist"] = "allow_all"
    database_allowed_hosts: str = ""
    database_allowed_cidrs: str = ""
    definition_source_allowed_cidrs: str = ""
    # Local SQLite inspection is useful in development, but deployments can
    # disable it independently of the remote database egress policy.
    allow_sqlite_connections: bool = True
    database_sqlite_allowed_roots: str = ""
    agent_worker_secret: str | None = None
    metrics_bearer_token: SecretStr | None = None
    agent_provider: Literal["auto", "openai", "anthropic"] = "auto"
    agent_worker_api_url: str = "http://localhost:8010"
    agent_worker_concurrency: int = Field(default=2, ge=1, le=16)
    agent_worker_poll_seconds: float = Field(default=2, ge=0.25, le=30)
    agent_worker_heartbeat_seconds: int = Field(default=30, ge=10, le=120)
    agent_worker_lease_seconds: int = Field(default=120, ge=30, le=600)
    ai_specialist_orchestration_enabled: bool = True
    ai_canonical_bpmn_enabled: bool = True
    openai_api_key: SecretStr | None = None
    openai_api_key_encrypted: SecretStr | None = None
    openai_model: str = "gpt-5.6-terra"
    openai_allowed_models: str = "gpt-5.6-luna,gpt-5.6-terra,gpt-5.6-sol"
    openai_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] = "medium"
    openai_request_timeout_seconds: int = Field(default=600, ge=30, le=1800)
    anthropic_api_key: SecretStr | None = None
    anthropic_api_key_encrypted: SecretStr | None = None
    anthropic_model: str = ""
    anthropic_request_timeout_seconds: int = Field(default=600, ge=30, le=1800)
    # Disabled unless the disposable real-AI release runner supplies both the
    # confirmation marker and its freshly bootstrapped project id. These are
    # API-side admission caps, not post-run assertions.
    real_ai_release_gate_confirm: str = ""
    real_ai_release_gate_project_id: UUID | None = None
    # Billable/generative calls and non-generative provider token-count control
    # calls are independently capped and reported by the disposable gate.
    real_ai_release_max_provider_calls: int = Field(default=24, ge=1, le=24)
    real_ai_release_max_provider_token_count_calls: int = Field(default=24, ge=1, le=24)
    real_ai_release_max_ordinary_credits: int = Field(default=8, ge=1, le=8)
    real_ai_release_max_suite_credits: int = Field(default=96, ge=1, le=96)
    real_ai_release_max_goal_credits: int = Field(default=10, ge=1, le=10)
    real_ai_release_max_cost_usd: Decimal = Field(
        default=Decimal("0.25"), gt=Decimal("0"), le=Decimal("0.25")
    )
    scheduler_interval_seconds: int = Field(default=60, ge=5, le=3600)
    scheduler_billing_stale_minutes: int = Field(default=360, ge=15, le=10080)
    scheduler_billing_batch_size: int = Field(default=25, ge=1, le=250)
    scheduler_auth_retention_days: int = Field(default=7, ge=1, le=90)
    scheduler_webhook_retention_days: int = Field(default=90, ge=30, le=730)
    scheduler_worker_retention_days: int = Field(default=7, ge=1, le=90)
    scheduler_soft_delete_retention_days: int = Field(default=30, ge=7, le=365)
    analytics_retention_days: int = Field(default=30, ge=7, le=90)
    site_page_view_retention_days: int = Field(default=90, ge=30, le=400)
    analytics_events_per_minute: int = Field(default=600, ge=10, le=10000)
    data_rights_retention_days: int = Field(default=730, ge=365, le=2555)
    realtime_backend: Literal["local", "postgres"] = "local"
    mcp_rate_limit_backend: Literal["local", "postgres"] = "local"
    email_verification_required: bool = False
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_address: str | None = None
    smtp_starttls: bool = True
    stripe_mode: Literal["test", "live"] = "test"
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_portal_configuration_id: str | None = None
    # Self-hosted production licences stay off sale until the operator turns
    # them on and a licence signing key is configured, so
    # no payment can be taken without a deliverable licence.
    self_hosted_sales_enabled: bool = False
    # Short lowercase key of the platform whose definition library this
    # deployment connects to. It prefixes the role kinds, participant values
    # and source references exchanged with that platform, for example
    # "platform_agent" or "platform_boundary".
    definition_platform_key: str = Field(default="platform", pattern=r"^[a-z][a-z0-9]{1,30}$")
    # Base64 raw 32-byte Ed25519 private key used to sign licence files.
    self_hosted_licence_signing_key: str | None = None
    # Release identifier (normally the immutable image tag) recorded on
    # self-hosted licences as the last release covered while paid.
    costruct_release: str = ""
    allowed_hosts: str = "localhost,127.0.0.1,test,testserver"
    trusted_proxy_cidrs: str = ""
    # Optional durable cache for revision-keyed first-paint snapshots. Production
    # mounts this outside the API container so a routine rollout cannot make the
    # first visitor rebuild a large board from PostgreSQL.
    paint_snapshot_cache_dir: str = ""

    @field_validator(
        "openai_api_key",
        "openai_api_key_encrypted",
        "anthropic_api_key",
        "anthropic_api_key_encrypted",
        mode="before",
    )
    @classmethod
    def normalize_empty_provider_secrets(cls, value):
        """An explicitly empty deployment variable is the same as no secret."""
        return None if value == "" else value

    @property
    def allowed_host_list(self) -> list[str]:
        return [value.strip() for value in self.allowed_hosts.split(",") if value.strip()]

    @property
    def is_local_development(self) -> bool:
        """True only for the ordinary localhost development server."""
        hostname = urlsplit(self.frontend_origin).hostname
        return self.environment == "development" and hostname in {"localhost", "127.0.0.1", "::1"}

    @property
    def effective_access_token_minutes(self) -> int:
        # Local work should survive a normal development day without repeated
        # sign-in prompts. Deployed and test environments retain the configured
        # short-lived access-token policy.
        return max(self.access_token_minutes, 12 * 60) if self.is_local_development else self.access_token_minutes

    @property
    def effective_refresh_session_hours(self) -> int:
        # Keep the renewal cookie alive longer than the local access token so a
        # returning tab can renew silently the next day.
        return max(self.refresh_session_hours, 24) if self.is_local_development else self.refresh_session_hours

    @property
    def openai_allowed_model_list(self) -> list[str]:
        return list(dict.fromkeys(
            value.strip() for value in self.openai_allowed_models.split(",") if value.strip()
        ))

    @property
    def trusted_proxy_networks(self):
        return tuple(
            ip_network(value.strip(), strict=False)
            for value in self.trusted_proxy_cidrs.split(",")
            if value.strip()
        )

    @property
    def database_allowed_host_list(self) -> tuple[str, ...]:
        return tuple(
            value.strip().casefold().rstrip(".")
            for value in self.database_allowed_hosts.split(",")
            if value.strip()
        )

    @property
    def database_allowed_networks(self):
        return tuple(
            ip_network(value.strip(), strict=False)
            for value in self.database_allowed_cidrs.split(",")
            if value.strip()
        )

    @property
    def stripe_enabled(self) -> bool:
        return bool(self.stripe_secret_key and self.stripe_webhook_secret)

    def require_agent_worker_configuration(self) -> None:
        if not self.agent_worker_secret or len(self.agent_worker_secret) < 32:
            raise ValueError("AGENT_WORKER_SECRET must be set to at least 32 characters")
        if not self.agent_worker_api_url.startswith(("http://", "https://")):
            raise ValueError("AGENT_WORKER_API_URL must be an HTTP(S) URL")
        if self.environment == "production":
            if not self.ai_provider_credential_secret or len(self.ai_provider_credential_secret) < 32:
                raise ValueError(
                    "AI_PROVIDER_CREDENTIAL_SECRET must be set to at least 32 characters for the agent worker"
                )
            if self.ai_provider_credential_secret == self.agent_worker_secret:
                raise ValueError(
                    "AI_PROVIDER_CREDENTIAL_SECRET must be distinct from AGENT_WORKER_SECRET"
                )
            if not self.database_url.startswith(("postgresql+psycopg://", "postgresql+asyncpg://")):
                raise ValueError("Agent worker DATABASE_URL must use PostgreSQL in production")

    def require_scheduler_configuration(self) -> None:
        if self.environment == "production" and not self.database_url.startswith(
            ("postgresql+psycopg://", "postgresql+asyncpg://")
        ):
            raise ValueError("Scheduler DATABASE_URL must use PostgreSQL in production")
        if self.environment == "production" and self.stripe_mode != "live":
            raise ValueError("Scheduler STRIPE_MODE must be live in production")
        expected_prefix = "sk_live_" if self.stripe_mode == "live" else "sk_test_"
        if not self.stripe_secret_key or not self.stripe_secret_key.startswith(expected_prefix):
            raise ValueError("Scheduler STRIPE_SECRET_KEY does not match STRIPE_MODE")

    @model_validator(mode="after")
    def validate_production_secrets(self):
        try:
            self.trusted_proxy_networks
            self.database_allowed_networks
        except ValueError as exc:
            raise ValueError("Proxy and database CIDR settings must contain valid IP networks") from exc
        release_gate_enabled = bool(self.real_ai_release_gate_confirm)
        if release_gate_enabled != bool(self.real_ai_release_gate_project_id):
            raise ValueError(
                "REAL_AI_RELEASE_GATE_CONFIRM and REAL_AI_RELEASE_GATE_PROJECT_ID must be configured together"
            )
        if release_gate_enabled:
            if self.real_ai_release_gate_confirm != "disposable-real-ai-release-gate":
                raise ValueError("REAL_AI_RELEASE_GATE_CONFIRM has an invalid value")
            if self.environment == "production":
                raise ValueError("The disposable real-AI release gate cannot run in production")
            if not self.database_url.startswith("sqlite+aiosqlite:///") or "real-ai-" not in self.database_url:
                raise ValueError("The real-AI release gate requires a marked disposable SQLite database")
        if self.environment != "production":
            return self
        if self.service_role == "agent_worker":
            self.require_agent_worker_configuration()
            return self
        if self.service_role == "scheduler":
            self.require_scheduler_configuration()
            return self
        if self.jwt_secret == "development-secret-change-me-before-production" or len(self.jwt_secret) < 32:
            raise ValueError("JWT_SECRET must be a unique production secret of at least 32 characters")
        if not self.database_connection_secret or len(self.database_connection_secret) < 32:
            raise ValueError("DATABASE_CONNECTION_SECRET must be set to at least 32 characters in production")
        if not self.mfa_credential_secret or len(self.mfa_credential_secret) < 32:
            raise ValueError("MFA_CREDENTIAL_SECRET must be set to at least 32 characters in production")
        if not self.ai_provider_credential_secret or len(self.ai_provider_credential_secret) < 32:
            raise ValueError("AI_PROVIDER_CREDENTIAL_SECRET must be set to at least 32 characters in production")
        if not self.database_url.startswith(("postgresql+psycopg://", "postgresql+asyncpg://")):
            raise ValueError("Production DATABASE_URL must use PostgreSQL")
        if not self.secure_cookies:
            raise ValueError("SECURE_COOKIES must be true in production")
        if len({
            self.jwt_secret,
            self.database_connection_secret,
            self.ai_provider_credential_secret,
            self.mfa_credential_secret,
        }) != 4:
            raise ValueError(
                "JWT_SECRET, DATABASE_CONNECTION_SECRET, AI_PROVIDER_CREDENTIAL_SECRET, and MFA_CREDENTIAL_SECRET must be different and distinct in production"
            )
        if self.database_outbound_policy == "allow_all":
            raise ValueError("DATABASE_OUTBOUND_POLICY must restrict production database connections")
        if self.database_outbound_policy == "allowlist" and not self.database_allowed_networks:
            raise ValueError("DATABASE_ALLOWED_CIDRS must pin production database destinations to explicit networks")
        if not self.agent_worker_secret or len(self.agent_worker_secret) < 32:
            raise ValueError("AGENT_WORKER_SECRET must be set to at least 32 characters in production")
        if self.agent_worker_secret in {
            self.jwt_secret,
            self.database_connection_secret,
            self.ai_provider_credential_secret,
            self.mfa_credential_secret,
        }:
            raise ValueError("AGENT_WORKER_SECRET must be distinct from other production secrets")
        if not self.metrics_bearer_token or len(self.metrics_bearer_token.get_secret_value()) < 32:
            raise ValueError("METRICS_BEARER_TOKEN must be set to at least 32 characters in production")
        if self.metrics_bearer_token.get_secret_value() in {
            self.jwt_secret,
            self.database_connection_secret,
            self.ai_provider_credential_secret,
            self.mfa_credential_secret,
            self.agent_worker_secret,
        }:
            raise ValueError("METRICS_BEARER_TOKEN must be distinct from other production secrets")
        if self.mcp_rate_limit_backend != "postgres":
            raise ValueError("MCP_RATE_LIMIT_BACKEND must be postgres in production")
        if self.realtime_backend != "postgres":
            raise ValueError("REALTIME_BACKEND must be postgres in production")
        if not self.frontend_origin.startswith("https://"):
            raise ValueError("FRONTEND_ORIGIN must use HTTPS in production")
        if not self.api_public_origin.startswith("https://"):
            raise ValueError("API_PUBLIC_ORIGIN must use HTTPS in production")
        if not self.allowed_host_list or "*" in self.allowed_host_list:
            raise ValueError("ALLOWED_HOSTS must contain explicit hosts in production")
        if not self.email_verification_required:
            raise ValueError("EMAIL_VERIFICATION_REQUIRED must be true in production")
        if not self.smtp_host or not self.smtp_from_address:
            raise ValueError("SMTP_HOST and SMTP_FROM_ADDRESS must be configured in production")
        if not self.smtp_starttls:
            raise ValueError("SMTP_STARTTLS must be true in production")
        if not self.stripe_enabled:
            raise ValueError(
                "STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET must be configured in production"
            )
        if self.stripe_mode != "live":
            raise ValueError("STRIPE_MODE must be live in production")
        if not self.stripe_secret_key.startswith("sk_live_"):
            raise ValueError("STRIPE_SECRET_KEY must be a live-mode secret in production")
        if not self.stripe_webhook_secret.startswith("whsec_"):
            raise ValueError("STRIPE_WEBHOOK_SECRET must start with whsec_")
        return self

    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")


settings = Settings()
