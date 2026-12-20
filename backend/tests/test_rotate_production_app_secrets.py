from __future__ import annotations

import importlib.util
from pathlib import Path
import stat


SCRIPT = Path(__file__).parents[2] / "scripts" / "rotate-production-app-secrets.py"


def load_module():
    spec = importlib.util.spec_from_file_location("rotate_production_app_secrets", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rotates_only_owned_secrets_without_weakening_file_mode(tmp_path):
    module = load_module()
    environment = tmp_path / "production.env"
    original = {
        "COSTRUCT_JWT_SECRET": "old-jwt",
        "COSTRUCT_DATABASE_CONNECTION_SECRET": "old-database-encryption",
        "COSTRUCT_AGENT_WORKER_SECRET": "old-worker",
        "COSTRUCT_METRICS_BEARER_TOKEN": "old-metrics",
        "COSTRUCT_STRIPE_SECRET_KEY": "provider-secret-is-untouched",
    }
    environment.write_text("".join(f"{key}={value}\n" for key, value in original.items()))
    environment.chmod(0o600)

    assert set(module.rotate(environment)) == set(module.ROTATED_KEYS)
    updated = dict(
        line.split("=", 1)
        for line in environment.read_text().splitlines()
    )
    assert updated["COSTRUCT_STRIPE_SECRET_KEY"] == original["COSTRUCT_STRIPE_SECRET_KEY"]
    for key in module.ROTATED_KEYS:
        assert updated[key] != original[key]
        assert len(updated[key]) >= 48
    assert stat.S_IMODE(environment.stat().st_mode) == 0o600


def test_refuses_duplicate_or_overexposed_environment_files(tmp_path):
    module = load_module()
    environment = tmp_path / "production.env"
    environment.write_text("\n".join(
        [f"{key}=value" for key in module.ROTATED_KEYS]
        + ["COSTRUCT_JWT_SECRET=duplicate"]
    ))
    environment.chmod(0o644)

    try:
        module.rotate(environment)
    except ValueError as exc:
        assert "must not be readable" in str(exc)
    else:
        raise AssertionError("Expected unsafe mode to be rejected")

    environment.chmod(0o600)
    try:
        module.rotate(environment)
    except ValueError as exc:
        assert "duplicate COSTRUCT_JWT_SECRET" in str(exc)
    else:
        raise AssertionError("Expected duplicate key to be rejected")
