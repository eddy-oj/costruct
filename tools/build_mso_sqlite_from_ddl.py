#!/usr/bin/env python3
"""Build a constraint-aware SQLite copy from SQL Server DDL.

The optional source SQLite database is opened read-only and is never modified.
Its rows and source-only columns are copied into a new database while declared
SQL Server primary, unique, and foreign keys are applied to the destination.
Unsupported or malformed declarations and every schema relaxation are recorded
in an adjacent JSON audit report.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


IDENTIFIER = r"(?:\[[^\]]+\]|\"[^\"]+\"|[A-Za-z_][\w$#@]*)"
QUALIFIED = rf"{IDENTIFIER}(?:\s*\.\s*{IDENTIFIER})?"


def unquote(value: str) -> str:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return value[1:-1].replace("]]", "]")
    if value.startswith('"') and value.endswith('"'):
        return value[1:-1].replace('""', '"')
    return value


def quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def qualified_parts(value: str) -> tuple[str, str]:
    parts = [unquote(part) for part in re.split(r"\s*\.\s*", value)]
    return (parts[-2], parts[-1]) if len(parts) > 1 else ("dbo", parts[-1])


def split_top_level(value: str) -> list[str]:
    parts: list[str] = []
    start = depth = 0
    quote_char = ""
    index = 0
    while index < len(value):
        char = value[index]
        if quote_char:
            if quote_char == "]" and char == "]":
                if index + 1 < len(value) and value[index + 1] == "]":
                    index += 1
                else:
                    quote_char = ""
            elif quote_char != "]" and char == quote_char:
                if index + 1 < len(value) and value[index + 1] == quote_char:
                    index += 1
                else:
                    quote_char = ""
        elif char == "[":
            quote_char = "]"
        elif char in "'\"":
            quote_char = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            parts.append(value[start:index].strip())
            start = index + 1
        index += 1
    tail = value[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def create_table_statements(source: str) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    pattern = re.compile(rf"\bCREATE\s+TABLE\s+({QUALIFIED})\s*\(", re.IGNORECASE)
    for match in pattern.finditer(source):
        index, depth, quote_char = match.end(), 1, ""
        while index < len(source) and depth:
            char = source[index]
            if quote_char:
                if quote_char == "]" and char == "]":
                    quote_char = ""
                elif quote_char != "]" and char == quote_char:
                    if index + 1 < len(source) and source[index + 1] == quote_char:
                        index += 1
                    else:
                        quote_char = ""
            elif char == "[":
                quote_char = "]"
            elif char in "'\"":
                quote_char = char
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            index += 1
        if depth == 0:
            results.append((match.group(1), source[match.end():index - 1]))
    return results


def sqlite_type(sql_server_type: str) -> str:
    base = re.split(r"\s|\(", sql_server_type.strip().upper(), 1)[0]
    if base in {"BIGINT", "INT", "INTEGER", "SMALLINT", "TINYINT", "BIT"}:
        return "INTEGER"
    if base in {"DECIMAL", "NUMERIC", "MONEY", "SMALLMONEY", "FLOAT", "REAL"}:
        return "REAL"
    if base in {"BINARY", "VARBINARY", "IMAGE", "ROWVERSION", "TIMESTAMP"}:
        return "BLOB"
    return "TEXT"


def column_list(value: str) -> list[str]:
    return [unquote(part.strip().split()[0]) for part in split_top_level(value) if part.strip()]


@dataclass
class Column:
    name: str
    data_type: str
    nullable: bool = True
    default: str | None = None
    source_only: bool = False


@dataclass
class ForeignKey:
    columns: list[str]
    target_key: tuple[str, str]
    target_columns: list[str]
    name: str = ""


@dataclass
class Table:
    source_name: str
    key: tuple[str, str]
    sqlite_name: str
    columns: list[Column] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    unique_keys: list[list[str]] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    skipped_constraints: list[str] = field(default_factory=list)


def normalized_key(value: str) -> tuple[str, str]:
    schema, table = qualified_parts(value)
    return schema.casefold(), table.casefold()


def parse_constraint(table: Table, clean: str, name: str = "") -> bool:
    primary = re.match(r"PRIMARY\s+KEY(?:\s+(?:CLUSTERED|NONCLUSTERED))?\s*\((.*?)\)", clean, re.IGNORECASE | re.DOTALL)
    unique = re.match(r"UNIQUE(?:\s+(?:CLUSTERED|NONCLUSTERED))?\s*\((.*?)\)", clean, re.IGNORECASE | re.DOTALL)
    foreign = re.match(rf"FOREIGN\s+KEY\s*\((.*?)\)\s+REFERENCES\s+({QUALIFIED})\s*\((.*?)\)", clean, re.IGNORECASE | re.DOTALL)
    if primary:
        columns = column_list(primary.group(1))
        if columns:
            table.primary_key = columns
        else:
            table.skipped_constraints.append(f"{name or 'primary key'}: no columns")
        return True
    if unique:
        columns = column_list(unique.group(1))
        if columns:
            table.unique_keys.append(columns)
        else:
            table.skipped_constraints.append(f"{name or 'unique key'}: no columns")
        return True
    if foreign:
        columns, target_columns = column_list(foreign.group(1)), column_list(foreign.group(3))
        if columns and len(columns) == len(target_columns):
            table.foreign_keys.append(ForeignKey(columns, normalized_key(foreign.group(2)), target_columns, name))
        else:
            table.skipped_constraints.append(f"{name or 'foreign key'}: missing or mismatched local columns")
        return True
    if re.match(r"(?:CHECK|DEFAULT)\b", clean, re.IGNORECASE):
        table.skipped_constraints.append(f"{name or 'constraint'}: unsupported {clean.split()[0].lower()}")
        return True
    return False


def parse_ddl(source: str) -> tuple[dict[tuple[str, str], Table], list[str]]:
    statements = create_table_statements(source)
    short_counts: dict[str, int] = {}
    for name, _ in statements:
        short = normalized_key(name)[1]
        short_counts[short] = short_counts.get(short, 0) + 1
    tables: dict[tuple[str, str], Table] = {}
    skipped: list[str] = []
    for source_name, body in statements:
        key = normalized_key(source_name)
        schema, table_name = qualified_parts(source_name)
        sqlite_name = table_name if short_counts[key[1]] == 1 else f"{schema}__{table_name}"
        table = Table(source_name=source_name, key=key, sqlite_name=sqlite_name)
        for entry in split_top_level(body):
            clean = re.sub(r"\s+", " ", entry.strip())
            constraint_name = ""
            named = re.match(rf"CONSTRAINT\s+({IDENTIFIER})\s+(.+)$", clean, re.IGNORECASE | re.DOTALL)
            if named:
                constraint_name, clean = unquote(named.group(1)), named.group(2)
            if parse_constraint(table, clean, constraint_name):
                continue
            column_match = re.match(rf"({IDENTIFIER})\s+(.+)$", clean, re.IGNORECASE | re.DOTALL)
            if not column_match:
                table.skipped_constraints.append(f"unparsed declaration: {clean[:120]}")
                continue
            name, remainder = unquote(column_match.group(1)), column_match.group(2)
            type_match = re.match(r"([A-Za-z]+(?:\s+[A-Za-z]+)?(?:\s*\([^)]*\))?)", remainder)
            if not type_match:
                table.skipped_constraints.append(f"{name}: unparsed data type")
                continue
            table.columns.append(Column(name, sqlite_type(type_match.group(1)), not bool(re.search(r"\bNOT\s+NULL\b", remainder, re.IGNORECASE))))
            if re.search(r"\bPRIMARY\s+KEY\b", remainder, re.IGNORECASE):
                table.primary_key = [name]
            if re.search(r"\bUNIQUE\b", remainder, re.IGNORECASE):
                table.unique_keys.append([name])
        tables[key] = table

    alter_pattern = re.compile(
        rf"\bALTER\s+TABLE\s+({QUALIFIED})(?:\s+WITH\s+(?:NO)?CHECK)?\s+ADD\s+(?:CONSTRAINT\s+({IDENTIFIER})\s+)?(.*?)(?=\bGO\b|;|\bALTER\s+TABLE\b|\bCREATE\s+(?:TABLE|INDEX)\b|\Z)",
        re.IGNORECASE | re.DOTALL,
    )
    for match in alter_pattern.finditer(source):
        key = normalized_key(match.group(1))
        table = tables.get(key)
        if not table:
            skipped.append(f"ALTER TABLE {match.group(1)}: table not found")
            continue
        clean = re.sub(r"\s+", " ", match.group(3).strip())
        name = unquote(match.group(2)) if match.group(2) else ""
        if not parse_constraint(table, clean, name):
            table.skipped_constraints.append(f"{name or 'alter constraint'}: unsupported declaration")
    return tables, skipped


def source_schema(source: sqlite3.Connection) -> dict[str, list[Column]]:
    names = [row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    result: dict[str, list[Column]] = {}
    for name in names:
        result[name] = [
            Column(str(row[1]), str(row[2]) or "BLOB", not bool(row[3]), row[4], source_only=True)
            for row in source.execute(f"PRAGMA table_info({quote(name)})")
        ]
    return result


def match_source_table(table: Table, source_tables: dict[str, list[Column]]) -> str | None:
    by_folded = {name.casefold(): name for name in source_tables}
    return by_folded.get(table.sqlite_name.casefold()) or by_folded.get(table.key[1])


def source_primary_key(source: sqlite3.Connection, table_name: str) -> list[str]:
    rows = list(source.execute(f"PRAGMA table_info({quote(table_name)})"))
    return [str(row[1]) for row in sorted((row for row in rows if row[5]), key=lambda row: row[5])]


def merge_source_columns(table: Table, source_name: str, columns: list[Column], source: sqlite3.Connection, relaxations: list[dict[str, str]]) -> None:
    source_by_name = {column.name.casefold(): column for column in columns}
    ddl_names = {column.name.casefold() for column in table.columns}
    row_count = int(source.execute(f"SELECT COUNT(*) FROM {quote(source_name)}").fetchone()[0])
    for column in table.columns:
        source_column = source_by_name.get(column.name.casefold())
        if source_column is None and row_count and not column.nullable:
            column.nullable = True
            relaxations.append({"table": table.sqlite_name, "column": column.name, "reason": "required DDL-only column relaxed for existing rows"})
        elif source_column is not None and not column.nullable:
            null_count = int(source.execute(f"SELECT COUNT(*) FROM {quote(source_name)} WHERE {quote(source_column.name)} IS NULL").fetchone()[0])
            if null_count:
                column.nullable = True
                relaxations.append({"table": table.sqlite_name, "column": column.name, "reason": f"required DDL column relaxed for {null_count} source null values"})
    for column in columns:
        if column.name.casefold() not in ddl_names:
            table.columns.append(column)
            relaxations.append({"table": table.sqlite_name, "column": column.name, "reason": "source-only column retained"})


def table_sql(table: Table, all_tables: dict[tuple[str, str], Table]) -> str:
    column_names = {column.name.casefold() for column in table.columns}
    definitions: list[str] = []
    for column in table.columns:
        definition = f"{quote(column.name)} {column.data_type or 'BLOB'}"
        if not column.nullable:
            definition += " NOT NULL"
        if column.default is not None and column.source_only:
            definition += f" DEFAULT {column.default}"
        definitions.append(definition)
    if table.primary_key and all(name.casefold() in column_names for name in table.primary_key):
        definitions.append(f"PRIMARY KEY ({', '.join(quote(name) for name in table.primary_key)})")
    for unique in table.unique_keys:
        if unique and all(name.casefold() in column_names for name in unique):
            definitions.append(f"UNIQUE ({', '.join(quote(name) for name in unique)})")
    for foreign in table.foreign_keys:
        target = all_tables.get(foreign.target_key)
        if not target or not all(name.casefold() in column_names for name in foreign.columns):
            table.skipped_constraints.append(f"{foreign.name or 'foreign key'}: target or local columns unavailable")
            continue
        target_columns = {column.name.casefold() for column in target.columns}
        if not all(name.casefold() in target_columns for name in foreign.target_columns):
            table.skipped_constraints.append(f"{foreign.name or 'foreign key'}: target columns unavailable")
            continue
        definitions.append(
            f"FOREIGN KEY ({', '.join(quote(name) for name in foreign.columns)}) "
            f"REFERENCES {quote(target.sqlite_name)} ({', '.join(quote(name) for name in foreign.target_columns)})"
        )
    return f"CREATE TABLE {quote(table.sqlite_name)} (\n  " + ",\n  ".join(definitions) + "\n)"


def compare_rows(source: sqlite3.Connection, destination: sqlite3.Connection, source_name: str, destination_name: str, columns: list[str]) -> bool:
    projection = ", ".join(quote(name) for name in columns)
    source_rows = list(source.execute(f"SELECT {projection} FROM {quote(source_name)} ORDER BY rowid"))
    destination_rows = list(destination.execute(f"SELECT {projection} FROM {quote(destination_name)} ORDER BY rowid"))
    return source_rows == destination_rows


def build_database(
    input_path: Path,
    output_path: Path,
    force: bool = False,
    source_sqlite: Path | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    ddl = input_path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    tables, global_skips = parse_ddl(ddl)
    if not tables:
        raise ValueError("No CREATE TABLE statements were found in the DDL.")
    if source_sqlite is not None and not source_sqlite.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {source_sqlite}")
    if output_path.exists() and not force:
        raise FileExistsError(f"{output_path} already exists; pass --force to replace it.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".building")
    temporary.unlink(missing_ok=True)
    relaxations: list[dict[str, str]] = []
    copied: list[tuple[str, Table]] = []
    source_connection: sqlite3.Connection | None = None
    source_tables: dict[str, list[Column]] = {}
    row_counts: dict[str, int] = {}
    foreign_key_violations: list[dict[str, Any]] = []
    try:
        if source_sqlite is not None:
            source_connection = sqlite3.connect(f"file:{source_sqlite.resolve()}?mode=ro", uri=True)
            source_tables = source_schema(source_connection)
            matched_sources: set[str] = set()
            for table in tables.values():
                source_name = match_source_table(table, source_tables)
                if source_name:
                    matched_sources.add(source_name)
                    merge_source_columns(table, source_name, source_tables[source_name], source_connection, relaxations)
                    if not table.primary_key:
                        table.primary_key = source_primary_key(source_connection, source_name)
                    copied.append((source_name, table))
            for source_name, columns in source_tables.items():
                if source_name in matched_sources:
                    continue
                key = ("source", source_name.casefold())
                table = Table(source_name=source_name, key=key, sqlite_name=source_name, columns=columns, primary_key=source_primary_key(source_connection, source_name))
                tables[key] = table
                copied.append((source_name, table))
                relaxations.append({"table": source_name, "column": "*", "reason": "source-only table retained"})

        with sqlite3.connect(temporary) as destination:
            destination.execute("PRAGMA foreign_keys=OFF")
            for table in tables.values():
                destination.execute(table_sql(table, tables))
            value_mismatches: list[str] = []
            if source_connection is not None:
                for source_name, table in copied:
                    source_columns = [column.name for column in source_tables[source_name]]
                    projection = ", ".join(quote(name) for name in source_columns)
                    placeholders = ", ".join("?" for _ in source_columns)
                    rows = list(source_connection.execute(f"SELECT {projection} FROM {quote(source_name)} ORDER BY rowid"))
                    destination.executemany(f"INSERT INTO {quote(table.sqlite_name)} ({projection}) VALUES ({placeholders})", rows)
                    row_counts[table.sqlite_name] = len(rows)
                    if not compare_rows(source_connection, destination, source_name, table.sqlite_name, source_columns):
                        value_mismatches.append(table.sqlite_name)
            integrity = destination.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_key_violations = [
                {"table": str(row[0]), "rowid": row[1], "target": str(row[2]), "constraint_index": row[3]}
                for row in destination.execute("PRAGMA foreign_key_check")
            ]
            if integrity != "ok" or value_mismatches:
                raise RuntimeError(f"Destination validation failed: integrity={integrity}, value_mismatches={value_mismatches}")
        temporary.replace(output_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        if source_connection is not None:
            source_connection.close()

    all_skips = [*global_skips, *(f"{table.source_name}: {reason}" for table in tables.values() for reason in table.skipped_constraints)]
    report: dict[str, Any] = {
        "ddl": str(input_path), "source_sqlite": str(source_sqlite) if source_sqlite else None,
        "output": str(output_path), "ddl_tables": len(create_table_statements(ddl)),
        "source_tables": len(source_tables), "tables_created": len(tables),
        "rows_copied": sum(row_counts.values()), "row_counts": row_counts,
        "columns_created": sum(len(table.columns) for table in tables.values()),
        "primary_key_tables": sum(bool(table.primary_key) for table in tables.values()),
        "foreign_keys_declared": sum(len(table.foreign_keys) for table in tables.values()),
        "relaxations": relaxations, "skipped_declarations": all_skips,
        "foreign_key_violations": foreign_key_violations, "integrity_check": "ok", "value_mismatches": [],
    }
    final_report_path = report_path or output_path.with_suffix(output_path.suffix + ".migration.json")
    final_report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["report"] = str(final_report_path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, default=Path("local_inputs/mso_ddl19-aug.ddl"), help="SQL Server DDL file")
    parser.add_argument("output", nargs="?", type=Path, default=Path("output/mso_ddl19-aug.sqlite"), help="New SQLite database")
    parser.add_argument("--source-sqlite", type=Path, help="Existing SQLite database whose rows and extra columns must be preserved")
    parser.add_argument("--report", type=Path, help="Audit report path (defaults beside the output database)")
    parser.add_argument("--force", action="store_true", help="Replace an existing output database")
    args = parser.parse_args()
    report = build_database(args.input, args.output, args.force, args.source_sqlite, args.report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
