from __future__ import annotations

import socket
from pathlib import Path

import pytest

from app import database_connections
from app.config import settings
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.database_connections import DatabaseConnectionError, _connection_url, connection_engine, validate_database_target


def resolve_to(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    results = [
        (socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 5432))
        for address in addresses
    ]
    monkeypatch.setattr(database_connections.socket, "getaddrinfo", lambda *args, **kwargs: results)


def configure_remote_policy(
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    *,
    hosts: str = "",
    cidrs: str = "",
) -> None:
    monkeypatch.setattr(settings, "database_outbound_policy", policy)
    monkeypatch.setattr(settings, "database_allowed_hosts", hosts)
    monkeypatch.setattr(settings, "database_allowed_cidrs", cidrs)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.8", "169.254.10.8", "::1"])
def test_public_only_policy_blocks_non_public_dns_answers(monkeypatch: pytest.MonkeyPatch, address: str):
    configure_remote_policy(monkeypatch, "public_only")
    resolve_to(monkeypatch, address)

    with pytest.raises(DatabaseConnectionError, match="non-public"):
        validate_database_target("postgresql", {"host": "db.example.com", "port": 5432})


def test_public_only_policy_allows_a_globally_routable_target(monkeypatch: pytest.MonkeyPatch):
    configure_remote_policy(monkeypatch, "public_only")
    resolve_to(monkeypatch, "8.8.8.8")

    validate_database_target("postgresql", {"host": "db.example.com", "port": 5432})


def test_allowlisted_hostname_can_resolve_to_a_private_network(monkeypatch: pytest.MonkeyPatch):
    configure_remote_policy(monkeypatch, "allowlist", hosts="readonly-db.internal")
    resolve_to(monkeypatch, "10.20.30.40")

    validate_database_target("postgresql", {"host": "READONLY-DB.INTERNAL.", "port": 5432})


def test_hostname_allowlist_does_not_enable_loopback_without_an_explicit_cidr(monkeypatch: pytest.MonkeyPatch):
    configure_remote_policy(monkeypatch, "allowlist", hosts="database.internal")
    resolve_to(monkeypatch, "127.0.0.1")

    with pytest.raises(DatabaseConnectionError, match="allowlist"):
        validate_database_target("postgresql", {"host": "database.internal", "port": 5432})


def test_explicit_cidr_can_enable_a_special_use_database_target(monkeypatch: pytest.MonkeyPatch):
    configure_remote_policy(monkeypatch, "allowlist", cidrs="127.0.0.1/32")
    resolve_to(monkeypatch, "127.0.0.1")

    validate_database_target("postgresql", {"host": "127.0.0.1", "port": 5432})


def test_allowlist_rejects_unapproved_and_mixed_dns_answers(monkeypatch: pytest.MonkeyPatch):
    configure_remote_policy(monkeypatch, "allowlist", cidrs="10.20.0.0/16")
    resolve_to(monkeypatch, "10.20.1.2", "10.21.1.2")

    with pytest.raises(DatabaseConnectionError, match="allowlist"):
        validate_database_target("postgresql", {"host": "database.internal", "port": 5432})


def test_invalid_or_unresolvable_database_hosts_are_rejected(monkeypatch: pytest.MonkeyPatch):
    configure_remote_policy(monkeypatch, "allowlist")

    with pytest.raises(DatabaseConnectionError, match="not a URL"):
        validate_database_target("postgresql", {"host": "https://database.example.com", "port": 5432})

    def fail_resolution(*args, **kwargs):
        raise socket.gaierror("not found")

    monkeypatch.setattr(database_connections.socket, "getaddrinfo", fail_resolution)
    with pytest.raises(DatabaseConnectionError, match="could not be resolved"):
        validate_database_target("postgresql", {"host": "missing.example.com", "port": 5432})


def test_sqlite_requires_an_existing_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "allow_sqlite_connections", True)
    monkeypatch.setattr(settings, "database_sqlite_allowed_roots", "")

    with pytest.raises(DatabaseConnectionError, match="already exist"):
        validate_database_target("sqlite", {"file_path": str(tmp_path / "missing.sqlite")})


def test_production_sqlite_requires_and_enforces_resolved_roots(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    allowed_database = allowed_root / "data.sqlite"
    allowed_database.touch()
    outside_database = tmp_path / "outside.sqlite"
    outside_database.touch()
    escape_link = allowed_root / "escape.sqlite"
    escape_link.symlink_to(outside_database)

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "allow_sqlite_connections", True)
    monkeypatch.setattr(settings, "database_sqlite_allowed_roots", "")
    with pytest.raises(DatabaseConnectionError, match="disabled"):
        validate_database_target("sqlite", {"file_path": str(allowed_database)})

    monkeypatch.setattr(settings, "database_sqlite_allowed_roots", str(allowed_root))
    validate_database_target("sqlite", {"file_path": str(allowed_database)})

    with pytest.raises(DatabaseConnectionError, match="outside"):
        validate_database_target("sqlite", {"file_path": str(outside_database)})
    with pytest.raises(DatabaseConnectionError, match="outside"):
        validate_database_target("sqlite", {"file_path": str(escape_link)})


def test_sqlite_policy_is_central_and_connections_are_opened_read_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    source = tmp_path / "readonly.sqlite"
    import sqlite3
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY)")

    monkeypatch.setattr(settings, "allow_sqlite_connections", False)
    with pytest.raises(DatabaseConnectionError, match="disabled by deployment policy"):
        validate_database_target("sqlite", {"file_path": str(source)})

    monkeypatch.setattr(settings, "allow_sqlite_connections", True)
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "database_sqlite_allowed_roots", "")
    with connection_engine("sqlite", {"file_path": str(source)}) as engine:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM records")).scalar_one() == 0
            with pytest.raises(OperationalError, match="readonly"):
                connection.execute(text("INSERT INTO records DEFAULT VALUES"))


def test_production_remote_connections_require_verified_tls_and_cidr_pinning(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "environment", "production")
    configure_remote_policy(monkeypatch, "allowlist", hosts="db.example.com", cidrs="8.8.8.0/24")
    resolve_to(monkeypatch, "8.8.8.8")

    with pytest.raises(DatabaseConnectionError, match="require TLS"):
        validate_database_target("postgresql", {"host": "db.example.com", "port": 5432, "ssl": False})
    with pytest.raises(DatabaseConnectionError, match="unverified"):
        validate_database_target("sqlserver", {
            "host": "db.example.com", "port": 1433, "ssl": True, "trust_server_certificate": True,
        })
    validate_database_target("postgresql", {"host": "db.example.com", "port": 5432, "ssl": True})


def test_tls_enabled_urls_verify_database_identity(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "environment", "development")
    configure_remote_policy(monkeypatch, "public_only")
    resolve_to(monkeypatch, "8.8.8.8")
    common = {"host": "db.example.com", "database": "app", "username": "reader", "password": "secret", "ssl": True}

    postgresql = _connection_url("postgresql", {**common, "port": 5432})
    assert postgresql.query["sslmode"] == "verify-full"
    mysql = _connection_url("mysql", {**common, "port": 3306})
    assert mysql.query["ssl_verify_cert"] == "true"
    assert mysql.query["ssl_verify_identity"] == "true"
