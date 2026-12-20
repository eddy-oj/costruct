"""Export the original Costruct billing catalogue without exporting API secrets.

It can use the original Django runtime or a read-only direct database URL held
in an environment variable. The resulting JSON contains Stripe product/price
identifiers, tier limits, credit packs and configured AI model rates; it never
contains Stripe secret keys or customer data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path


TIER_FIELDS = (
    "ref_name", "mode", "name", "duration_months", "max_users",
    "max_historical_model_count", "max_historical_time_period",
    "price_monthly_usd", "price_yearly_usd", "max_projects",
    "max_viewers_per_project", "included_editor_seats",
    "per_seat_price_monthly_usd", "stripe_product_id",
    "stripe_monthly_price_id", "stripe_yearly_price_id",
    "stripe_per_seat_price_id", "is_public", "sort_order",
)
PACK_FIELDS = (
    "name", "mode", "credit_amount_usd", "price_usd", "sort_order",
    "is_active", "stripe_product_id", "stripe_price_id",
)
PRICING_FIELDS = (
    "provider", "model_id", "service_tier", "rates", "currency", "source",
    "effective_from", "effective_to", "is_active", "notes",
)
APPROVED_TIERS = ("free", "pro", "team", "enterprise")
APPROVED_PACKS = ("Starter Pack", "Basic Pack", "Plus Pack", "Power Pack")


def json_value(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def load_environment(path: Path) -> None:
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


def django_payload(legacy_project: Path, source_env: Path) -> dict:
    load_environment(source_env)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    import sys
    sys.path.insert(0, str(legacy_project.resolve()))
    import django
    django.setup()

    from costruct.models import AIModelPricing, CreditPack, SubscriptionTier

    def rows(queryset, fields):
        return [{
            key: json_value(value) if key != "rates" else value
            for key, value in zip(fields, row, strict=True)
        } for row in queryset.order_by("pk").values_list(*fields)]

    return {
        "format": "costruct-billing-catalog-v1",
        "subscription_tiers": rows(
            SubscriptionTier.objects.filter(ref_name__in=APPROVED_TIERS, mode__in=("live", "test")),
            TIER_FIELDS,
        ),
        "credit_packs": rows(
            CreditPack.objects.filter(name__in=APPROVED_PACKS, mode__in=("live", "test")),
            PACK_FIELDS,
        ),
        "ai_model_pricing": rows(AIModelPricing.objects.all(), PRICING_FIELDS),
    }


def direct_database_payload(database_url: str) -> dict:
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.engine import make_url

    url = make_url(database_url)
    if url.drivername in {"postgres", "postgresql", "postgresql+asyncpg"}:
        url = url.set(drivername="postgresql+psycopg")
    engine = create_engine(url, pool_pre_ping=True)
    try:
        available = set(inspect(engine).get_table_names())
        required = {"costruct_subscriptiontier", "costruct_creditpack"}
        if missing := required - available:
            raise SystemExit(f"Source database is missing catalogue tables: {', '.join(sorted(missing))}")
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                if connection.dialect.name == "postgresql":
                    connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

                def rows(table: str, fields: tuple[str, ...], where: str) -> list[dict]:
                    columns = ", ".join(fields)
                    values = connection.execute(text(
                        f"SELECT {columns} FROM {table} WHERE {where} ORDER BY id"  # noqa: S608 - constants only
                    )).mappings()
                    return [{key: json_value(value) if key != "rates" else value for key, value in row.items()}
                            for row in values]

                tiers = rows(
                    "costruct_subscriptiontier",
                    TIER_FIELDS,
                    "mode IN ('live', 'test') AND ref_name IN ('free', 'pro', 'team', 'enterprise')",
                )
                packs = rows(
                    "costruct_creditpack",
                    PACK_FIELDS,
                    "mode IN ('live', 'test') AND name IN ('Starter Pack', 'Basic Pack', 'Plus Pack', 'Power Pack')",
                )
                pricing = rows(
                    "costruct_aimodelpricing",
                    PRICING_FIELDS,
                    "TRUE",
                ) if "costruct_aimodelpricing" in available else []
                return {
                    "format": "costruct-billing-catalog-v1",
                    "subscription_tiers": tiers,
                    "credit_packs": packs,
                    "ai_model_pricing": pricing,
                }
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy-project", type=Path)
    parser.add_argument("--source-env", type=Path)
    parser.add_argument(
        "--source-database-url-env",
        metavar="NAME",
        help="Read a direct source URL from this environment variable (the value is never printed)",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    django_mode = bool(args.legacy_project or args.source_env)
    direct_mode = bool(args.source_database_url_env)
    if django_mode == direct_mode:
        parser.error("choose either --legacy-project with --source-env, or --source-database-url-env")
    if django_mode:
        if not args.legacy_project or not args.source_env:
            parser.error("--legacy-project and --source-env must be supplied together")
        payload = django_payload(args.legacy_project, args.source_env)
    else:
        database_url = os.environ.get(args.source_database_url_env or "", "")
        if not database_url:
            parser.error("the selected source database URL environment variable is empty")
        payload = direct_database_payload(database_url)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    args.output.write_bytes(encoded)
    checksum = hashlib.sha256(encoded).hexdigest()
    checksum_path = args.output.with_suffix(args.output.suffix + ".sha256")
    checksum_path.write_text(f"{checksum}  {args.output.name}\n", encoding="utf-8")
    print(
        f"Exported {len(payload['subscription_tiers'])} tiers, "
        f"{len(payload['credit_packs'])} approved credit packs and "
        f"{len(payload['ai_model_pricing'])} AI prices; SHA-256 {checksum}"
    )


if __name__ == "__main__":
    main()
