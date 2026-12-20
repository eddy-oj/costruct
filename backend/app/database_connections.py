from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import MetaData, String, Table, and_, cast, create_engine, func, inspect, or_, select, text
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import SQLAlchemyError

from .config import settings

SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "sys"}
DEFAULT_PORTS = {"postgresql": 5432, "mysql": 3306, "sqlserver": 1433}


class DatabaseConnectionError(RuntimeError):
    pass


def _normalized_host(value: str) -> str:
    host = value.strip().casefold().rstrip(".")
    if not host or any(character in host for character in "/\\@?#") or any(character.isspace() for character in host):
        raise DatabaseConnectionError("Database host must be a hostname or IP address, not a URL.")
    return host


def _resolved_addresses(host: str, port: int) -> tuple:
    try:
        addresses = {
            ip_address(result[4][0])
            for result in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as error:
        raise DatabaseConnectionError("Database host could not be resolved.") from error
    if not addresses:
        raise DatabaseConnectionError("Database host did not resolve to an address.")
    return tuple(sorted(addresses, key=str))


def validate_database_target(engine: str, config: dict[str, Any]) -> None:
    if engine == "sqlite":
        if not settings.allow_sqlite_connections:
            raise DatabaseConnectionError("SQLite connections are disabled by deployment policy.")
        file_path = str(config.get("file_path") or "").strip()
        if not file_path:
            raise DatabaseConnectionError("Choose a SQLite database file.")
        resolved = Path(file_path).expanduser().resolve()
        if not resolved.is_file():
            raise DatabaseConnectionError("SQLite database file must already exist.")
        roots = tuple(
            Path(value.strip()).expanduser().resolve()
            for value in settings.database_sqlite_allowed_roots.split(",")
            if value.strip()
        )
        if settings.environment == "production" and not roots:
            raise DatabaseConnectionError("SQLite connections are disabled until an allowed root is configured.")
        if roots and not any(resolved.is_relative_to(root) for root in roots):
            raise DatabaseConnectionError("SQLite database file is outside the configured allowed roots.")
        return

    if settings.environment == "production":
        if not config.get("ssl"):
            raise DatabaseConnectionError("Production database connections require TLS with certificate verification.")
        if config.get("trust_server_certificate"):
            raise DatabaseConnectionError("Production database connections cannot trust an unverified server certificate.")

    host = _normalized_host(str(config.get("host") or "localhost"))
    port = int(config.get("port") or DEFAULT_PORTS.get(engine, 0))
    addresses = _resolved_addresses(host, port)
    policy = settings.database_outbound_policy
    if policy == "allow_all":
        return
    if policy == "public_only":
        if not all(address.is_global for address in addresses):
            raise DatabaseConnectionError("Database host resolves to a non-public address blocked by egress policy.")
        return
    if policy == "allowlist":
        unsafe_special = any(
            address.is_loopback or address.is_link_local or address.is_unspecified or address.is_multicast
            for address in addresses
        )
        # Hostname allowlists are convenient in development, but production
        # must pin resolved addresses to CIDRs so DNS rebinding cannot turn a
        # previously approved name into an arbitrary internal destination.
        host_allowed = (
            settings.environment != "production"
            and host in set(settings.database_allowed_host_list)
            and not unsafe_special
        )
        addresses_allowed = bool(settings.database_allowed_networks) and all(
            any(address in network for network in settings.database_allowed_networks)
            for address in addresses
        )
        if not host_allowed and not addresses_allowed:
            raise DatabaseConnectionError("Database host is not in the configured outbound allowlist.")
        return
    raise DatabaseConnectionError("Unsupported database outbound policy.")


def _fernet() -> Fernet:
    secret = settings.database_connection_secret or settings.jwt_secret
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_config(config: dict[str, Any]) -> str:
    payload = json.dumps(config, separators=(",", ":")).encode("utf-8")
    return _fernet().encrypt(payload).decode("ascii")


def decrypt_config(value: str) -> dict[str, Any]:
    try:
        return json.loads(_fernet().decrypt(value.encode("ascii")))
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError) as error:
        raise DatabaseConnectionError("The saved connection credentials could not be decrypted.") from error


def _connection_url(engine: str, config: dict[str, Any]) -> str | URL:
    validate_database_target(engine, config)
    if engine == "sqlite":
        file_path = str(config.get("file_path") or "").strip()
        resolved = Path(file_path).expanduser().resolve().as_posix()
        # SQLite URI mode is the only reliable way to make the connection
        # itself read-only. Application intent and SELECT-only call sites are
        # not sufficient protection if a future query regresses.
        return f"sqlite+pysqlite:///file:{quote(resolved, safe='/:')}?mode=ro&uri=true"

    database = str(config.get("database") or "").strip()
    if not database:
        raise DatabaseConnectionError("Database name is required.")
    host = str(config.get("host") or "localhost").strip()
    port = int(config.get("port") or DEFAULT_PORTS[engine])
    common = {
        "host": host,
        "port": port,
        "database": database,
        "username": str(config.get("username") or "") or None,
        "password": str(config.get("password") or "") or None,
    }
    if engine == "postgresql":
        query = {"connect_timeout": "8", **({"sslmode": "verify-full"} if config.get("ssl") else {})}
        return URL.create("postgresql+psycopg", **common, query=query)
    if engine == "mysql":
        query = {
            "ssl": "true",
            "ssl_verify_cert": "true",
            "ssl_verify_identity": "true",
        } if config.get("ssl") else {}
        return URL.create("mysql+pymysql", **common, query=query)
    if engine == "sqlserver":
        query = {
            "driver": str(config.get("driver") or "ODBC Driver 18 for SQL Server"),
            "Encrypt": "yes" if config.get("ssl", True) else "no",
            "TrustServerCertificate": "yes" if config.get("trust_server_certificate") else "no",
        }
        return URL.create("mssql+pyodbc", **common, query=query)
    raise DatabaseConnectionError("Unsupported database type.")


@contextmanager
def connection_engine(engine_name: str, config: dict[str, Any]) -> Iterator[Engine]:
    try:
        connect_args = {"timeout": 8} if engine_name in {"sqlite", "sqlserver"} else {"connect_timeout": 8} if engine_name == "mysql" else {}
        engine = create_engine(
            _connection_url(engine_name, config),
            pool_pre_ping=True,
            connect_args=connect_args,
        )
    except (ImportError, ModuleNotFoundError) as error:
        raise DatabaseConnectionError(_driver_error(engine_name)) from error
    try:
        yield engine
    finally:
        engine.dispose()


@contextmanager
def read_only_connection(engine_name: str, config: dict[str, Any]) -> Iterator[Any]:
    """Open a connection whose database session is read-only where supported.

    SQLite is opened with URI ``mode=ro`` in ``_connection_url``. PostgreSQL
    and MySQL expose session-level read-only controls. SQL Server has no
    equivalent connection setting, so production deployments must additionally
    use a login without data-definition or data-modification grants.
    """
    with connection_engine(engine_name, config) as engine:
        with engine.connect() as connection:
            _validate_connected_peer(connection, engine_name)
            if engine_name == "postgresql":
                connection.exec_driver_sql("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            elif engine_name == "mysql":
                connection.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")
            _validate_read_only_privileges(connection, engine_name)
            yield connection


def _validate_connected_peer(connection: Any, engine_name: str) -> None:
    if settings.environment != "production" or engine_name == "sqlite":
        return
    peer: str | None = None
    try:
        driver_connection = connection.connection.driver_connection
        if engine_name == "postgresql":
            peer = str(driver_connection.info.hostaddr or "")
        elif engine_name == "mysql" and getattr(driver_connection, "_sock", None):
            peer = str(driver_connection._sock.getpeername()[0])
        elif engine_name == "sqlserver":
            peer = str(connection.exec_driver_sql(
                "SELECT CONVERT(varchar(48), CONNECTIONPROPERTY('local_net_address'))"
            ).scalar_one_or_none() or "")
        address = ip_address(peer)
    except (AttributeError, OSError, TypeError, ValueError, SQLAlchemyError) as error:
        raise DatabaseConnectionError("The connected database peer address could not be verified.") from error
    if not any(address in network for network in settings.database_allowed_networks):
        raise DatabaseConnectionError("The connected database peer is outside the production egress allowlist.")


def _validate_read_only_privileges(connection: Any, engine_name: str) -> None:
    if settings.environment != "production" or engine_name == "sqlite":
        return
    try:
        if engine_name == "postgresql":
            has_write_access = bool(connection.exec_driver_sql("""
                SELECT current_setting('is_superuser') = 'on' OR EXISTS (
                    SELECT 1
                    FROM information_schema.role_table_grants
                    WHERE grantee IN (SELECT role_name FROM information_schema.enabled_roles)
                      AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER', 'REFERENCES')
                )
            """).scalar_one())
        elif engine_name == "mysql":
            has_write_access = bool(connection.exec_driver_sql("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.user_privileges
                    WHERE REPLACE(grantee, '\'', '') = CURRENT_USER()
                      AND privilege_type NOT IN ('USAGE', 'SELECT', 'SHOW VIEW')
                    UNION ALL
                    SELECT 1 FROM information_schema.schema_privileges
                    WHERE REPLACE(grantee, '\'', '') = CURRENT_USER()
                      AND privilege_type NOT IN ('SELECT', 'SHOW VIEW')
                    UNION ALL
                    SELECT 1 FROM information_schema.table_privileges
                    WHERE REPLACE(grantee, '\'', '') = CURRENT_USER()
                      AND privilege_type NOT IN ('SELECT')
                )
            """).scalar_one())
        elif engine_name == "sqlserver":
            has_write_access = bool(connection.exec_driver_sql("""
                SELECT CASE WHEN
                    IS_SRVROLEMEMBER('sysadmin') = 1 OR IS_MEMBER('db_owner') = 1 OR
                    EXISTS (
                        SELECT 1 FROM sys.database_permissions
                        WHERE grantee_principal_id IN (
                            DATABASE_PRINCIPAL_ID(),
                            DATABASE_PRINCIPAL_ID('public')
                        )
                        AND state IN ('G', 'W')
                        AND permission_name IN (
                            'CONTROL', 'ALTER', 'CREATE TABLE', 'INSERT', 'UPDATE', 'DELETE',
                            'EXECUTE', 'TAKE OWNERSHIP'
                        )
                    )
                THEN 1 ELSE 0 END
            """).scalar_one())
        else:
            has_write_access = True
    except SQLAlchemyError as error:
        raise DatabaseConnectionError("Database read-only privileges could not be verified.") from error
    if has_write_access:
        raise DatabaseConnectionError("Production database credentials must be restricted to read-only privileges.")


def _driver_error(engine: str) -> str:
    if engine == "sqlserver":
        return "SQL Server support requires pyodbc and Microsoft ODBC Driver 18 for SQL Server on the application host."
    if engine == "postgresql":
        return "PostgreSQL support requires the psycopg driver on the application host."
    if engine == "mysql":
        return "MySQL support requires the PyMySQL driver on the application host."
    return "The database driver is not installed on the application host."


def _friendly_error(error: Exception, engine: str) -> DatabaseConnectionError:
    message = str(error).strip().splitlines()[0] if str(error).strip() else "Connection failed."
    lowered = message.lower()
    if "no module named" in lowered or "can't load plugin" in lowered:
        message = _driver_error(engine)
    elif "data source name not found" in lowered or "driver" in lowered and "not found" in lowered:
        message = _driver_error(engine)
    return DatabaseConnectionError(message[:800])


def _test_connection_sync(engine_name: str, config: dict[str, Any]) -> dict[str, Any]:
    try:
        with read_only_connection(engine_name, config) as connection:
            connection.execute(text("SELECT 1"))
        return {"ok": True, "message": "Connected successfully."}
    except DatabaseConnectionError:
        raise
    except (SQLAlchemyError, OSError, ValueError) as error:
        raise _friendly_error(error, engine_name) from error


async def test_connection(engine_name: str, config: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(_test_connection_sync, engine_name, config)


def _schemas(inspector: Any, engine_name: str) -> list[str | None]:
    if engine_name == "sqlite":
        return [None]
    try:
        names = inspector.get_schema_names()
    except SQLAlchemyError:
        names = []
    usable = [name for name in names if name and name.lower() not in SYSTEM_SCHEMAS]
    if engine_name == "postgresql":
        usable = [name for name in usable if not name.startswith("pg_")]
    return usable or [None]


def _inspect_tables_sync(engine_name: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        with read_only_connection(engine_name, config) as connection:
            inspector = inspect(connection)
            tables: list[dict[str, Any]] = []
            for schema_name in _schemas(inspector, engine_name):
                for table_name in inspector.get_table_names(schema=schema_name):
                    columns = inspector.get_columns(table_name, schema=schema_name)
                    primary_key = list((inspector.get_pk_constraint(table_name, schema=schema_name) or {}).get("constrained_columns") or [])
                    primary_key_names = set(primary_key)
                    try:
                        foreign_keys = inspector.get_foreign_keys(table_name, schema=schema_name) or []
                    except (SQLAlchemyError, NotImplementedError):
                        foreign_keys = []
                    try:
                        indexes = inspector.get_indexes(table_name, schema=schema_name) or []
                    except (SQLAlchemyError, NotImplementedError):
                        indexes = []
                    try:
                        unique_constraints = inspector.get_unique_constraints(table_name, schema=schema_name) or []
                    except (SQLAlchemyError, NotImplementedError):
                        unique_constraints = []
                    try:
                        checks = inspector.get_check_constraints(table_name, schema=schema_name) or []
                    except (SQLAlchemyError, NotImplementedError):
                        checks = []
                    tables.append({
                        "schema_name": schema_name or "main",
                        "table_name": table_name,
                        "qualified_name": f"{schema_name}.{table_name}" if schema_name else table_name,
                        "columns": [{
                            "name": column["name"],
                            "data_type": str(column.get("type") or ""),
                            "nullable": bool(column.get("nullable", True)),
                            "primary_key": column["name"] in primary_key_names,
                            "default": str(column.get("default") or ""),
                            "computed": str((column.get("computed") or {}).get("sqltext") or "") if isinstance(column.get("computed"), dict) else "",
                        } for column in columns],
                        "primary_key": primary_key,
                        "foreign_keys": [{
                            "name": str(item.get("name") or ""),
                            "columns": list(item.get("constrained_columns") or []),
                            "referred_schema": str(item.get("referred_schema") or schema_name or "main"),
                            "referred_table": str(item.get("referred_table") or ""),
                            "referred_columns": list(item.get("referred_columns") or []),
                            "options": dict(item.get("options") or {}),
                        } for item in foreign_keys],
                        "indexes": [{
                            "name": str(item.get("name") or ""),
                            "columns": list(item.get("column_names") or []),
                            "unique": bool(item.get("unique")),
                        } for item in indexes],
                        "unique_constraints": [{
                            "name": str(item.get("name") or ""),
                            "columns": list(item.get("column_names") or []),
                        } for item in unique_constraints],
                        "checks": [{"name": str(item.get("name") or ""), "expression": str(item.get("sqltext") or "")} for item in checks],
                    })
            return sorted(tables, key=lambda item: item["qualified_name"].casefold())
    except DatabaseConnectionError:
        raise
    except (SQLAlchemyError, OSError, ValueError) as error:
        raise _friendly_error(error, engine_name) from error


async def inspect_tables(engine_name: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    return await asyncio.to_thread(_inspect_tables_sync, engine_name, config)


def _dbml_identifier(value: object) -> str:
    source = str(value or "").strip()
    if source and source.replace("_", "a").isalnum() and not source[0].isdigit():
        return source
    return f"`{source.replace('`', '``')}`"


def inspected_tables_to_dbml(tables: list[dict[str, Any]], database_name: str = "live_database") -> str:
    """Create reviewable DBML from read-only SQLAlchemy inspection output."""
    blocks = [f"Project {_dbml_identifier(database_name)} {{\n  Note: 'Imported from a read-only live database connection'\n}}"]
    references: list[str] = []
    for table in tables:
        schema_name = str(table.get("schema_name") or "main")
        table_name = str(table.get("table_name") or "table")
        qualified_name = f"{_dbml_identifier(schema_name)}.{_dbml_identifier(table_name)}"
        lines = [f"Table {qualified_name} {{"]
        primary_key = list(table.get("primary_key") or [])
        unique_singletons = {
            columns[0]
            for constraint in table.get("unique_constraints") or []
            if len(columns := list(constraint.get("columns") or [])) == 1
        }
        for column in table.get("columns") or []:
            name = str(column.get("name") or "column")
            attributes = []
            if len(primary_key) == 1 and name == primary_key[0]:
                attributes.append("pk")
            if not bool(column.get("nullable", True)):
                attributes.append("not null")
            if name in unique_singletons:
                attributes.append("unique")
            suffix = f" [{', '.join(attributes)}]" if attributes else ""
            data_type = " ".join(str(column.get("data_type") or "varchar").split())
            lines.append(f"  {_dbml_identifier(name)} {data_type}{suffix}")
        index_lines = []
        if len(primary_key) > 1:
            values = ", ".join(_dbml_identifier(value) for value in primary_key)
            index_lines.append(f"    ({values}) [pk]")
        unique_composites = [item for item in table.get("unique_constraints") or [] if len(item.get("columns") or []) > 1]
        for item in [*(table.get("indexes") or []), *unique_composites]:
            columns = list(item.get("columns") or [])
            if not columns:
                continue
            values = ", ".join(_dbml_identifier(value) for value in columns)
            options = ["unique"] if item.get("unique") or item in unique_composites else []
            if item.get("name"):
                options.append(f"name: '{str(item['name']).replace(chr(39), chr(92) + chr(39))}'")
            index_lines.append(f"    ({values})" + (f" [{', '.join(options)}]" if options else ""))
        if index_lines:
            lines.extend(["  indexes {", *index_lines, "  }"])
        lines.append("}")
        blocks.append("\n".join(lines))
        for key in table.get("foreign_keys") or []:
            from_columns = list(key.get("columns") or [])
            to_columns = list(key.get("referred_columns") or [])
            if not from_columns or len(from_columns) != len(to_columns) or not key.get("referred_table"):
                continue
            left = f"{qualified_name}." + (f"({', '.join(_dbml_identifier(value) for value in from_columns)})" if len(from_columns) > 1 else _dbml_identifier(from_columns[0]))
            referred_schema = str(key.get("referred_schema") or schema_name)
            right_table = f"{_dbml_identifier(referred_schema)}.{_dbml_identifier(key['referred_table'])}"
            right = f"{right_table}." + (f"({', '.join(_dbml_identifier(value) for value in to_columns)})" if len(to_columns) > 1 else _dbml_identifier(to_columns[0]))
            name = f" {_dbml_identifier(key['name'])}:" if key.get("name") else ":"
            references.append(f"Ref{name} {left} > {right}")
    return "\n\n".join([*blocks, *references]).strip() + "\n"


def json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    return str(value)


def _reflected_table(connection: Any, engine_name: str, schema_name: str, table_name: str) -> Table:
    schema = None if engine_name == "sqlite" or schema_name in {"", "main"} else schema_name
    return Table(table_name, MetaData(), schema=schema, autoload_with=connection)


def _browse_records_sync(
    engine_name: str,
    config: dict[str, Any],
    schema_name: str,
    table_name: str,
    query: str,
    offset: int,
    limit: int,
    allowed_columns: list[str] | None = None,
) -> dict[str, Any]:
    try:
        with read_only_connection(engine_name, config) as connection:
            table = _reflected_table(connection, engine_name, schema_name, table_name)
            selected_columns = [table.c[name] for name in (allowed_columns or []) if name in table.c]
            if allowed_columns is not None and not selected_columns:
                raise DatabaseConnectionError("This table has no columns approved for record browsing.")
            visible_columns = selected_columns or list(table.columns)
            statement = select(*visible_columns)
            count_statement = select(func.count()).select_from(table)
            term = query.strip()
            if term:
                searchable = [cast(column, String).ilike(f"%{term}%") for column in visible_columns]
                predicate = or_(*searchable)
                statement = statement.where(predicate)
                count_statement = count_statement.where(predicate)
            pk_names = [column.name for column in table.primary_key.columns]
            if pk_names:
                statement = statement.order_by(*(table.c[name] for name in pk_names))
            rows = connection.execute(statement.offset(offset).limit(limit)).mappings().all()
            total = int(connection.execute(count_statement).scalar_one())
            return {
                "columns": [{"name": column.name, "data_type": str(column.type), "primary_key": column.name in pk_names} for column in visible_columns],
                "primary_key": pk_names,
                "rows": [{key: json_value(value) for key, value in row.items()} for row in rows],
                "offset": offset,
                "limit": limit,
                "total": total,
            }
    except DatabaseConnectionError:
        raise
    except (SQLAlchemyError, OSError, ValueError) as error:
        raise _friendly_error(error, engine_name) from error


async def browse_records(engine_name: str, config: dict[str, Any], schema_name: str, table_name: str, query: str, offset: int, limit: int, allowed_columns: list[str] | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(_browse_records_sync, engine_name, config, schema_name, table_name, query, offset, limit, allowed_columns)


def _record_exists_sync(engine_name: str, config: dict[str, Any], schema_name: str, table_name: str, primary_key: dict[str, Any]) -> bool:
    try:
        with read_only_connection(engine_name, config) as connection:
            table = _reflected_table(connection, engine_name, schema_name, table_name)
            predicates = []
            for key, value in primary_key.items():
                if key not in table.c:
                    return False
                predicates.append(table.c[key] == value)
            if not predicates:
                return False
            return connection.execute(select(func.count()).select_from(table).where(and_(*predicates))).scalar_one() > 0
    except DatabaseConnectionError:
        raise
    except (SQLAlchemyError, OSError, ValueError) as error:
        raise _friendly_error(error, engine_name) from error


async def record_exists(engine_name: str, config: dict[str, Any], schema_name: str, table_name: str, primary_key: dict[str, Any]) -> bool:
    return await asyncio.to_thread(_record_exists_sync, engine_name, config, schema_name, table_name, primary_key)
