"""Self-hosted production licence files.

A licence file is a small JSON document signed with Costruct's Ed25519 key.
It is delivered to the paying organisation's billing administrator and checked
offline: a self-hosted deployment never contacts Costruct to verify it, and the
document carries no usage data.  See ``docs/self-hosted-licensing.md``.

Command-line verification (no network access)::

    python -m app.self_hosted_licence verify licence.json --public-key <base64>
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import sys
from datetime import datetime, timezone
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .config import settings
from .models import Organization, SelfHostedLicence

LICENCE_FORMAT = "costruct-self-hosted-licence-v1"
LICENCE_TERMS = (
    "Production use of the covered Costruct releases under the Costruct commercial "
    "production licence. Releases first published on or before updates_covered_until "
    "remain licensed for production use after this subscription ends."
)


class LicenceError(ValueError):
    pass


def _decode_key(value: str) -> bytes:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise LicenceError("Licence key is not valid base64") from exc
    if len(raw) != 32:
        raise LicenceError("Licence key must be 32 raw Ed25519 bytes")
    return raw


def signing_key() -> Ed25519PrivateKey:
    if not settings.self_hosted_licence_signing_key:
        raise LicenceError("Self-hosted licence signing is not configured")
    return Ed25519PrivateKey.from_private_bytes(_decode_key(settings.self_hosted_licence_signing_key))


def licence_signing_configured() -> bool:
    try:
        signing_key()
    except LicenceError:
        return False
    return True


def public_key_base64(key: Ed25519PrivateKey) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _canonical(document: dict[str, Any]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def licence_document(organization: Organization, licence: SelfHostedLicence, *, issued_at: datetime) -> dict[str, Any]:
    """Return the minimal, signable licence content.

    It identifies the licensee and the entitlement only.  It contains no user
    emails, payment details, usage counts, or deployment telemetry.
    """
    return {
        "format": LICENCE_FORMAT,
        "licence_id": str(licence.id),
        "licensee": {"organization_id": str(organization.id), "name": organization.name},
        "plan_key": licence.plan_key,
        "deployment_type": "self_hosted",
        "editor_allowance": licence.editor_allowance,
        "viewers": "unlimited",
        "update_channel": licence.update_channel,
        "status": licence.status,
        "stripe_mode": licence.mode,
        "updates_covered_until": _iso(licence.updates_covered_until),
        "last_covered_release": licence.last_covered_release,
        "issued_at": _iso(issued_at),
        "terms": LICENCE_TERMS,
    }


def sign_licence(document: dict[str, Any]) -> dict[str, Any]:
    key = signing_key()
    signature = key.sign(_canonical(document))
    return {
        "licence": document,
        "signature": {
            "algorithm": "Ed25519",
            "public_key": public_key_base64(key),
            "value": base64.b64encode(signature).decode(),
        },
    }


def verify_licence(signed: dict[str, Any], public_key: str) -> dict[str, Any]:
    """Verify a licence file offline against Costruct's published public key."""
    document = signed.get("licence")
    signature = signed.get("signature") or {}
    if not isinstance(document, dict) or document.get("format") != LICENCE_FORMAT:
        raise LicenceError("Unsupported licence file")
    if signature.get("algorithm") != "Ed25519":
        raise LicenceError("Unsupported licence signature")
    try:
        value = base64.b64decode(str(signature.get("value") or ""), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise LicenceError("Licence signature is not valid base64") from exc
    try:
        Ed25519PublicKey.from_public_bytes(_decode_key(public_key)).verify(value, _canonical(document))
    except InvalidSignature as exc:
        raise LicenceError("Licence signature does not match") from exc
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Costruct self-hosted licence file offline")
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("path")
    verify.add_argument("--public-key", required=True, help="Costruct's published base64 Ed25519 public key")
    commands.add_parser("generate-key", help="Print a new signing key pair for operator setup")
    args = parser.parse_args(argv)
    if args.command == "generate-key":
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

        key = Ed25519PrivateKey.generate()
        private = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        print(json.dumps({
            "SELF_HOSTED_LICENCE_SIGNING_KEY": base64.b64encode(private).decode(),
            "public_key": public_key_base64(key),
        }, indent=2))
        return 0
    try:
        with open(args.path, encoding="utf-8") as handle:
            document = verify_licence(json.load(handle), args.public_key)
    except (OSError, json.JSONDecodeError, LicenceError) as exc:
        print(f"Licence is not valid: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "valid_signature": True,
        "licensee": document["licensee"]["name"],
        "plan_key": document["plan_key"],
        "status": document["status"],
        "updates_covered_until": document["updates_covered_until"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
