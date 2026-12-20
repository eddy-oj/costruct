import type { DbmlExampleRow, DbmlSchema } from './domain'

/** Semantic form accepted by the server's atomic schema and version writer. */
export function atomicDbmlPatch(schema: DbmlSchema, options: {
  databaseNodeId: string
  boardRevision: number
  databaseRevision: number
  tableRenames?: Record<string, string>
  groupObjectIds?: Record<string, string>
  examples?: Record<string, DbmlExampleRow[]>
  exampleOverrides?: Record<string, DbmlExampleRow[]>
  sourceContent?: string
}) {
  const tableRenames = options.tableRenames || {}
  const groupObjectIds = options.groupObjectIds || {}
  return {
    database_node_id: options.databaseNodeId,
    base_revision: options.boardRevision,
    expected_revision: options.databaseRevision,
    ...(options.sourceContent != null ? { source_content: options.sourceContent } : {}),
    tables: schema.tables.map((table) => ({
      schema_name: table.schemaName,
      name: table.name,
      rename_from: tableRenames[table.qualifiedName] || tableRenames[table.qualifiedName.toLowerCase()] || null,
      note: table.note,
      header_color: table.headerColor,
      governance: table.governance || null,
      columns: table.columns.map((column) => ({
        name: column.name,
        data_type: column.dataType,
        primary_key: column.primaryKey,
        not_null: column.notNull,
        unique: column.unique,
        increment: column.increment,
        default_value: column.defaultValue,
        note: column.note,
        classification_override: column.classificationOverride || null,
        retention_policy_override: column.retentionPolicyOverride || null,
        checks: column.checks.map(({ name, expression }) => ({ name, expression })),
      })),
      indexes: table.indexes.map((index) => ({
        name: index.name,
        type: index.type,
        unique: index.unique,
        primary_key: index.primaryKey,
        note: index.note,
        columns: index.columns.map(({ value, type }) => ({ value, type })),
      })),
      checks: table.checks.map(({ name, expression }) => ({ name, expression })),
    })),
    relationships: schema.relationships.map((relationship) => ({
      // The server derives a stable identity from every endpoint column.
      // Editor display keys may exceed the server's optional 160-char label.
      name: relationship.name,
      from_table: relationship.fromTable,
      from_columns: relationship.fromColumns,
      to_table: relationship.toTable,
      to_columns: relationship.toColumns,
      // The editor records the many-side endpoint as `from`. The server's
      // canonical name for that direction is many_to_one.
      cardinality: relationship.cardinality === 'one_to_many' ? 'many_to_one' : relationship.cardinality,
      on_delete: relationship.onDelete,
      on_update: relationship.onUpdate,
      color: relationship.color,
    })),
    enums: schema.enums.map((item) => ({
      schema_name: item.schemaName,
      name: item.name,
      note: item.note,
      values: item.values.map(({ name, note }) => ({ name, note })),
    })),
    table_groups: schema.tableGroups.map((group) => ({
      schema_name: group.schemaName,
      name: group.name,
      model_object_id: groupObjectIds[group.qualifiedName] || null,
      note: group.note,
      color: group.color,
      table_names: group.tableNames,
    })),
    ...(options.examples ? {
      examples: Object.fromEntries(Object.entries(options.examples).map(([table, rows]) => [
        table, rows.map((row) => ({ key: row.id, values: row.values })),
      ])),
    } : {}),
    ...(options.exampleOverrides ? {
      example_overrides: Object.fromEntries(Object.entries(options.exampleOverrides).map(([table, rows]) => [
        table, rows.map((row) => ({ key: row.id, values: row.values })),
      ])),
    } : {}),
    version: {
      title: 'DBML schema update',
      change_reason: 'Saved from the database model editor',
    },
  }
}
