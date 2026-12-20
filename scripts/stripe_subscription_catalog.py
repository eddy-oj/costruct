"""Create the approved Costruct subscription prices in Stripe, safely.

The checked-in billing catalogue (``deployment/bootstrap/costruct-billing-catalog.json``)
is the source the guarded production bootstrap imports.  This script fills in
the Stripe Product and Price IDs for the current price catalogue version.

* ``plan`` (default) is read-only.  It prints exactly which Products and Prices
  would be created or reused for one Stripe mode and changes nothing.
* ``apply`` creates any missing Products and Prices, then writes their IDs into
  the catalogue file and refreshes its ``.sha256`` checksum.  Live mode also
  requires ``--confirm create-live-stripe-catalog`` and a ``sk_live_`` key.

Prices are found again by a stable ``lookup_key`` and created with Stripe
idempotency keys, so re-running never duplicates or repurposes a price.  Legacy
Pro/Team prices are never modified or archived here.  Secrets are read from
``STRIPE_SECRET_KEY`` and never printed.

    STRIPE_SECRET_KEY=sk_test_... python scripts/stripe_subscription_catalog.py plan --mode test
    STRIPE_SECRET_KEY=sk_test_... python scripts/stripe_subscription_catalog.py apply --mode test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.billing_catalog_seed import (  # noqa: E402
    CURRENT_PRICE_CATALOG_VERSION,
    PRICE_SEEDS,
    TIER_SEEDS,
)

DEFAULT_CATALOG = ROOT / "deployment" / "bootstrap" / "costruct-billing-catalog.json"
LIVE_CONFIRMATION = "create-live-stripe-catalog"
PLAN_NAMES = {str(row["ref_name"]): str(row["name"]) for row in TIER_SEEDS}
DEPLOYMENT_NAMES = {"hosted": "Costruct-hosted", "self_hosted": "Self-hosted production licence"}
INTERVALS = {"monthly": "month", "yearly": "year"}


def lookup_key(row: dict[str, Any]) -> str:
    return "-".join((
        "costruct", str(row["catalog_version"]), str(row["plan_key"]),
        str(row["deployment_type"]).replace("_", "-"), str(row["billing_cycle"]),
    ))


def product_key(row: dict[str, Any]) -> str:
    return f"costruct-{row['plan_key']}-{str(row['deployment_type']).replace('_', '-')}"


def product_name(row: dict[str, Any]) -> str:
    return f"Costruct {PLAN_NAMES[str(row['plan_key'])]} — {DEPLOYMENT_NAMES[str(row['deployment_type'])]}"


def cents(amount: Any) -> int:
    value = Decimal(str(amount)) * 100
    if value != value.to_integral_value():
        raise SystemExit("Approved prices must be whole cents")
    return int(value)


def stripe_client(mode: str):
    import stripe

    key = os.environ.get("STRIPE_SECRET_KEY", "")
    expected = "sk_live_" if mode == "live" else "sk_test_"
    if not key.startswith(expected):
        raise SystemExit(f"STRIPE_SECRET_KEY must be a {mode}-mode secret key ({expected}…)")
    return stripe.StripeClient(key)


def as_dict(value: Any) -> dict[str, Any]:
    return value.to_dict() if hasattr(value, "to_dict") else dict(value or {})


def find_product(client, row: dict[str, Any]) -> dict[str, Any] | None:
    query = (
        f"metadata['costruct_product_key']:'{product_key(row)}' AND active:'true'"
    )
    found = as_dict(client.v1.products.search({"query": query, "limit": 10})).get("data") or []
    found = [as_dict(item) for item in found]
    if len(found) > 1:
        raise SystemExit(f"More than one active Stripe product claims {product_key(row)}")
    return found[0] if found else None


def find_price(client, row: dict[str, Any]) -> dict[str, Any] | None:
    found = as_dict(client.v1.prices.list({"lookup_keys": [lookup_key(row)], "limit": 10})).get("data") or []
    return as_dict(found[0]) if found else None


def check_existing_price(price: dict[str, Any], row: dict[str, Any], mode: str) -> None:
    recurring = as_dict(price.get("recurring"))
    metadata = as_dict(price.get("metadata"))
    problems = []
    if bool(price.get("livemode")) != (mode == "live"):
        problems.append("mode")
    if str(price.get("currency")) != "usd" or price.get("unit_amount") != cents(row["amount_usd"]):
        problems.append("amount")
    if recurring.get("interval") != INTERVALS[str(row["billing_cycle"])] or recurring.get("interval_count", 1) != 1:
        problems.append("interval")
    for key in ("plan_key", "deployment_type", "billing_cycle", "catalog_version", "pricing_unit"):
        if str(metadata.get(key) or "") != str(row[key]):
            problems.append(f"{key} metadata")
    if problems:
        raise SystemExit(
            f"Stripe price {price.get('id')} uses lookup key {lookup_key(row)} but differs in "
            + ", ".join(problems) + "; refusing to reuse it"
        )


def current_rows(catalog: dict[str, Any], mode: str) -> list[dict[str, Any]]:
    rows = [
        row for row in catalog["subscription_prices"]
        if row["mode"] == mode and row["catalog_version"] == CURRENT_PRICE_CATALOG_VERSION
    ]
    expected = {
        (seed["plan_key"], seed["deployment_type"], seed["billing_cycle"]): seed for seed in PRICE_SEEDS
    }
    actual = {(row["plan_key"], row["deployment_type"], row["billing_cycle"]): row for row in rows}
    if set(actual) != set(expected):
        raise SystemExit("Catalogue file does not list exactly the approved current prices for this mode")
    for selection, row in actual.items():
        if row.get("pricing_unit") != expected[selection]["pricing_unit"]:
            raise SystemExit(f"Catalogue pricing unit for {lookup_key(row)} differs from the approved price")
        if Decimal(str(row["amount_usd"])) != expected[selection]["amount_usd"]:
            raise SystemExit(f"Catalogue amount for {lookup_key(row)} differs from the approved price")
    return sorted(rows, key=lambda row: (row["deployment_type"], row["plan_key"], row["billing_cycle"]))


def write_catalog(path: Path, catalog: dict[str, Any]) -> str:
    encoded = (json.dumps(catalog, indent=2, sort_keys=True) + "\n").encode()
    path.write_bytes(encoded)
    digest = hashlib.sha256(encoded).hexdigest()
    path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n")
    return digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("plan", "apply"), nargs="?", default="plan")
    parser.add_argument("--mode", choices=("test", "live"), required=True)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--offline", action="store_true", help="plan only: do not query Stripe")
    parser.add_argument("--confirm", default="", help=f"live apply requires {LIVE_CONFIRMATION}")
    args = parser.parse_args()

    catalog = json.loads(args.catalog.read_text())
    if catalog.get("format") != "costruct-billing-catalog-v2":
        raise SystemExit("Catalogue file must use costruct-billing-catalog-v2")
    rows = current_rows(catalog, args.mode)
    if args.command == "apply" and args.mode == "live" and args.confirm != LIVE_CONFIRMATION:
        raise SystemExit(f"Live apply refused: pass --confirm {LIVE_CONFIRMATION}")
    client = None if args.offline and args.command == "plan" else stripe_client(args.mode)

    print(f"Stripe {args.mode} mode · catalogue {CURRENT_PRICE_CATALOG_VERSION} · {len(rows)} prices")
    products: dict[str, dict[str, Any]] = {}
    changed = False
    for row in rows:
        unit = " per editor" if row["pricing_unit"] == "editor" else " per workspace"
        amount = f"${Decimal(str(row['amount_usd'])):,.2f} USD{unit} / {INTERVALS[row['billing_cycle']]}"
        key = product_key(row)
        if client is None:
            print(f"  would ensure product '{product_name(row)}' and price {lookup_key(row)} at {amount}")
            continue
        product = products.get(key) or find_product(client, row)
        if product is None:
            if args.command == "plan":
                print(f"  CREATE product '{product_name(row)}' (metadata plan_key={row['plan_key']}, deployment_type={row['deployment_type']})")
                product = {"id": "<new>"}
            else:
                product = as_dict(client.v1.products.create({
                    "name": product_name(row),
                    "metadata": {
                        "costruct_product_key": key,
                        "plan_key": row["plan_key"],
                        "deployment_type": row["deployment_type"],
                    },
                }, options={"idempotency_key": f"{key}-{args.mode}-product-v1"}))
                print(f"  ensured product {product['id']} '{product_name(row)}'")
        products[key] = product
        price = None if product["id"] == "<new>" else find_price(client, row)
        if price is not None:
            check_existing_price(price, row, args.mode)
            if str(price.get("product")) != product["id"]:
                raise SystemExit(f"Stripe price {price['id']} belongs to an unexpected product")
            print(f"  reuse  price {price['id']} {lookup_key(row)} at {amount}")
        elif args.command == "plan":
            print(f"  CREATE price {lookup_key(row)} at {amount}")
        else:
            price = as_dict(client.v1.prices.create({
                "product": product["id"],
                "currency": "usd",
                "unit_amount": cents(row["amount_usd"]),
                "recurring": {"interval": INTERVALS[row["billing_cycle"]], "interval_count": 1},
                "lookup_key": lookup_key(row),
                "metadata": {
                    "plan_key": row["plan_key"],
                    "deployment_type": row["deployment_type"],
                    "billing_cycle": row["billing_cycle"],
                    "catalog_version": row["catalog_version"],
                    "pricing_unit": row["pricing_unit"],
                },
            }, options={"idempotency_key": f"{lookup_key(row)}-{args.mode}-price-v1"}))
            print(f"  created price {price['id']} {lookup_key(row)} at {amount}")
        if args.command == "apply" and price is not None:
            for field_name, value in (("stripe_product_id", product["id"]), ("stripe_price_id", price["id"])):
                if row.get(field_name) and row[field_name] != value:
                    raise SystemExit(f"Catalogue already records a different {field_name} for {lookup_key(row)}")
                if row.get(field_name) != value:
                    row[field_name] = value
                    changed = True

    if args.command == "apply":
        if changed:
            digest = write_catalog(args.catalog, catalog)
            print(f"Updated {args.catalog.relative_to(ROOT)} (sha256 {digest}).")
            print("Set COSTRUCT_BILLING_CATALOG_SHA256 to this value before the next bootstrap.")
        else:
            print("Catalogue file already records these Stripe IDs; nothing changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
