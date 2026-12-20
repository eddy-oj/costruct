"""Apply least-privilege PostgreSQL grants after migrations and bootstrap."""

from __future__ import annotations

import argparse
import asyncio
import os
import re

from sqlalchemy import text
from sqlalchemy.engine import make_url

from .config import settings
from .database import engine


CONFIRMATION = "grant-runtime-privileges"
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def quote_identifier(value: str, *, label: str) -> str:
    if not IDENTIFIER.fullmatch(value):
        raise RuntimeError(f"{label} must be a simple PostgreSQL identifier")
    return f'"{value}"'


def grant_statements(
    database: str,
    runtime_role: str,
    agent_worker_role: str | None = None,
) -> tuple[str, ...]:
    database_identifier = quote_identifier(database, label="Database name")
    runtime_identifier = quote_identifier(runtime_role, label="Runtime role")
    statements = (
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"REVOKE CONNECT ON DATABASE {database_identifier} FROM PUBLIC",
        f"GRANT CONNECT ON DATABASE {database_identifier} TO {runtime_identifier}",
        f"GRANT USAGE ON SCHEMA public TO {runtime_identifier}",
        (
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
            f"TO {runtime_identifier}"
        ),
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {runtime_identifier}",
        (
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES "
            f"TO {runtime_identifier}"
        ),
        (
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            f"GRANT USAGE, SELECT ON SEQUENCES TO {runtime_identifier}"
        ),
    )
    if not agent_worker_role:
        return statements

    worker_identifier = quote_identifier(agent_worker_role, label="Agent worker role")
    return statements + (
        f"GRANT CONNECT ON DATABASE {database_identifier} TO {worker_identifier}",
        f"GRANT USAGE ON SCHEMA public TO {worker_identifier}",
        (
            "GRANT SELECT ON TABLE public.ai_provider_configurations, "
            "public.ai_model_catalog_entries, public.ai_model_pricing, "
            "public.organization_ai_provider_connections, public.organization_ai_models, "
            "public.organizations, public.projects, public.project_ai_configurations, "
            "public.ai_platform_configurations "
            f"TO {worker_identifier}"
        ),
    )


def validate_database_identity(
    *,
    database: str,
    owner_role: str,
    ssl_enabled: bool,
    expected_database: str,
    expected_owner_role: str,
    require_tls: bool,
    configured_host: str | None = None,
    expected_host: str | None = None,
) -> None:
    if expected_host and configured_host != expected_host:
        raise RuntimeError(
            "Runtime grants refused: configured PostgreSQL host does not match the expected cluster"
        )
    if database != expected_database:
        raise RuntimeError(
            f"Runtime grants refused: connected to {database}, expected {expected_database}"
        )
    if owner_role != expected_owner_role:
        raise RuntimeError(
            f"Runtime grants refused: connected as {owner_role}, expected {expected_owner_role}"
        )
    if require_tls and not ssl_enabled:
        raise RuntimeError("Runtime grants refused: PostgreSQL connection is not using TLS")


async def apply_runtime_grants(
    *,
    expected_database: str,
    expected_owner_role: str,
    runtime_role: str,
    agent_worker_role: str | None = None,
    apply: bool,
    require_tls: bool = False,
    expected_host: str | None = None,
) -> dict[str, object]:
    async with engine.begin() as connection:
        if connection.dialect.name != "postgresql":
            raise RuntimeError("Runtime grants can only be applied to PostgreSQL")
        database = str(await connection.scalar(text("SELECT current_database()")))
        owner_role = str(await connection.scalar(text("SELECT current_user")))
        ssl_enabled = bool(await connection.scalar(text(
            "SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
        )))
        validate_database_identity(
            database=database,
            owner_role=owner_role,
            ssl_enabled=ssl_enabled,
            expected_database=expected_database,
            expected_owner_role=expected_owner_role,
            require_tls=require_tls,
            configured_host=make_url(settings.database_url).host,
            expected_host=expected_host,
        )
        statements = grant_statements(database, runtime_role, agent_worker_role)
        if apply:
            for statement in statements:
                await connection.exec_driver_sql(statement)
        return {
            "status": "applied" if apply else "validated",
            "database": database,
            "owner_role": owner_role,
            "runtime_role": runtime_role,
            "agent_worker_role": agent_worker_role,
            "tls": ssl_enabled,
            "statement_count": len(statements),
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Grant Costruct2 runtime DML without granting schema mutation"
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm")
    args = parser.parse_args()
    if args.apply and args.confirm != CONFIRMATION:
        raise SystemExit(f"--apply requires --confirm {CONFIRMATION}")

    expected_database = os.environ.get("COSTRUCT_DATABASE_NAME", "costruct2")
    expected_owner_role = os.environ.get("COSTRUCT_DATABASE_OWNER_ROLE", "costruct2_owner")
    runtime_role = os.environ.get("COSTRUCT_DATABASE_RUNTIME_ROLE", "costruct2_app")
    agent_worker_role = (
        os.environ.get("COSTRUCT_DATABASE_AGENT_WORKER_ROLE", "").strip() or None
    )
    require_tls = os.environ.get("COSTRUCT_DATABASE_REQUIRE_TLS", "false").strip().lower() in {
        "1", "true", "yes", "on",
    }
    expected_host = os.environ.get("COSTRUCT_DATABASE_EXPECTED_HOST", "").strip() or None
    result = asyncio.run(apply_runtime_grants(
        expected_database=expected_database,
        expected_owner_role=expected_owner_role,
        runtime_role=runtime_role,
        agent_worker_role=agent_worker_role,
        apply=args.apply,
        require_tls=require_tls,
        expected_host=expected_host,
    ))
    print(
        f"Runtime database privileges {result['status']} for "
        f"{result['runtime_role']} on {result['database']}"
    )


if __name__ == "__main__":
    main()
