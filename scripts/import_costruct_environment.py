"""Import compatible configuration from the legacy Costruct project.

The legacy application stores ordinary service settings in an env file and
social OAuth applications in Django's database. This importer maps only values
that Costruct 2 understands, keeps secrets out of stdout, and writes the target
env file atomically with owner-only permissions.

It intentionally does not reuse the legacy Django signing secret, callback
URLs, or database connection. Costruct 2 has a different authentication
boundary and schema. In the production profile it writes Compose's
``COSTRUCT_*`` variables and generates six independent service secrets.
Stripe product and price identifiers are database catalogue data and are
handled by export_costruct_billing_catalog.py plus import_billing_catalog.py.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from cryptography.fernet import Fernet


KEY_MAP = {
    "GOOGLE_AUTH_CLIENT_ID": "GOOGLE_OAUTH_CLIENT_ID",
    "GOOGLE_AUTH_CLIENT_SECRET": "GOOGLE_OAUTH_CLIENT_SECRET",
    "GITHUB_AUTH_CLIENT_ID": "GITHUB_OAUTH_CLIENT_ID",
    "GITHUB_AUTH_CLIENT_SECRET": "GITHUB_OAUTH_CLIENT_SECRET",
    "MICROSOFT_AUTH_CLIENT_ID": "MICROSOFT_OAUTH_CLIENT_ID",
    "MICROSOFT_AUTH_CLIENT_SECRET": "MICROSOFT_OAUTH_CLIENT_SECRET",
    "OPENAI_API_KEY": "OPENAI_API_KEY",
    "CLAUDE_API_KEY": "ANTHROPIC_API_KEY",
    "ANTHROPIC_API_KEY": "ANTHROPIC_API_KEY",
    "EMAIL_HOST": "SMTP_HOST",
    "EMAIL_PORT": "SMTP_PORT",
    "EMAIL_HOST_USER": "SMTP_USERNAME",
    "EMAIL_HOST_PASSWORD": "SMTP_PASSWORD",
    "DEFAULT_FROM_EMAIL": "SMTP_FROM_ADDRESS",
    "EMAIL_USE_TLS": "SMTP_STARTTLS",
    "STRIPE_SECRET_KEY": "STRIPE_SECRET_KEY",
    "STRIPE_WEBHOOK_SECRET": "STRIPE_WEBHOOK_SECRET",
}

SOCIAL_KEY_MAP = {
    "google": ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"),
    "github": ("GITHUB_OAUTH_CLIENT_ID", "GITHUB_OAUTH_CLIENT_SECRET"),
    "microsoft": ("MICROSOFT_OAUTH_CLIENT_ID", "MICROSOFT_OAUTH_CLIENT_SECRET"),
}

SAFE_ENV_VALUE = re.compile(r"^[A-Za-z0-9_./:@+,-]*$")


def encrypt_provider_credential(value: str, secret: str) -> str:
    derived = hashlib.sha256(f"costruct-ai-provider-v1:{secret}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived)).encrypt(value.encode("utf-8")).decode("ascii")


def entries(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key.strip()] = value
    return result


def encoded(value: str) -> str:
    return value if SAFE_ENV_VALUE.fullmatch(value) else json.dumps(value)


def import_legacy_social_apps(
    *,
    legacy_project: Path,
    site_id: int,
    source: dict[str, str],
    target: dict[str, str],
    target_prefix: str = "",
) -> set[str]:
    for key, value in source.items():
        os.environ.setdefault(key, value)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    sys.path.insert(0, str(legacy_project.resolve()))

    import django

    django.setup()
    from allauth.socialaccount.models import SocialApp
    from costruct.models import PlatformAIConfig

    imported: set[str] = set()
    for provider, (client_key, secret_key) in SOCIAL_KEY_MAP.items():
        client_key = target_prefix + client_key
        secret_key = target_prefix + secret_key
        applications = list(
            SocialApp.objects.filter(provider=provider, sites__id=site_id).distinct()
        )
        if len(applications) > 1:
            raise SystemExit(
                f"Multiple {provider} social applications are attached to legacy site {site_id}"
            )
        if not applications:
            continue
        application = applications[0]
        if application.client_id and application.secret:
            target[client_key] = application.client_id
            target[secret_key] = application.secret
            imported.update((client_key, secret_key))

    provider_keys = {
        "openai": ("OPENAI_API_KEY", "OPENAI_MODEL"),
        "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"),
    }
    for configuration in PlatformAIConfig.get_active_configs():
        provider = str(configuration.provider or "").strip()
        if provider not in provider_keys:
            continue
        api_key_name, model_name = provider_keys[provider]
        api_key_name = target_prefix + api_key_name
        model_name = target_prefix + model_name
        try:
            api_key = configuration.get_decrypted_api_key()
        except Exception as error:
            raise SystemExit(f"Could not decrypt the legacy {provider} provider credential") from error
        if api_key:
            target[api_key_name] = api_key
            imported.add(api_key_name)
        if configuration.model_name:
            target[model_name] = str(configuration.model_name).strip()
            imported.add(model_name)
    return imported


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-env", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--legacy-project", type=Path)
    parser.add_argument("--site-id", type=int, default=1)
    parser.add_argument(
        "--profile",
        choices=("development", "production"),
        default="development",
        help="Production writes COSTRUCT_* Compose variables and fresh service secrets",
    )
    parser.add_argument(
        "--public-origin",
        help="Required HTTPS origin for the production profile, for example https://co-struct.ai",
    )
    args = parser.parse_args()

    source = entries(args.source_env)
    if not source:
        raise SystemExit("The source environment is absent or empty")
    target = entries(args.target)
    imported: set[str] = set()
    target_prefix = "COSTRUCT_" if args.profile == "production" else ""

    for source_key, target_key in KEY_MAP.items():
        value = source.get(source_key, "")
        if value:
            target_key = target_prefix + target_key
            target[target_key] = value
            imported.add(target_key)

    stripe_secret = source.get("STRIPE_SECRET_KEY", "")
    stripe_mode = "live" if stripe_secret.startswith("sk_live_") else "test"
    if stripe_secret:
        stripe_mode_key = target_prefix + "STRIPE_MODE"
        target[stripe_mode_key] = stripe_mode
        imported.add(stripe_mode_key)

    if args.legacy_project:
        imported.update(import_legacy_social_apps(
            legacy_project=args.legacy_project,
            site_id=args.site_id,
            source=source,
            target=target,
            target_prefix=target_prefix,
        ))

    if args.profile == "production":
        if not args.public_origin:
            raise SystemExit("--public-origin is required for the production profile")
        origin = args.public_origin.rstrip("/")
        parsed_origin = urlsplit(origin)
        if (
            parsed_origin.scheme != "https"
            or not parsed_origin.hostname
            or parsed_origin.path
            or parsed_origin.query
            or parsed_origin.fragment
            or parsed_origin.username
            or parsed_origin.password
        ):
            raise SystemExit("--public-origin must be an HTTPS origin without a path")

        production_defaults = {
            "COSTRUCT_PUBLIC_ORIGIN": origin,
            "COSTRUCT_ALLOWED_HOSTS": parsed_origin.hostname,
            "COSTRUCT_DATABASE_NAME": "costruct2",
            "COSTRUCT_HTTP_PORT": "8081",
            "COSTRUCT_OPENAI_MODEL": "gpt-5.6-terra",
            "COSTRUCT_OPENAI_ALLOWED_MODELS": "gpt-5.6-luna,gpt-5.6-terra,gpt-5.6-sol",
            "COSTRUCT_STRIPE_MODE": "live",
        }
        for key, value in production_defaults.items():
            if target.get(key) != value:
                target[key] = value
                imported.add(key)

        generated_secret_keys = (
            "COSTRUCT_JWT_SECRET",
            "COSTRUCT_DATABASE_CONNECTION_SECRET",
            "COSTRUCT_MFA_CREDENTIAL_SECRET",
            "COSTRUCT_AI_PROVIDER_CREDENTIAL_SECRET",
            "COSTRUCT_AGENT_WORKER_SECRET",
            "COSTRUCT_METRICS_BEARER_TOKEN",
        )
        for key in generated_secret_keys:
            current_value = target.get(key, "")
            if not current_value or current_value.startswith("replace-with-"):
                target[key] = secrets.token_urlsafe(48)
                imported.add(key)
        if len({target[key] for key in generated_secret_keys}) != len(generated_secret_keys):
            raise SystemExit("Production service secrets must be independent")

        for forbidden_key in (
            "DATABASE_URL",
            "DJANGO_SECRET_KEY",
            "SECRET_KEY",
        ):
            target.pop(forbidden_key, None)
        live_key = target.get("COSTRUCT_STRIPE_SECRET_KEY", "")
        if not live_key.startswith("sk_live_") or "replace-with" in live_key:
            raise SystemExit("The production profile requires a legacy live Stripe secret")

    provider_secret_key = target_prefix + "AI_PROVIDER_CREDENTIAL_SECRET"
    if not target.get(provider_secret_key):
        target[provider_secret_key] = secrets.token_urlsafe(48)
        imported.add(provider_secret_key)
    for plaintext_key, encrypted_key in (
        (target_prefix + "OPENAI_API_KEY", target_prefix + "OPENAI_API_KEY_ENCRYPTED"),
        (target_prefix + "ANTHROPIC_API_KEY", target_prefix + "ANTHROPIC_API_KEY_ENCRYPTED"),
    ):
        plaintext = target.pop(plaintext_key, "")
        imported.discard(plaintext_key)
        if plaintext:
            target[encrypted_key] = encrypt_provider_credential(
                plaintext, target[provider_secret_key]
            )
            imported.add(encrypted_key)

    if not imported:
        raise SystemExit("No compatible Costruct settings were found")
    args.target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=args.target.parent, delete=False) as handle:
        for key in sorted(target):
            handle.write(f"{key}={encoded(target[key])}\n")
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    temporary.replace(args.target)
    print("Imported target keys: " + ", ".join(sorted(imported)))


if __name__ == "__main__":
    main()
