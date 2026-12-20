from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "build_mso_sqlite_from_ddl.py"
SPEC = importlib.util.spec_from_file_location("build_mso_sqlite_from_ddl", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_sql_server_fixture_builder_creates_discoverable_sqlite_schema(tmp_path: Path):
    source = tmp_path / "source.ddl"
    source.write_text("""
      CREATE TABLE [dbo].[customers] (
        [tenant_id] bigint NOT NULL,
        [customer_id] bigint NOT NULL,
        [name] nvarchar(100),
        CONSTRAINT [PK_customers] PRIMARY KEY CLUSTERED ([tenant_id], [customer_id])
      );
      GO
      CREATE TABLE [sales].[orders] (
        [id] bigint IDENTITY(1,1) NOT NULL PRIMARY KEY,
        [tenant_id] bigint NOT NULL,
        [customer_id] bigint NOT NULL,
        CONSTRAINT [FK_orders_customers] FOREIGN KEY ([tenant_id], [customer_id])
          REFERENCES [dbo].[customers] ([tenant_id], [customer_id])
      );
    """, encoding="utf-8")
    target = tmp_path / "fixture.sqlite"

    report = MODULE.build_database(source, target)

    assert report["tables_created"] == 2
    with sqlite3.connect(target) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"customers", "orders"} <= tables
        customer_columns = connection.execute("PRAGMA table_info(customers)").fetchall()
        assert [row[1] for row in customer_columns if row[5]] == ["tenant_id", "customer_id"]


def test_builder_copies_source_rows_applies_alter_keys_and_reports_drift(tmp_path: Path):
    source_database = tmp_path / "source.sqlite"
    with sqlite3.connect(source_database) as connection:
        connection.execute("CREATE TABLE customers (tenant_id INTEGER, customer_id INTEGER, name TEXT, legacy_code TEXT)")
        connection.execute("CREATE TABLE orders (id INTEGER, tenant_id INTEGER, customer_id INTEGER)")
        connection.execute("CREATE TABLE source_only (id INTEGER PRIMARY KEY, payload BLOB)")
        connection.execute("INSERT INTO customers VALUES (1, 10, 'Ada', 'legacy')")
        connection.execute("INSERT INTO orders VALUES (100, 1, 10)")
        connection.execute("INSERT INTO orders VALUES (101, 1, 999)")
        connection.execute("INSERT INTO source_only VALUES (7, X'0102')")

    ddl = tmp_path / "source.ddl"
    ddl.write_text("""
      CREATE TABLE [dbo].[customers] (
        [tenant_id] bigint NOT NULL,
        [customer_id] bigint NOT NULL,
        [name] nvarchar(100),
        [new_required] nvarchar(20) NOT NULL
      );
      GO
      CREATE TABLE [sales].[orders] (
        [id] bigint NOT NULL,
        [tenant_id] bigint NOT NULL,
        [customer_id] bigint NOT NULL
      );
      GO
      CREATE TABLE [dbo].[ddl_only] ([id] bigint NOT NULL PRIMARY KEY);
      GO
      ALTER TABLE [dbo].[customers] ADD CONSTRAINT [PK_customers]
        PRIMARY KEY CLUSTERED ([tenant_id], [customer_id]);
      GO
      ALTER TABLE [sales].[orders] ADD CONSTRAINT [PK_orders]
        PRIMARY KEY NONCLUSTERED ([id]);
      GO
      ALTER TABLE [sales].[orders] WITH CHECK ADD CONSTRAINT [FK_orders_customers]
        FOREIGN KEY ([tenant_id], [customer_id]) REFERENCES [dbo].[customers] ([tenant_id], [customer_id]);
      GO
      ALTER TABLE [sales].[orders] ADD CONSTRAINT [FK_malformed] FOREIGN KEY
        REFERENCES [dbo].[customers] ([tenant_id], [customer_id]);
    """, encoding="utf-8")
    target = tmp_path / "copy.sqlite"

    report = MODULE.build_database(ddl, target, source_sqlite=source_database)

    assert report["tables_created"] == 4
    assert report["rows_copied"] == 4
    assert report["primary_key_tables"] == 4
    assert report["foreign_keys_declared"] == 1
    assert len(report["foreign_key_violations"]) == 1
    assert any(item["column"] == "legacy_code" for item in report["relaxations"])
    assert any(item["column"] == "new_required" for item in report["relaxations"])
    assert any("FK_malformed" in item for item in report["skipped_declarations"])
    assert json.loads(Path(report["report"]).read_text(encoding="utf-8"))["integrity_check"] == "ok"

    with sqlite3.connect(target) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("SELECT tenant_id, customer_id, name, legacy_code, new_required FROM customers").fetchall() == [(1, 10, "Ada", "legacy", None)]
        assert connection.execute("SELECT id, payload FROM source_only").fetchall() == [(7, b"\x01\x02")]
        assert connection.execute("SELECT COUNT(*) FROM ddl_only").fetchone() == (0,)
        assert [row[1] for row in connection.execute("PRAGMA table_info(customers)") if row[5]] == ["tenant_id", "customer_id"]
        assert len(connection.execute("PRAGMA foreign_key_list(orders)").fetchall()) == 2
        try:
            connection.execute("INSERT INTO orders VALUES (102, 9, 9)")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("new orphan foreign-key rows must be rejected")
