from __future__ import annotations

from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize("filename", ["compose.yaml", "compose.digitalocean.yaml"])
def test_api_and_worker_share_provider_encryption_secret_without_worker_provider_keys(filename):
    document = yaml.safe_load((ROOT / filename).read_text())
    services = document["services"]
    api_environment = services["api"]["environment"]
    worker_environment = services["agent-worker"]["environment"]

    assert "AI_PROVIDER_CREDENTIAL_SECRET" in api_environment
    assert worker_environment["AI_PROVIDER_CREDENTIAL_SECRET"] == (
        api_environment["AI_PROVIDER_CREDENTIAL_SECRET"]
    )
    assert "COSTRUCT_AGENT_WORKER_DATABASE_URL" in worker_environment["DATABASE_URL"]
    assert worker_environment["SERVICE_ROLE"] == "agent_worker"
    assert worker_environment["AGENT_PROVIDER"] == "auto"
    assert not {
        "OPENAI_API_KEY",
        "OPENAI_API_KEY_ENCRYPTED",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_API_KEY_ENCRYPTED",
    }.intersection(worker_environment)
    assert "OPENAI_API_KEY_ENCRYPTED" in api_environment
    assert "ANTHROPIC_API_KEY_ENCRYPTED" in api_environment


def test_environment_examples_include_independent_provider_and_worker_database_plumbing():
    development = (ROOT / ".env.example").read_text()
    production = (ROOT / ".env.production.example").read_text()

    for key in (
        "AI_PROVIDER_CREDENTIAL_SECRET",
        "OPENAI_API_KEY_ENCRYPTED",
        "ANTHROPIC_API_KEY_ENCRYPTED",
    ):
        assert f"{key}=" in development
        assert f"COSTRUCT_{key}=" in production
    assert "COSTRUCT_AGENT_WORKER_DATABASE_URL=" in production
    assert "COSTRUCT_DATABASE_AGENT_WORKER_ROLE=" in production
    assert "costruct2_ai_worker" in production


def test_production_routes_mcp_away_from_the_interactive_api_process():
    document = yaml.safe_load((ROOT / "compose.digitalocean.yaml").read_text())
    services = document["services"]
    nginx = (ROOT / "frontend" / "nginx.conf").read_text()
    deploy = (ROOT / "scripts" / "deploy-digitalocean.sh").read_text()

    assert services["mcp-api"]["image"] == services["api"]["image"]
    assert services["web"]["depends_on"]["mcp-api"]["condition"] == "service_healthy"
    assert "location /mcp/" in nginx
    assert "proxy_pass http://mcp-api:8010;" in nginx
    assert "--wait api mcp-api hydration-api agent-worker scheduler web" in deploy


def test_production_routes_background_hydration_to_a_capped_api_process():
    document = yaml.safe_load((ROOT / "compose.digitalocean.yaml").read_text())
    services = document["services"]
    nginx = (ROOT / "frontend" / "nginx.conf").read_text()
    deploy = (ROOT / "scripts" / "deploy-digitalocean.sh").read_text()

    assert services["hydration-api"]["image"] == services["api"]["image"]
    assert services["hydration-api"]["cpus"] <= 0.35
    assert services["web"]["depends_on"]["hydration-api"]["condition"] == "service_healthy"
    assert "snapshot/background-details" in nginx
    assert "snapshot/background-full" in nginx
    assert "snapshot/background-paint" in nginx
    assert "table-contracts/background-audit" in nginx
    assert nginx.count("proxy_pass http://hydration-api:8010;") == 4
    assert services["hydration-api"]["volumes"] == services["api"]["volumes"]
    assert "--wait api mcp-api hydration-api agent-worker scheduler web" in deploy
