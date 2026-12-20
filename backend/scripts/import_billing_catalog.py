"""Import a checksummed original-Costruct billing catalogue.

This catalogue-only utility is useful for development and preflight checks.
Production cutover must use ``python -m app.production_bootstrap`` so the
billing shells and Stripe state are reconciled in the same transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from app.database import SessionLocal
from app.config import settings
from app.production_bootstrap import BootstrapError, apply_catalog, load_verified_catalog


CONFIRMATION = "import-approved-catalog"


async def import_catalog(path: Path, checksum: str, *, apply: bool) -> dict[str, int | str]:
    if apply and settings.environment == "production":
        raise BootstrapError(
            "Catalogue-only imports are disabled in production; use app.production_bootstrap"
        )
    payload = load_verified_catalog(path, checksum)
    async with SessionLocal() as session:
        try:
            await apply_catalog(session, payload)
            if apply:
                await session.commit()
            else:
                await session.rollback()
        except Exception:
            await session.rollback()
            raise
    return {
        "mode": "applied" if apply else "dry-run",
        "subscription_tiers": len(payload["subscription_tiers"]),
        "subscription_prices": len(payload["subscription_prices"]),
        "credit_packs": len(payload["credit_packs"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog", type=Path)
    parser.add_argument(
        "--catalog-sha256",
        default=os.environ.get("COSTRUCT_BILLING_CATALOG_SHA256", ""),
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    if args.apply and args.confirm != CONFIRMATION:
        parser.error(f"--apply requires --confirm {CONFIRMATION}")
    try:
        result = asyncio.run(import_catalog(
            args.catalog,
            args.catalog_sha256,
            apply=bool(args.apply),
        ))
    except BootstrapError as exc:
        raise SystemExit(f"Catalogue import refused: {exc}") from exc
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
