import { describe, expect, it, vi } from 'vitest'
import { assertExampleRowLimit, exampleRowsToCsv, importExampleRows, MAX_DBML_EXAMPLE_ROWS_PER_TABLE, validateExampleRows } from './exampleData'
import type { DbmlSchema, DbmlTable } from './domain'

vi.stubGlobal('crypto', { randomUUID: () => 'row-id' })

const table: DbmlTable = {
  schemaName: 'public', name: 'users', qualifiedName: 'public.users', note: '', headerColor: '', partialNames: [], sourceRange: { start: 0, end: 0 }, checks: [],
  indexes: [{ name: 'uq_tenant_email', type: '', unique: true, primaryKey: false, note: '', sourcePartialName: '', columns: [{ value: 'tenant_id', type: 'column' }, { value: 'email', type: 'column' }] }],
  columns: [
    { name: 'id', dataType: 'int', primaryKey: true, notNull: true, unique: false, increment: false, defaultValue: '', note: '', checks: [], sourcePartialName: '' },
    { name: 'tenant_id', dataType: 'int', primaryKey: false, notNull: true, unique: false, increment: false, defaultValue: '', note: '', checks: [], sourcePartialName: '' },
    { name: 'email', dataType: 'varchar', primaryKey: false, notNull: true, unique: false, increment: false, defaultValue: '', note: '', checks: [], sourcePartialName: '' },
  ],
}
const schema = { tables: [table], relationships: [], enums: [], tablePartials: [], tableGroups: [] } satisfies DbmlSchema

describe('DBML example data', () => {
  it('allows up to 10,000 example rows per table', () => {
    expect(() => assertExampleRowLimit(MAX_DBML_EXAMPLE_ROWS_PER_TABLE)).not.toThrow()
    expect(() => assertExampleRowLimit(MAX_DBML_EXAMPLE_ROWS_PER_TABLE + 1))
      .toThrow('A table can contain at most 10,000 example rows.')
  })

  it('validates required, typed, and composite unique values', () => {
    const issues = validateExampleRows(table, [
      { id: 'one', values: { id: 'bad', tenant_id: '1', email: 'same@example.com' } },
      { id: 'two', values: { id: '', tenant_id: '1', email: 'same@example.com' } },
    ], schema)
    expect(issues.map((issue) => [issue.rowIndex, issue.column])).toEqual([[0, 'id'], [1, 'id'], [1, 'tenant_id'], [1, 'email']])
  })

  it('round-trips quoted CSV by column name', () => {
    const csv = exampleRowsToCsv(table, [{ id: 'one', values: { id: '1', tenant_id: '2', email: 'Ada, "A"' } }])
    expect(importExampleRows(csv, table, 'csv')[0].values.email).toBe('Ada, "A"')
  })

  it('accepts UUIDv7 example identifiers', () => {
    const uuidTable: DbmlTable = {
      ...table,
      columns: [{
        ...table.columns[0],
        name: 'id',
        dataType: 'uuid',
      }],
      indexes: [],
    }
    expect(validateExampleRows(uuidTable, [{
      id: 'row-v7',
      values: { id: '0195f4b0-7c00-7000-8000-000000006810' },
    }], { ...schema, tables: [uuidTable] })).toEqual([])
  })
})
