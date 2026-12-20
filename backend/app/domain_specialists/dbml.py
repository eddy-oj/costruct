from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .common import (
    DomainEdgeSpec,
    DomainGraphSpec,
    DomainNodeSpec,
    DomainValidationError,
    MAX_COORDINATE,
    StrictDomainModel,
    canonical_json,
    clean_text,
    normalize_multiline,
    validate_bounded_json,
)


DBML_DIALECTS = frozenset({
    "postgres", "mysql", "sqlite", "mssql", "oracle", "snowflake", "databricks", "generic",
})
MAX_DBML_TABLES = 1_000
MAX_DBML_COLUMNS_PER_TABLE = 500
MAX_DBML_RELATIONSHIPS = 3_000
MAX_DBML_GROUPS = 200
MAX_DBML_ENUMS = 250
MAX_DBML_EXAMPLE_ROWS_PER_TABLE = 10_000

DBML_GOVERNANCE_MARKER = "@costruct.io/dbml-governance/v1"
DBML_DATA_CATEGORIES = frozenset({
    "reference", "master", "configuration", "transaction", "evidence", "derived",
    "operational_metadata",
})
DBML_SYSTEMS_OF_RECORD = frozenset({
    "external_standard", "platform", "provider", "client_cell", "external_system", "mixed",
})
DBML_CELL_PLACEMENTS = frozenset({
    "platform_only", "provider_only", "all_cells", "client_cells_only", "supervisory_only",
})
DBML_SYNCHRONIZATION_SCOPES = frozenset({
    "none", "signed_snapshot", "external_party_projection", "aggregated_or_masked",
    "filtered_rows", "filtered_rows_and_columns",
})
DBML_SYNCHRONIZATION_METHODS = frozenset({
    "none", "signed_api", "transactional_outbox", "database_table_replication",
    "controlled_file_transfer",
})
DBML_CELL_WRITE_POLICIES = frozenset({
    "read_only_projection", "authoritative_local", "namespaced_extension", "derived_rebuildable",
})
DBML_UPWARD_POLICIES = frozenset({
    "none", "allowlisted_metadata_only", "aggregated_metadata_only",
})
DBML_CLASSIFICATIONS = (
    "public", "internal", "confidential", "pii", "payroll", "financial-sensitive",
    "clinical-regulated", "scientific-restricted", "secret",
)
DBML_CLASSIFICATION_RANK = {value: index for index, value in enumerate(DBML_CLASSIFICATIONS)}

DBML_DATABASE_ROOT_KEY = "dbml-database"
DBML_DATABASE_DEFAULT_WIDTH = 780.0
DBML_DATABASE_DEFAULT_HEIGHT = 480.0
DBML_DATABASE_HEADER_HEIGHT = 48.0
DBML_TABLE_WIDTH = 286.0
DBML_TABLE_GROUP_HEADER_HEIGHT = 30.0
DBML_TABLE_HEADER_HEIGHT = 34.0
DBML_TABLE_ROW_HEIGHT = 25.0
DBML_TABLE_FOOTER_HEIGHT = 24.0
DBML_TABLE_MIN_HEIGHT = 112.0
# Matches dbmlConceptualTableHeight in the frontend: conceptual tables show only their name.
DBML_CONCEPTUAL_TABLE_HEIGHT = 64.0
DBML_DATABASE_PADDING = 24.0
DBML_TABLE_GAP = 30.0
DBML_TABLE_GROUP_PADDING = 14.0

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_EXAMPLE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$")
_INTEGER_VALUE = re.compile(r"^[+-]?\d+$")


def _name(value: str, *, label: str, max_length: int = 255) -> str:
    result = clean_text(value, label=label, max_length=max_length)
    if "." in result:
        raise ValueError(f"{label} must not contain a schema separator")
    return result


def qualified_name(schema_name: str, name: str) -> str:
    return f"{schema_name}.{name}"


class DbmlCheck(StrictDomainModel):
    name: str = Field(default="", max_length=255)
    expression: str = Field(min_length=1, max_length=10_000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return value.strip()

    @field_validator("expression")
    @classmethod
    def clean_expression(cls, value: str) -> str:
        return clean_text(value, label="check expression", max_length=10_000)


class DbmlTableGovernance(StrictDomainModel):
    data_category: Literal[
        "reference", "master", "configuration", "transaction", "evidence", "derived",
        "operational_metadata",
    ]
    system_of_record: Literal[
        "external_standard", "platform", "provider", "client_cell", "external_system", "mixed",
    ]
    cell_placement: Literal[
        "platform_only", "provider_only", "all_cells", "client_cells_only", "supervisory_only",
    ]
    synchronization_to_others: Literal[
        "none", "signed_snapshot", "external_party_projection", "aggregated_or_masked",
        "filtered_rows", "filtered_rows_and_columns",
    ]
    synchronization_method: Literal[
        "none", "signed_api", "transactional_outbox", "database_table_replication",
        "controlled_file_transfer",
    ]
    cell_write_policy: Literal[
        "read_only_projection", "authoritative_local", "namespaced_extension", "derived_rebuildable",
    ]
    local_extensions_allowed: bool
    upward_policy: Literal["none", "allowlisted_metadata_only", "aggregated_metadata_only"]
    classification: Literal[
        "public", "internal", "confidential", "pii", "payroll", "financial-sensitive",
        "clinical-regulated", "scientific-restricted", "secret",
    ]
    retention_policy_key: str = Field(min_length=1, max_length=160)
    source_reference: str | None = Field(default=None, min_length=1, max_length=2_000)

    @field_validator("retention_policy_key")
    @classmethod
    def clean_retention_policy_key(cls, value: str) -> str:
        return clean_text(value, label="retention_policy_key", max_length=160)

    @field_validator("source_reference")
    @classmethod
    def clean_source_reference(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="source_reference", max_length=2_000)

    @model_validator(mode="after")
    def coherent_distribution(self):
        synchronizes = self.synchronization_to_others != "none"
        has_method = self.synchronization_method != "none"
        if synchronizes != has_method:
            raise DomainValidationError(
                "synchronization_to_others and synchronization_method must either both be none or both describe a transfer"
            )
        if self.cell_write_policy == "namespaced_extension" and not self.local_extensions_allowed:
            raise DomainValidationError("namespaced_extension requires local_extensions_allowed")
        if self.cell_placement == "supervisory_only" and self.system_of_record == "client_cell":
            raise DomainValidationError("a Client Cell system of record cannot be supervisory_only")
        if self.system_of_record == "client_cell" and self.cell_placement != "client_cells_only":
            raise DomainValidationError("a Client Cell system of record must be client_cells_only")
        if self.system_of_record == "provider" and self.cell_placement == "platform_only":
            raise DomainValidationError("a provider system of record cannot be platform_only")
        if self.system_of_record == "client_cell" and self.cell_write_policy == "read_only_projection":
            raise DomainValidationError("a Client Cell system of record cannot be a read-only projection")
        if self.data_category in {"transaction", "evidence"} and self.system_of_record == "client_cell":
            if self.cell_placement != "client_cells_only" or synchronizes:
                raise DomainValidationError(
                    "Client Cell transactions and evidence must stay in Client Cells and cannot be distributed to other planes"
                )
        if self.classification not in {"public", "internal"} and self.upward_policy != "none":
            raise DomainValidationError(
                "confidential, personal, regulated, restricted, financial-sensitive, payroll, and secret data cannot be projected upward"
            )
        if self.upward_policy != "none" and self.data_category not in {"derived", "operational_metadata"}:
            raise DomainValidationError("upward flows are limited to derived or operational metadata")
        if self.synchronization_to_others == "external_party_projection":
            if self.data_category != "master" or self.cell_write_policy != "read_only_projection":
                raise DomainValidationError(
                    "external_party_projection is a read-only projection of master data"
                )
            if self.classification not in {"public", "internal"}:
                raise DomainValidationError("external party projections must contain only public or internal data")
        return self


class DbmlColumn(StrictDomainModel):
    name: str = Field(min_length=1, max_length=255)
    data_type: str = Field(default="varchar", min_length=1, max_length=255)
    primary_key: bool = False
    not_null: bool = False
    unique: bool = False
    increment: bool = False
    default_value: str = Field(default="", max_length=2_000)
    note: str = Field(default="", max_length=10_000)
    classification_override: Literal[
        "public", "internal", "confidential", "pii", "payroll", "financial-sensitive",
        "clinical-regulated", "scientific-restricted", "secret",
    ] | None = None
    retention_policy_override: str | None = Field(default=None, min_length=1, max_length=160)
    checks: list[DbmlCheck] = Field(default_factory=list, max_length=50)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return _name(value, label="column name")

    @field_validator("data_type")
    @classmethod
    def clean_type(cls, value: str) -> str:
        result = clean_text(value, label="column data_type", max_length=255)
        if any(character in result for character in "\r\n{};`"):
            raise ValueError("column data_type contains DBML structural characters")
        return result

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str) -> str:
        result = normalize_multiline(value, label="column note", max_length=10_000).strip()
        if DBML_GOVERNANCE_MARKER in result:
            raise ValueError("column note contains the reserved Costruct governance marker")
        return result

    @field_validator("default_value")
    @classmethod
    def clean_default(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("column default_value must not contain NUL characters")
        return value.strip()

    @field_validator("retention_policy_override")
    @classmethod
    def clean_retention_override(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="retention_policy_override", max_length=160)


class DbmlIndexColumn(StrictDomainModel):
    value: str = Field(min_length=1, max_length=2_000)
    type: Literal["column", "expression"] = "column"

    @field_validator("value")
    @classmethod
    def clean_value(cls, value: str) -> str:
        return clean_text(value, label="index column", max_length=2_000)


class DbmlIndex(StrictDomainModel):
    name: str = Field(default="", max_length=255)
    type: str = Field(default="", max_length=64)
    unique: bool = False
    primary_key: bool = False
    note: str = Field(default="", max_length=10_000)
    columns: list[DbmlIndexColumn] = Field(min_length=1, max_length=32)

    @field_validator("name", "type")
    @classmethod
    def clean_short_text(cls, value: str) -> str:
        return value.strip()


class DbmlTable(StrictDomainModel):
    schema_name: str = Field(default="public", min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    rename_from: str | None = Field(default=None, min_length=1, max_length=511)
    model_object_id: UUID | None = None
    note: str = Field(default="", max_length=20_000)
    header_color: str = Field(default="", max_length=7)
    governance: DbmlTableGovernance | None = None
    columns: list[DbmlColumn] = Field(min_length=1, max_length=MAX_DBML_COLUMNS_PER_TABLE)
    indexes: list[DbmlIndex] = Field(default_factory=list, max_length=100)
    checks: list[DbmlCheck] = Field(default_factory=list, max_length=100)

    @field_validator("schema_name")
    @classmethod
    def clean_schema(cls, value: str) -> str:
        return _name(value, label="schema name")

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return _name(value, label="table name")

    @field_validator("rename_from")
    @classmethod
    def clean_rename_from(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="rename_from", max_length=511)

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str) -> str:
        result = normalize_multiline(value, label="table note", max_length=20_000).strip()
        if DBML_GOVERNANCE_MARKER in result:
            raise ValueError("table note contains the reserved Costruct governance marker")
        return result

    @field_validator("header_color")
    @classmethod
    def valid_color(cls, value: str) -> str:
        result = value.strip()
        if result and not _COLOR.fullmatch(result):
            raise ValueError("header_color must be a six-digit hexadecimal colour")
        return result.lower()

    @model_validator(mode="after")
    def unique_members(self):
        column_names = [column.name.casefold() for column in self.columns]
        if len(column_names) != len(set(column_names)):
            raise DomainValidationError(f'table "{self.name}" has duplicate column names')
        index_names = [index.name.casefold() for index in self.indexes if index.name]
        if len(index_names) != len(set(index_names)):
            raise DomainValidationError(f'table "{self.name}" has duplicate named indexes')
        known_columns = set(column_names)
        for index in self.indexes:
            for entry in index.columns:
                if entry.type == "column" and entry.value.casefold() not in known_columns:
                    raise DomainValidationError(
                        f'index on table "{self.name}" references missing column "{entry.value}"'
                    )
        if self.governance is None and any(
            column.classification_override is not None or column.retention_policy_override is not None
            for column in self.columns
        ):
            raise DomainValidationError(
                f'table "{self.name}" must define governance before column overrides can be used'
            )
        if (
            self.governance is not None
            and self.governance.upward_policy != "none"
            and self.effective_classification not in {"public", "internal"}
        ):
            raise DomainValidationError(
                f'table "{self.name}" has a sensitive column and cannot project upward'
            )
        return self

    @property
    def effective_classification(self) -> str:
        values = [self.governance.classification] if self.governance is not None else []
        values.extend(
            column.classification_override
            for column in self.columns
            if column.classification_override is not None
        )
        if not values:
            return "unclassified"
        return max(values, key=lambda value: DBML_CLASSIFICATION_RANK[value])

    @property
    def qualified_name(self) -> str:
        return qualified_name(self.schema_name, self.name)


def dbml_governance_findings(tables: list[DbmlTable]) -> list[dict[str, str]]:
    return [
        {
            "code": "dbml.table.governance.unclassified",
            "severity": "review",
            "table": table.qualified_name,
            "message": "Table governance is not classified.",
        }
        for table in sorted(tables, key=lambda item: item.qualified_name.casefold())
        if table.governance is None
    ]

class DbmlRelationship(StrictDomainModel):
    key: str = Field(default="", max_length=160)
    name: str = Field(default="", max_length=255)
    from_table: str = Field(min_length=1, max_length=511)
    from_columns: list[str] = Field(min_length=1, max_length=16)
    to_table: str = Field(min_length=1, max_length=511)
    to_columns: list[str] = Field(min_length=1, max_length=16)
    cardinality: Literal["one_to_one", "one_to_many", "many_to_one", "many_to_many"] = "many_to_one"
    on_delete: str = Field(default="", max_length=64)
    on_update: str = Field(default="", max_length=64)
    color: str = Field(default="", max_length=7)

    @field_validator("key", "name")
    @classmethod
    def clean_optional(cls, value: str) -> str:
        return value.strip()

    @field_validator("on_delete", "on_update")
    @classmethod
    def clean_referential_action(cls, value: str) -> str:
        result = " ".join(value.strip().casefold().replace("_", " ").split())
        if result not in {"", "cascade", "restrict", "no action", "set null", "set default"}:
            raise ValueError("referential action must be cascade, restrict, no action, set null, or set default")
        return result

    @field_validator("from_table", "to_table")
    @classmethod
    def clean_table_ref(cls, value: str) -> str:
        return clean_text(value, label="relationship table reference", max_length=511)

    @field_validator("from_columns", "to_columns")
    @classmethod
    def clean_columns(cls, value: list[str]) -> list[str]:
        result = [_name(item, label="relationship column name") for item in value]
        if len({item.casefold() for item in result}) != len(result):
            raise ValueError("relationship column lists must not contain duplicates")
        return result

    @field_validator("color")
    @classmethod
    def valid_color(cls, value: str) -> str:
        result = value.strip()
        if result and not _COLOR.fullmatch(result):
            raise ValueError("relationship color must be a six-digit hexadecimal colour")
        return result.lower()

    @model_validator(mode="after")
    def matching_arity(self):
        if len(self.from_columns) != len(self.to_columns):
            raise DomainValidationError("relationship endpoints must contain the same number of columns")
        return self


class DbmlEnumValue(StrictDomainModel):
    name: str = Field(min_length=1, max_length=255)
    note: str = Field(default="", max_length=10_000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return _name(value, label="enum value")


class DbmlEnum(StrictDomainModel):
    schema_name: str = Field(default="public", min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    note: str = Field(default="", max_length=10_000)
    values: list[DbmlEnumValue] = Field(min_length=1, max_length=500)

    @field_validator("schema_name")
    @classmethod
    def clean_schema(cls, value: str) -> str:
        return _name(value, label="enum schema name")

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return _name(value, label="enum name")

    @model_validator(mode="after")
    def unique_values(self):
        names = [value.name.casefold() for value in self.values]
        if len(names) != len(set(names)):
            raise DomainValidationError(f'enum "{self.name}" has duplicate values')
        return self

    @property
    def qualified_name(self) -> str:
        return qualified_name(self.schema_name, self.name)


class DbmlTableGroup(StrictDomainModel):
    schema_name: str = Field(default="public", min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    model_object_id: UUID | None = None
    note: str = Field(default="", max_length=10_000)
    color: str = Field(default="", max_length=7)
    table_names: list[str] = Field(min_length=1, max_length=MAX_DBML_TABLES)

    @field_validator("schema_name")
    @classmethod
    def clean_schema(cls, value: str) -> str:
        return _name(value, label="table group schema name")

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return _name(value, label="table group name")

    @field_validator("table_names")
    @classmethod
    def clean_table_names(cls, value: list[str]) -> list[str]:
        result = [clean_text(item, label="group table name", max_length=511) for item in value]
        if len({item.casefold() for item in result}) != len(result):
            raise ValueError("a table group must not reference the same table twice")
        return result

    @field_validator("color")
    @classmethod
    def valid_color(cls, value: str) -> str:
        result = value.strip()
        if result and not _COLOR.fullmatch(result):
            raise ValueError("table group color must be a six-digit hexadecimal colour")
        return result.lower()

    @property
    def qualified_name(self) -> str:
        return qualified_name(self.schema_name, self.name)


class DbmlExampleRow(StrictDomainModel):
    key: str = Field(min_length=1, max_length=160)
    values: dict[str, object] = Field(default_factory=dict, max_length=MAX_DBML_COLUMNS_PER_TABLE)

    @field_validator("key")
    @classmethod
    def clean_key(cls, value: str) -> str:
        result = value.strip()
        if not _EXAMPLE_KEY.fullmatch(result):
            raise ValueError("example row key contains unsupported characters")
        return result

    @field_validator("values")
    @classmethod
    def scalar_values(cls, value: dict[str, object]) -> dict[str, object]:
        for column, item in value.items():
            _name(column, label="example column name")
            if item is not None and (isinstance(item, (dict, list)) or not isinstance(item, (str, bool, int, float))):
                raise ValueError(f'example value for "{column}" must be a JSON scalar')
            if isinstance(item, float) and not math.isfinite(item):
                raise ValueError(f'example value for "{column}" must be finite')
        return value


class DbmlVersionMetadata(StrictDomainModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=100_000)
    change_reason: str = Field(min_length=1, max_length=20_000)

    @field_validator("title", "change_reason")
    @classmethod
    def clean_required_text(cls, value: str) -> str:
        return clean_text(value, label="DBML version metadata", max_length=20_000)

    @field_validator("description")
    @classmethod
    def clean_version_description(cls, value: str) -> str:
        return normalize_multiline(value, label="DBML version description", max_length=100_000).strip()


def _table_indexes(tables: list[DbmlTable]) -> tuple[dict[str, DbmlTable], dict[str, list[DbmlTable]]]:
    by_qualified = {table.qualified_name.casefold(): table for table in tables}
    by_short: dict[str, list[DbmlTable]] = defaultdict(list)
    for table in tables:
        by_short[table.name.casefold()].append(table)
    return by_qualified, by_short


def _resolve_table(
    reference: str,
    by_qualified: dict[str, DbmlTable],
    by_short: dict[str, list[DbmlTable]],
) -> DbmlTable:
    clean = reference.strip().casefold()
    if "." in clean:
        match = by_qualified.get(clean)
        if match is None:
            raise DomainValidationError(f'DBML reference names missing table "{reference}"')
        return match
    matches = by_short.get(clean, [])
    if not matches:
        raise DomainValidationError(f'DBML reference names missing table "{reference}"')
    if len(matches) > 1:
        raise DomainValidationError(f'DBML table reference "{reference}" is ambiguous; qualify it with a schema')
    return matches[0]


def _type_family(data_type: str) -> str:
    normalized = re.sub(r"\s+", " ", data_type.strip().casefold())
    base = re.split(r"[\s(\[]", normalized, maxsplit=1)[0]
    if base in {"smallint", "int", "integer", "bigint", "serial", "bigserial", "decimal", "numeric", "real", "float", "double"}:
        return "numeric"
    if base in {"char", "character", "varchar", "nvarchar", "text", "citext", "string"}:
        return "text"
    if base in {"date", "time", "timestamp", "timestamptz", "datetime"}:
        return "temporal"
    if base in {"bool", "boolean"}:
        return "boolean"
    if base in {"uuid", "uniqueidentifier"}:
        return "uuid"
    if base in {"binary", "varbinary", "blob", "bytea"}:
        return "binary"
    return normalized


def _validate_schema(state: "DbmlSchemaState") -> None:
    table_keys = [table.qualified_name.casefold() for table in state.tables]
    if len(table_keys) != len(set(table_keys)):
        raise DomainValidationError("DBML tables must have unique schema-qualified names")
    table_object_ids = [table.model_object_id for table in state.tables if table.model_object_id is not None]
    if len(table_object_ids) != len(set(table_object_ids)):
        raise DomainValidationError("a DBML table model object may appear only once in a database")
    enum_keys = [enum.qualified_name.casefold() for enum in state.enums]
    if len(enum_keys) != len(set(enum_keys)):
        raise DomainValidationError("DBML enums must have unique schema-qualified names")
    group_keys = [group.qualified_name.casefold() for group in state.table_groups]
    if len(group_keys) != len(set(group_keys)):
        raise DomainValidationError("DBML table groups must have unique schema-qualified names")
    group_object_ids = [group.model_object_id for group in state.table_groups if group.model_object_id is not None]
    if len(group_object_ids) != len(set(group_object_ids)):
        raise DomainValidationError("a DBML table-group model object may appear only once in a database")

    by_qualified, by_short = _table_indexes(state.tables)
    grouped: set[str] = set()
    for group in state.table_groups:
        for reference in group.table_names:
            table = _resolve_table(reference, by_qualified, by_short)
            key = table.qualified_name.casefold()
            if key in grouped:
                raise DomainValidationError(f'table "{table.qualified_name}" may belong to only one table group')
            grouped.add(key)

    relationship_keys: set[str] = set()
    endpoint_keys: set[tuple[str, tuple[str, ...], str, tuple[str, ...]]] = set()
    for relationship in state.relationships:
        source = _resolve_table(relationship.from_table, by_qualified, by_short)
        target = _resolve_table(relationship.to_table, by_qualified, by_short)
        source_columns = {column.name.casefold(): column for column in source.columns}
        target_columns = {column.name.casefold(): column for column in target.columns}
        for source_name, target_name in zip(relationship.from_columns, relationship.to_columns, strict=True):
            source_column = source_columns.get(source_name.casefold())
            target_column = target_columns.get(target_name.casefold())
            if source_column is None:
                raise DomainValidationError(
                    f'relationship references missing source column "{source.qualified_name}.{source_name}"'
                )
            if target_column is None:
                raise DomainValidationError(
                    f'relationship references missing target column "{target.qualified_name}.{target_name}"'
                )
            if _type_family(source_column.data_type) != _type_family(target_column.data_type):
                raise DomainValidationError(
                    f'relationship columns "{source_name}" and "{target_name}" have incompatible types'
                )
        endpoint_key = (
            source.qualified_name.casefold(),
            tuple(value.casefold() for value in relationship.from_columns),
            target.qualified_name.casefold(),
            tuple(value.casefold() for value in relationship.to_columns),
        )
        if endpoint_key in endpoint_keys:
            raise DomainValidationError("duplicate DBML relationship endpoints are not allowed")
        endpoint_keys.add(endpoint_key)
        relationship_key = relationship.key.casefold() if relationship.key else repr(endpoint_key)
        if relationship_key in relationship_keys:
            raise DomainValidationError("DBML relationship keys must be unique")
        relationship_keys.add(relationship_key)


class DbmlSchemaState(StrictDomainModel):
    name: str = Field(min_length=1, max_length=200)
    dialect: Literal["postgres", "mysql", "sqlite", "mssql", "oracle", "snowflake", "databricks", "generic"] = "postgres"
    description: str = Field(default="", max_length=20_000)
    x: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    tables: list[DbmlTable] = Field(default_factory=list, max_length=MAX_DBML_TABLES)
    relationships: list[DbmlRelationship] = Field(default_factory=list, max_length=MAX_DBML_RELATIONSHIPS)
    enums: list[DbmlEnum] = Field(default_factory=list, max_length=MAX_DBML_ENUMS)
    table_groups: list[DbmlTableGroup] = Field(default_factory=list, max_length=MAX_DBML_GROUPS)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="database name", max_length=200)

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        return normalize_multiline(value, label="database description", max_length=20_000).strip()

    @model_validator(mode="after")
    def valid_schema(self):
        _validate_schema(self)
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="DBML semantic payload",
            max_bytes=5_000_000,
        )
        return self


class DbmlSchemaCreate(DbmlSchemaState):
    board_id: UUID
    base_revision: int = Field(ge=0)
    tables: list[DbmlTable] = Field(min_length=1, max_length=MAX_DBML_TABLES)
    examples: dict[str, list[DbmlExampleRow]] = Field(default_factory=dict, max_length=MAX_DBML_TABLES)
    version: DbmlVersionMetadata | None = None

    @model_validator(mode="after")
    def valid_examples(self):
        normalize_dbml_examples(self, self.examples)
        return self


class DbmlSchemaPatch(StrictDomainModel):
    database_node_id: UUID
    base_revision: int = Field(ge=0)
    expected_revision: int = Field(ge=0)
    source_content: str | None = Field(default=None, max_length=5_000_000)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    dialect: Literal["postgres", "mysql", "sqlite", "mssql", "oracle", "snowflake", "databricks", "generic"] | None = None
    description: str | None = Field(default=None, max_length=20_000)
    x: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    tables: list[DbmlTable] | None = Field(default=None, max_length=MAX_DBML_TABLES)
    relationships: list[DbmlRelationship] | None = Field(default=None, max_length=MAX_DBML_RELATIONSHIPS)
    enums: list[DbmlEnum] | None = Field(default=None, max_length=MAX_DBML_ENUMS)
    table_groups: list[DbmlTableGroup] | None = Field(default=None, max_length=MAX_DBML_GROUPS)
    examples: dict[str, list[DbmlExampleRow]] | None = Field(default=None, max_length=MAX_DBML_TABLES)
    example_overrides: dict[str, list[DbmlExampleRow]] | None = Field(default=None, max_length=MAX_DBML_TABLES)
    version: DbmlVersionMetadata | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="database name", max_length=200)

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        return None if value is None else normalize_multiline(
            value,
            label="database description",
            max_length=20_000,
        ).strip()

    @model_validator(mode="after")
    def has_change(self):
        mutable = {
            "name", "dialect", "description", "x", "y", "tables", "relationships", "enums",
            "table_groups", "examples", "version",
        }
        if not (mutable & self.model_fields_set):
            raise ValueError("at least one DBML schema field is required")
        if self.tables is not None:
            table_names = [table.qualified_name.casefold() for table in self.tables]
            if len(table_names) != len(set(table_names)):
                raise DomainValidationError("DBML patch tables must have unique schema-qualified names")
            rename_sources = [table.rename_from.casefold() for table in self.tables if table.rename_from]
            if len(rename_sources) != len(set(rename_sources)):
                raise DomainValidationError("a DBML patch may rename each source table only once")
        if self.enums is not None:
            enum_names = [enum.qualified_name.casefold() for enum in self.enums]
            if len(enum_names) != len(set(enum_names)):
                raise DomainValidationError("DBML patch enums must have unique schema-qualified names")
        if self.table_groups is not None:
            group_names = [group.qualified_name.casefold() for group in self.table_groups]
            if len(group_names) != len(set(group_names)):
                raise DomainValidationError("DBML patch table groups must have unique schema-qualified names")
        if self.relationships is not None:
            relationship_keys = [item.key.casefold() for item in self.relationships if item.key]
            if len(relationship_keys) != len(set(relationship_keys)):
                raise DomainValidationError("DBML patch relationship keys must be unique")
        if self.tables is not None:
            DbmlSchemaState(
                name="patch-validation",
                tables=self.tables,
                relationships=self.relationships or [],
                enums=self.enums or [],
                table_groups=self.table_groups or [],
            )
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="DBML patch payload",
            max_bytes=5_000_000,
        )
        return self


def _example_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _validate_example_scalar(column: DbmlColumn, value: object, enum: DbmlEnum | None) -> str:
    text = _example_text(value).strip()
    if enum is not None:
        if text not in {item.name for item in enum.values}:
            allowed = ", ".join(item.name for item in enum.values)
            raise DomainValidationError(
                f'example value for "{column.name}" must be one of: {allowed}'
            )
        return text
    family = _type_family(column.data_type)
    if family == "boolean" and text.casefold() not in {"true", "false", "0", "1"}:
        raise DomainValidationError(f'example value for "{column.name}" must be a boolean')
    if family == "numeric":
        base = re.split(r"[\s(\[]", column.data_type.strip().casefold(), maxsplit=1)[0]
        if base in {"tinyint", "smallint", "int", "integer", "bigint", "serial", "bigserial"}:
            if not _INTEGER_VALUE.fullmatch(text):
                raise DomainValidationError(f'example value for "{column.name}" must be a whole number')
        else:
            try:
                if not Decimal(text).is_finite():
                    raise InvalidOperation
            except InvalidOperation as exc:
                raise DomainValidationError(
                    f'example value for "{column.name}" must be a finite number'
                ) from exc
    elif family == "uuid":
        try:
            parsed = UUID(text)
        except (ValueError, AttributeError) as exc:
            raise DomainValidationError(f'example value for "{column.name}" must be a UUID') from exc
        if str(parsed) != text.casefold():
            raise DomainValidationError(f'example value for "{column.name}" must be a canonical UUID')
    elif family == "temporal":
        try:
            base = re.split(r"[\s(\[]", column.data_type.strip().casefold(), maxsplit=1)[0]
            if base == "date":
                date.fromisoformat(text)
            elif base == "time":
                datetime.fromisoformat(f"2000-01-01T{text.replace('Z', '+00:00')}")
            else:
                datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise DomainValidationError(
                f'example value for "{column.name}" must be an ISO date or time'
            ) from exc
    elif family in {"json", "jsonb", "variant"}:
        try:
            json.loads(text)
        except (TypeError, ValueError) as exc:
            raise DomainValidationError(f'example value for "{column.name}" must be valid JSON') from exc
    return text


def normalize_dbml_examples(
    state: DbmlSchemaState | DbmlSchemaCreate,
    examples: dict[str, list[DbmlExampleRow]] | None,
    reference_examples: dict[str, list[dict[str, object]]] | None = None,
) -> dict[str, list[dict[str, object]]]:
    """Validate and convert MCP example rows to the native canvas/version representation."""

    if examples is None:
        return {}
    oversized_tables = sorted(
        table_name
        for table_name, rows in examples.items()
        if len(rows) > MAX_DBML_EXAMPLE_ROWS_PER_TABLE
    )
    if oversized_tables:
        raise DomainValidationError(
            f'DBML table "{oversized_tables[0]}" may contain at most '
            f"{MAX_DBML_EXAMPLE_ROWS_PER_TABLE} example rows"
        )
    tables = {table.qualified_name: table for table in state.tables}
    unknown_tables = sorted(set(examples) - set(tables))
    if unknown_tables:
        raise DomainValidationError(
            f'example rows reference missing table "{unknown_tables[0]}"; use an exact schema-qualified name'
        )
    enum_by_qualified = {enum.qualified_name: enum for enum in state.enums}
    enum_by_short: dict[str, list[DbmlEnum]] = defaultdict(list)
    for enum in state.enums:
        enum_by_short[enum.name].append(enum)

    native: dict[str, list[dict[str, object]]] = {}
    row_keys: set[str] = set()
    for table_name in sorted(examples):
        table = tables[table_name]
        columns = {column.name: column for column in table.columns}
        rows: list[dict[str, object]] = []
        unique_sets = [
            [column.name]
            for column in table.columns
            if column.primary_key or column.unique
        ] + [
            [entry.value for entry in index.columns]
            for index in table.indexes
            if (index.unique or index.primary_key)
            and all(entry.type == "column" for entry in index.columns)
        ]
        seen_unique = [set() for _ in unique_sets]
        for row_number, row in enumerate(examples[table_name], start=1):
            if row.key in row_keys:
                raise DomainValidationError(f'duplicate example row key "{row.key}"')
            row_keys.add(row.key)
            unknown_columns = sorted(set(row.values) - set(columns))
            if unknown_columns:
                raise DomainValidationError(
                    f'example row "{row.key}" references missing column "{table_name}.{unknown_columns[0]}"'
                )
            values: dict[str, str] = {}
            for column in table.columns:
                raw = row.values.get(column.name)
                empty = raw is None or (isinstance(raw, str) and not raw.strip())
                if empty:
                    if column.primary_key or column.not_null:
                        raise DomainValidationError(
                            f'example row "{row.key}" requires "{table_name}.{column.name}"'
                        )
                    values[column.name] = ""
                    continue
                enum = enum_by_qualified.get(column.data_type)
                if enum is None:
                    matches = enum_by_short.get(column.data_type, [])
                    enum = matches[0] if len(matches) == 1 else None
                values[column.name] = _validate_example_scalar(column, raw, enum)
            for index, column_names in enumerate(unique_sets):
                key = tuple(values[name] for name in column_names)
                if any(not item for item in key):
                    continue
                if key in seen_unique[index]:
                    joined = ", ".join(column_names)
                    raise DomainValidationError(
                        f'example row {row_number} duplicates unique value for "{table_name}" ({joined})'
                    )
                seen_unique[index].add(key)
            rows.append({"id": row.key, "values": values})
        native[table_name] = rows

    by_qualified, by_short = _table_indexes(state.tables)
    for relationship in state.relationships:
        source = _resolve_table(relationship.from_table, by_qualified, by_short)
        target = _resolve_table(relationship.to_table, by_qualified, by_short)
        if relationship.cardinality == "one_to_many":
            referencing, referencing_columns = target, relationship.to_columns
            referenced, referenced_columns = source, relationship.from_columns
        else:
            referencing, referencing_columns = source, relationship.from_columns
            referenced, referenced_columns = target, relationship.to_columns
        referencing_rows = native.get(referencing.qualified_name, [])
        if not referencing_rows:
            continue
        referenced_rows = (
            native[referenced.qualified_name]
            if referenced.qualified_name in native else (reference_examples or {}).get(referenced.qualified_name, [])
        )
        referenced_values = {
            tuple(str(row["values"].get(name, "")) for name in referenced_columns)
            for row in referenced_rows
        }
        for row in referencing_rows:
            foreign_key_values = tuple(str(row["values"][name]) for name in referencing_columns)
            # PostgreSQL MATCH SIMPLE treats a composite foreign key with any
            # NULL component as absent. Example rows represent NULL as empty.
            if not all(foreign_key_values):
                continue
            if foreign_key_values not in referenced_values:
                raise DomainValidationError(
                    f'example row "{row["id"]}" references a missing "{referenced.qualified_name}" example'
                )

    validate_bounded_json(native, label="DBML examples", max_bytes=5_000_000)
    return native


def carry_dbml_example_rows(
    previous: DbmlTable,
    desired: DbmlTable,
    rows: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Preserve old rows while checking only fields changed by this patch.

    Historical examples on unrelated tables may predate required-field rules.
    Their separate cleanup must not block an atomic edit elsewhere.
    """
    old_fields = {column.name: column for column in previous.columns}
    new_fields = {column.name: column for column in desired.columns}
    changed = old_fields.keys() != new_fields.keys() or any(
        (
            old_fields[name].data_type,
            old_fields[name].primary_key,
            old_fields[name].not_null,
            old_fields[name].unique,
        ) != (
            new_fields[name].data_type,
            new_fields[name].primary_key,
            new_fields[name].not_null,
            new_fields[name].unique,
        )
        for name in old_fields.keys() & new_fields.keys()
    )
    if not changed:
        return rows
    for name in old_fields.keys() & new_fields.keys():
        old = old_fields[name]
        new = new_fields[name]
        if (old.data_type, old.primary_key, old.unique) != (
            new.data_type, new.primary_key, new.unique,
        ) and rows:
            raise DomainValidationError(
                f'example rows for "{desired.qualified_name}" need review after changing "{name}"'
            )
    carried = []
    for row in rows:
        values = dict(row.get("values") or {})
        unknown = sorted(set(values) - set(new_fields))
        if unknown:
            raise DomainValidationError(
                f'example row "{row["id"]}" references missing column '
                f'"{desired.qualified_name}.{unknown[0]}"'
            )
        for column in desired.columns:
            value = values.get(column.name)
            if (column.primary_key or column.not_null) and (
                value is None or (isinstance(value, str) and not value.strip())
            ):
                raise DomainValidationError(
                    f'example row "{row["id"]}" requires '
                    f'"{desired.qualified_name}.{column.name}"'
                )
            values.setdefault(column.name, "")
        carried.append({"id": str(row["id"]), "values": values})
    return carried


def apply_dbml_schema_patch(current: DbmlSchemaState, patch: DbmlSchemaPatch) -> DbmlSchemaState:
    values = current.model_dump()
    for field_name in ("name", "dialect", "description", "x", "y", "tables", "relationships", "enums", "table_groups"):
        if field_name in patch.model_fields_set:
            values[field_name] = getattr(patch, field_name)
    if "tables" in patch.model_fields_set and patch.tables is not None:
        current_by_qualified, current_by_short = _table_indexes(current.tables)
        renamed: dict[str, str] = {}
        for table in patch.tables:
            if not table.rename_from:
                continue
            old = _resolve_table(table.rename_from, current_by_qualified, current_by_short)
            renamed[old.qualified_name.casefold()] = table.qualified_name
        desired_names = {table.qualified_name.casefold() for table in patch.tables}

        if "relationships" not in patch.model_fields_set:
            reconciled_relationships: list[DbmlRelationship] = []
            for relationship in current.relationships:
                source = _resolve_table(relationship.from_table, current_by_qualified, current_by_short)
                target = _resolve_table(relationship.to_table, current_by_qualified, current_by_short)
                source_name = renamed.get(source.qualified_name.casefold(), source.qualified_name)
                target_name = renamed.get(target.qualified_name.casefold(), target.qualified_name)
                if source_name.casefold() not in desired_names or target_name.casefold() not in desired_names:
                    continue
                reconciled_relationships.append(relationship.model_copy(update={
                    "from_table": source_name,
                    "to_table": target_name,
                }))
            values["relationships"] = reconciled_relationships

        if "table_groups" not in patch.model_fields_set:
            reconciled_groups: list[DbmlTableGroup] = []
            for group in current.table_groups:
                table_names: list[str] = []
                for reference in group.table_names:
                    table = _resolve_table(reference, current_by_qualified, current_by_short)
                    name = renamed.get(table.qualified_name.casefold(), table.qualified_name)
                    if name.casefold() in desired_names:
                        table_names.append(name)
                if table_names:
                    reconciled_groups.append(group.model_copy(update={"table_names": table_names}))
            values["table_groups"] = reconciled_groups
    return DbmlSchemaState.model_validate(values)


def _dbml_identifier(value: str) -> str:
    if _IDENTIFIER.fullmatch(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dbml_qualified(value: str) -> str:
    return ".".join(_dbml_identifier(part) for part in value.split("."))


def _single_quoted(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"


def _governance_note(note: str, metadata: dict[str, object] | None) -> str:
    if metadata is None:
        return note
    marker = DBML_GOVERNANCE_MARKER + " " + json.dumps(
        metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return f"{note}\n\n{marker}" if note else marker


def _column_governance(column: DbmlColumn) -> dict[str, object] | None:
    metadata: dict[str, object] = {}
    if column.classification_override is not None:
        metadata["classification_override"] = column.classification_override
    if column.retention_policy_override is not None:
        metadata["retention_policy_override"] = column.retention_policy_override
    return metadata or None


def _endpoint(table_name: str, columns: list[str]) -> str:
    rendered = [_dbml_identifier(column) for column in columns]
    suffix = rendered[0] if len(rendered) == 1 else f"({', '.join(rendered)})"
    return f"{_dbml_qualified(table_name)}.{suffix}"


def serialize_dbml(state: DbmlSchemaState | DbmlSchemaCreate) -> str:
    """Render canonical DBML; ordering is independent of LLM response ordering."""

    lines = [f"Project {_dbml_identifier(state.name)} {{"]
    lines.append(f"  database_type: {_single_quoted(state.dialect)}")
    if state.description:
        lines.append(f"  Note: {_single_quoted(state.description)}")
    lines.extend(["}", ""])

    for enum in sorted(state.enums, key=lambda item: item.qualified_name.casefold()):
        lines.append(f"Enum {_dbml_qualified(enum.qualified_name)} {{")
        if enum.note:
            lines.append(f"  Note: {_single_quoted(enum.note)}")
        for value in enum.values:
            settings = f" [note: {_single_quoted(value.note)}]" if value.note else ""
            lines.append(f"  {_dbml_identifier(value.name)}{settings}")
        lines.extend(["}", ""])

    for table in sorted(state.tables, key=lambda item: item.qualified_name.casefold()):
        table_settings = f" [headercolor: {table.header_color}]" if table.header_color else ""
        lines.append(f"Table {_dbml_qualified(table.qualified_name)}{table_settings} {{")
        for column in table.columns:
            settings: list[str] = []
            if column.primary_key:
                settings.append("pk")
            if column.not_null:
                settings.append("not null")
            if column.unique:
                settings.append("unique")
            if column.increment:
                settings.append("increment")
            if column.default_value:
                safe_default = column.default_value.replace("`", "\\`")
                settings.append(f"default: `{safe_default}`")
            column_note = _governance_note(column.note, _column_governance(column))
            if column_note:
                settings.append(f"note: {_single_quoted(column_note)}")
            suffix = f" [{', '.join(settings)}]" if settings else ""
            # Multi-word PostgreSQL types and array brackets are structural tokens
            # in DBML unless the complete type is quoted.
            data_type = column.data_type
            if any(character.isspace() or character in "[]" for character in data_type):
                data_type = json.dumps(data_type, ensure_ascii=False)
            lines.append(f"  {_dbml_identifier(column.name)} {data_type}{suffix}")
        if table.indexes:
            lines.append("")
            lines.append("  indexes {")
            for index in table.indexes:
                rendered_columns = [
                    _dbml_identifier(item.value) if item.type == "column" else f"`{item.value.replace('`', '\\`')}`"
                    for item in index.columns
                ]
                value = rendered_columns[0] if len(rendered_columns) == 1 else f"({', '.join(rendered_columns)})"
                settings: list[str] = []
                if index.primary_key:
                    settings.append("pk")
                if index.unique:
                    settings.append("unique")
                if index.name:
                    settings.append(f"name: {_single_quoted(index.name)}")
                if index.type:
                    settings.append(f"type: {_single_quoted(index.type)}")
                if index.note:
                    settings.append(f"note: {_single_quoted(index.note)}")
                suffix = f" [{', '.join(settings)}]" if settings else ""
                lines.append(f"    {value}{suffix}")
            lines.append("  }")
        checks = [*table.checks, *(check for column in table.columns for check in column.checks)]
        if checks:
            lines.append("  checks {")
            for check in checks:
                name = f" [name: {_single_quoted(check.name)}]" if check.name else ""
                lines.append(f"    `{check.expression.replace('`', '\\`')}`{name}")
            lines.append("  }")
        table_note = _governance_note(
            table.note,
            table.governance.model_dump(mode="json") if table.governance is not None else None,
        )
        if table_note:
            lines.append(f"  Note: {_single_quoted(table_note)}")
        lines.extend(["}", ""])

    by_qualified, by_short = _table_indexes(state.tables)
    relationship_symbol = {
        "one_to_one": "-",
        "one_to_many": "<",
        "many_to_one": ">",
        "many_to_many": "<>",
    }
    def relationship_sort_key(item: DbmlRelationship) -> tuple[str, str, tuple[str, ...], tuple[str, ...]]:
        source = _resolve_table(item.from_table, by_qualified, by_short).qualified_name
        target = _resolve_table(item.to_table, by_qualified, by_short).qualified_name
        return source.casefold(), target.casefold(), tuple(item.from_columns), tuple(item.to_columns)

    for relationship in sorted(state.relationships, key=relationship_sort_key):
        source = _resolve_table(relationship.from_table, by_qualified, by_short).qualified_name
        target = _resolve_table(relationship.to_table, by_qualified, by_short).qualified_name
        name = f" {_dbml_identifier(relationship.name)}" if relationship.name else ""
        settings: list[str] = []
        if relationship.on_delete:
            settings.append(f"delete: {relationship.on_delete}")
        if relationship.on_update:
            settings.append(f"update: {relationship.on_update}")
        if relationship.color:
            settings.append(f"color: {relationship.color}")
        suffix = f" [{', '.join(settings)}]" if settings else ""
        lines.append(
            f"Ref{name}: {_endpoint(source, relationship.from_columns)} "
            f"{relationship_symbol[relationship.cardinality]} {_endpoint(target, relationship.to_columns)}{suffix}"
        )

    if state.relationships:
        lines.append("")
    for group in state.table_groups:
        # DBML table-group names are a single identifier, not a schema-qualified
        # name. Keep the semantic schema/name pair by quoting the full qualified
        # value as one identifier (for example, "model.documents").
        lines.append(f"TableGroup {_dbml_identifier(group.qualified_name)} {{")
        for table_name in group.table_names:
            table = _resolve_table(table_name, by_qualified, by_short)
            lines.append(f"  {_dbml_qualified(table.qualified_name)}")
        if group.note:
            lines.append(f"  Note: {_single_quoted(group.note)}")
        lines.extend(["}", ""])
    return "\n".join(lines).rstrip() + "\n"


def serialize_dbml_semantic_json(state: DbmlSchemaState | DbmlSchemaCreate) -> str:
    return canonical_json(DbmlSchemaState.model_validate(
        state.model_dump(exclude={"board_id", "base_revision", "examples", "version"})
    ))


def _local_key(prefix: str, semantic_key: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.:-]+", "-", semantic_key).strip("-.")[:96] or "item"
    digest = hashlib.sha256(semantic_key.casefold().encode("utf-8")).hexdigest()[:12]
    return f"{prefix}:{slug}:{digest}"


def _table_height(table: DbmlTable) -> float:
    return max(
        DBML_TABLE_MIN_HEIGHT,
        DBML_TABLE_HEADER_HEIGHT + max(1, len(table.columns)) * DBML_TABLE_ROW_HEIGHT + DBML_TABLE_FOOTER_HEIGHT,
    )


def _check_payload(check: DbmlCheck) -> dict[str, str]:
    return {"name": check.name, "expression": check.expression, "sourcePartialName": ""}


def _column_payload(column: DbmlColumn) -> dict[str, object]:
    return {
        "name": column.name,
        "dataType": column.data_type,
        "primaryKey": column.primary_key,
        "notNull": column.not_null,
        "unique": column.unique,
        "increment": column.increment,
        "defaultValue": column.default_value,
        "note": column.note,
        "classificationOverride": column.classification_override,
        "retentionPolicyOverride": column.retention_policy_override,
        "checks": [_check_payload(check) for check in column.checks],
        "sourcePartialName": "",
    }


def _index_payload(index: DbmlIndex) -> dict[str, object]:
    return {
        "name": index.name,
        "type": index.type,
        "unique": index.unique,
        "primaryKey": index.primary_key,
        "note": index.note,
        "columns": [column.model_dump(mode="json") for column in index.columns],
        "sourcePartialName": "",
    }


def _enum_payload(enum: DbmlEnum) -> dict[str, object]:
    return {
        "schemaName": enum.schema_name,
        "name": enum.name,
        "qualifiedName": enum.qualified_name,
        "note": enum.note,
        "values": [value.model_dump(mode="json") for value in enum.values],
    }


def _group_payload(group: DbmlTableGroup) -> dict[str, object]:
    return {
        "schemaName": group.schema_name,
        "name": group.name,
        "qualifiedName": group.qualified_name,
        "note": group.note,
        "color": group.color,
        "tableNames": group.table_names,
    }


def frontend_dbml_schema(state: DbmlSchemaState | DbmlSchemaCreate) -> dict[str, object]:
    by_qualified, by_short = _table_indexes(state.tables)
    def relationship_payload(relationship: DbmlRelationship) -> dict[str, object]:
        source_table = _resolve_table(relationship.from_table, by_qualified, by_short).qualified_name
        target_table = _resolve_table(relationship.to_table, by_qualified, by_short).qualified_name
        source_columns = relationship.from_columns
        target_columns = relationship.to_columns
        cardinality = relationship.cardinality
        if cardinality == "many_to_one":
            source_table, target_table = target_table, source_table
            source_columns, target_columns = target_columns, source_columns
            cardinality = "one_to_many"
        return {
            "key": relationship.key or (
                f"{source_table}.{','.join(source_columns)}>"
                f"{target_table}.{','.join(target_columns)}"
            ).casefold(),
            "name": relationship.name,
            "fromTable": source_table,
            "fromColumn": source_columns[0],
            "fromColumns": source_columns,
            "toTable": target_table,
            "toColumn": target_columns[0],
            "toColumns": target_columns,
            "cardinality": cardinality,
            "onDelete": relationship.on_delete,
            "onUpdate": relationship.on_update,
            "color": relationship.color,
        }

    return {
        "tables": [{
            "schemaName": table.schema_name,
            "name": table.name,
            "qualifiedName": table.qualified_name,
            "note": table.note,
            "headerColor": table.header_color,
            "governance": table.governance.model_dump(mode="json") if table.governance is not None else None,
            "effectiveClassification": table.effective_classification,
            "columns": [_column_payload(column) for column in table.columns],
            "indexes": [_index_payload(index) for index in table.indexes],
            "checks": [_check_payload(check) for check in table.checks],
            "partialNames": [],
        } for table in sorted(state.tables, key=lambda item: item.qualified_name.casefold())],
        "relationships": [relationship_payload(relationship) for relationship in state.relationships],
        "enums": [_enum_payload(enum) for enum in sorted(
            state.enums, key=lambda item: item.qualified_name.casefold()
        )],
        "tablePartials": [],
        "tableGroups": [_group_payload(group) for group in state.table_groups],
    }


def _grid_layout(items: list[DbmlTable], left: float, top: float) -> tuple[dict[str, tuple[float, float]], float, float]:
    if not items:
        return {}, DBML_TABLE_WIDTH, DBML_TABLE_MIN_HEIGHT
    columns = max(1, math.ceil(math.sqrt(len(items))))
    rows = math.ceil(len(items) / columns)
    row_heights = [
        max(_table_height(item) for item in items[row * columns:(row + 1) * columns])
        for row in range(rows)
    ]
    row_offsets: list[float] = []
    cursor = 0.0
    for height in row_heights:
        row_offsets.append(cursor)
        cursor += height + DBML_TABLE_GAP
    positions = {
        table.qualified_name.casefold(): (
            left + (index % columns) * (DBML_TABLE_WIDTH + DBML_TABLE_GAP),
            top + row_offsets[index // columns],
        )
        for index, table in enumerate(items)
    }
    width = columns * DBML_TABLE_WIDTH + max(0, columns - 1) * DBML_TABLE_GAP
    height = sum(row_heights) + max(0, rows - 1) * DBML_TABLE_GAP
    return positions, width, height


def build_dbml_graph(state: DbmlSchemaState | DbmlSchemaCreate) -> DomainGraphSpec:
    tables = sorted(state.tables, key=lambda table: table.qualified_name.casefold())
    by_qualified, by_short = _table_indexes(tables)
    groups = state.table_groups
    table_group: dict[str, DbmlTableGroup] = {}
    table_positions: dict[str, tuple[float, float]] = {}
    group_rects: dict[str, tuple[float, float, float, float]] = {}
    cursor_y = state.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING
    content_width = DBML_DATABASE_DEFAULT_WIDTH - DBML_DATABASE_PADDING * 2

    for group in groups:
        members = [_resolve_table(name, by_qualified, by_short) for name in group.table_names]
        for table in members:
            table_group[table.qualified_name.casefold()] = group
        group_x = state.x + DBML_DATABASE_PADDING
        member_top = cursor_y + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING
        positions, member_width, member_height = _grid_layout(
            members,
            group_x + DBML_TABLE_GROUP_PADDING,
            member_top,
        )
        table_positions.update(positions)
        width = max(DBML_TABLE_WIDTH + DBML_TABLE_GROUP_PADDING * 2, member_width + DBML_TABLE_GROUP_PADDING * 2)
        height = max(
            DBML_TABLE_MIN_HEIGHT + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2,
            DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2 + member_height,
        )
        group_rects[group.qualified_name.casefold()] = (group_x, cursor_y, width, height)
        content_width = max(content_width, width)
        cursor_y += height + DBML_TABLE_GAP

    ungrouped = [table for table in tables if table.qualified_name.casefold() not in table_group]
    if ungrouped:
        positions, ungrouped_width, ungrouped_height = _grid_layout(
            ungrouped,
            state.x + DBML_DATABASE_PADDING,
            cursor_y,
        )
        table_positions.update(positions)
        content_width = max(content_width, ungrouped_width)
        cursor_y += ungrouped_height
    elif groups:
        cursor_y -= DBML_TABLE_GAP

    database_width = max(DBML_DATABASE_DEFAULT_WIDTH, content_width + DBML_DATABASE_PADDING * 2)
    database_height = max(DBML_DATABASE_DEFAULT_HEIGHT, cursor_y - state.y + DBML_DATABASE_PADDING)
    content = serialize_dbml(state)
    nodes: list[DomainNodeSpec] = [DomainNodeSpec(
        key=DBML_DATABASE_ROOT_KEY,
        node_type="dbmlDatabase",
        x=state.x,
        y=state.y,
        width=database_width,
        height=database_height,
        label={"text": state.name, "anchor": "header", "fontSize": 16, "textAlign": "left"},
        style={"fill": "#101419", "stroke": "#27abaa", "textColor": "#eef4fb", "headerFill": "#172026"},
        payload={
            "dbmlDatabase": True,
            "dbmlDialect": state.dialect,
            "dbmlDescription": state.description,
            "dbmlContent": content,
            "dbmlAppliedContent": content,
            "dbmlTableCount": len(tables),
            "dbmlRelationshipCount": len(state.relationships),
            "dbmlEnums": [_enum_payload(enum) for enum in state.enums],
            "dbmlTablePartials": [],
            "dbmlTableGroups": [_group_payload(group) for group in groups],
        },
        payload_references={"dbmlDatabaseId": DBML_DATABASE_ROOT_KEY},
        sort_order=0,
    )]

    group_node_keys: dict[str, str] = {}
    sort_order = 1
    for group_index, group in enumerate(groups):
        group_key = _local_key("dbml-group", group.qualified_name)
        group_node_keys[group.qualified_name.casefold()] = group_key
        x, y, width, height = group_rects[group.qualified_name.casefold()]
        nodes.append(DomainNodeSpec(
            key=group_key,
            node_type="dbmlTableGroup",
            x=x,
            y=y,
            width=width,
            height=height,
            label={"text": group.name, "anchor": "header", "fontSize": 12},
            style={
                "fill": "#141a22", "fillOpacity": 0.54, "textColor": "#eef4fb",
                "headerFill": "#1b2430", "stroke": group.color or "#6366f1",
            },
            payload={
                "dbmlQualifiedName": group.qualified_name,
                "dbmlSchemaName": group.schema_name,
                "dbmlGroupName": group.name,
                "dbmlGroupNote": group.note,
                "dbmlGroupColor": group.color,
                "dbmlTableNames": group.table_names,
                "dbmlSourceOrder": group_index,
            },
            payload_references={"dbmlDatabaseId": DBML_DATABASE_ROOT_KEY},
            parent_key=DBML_DATABASE_ROOT_KEY,
            model_object_id=group.model_object_id,
            sort_order=sort_order,
            lift=1,
        ))
        sort_order += 1

    table_node_keys: dict[str, str] = {}
    for table in tables:
        table_key = _local_key("dbml-table", table.qualified_name)
        table_node_keys[table.qualified_name.casefold()] = table_key
        x, y = table_positions[table.qualified_name.casefold()]
        group = table_group.get(table.qualified_name.casefold())
        parent_key = group_node_keys[group.qualified_name.casefold()] if group else DBML_DATABASE_ROOT_KEY
        nodes.append(DomainNodeSpec(
            key=table_key,
            node_type="dbmlTable",
            x=x,
            y=y,
            width=DBML_TABLE_WIDTH,
            height=_table_height(table),
            label={"text": table.qualified_name, "anchor": "header", "fontSize": 13},
            style={"fill": "#191a1d", "stroke": "#484b50", "textColor": "#eef4fb", "headerFill": "#202226"},
            payload={
                "dbmlQualifiedName": table.qualified_name,
                "dbmlSchemaName": table.schema_name,
                "dbmlTableName": table.name,
                "dbmlNote": table.note,
                "dbmlHeaderColor": table.header_color,
                "dbmlGovernance": table.governance.model_dump(mode="json") if table.governance is not None else None,
                "dbmlEffectiveClassification": table.effective_classification,
                "dbmlColumns": [_column_payload(column) for column in table.columns],
                "dbmlIndexes": [_index_payload(index) for index in table.indexes],
                "dbmlChecks": [_check_payload(check) for check in table.checks],
                "dbmlExampleRows": [],
            },
            payload_references={"dbmlDatabaseId": DBML_DATABASE_ROOT_KEY},
            parent_key=parent_key,
            model_object_id=table.model_object_id,
            sort_order=sort_order,
            lift=2 if group else 1,
        ))
        sort_order += 1

    edges: list[DomainEdgeSpec] = []
    relationships = sorted(
        state.relationships,
        key=lambda item: (
            _resolve_table(item.from_table, by_qualified, by_short).qualified_name.casefold(),
            _resolve_table(item.to_table, by_qualified, by_short).qualified_name.casefold(),
            tuple(value.casefold() for value in item.from_columns),
        ),
    )
    for relationship in relationships:
        source = _resolve_table(relationship.from_table, by_qualified, by_short)
        target = _resolve_table(relationship.to_table, by_qualified, by_short)
        semantic_key = relationship.key or (
            f"{source.qualified_name}.{','.join(relationship.from_columns)}:"
            f"{target.qualified_name}.{','.join(relationship.to_columns)}"
        )
        edges.append(DomainEdgeSpec(
            key=_local_key("dbml-ref", semantic_key),
            source_key=table_node_keys[source.qualified_name.casefold()],
            target_key=table_node_keys[target.qualified_name.casefold()],
            source={"port": "right"},
            target={"port": "left"},
            routing="smoothstep",
            style={
                "stroke": relationship.color or "#27abaa",
                "lineStyle": "dashed" if relationship.cardinality == "many_to_many" else "solid",
                "dbmlRelationship": True,
                "dbmlRelationshipKey": semantic_key,
                "dbmlRelationshipName": relationship.name,
                "dbmlCardinality": relationship.cardinality,
                "dbmlOnDelete": relationship.on_delete,
                "dbmlOnUpdate": relationship.on_update,
                "dbmlFromColumns": relationship.from_columns,
                "dbmlToColumns": relationship.to_columns,
            },
            style_references={"dbmlDatabaseId": DBML_DATABASE_ROOT_KEY},
            label=f"{', '.join(relationship.from_columns)} → {', '.join(relationship.to_columns)}",
            directed=True,
            rewirable=True,
            sort_order=sort_order,
        ))
        sort_order += 1
    return DomainGraphSpec(nodes=nodes, edges=edges, root_keys=[DBML_DATABASE_ROOT_KEY])
