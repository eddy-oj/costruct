from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path

import pytest

from app.ai_provider_credentials import decrypt_provider_credential
from app.config import settings


SCRIPT = Path(__file__).parents[2] / "scripts" / "import_costruct_environment.py"


def load_importer():
    spec = importlib.util.spec_from_file_location("import_costruct_environment", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_imports_compatible_operational_values_without_printing_secrets(tmp_path, capsys, monkeypatch):
    importer = load_importer()
    source = tmp_path / "legacy.env"
    target = tmp_path / "target.env"
    source.write_text(
        "GOOGLE_AUTH_CLIENT_ID=google-id\n"
        "GOOGLE_AUTH_CLIENT_SECRET=google-secret\n"
        "OPENAI_API_KEY=openai-secret\n"
        "CLAUDE_API_KEY=anthropic-secret\n"
        "EMAIL_HOST=smtp.example.test\n"
        "EMAIL_HOST_PASSWORD=smtp secret with spaces\n"
        "EMAIL_USE_TLS=True\n"
        "STRIPE_SECRET_KEY=sk_test_private\n"
        "STRIPE_WEBHOOK_SECRET=whsec_private\n"
    )
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), "--source-env", str(source), "--target", str(target),
    ])

    importer.main()

    output = capsys.readouterr().out
    assert "GOOGLE_OAUTH_CLIENT_SECRET" in output
    assert "google-secret" not in output
    assert "openai-secret" not in output
    assert "anthropic-secret" not in output
    assert "whsec_private" not in output
    values = importer.entries(target)
    assert values["GOOGLE_OAUTH_CLIENT_ID"] == "google-id"
    assert values["SMTP_PASSWORD"] == "smtp secret with spaces"
    assert values["STRIPE_MODE"] == "test"
    assert "OPENAI_API_KEY" not in values
    assert "ANTHROPIC_API_KEY" not in values
    assert "openai-secret" not in target.read_text()
    assert "anthropic-secret" not in target.read_text()
    monkeypatch.setattr(settings, "ai_provider_credential_secret", values["AI_PROVIDER_CREDENTIAL_SECRET"])
    assert decrypt_provider_credential(values["OPENAI_API_KEY_ENCRYPTED"]) == "openai-secret"
    assert decrypt_provider_credential(values["ANTHROPIC_API_KEY_ENCRYPTED"]) == "anthropic-secret"
    assert os.stat(target).st_mode & 0o777 == 0o600


def test_production_import_generates_distinct_mfa_credential_secret(
    tmp_path,
    monkeypatch,
):
    importer = load_importer()
    source = tmp_path / "legacy.env"
    target = tmp_path / "target.env"
    source.write_text("STRIPE_SECRET_KEY=sk_live_private\n")
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT),
        "--profile", "production",
        "--public-origin", "https://costruct.example.com",
        "--source-env", str(source),
        "--target", str(target),
    ])

    importer.main()

    values = importer.entries(target)
    secret_keys = (
        "COSTRUCT_JWT_SECRET",
        "COSTRUCT_DATABASE_CONNECTION_SECRET",
        "COSTRUCT_MFA_CREDENTIAL_SECRET",
        "COSTRUCT_AI_PROVIDER_CREDENTIAL_SECRET",
        "COSTRUCT_AGENT_WORKER_SECRET",
        "COSTRUCT_METRICS_BEARER_TOKEN",
    )
    assert all(len(values[key]) >= 48 for key in secret_keys)
    assert len({values[key] for key in secret_keys}) == len(secret_keys)


@pytest.mark.parametrize("legacy_key", ["CLAUDE_API_KEY", "ANTHROPIC_API_KEY"])
def test_imports_both_legacy_anthropic_environment_names(
    legacy_key,
    tmp_path,
    capsys,
    monkeypatch,
):
    importer = load_importer()
    source = tmp_path / "legacy.env"
    target = tmp_path / "target.env"
    source.write_text(f"{legacy_key}=legacy-anthropic-fixture\n")
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), "--source-env", str(source), "--target", str(target),
    ])

    importer.main()

    values = importer.entries(target)
    assert "legacy-anthropic-fixture" not in capsys.readouterr().out
    assert "legacy-anthropic-fixture" not in target.read_text()
    monkeypatch.setattr(settings, "ai_provider_credential_secret", values["AI_PROVIDER_CREDENTIAL_SECRET"])
    assert decrypt_provider_credential(values["ANTHROPIC_API_KEY_ENCRYPTED"]) == (
        "legacy-anthropic-fixture"
    )


def test_legacy_database_provider_configs_are_decrypted_then_reencrypted(
    tmp_path,
    capsys,
    monkeypatch,
):
    importer = load_importer()
    source = tmp_path / "legacy.env"
    target = tmp_path / "target.env"
    legacy_project = tmp_path / "legacy-project"
    legacy_project.mkdir()
    source.write_text("EMAIL_HOST=smtp.example.test\n")

    django = types.ModuleType("django")
    django.setup = lambda: None

    class EmptySocialApps:
        def filter(self, **_kwargs):
            return self

        def distinct(self):
            return []

    class SocialApp:
        objects = EmptySocialApps()

    class LegacyProvider:
        def __init__(self, provider: str, api_key: str, model_name: str) -> None:
            self.provider = provider
            self._api_key = api_key
            self.model_name = model_name

        def get_decrypted_api_key(self):
            return self._api_key

    class PlatformAIConfig:
        @staticmethod
        def get_active_configs():
            return [
                LegacyProvider("openai", "legacy-db-openai-fixture", "gpt-legacy-test"),
                LegacyProvider(
                    "anthropic",
                    "legacy-db-anthropic-fixture",
                    "claude-legacy-test",
                ),
            ]

    allauth = types.ModuleType("allauth")
    socialaccount = types.ModuleType("allauth.socialaccount")
    allauth_models = types.ModuleType("allauth.socialaccount.models")
    allauth_models.SocialApp = SocialApp
    costruct = types.ModuleType("costruct")
    costruct_models = types.ModuleType("costruct.models")
    costruct_models.PlatformAIConfig = PlatformAIConfig
    for name, module in {
        "django": django,
        "allauth": allauth,
        "allauth.socialaccount": socialaccount,
        "allauth.socialaccount.models": allauth_models,
        "costruct": costruct,
        "costruct.models": costruct_models,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT),
        "--source-env", str(source),
        "--target", str(target),
        "--legacy-project", str(legacy_project),
    ])
    importer.main()

    output = capsys.readouterr().out
    file_text = target.read_text()
    assert "legacy-db-openai-fixture" not in output + file_text
    assert "legacy-db-anthropic-fixture" not in output + file_text
    values = importer.entries(target)
    monkeypatch.setattr(settings, "ai_provider_credential_secret", values["AI_PROVIDER_CREDENTIAL_SECRET"])
    assert decrypt_provider_credential(values["OPENAI_API_KEY_ENCRYPTED"]) == (
        "legacy-db-openai-fixture"
    )
    assert decrypt_provider_credential(values["ANTHROPIC_API_KEY_ENCRYPTED"]) == (
        "legacy-db-anthropic-fixture"
    )
    assert values["OPENAI_MODEL"] == "gpt-legacy-test"
    assert values["ANTHROPIC_MODEL"] == "claude-legacy-test"
