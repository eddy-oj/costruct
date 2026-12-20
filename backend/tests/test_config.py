from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings


def production_settings(**overrides) -> Settings:
    values = {
        "environment": "production",
        "database_url": "postgresql+psycopg://costruct:password@database/costruct",
        "jwt_secret": "jwt-secret-with-more-than-thirty-two-characters",
        "database_connection_secret": "database-secret-with-more-than-thirty-two-characters",
        "ai_provider_credential_secret": "ai-provider-secret-with-more-than-thirty-two-characters",
        "mfa_credential_secret": "mfa-secret-with-more-than-thirty-two-characters",
        "database_outbound_policy": "allowlist",
        "database_allowed_cidrs": "10.20.30.40/32",
        "agent_worker_secret": "worker-secret-with-more-than-thirty-two-characters",
        "metrics_bearer_token": "metrics-token-with-more-than-thirty-two-characters",
        "mcp_rate_limit_backend": "postgres",
        "realtime_backend": "postgres",
        "frontend_origin": "https://costruct.example.com",
        "api_public_origin": "https://costruct.example.com",
        "secure_cookies": True,
        "allowed_hosts": "costruct.example.com",
        "email_verification_required": True,
        "smtp_host": "smtp.example.com",
        "smtp_from_address": "accounts@costruct.example.com",
        "stripe_mode": "live",
        "stripe_secret_key": "sk_live_production-secret-placeholder",
        "stripe_webhook_secret": "whsec_production-placeholder",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_default_openai_project_model_is_terra_with_medium_reasoning():
    configured = Settings(_env_file=None)

    assert configured.openai_model == "gpt-5.6-terra"
    assert configured.openai_reasoning_effort == "medium"
    assert configured.ai_specialist_orchestration_enabled is True
    assert configured.ai_canonical_bpmn_enabled is True


def test_localhost_development_sessions_last_through_a_working_day():
    configured = Settings(_env_file=None)

    assert configured.is_local_development is True
    assert configured.effective_access_token_minutes == 12 * 60
    assert configured.effective_refresh_session_hours == 24


def test_non_local_and_production_sessions_keep_the_short_policy():
    remote_development = Settings(
        _env_file=None,
        frontend_origin="https://development.costruct.example.com",
    )
    production = production_settings()

    assert remote_development.is_local_development is False
    assert remote_development.effective_access_token_minutes == 15
    assert remote_development.effective_refresh_session_hours == 3
    assert production.is_local_development is False
    assert production.effective_access_token_minutes == 15
    assert production.effective_refresh_session_hours == 3


def test_production_settings_accept_explicit_secure_configuration():
    configured = production_settings(
        allowed_hosts="costruct.example.com, api.costruct.example.com",
        trusted_proxy_cidrs="172.16.0.0/12, 10.0.0.4/32",
    )

    assert configured.allowed_host_list == ["costruct.example.com", "api.costruct.example.com"]
    assert [str(network) for network in configured.trusted_proxy_networks] == [
        "172.16.0.0/12", "10.0.0.4/32",
    ]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"database_url": "sqlite+aiosqlite:///./costruct.db"}, "must use PostgreSQL"),
        ({"jwt_secret": "too-short"}, "JWT_SECRET"),
        ({"database_connection_secret": "too-short"}, "DATABASE_CONNECTION_SECRET"),
        ({"ai_provider_credential_secret": "too-short"}, "AI_PROVIDER_CREDENTIAL_SECRET"),
        ({"mfa_credential_secret": "too-short"}, "MFA_CREDENTIAL_SECRET"),
        ({"database_outbound_policy": "allow_all"}, "DATABASE_OUTBOUND_POLICY"),
        ({"secure_cookies": False}, "SECURE_COOKIES"),
        ({"frontend_origin": "http://costruct.example.com"}, "must use HTTPS"),
        ({"api_public_origin": "http://costruct.example.com"}, "must use HTTPS"),
        ({"allowed_hosts": "*"}, "explicit hosts"),
        ({"trusted_proxy_cidrs": "not-a-network"}, "CIDR"),
        ({"database_allowed_cidrs": "not-a-network"}, "CIDR"),
        ({"agent_worker_secret": "too-short"}, "AGENT_WORKER_SECRET"),
        ({"metrics_bearer_token": "too-short"}, "METRICS_BEARER_TOKEN"),
        ({"mcp_rate_limit_backend": "local"}, "MCP_RATE_LIMIT_BACKEND"),
        ({"realtime_backend": "local"}, "REALTIME_BACKEND"),
        ({"email_verification_required": False}, "EMAIL_VERIFICATION_REQUIRED"),
        ({"smtp_host": None}, "SMTP_HOST"),
        ({"stripe_secret_key": None}, "STRIPE_SECRET_KEY"),
        ({"stripe_mode": "test", "stripe_secret_key": "sk_test_placeholder"}, "STRIPE_MODE"),
        ({"stripe_secret_key": "sk_test_wrong-mode"}, "live-mode secret"),
        ({"stripe_webhook_secret": "wrong"}, "whsec_"),
    ],
)
def test_production_settings_reject_unsafe_configuration(override, message):
    with pytest.raises(ValidationError, match=message):
        production_settings(**override)


def test_production_settings_require_distinct_encryption_secret():
    shared_secret = "shared-secret-with-more-than-thirty-two-characters"

    with pytest.raises(ValidationError, match="must be different"):
        production_settings(jwt_secret=shared_secret, database_connection_secret=shared_secret)


def test_production_settings_require_distinct_worker_secret():
    shared_secret = "shared-secret-with-more-than-thirty-two-characters"

    with pytest.raises(ValidationError, match="must be distinct"):
        production_settings(mfa_credential_secret=shared_secret, agent_worker_secret=shared_secret)


def test_production_settings_require_distinct_metrics_secret():
    shared_secret = "shared-secret-with-more-than-thirty-two-characters"

    with pytest.raises(ValidationError, match="METRICS_BEARER_TOKEN must be distinct"):
        production_settings(mfa_credential_secret=shared_secret, metrics_bearer_token=shared_secret)
