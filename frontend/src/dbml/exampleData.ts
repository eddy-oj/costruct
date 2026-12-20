import type { DbmlExampleRow, DbmlSchema, DbmlTable } from './domain'

export interface DbmlExampleIssue {
  rowId: string
  rowIndex: number
  column: string
  message: string
}

export const MAX_DBML_EXAMPLE_ROWS_PER_TABLE = 10_000

export function assertExampleRowLimit(rowCount: number): void {
  if (rowCount > MAX_DBML_EXAMPLE_ROWS_PER_TABLE) {
    throw new Error('A table can contain at most 10,000 example rows.')
  }
}

const empty = (value: string | undefined) => value == null || value.trim() === ''

function scalarIssue(dataType: string, value: string): string {
  const type = dataType.toLowerCase()
  if (/\b(bool|boolean)\b/.test(type) && !/^(true|false|0|1)$/i.test(value)) return 'Use true, false, 0, or 1.'
  if (/\b(tinyint|smallint|int|integer|bigint|serial|bigserial)\b/.test(type) && !/^[+-]?\d+$/.test(value)) return 'Enter a whole number.'
  if (/\b(decimal|numeric|number|float|double|real)\b/.test(type) && !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value)) return 'Enter a number.'
  if (/\buuid\b/.test(type) && !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)) return 'Enter a valid UUID.'
  if (/\bdate\b/.test(type) && !/timestamp|datetime/.test(type) && Number.isNaN(Date.parse(`${value}T00:00:00Z`))) return 'Enter a valid date.'
  if (/timestamp|datetime/.test(type) && Number.isNaN(Date.parse(value))) return 'Enter a valid date and time.'
  if (/\b(json|jsonb|variant)\b/.test(type)) {
    try { JSON.parse(value) } catch { return 'Enter valid JSON.' }
  }
  return ''
}

export function validateExampleRows(table: DbmlTable, rows: DbmlExampleRow[], schema: DbmlSchema | null): DbmlExampleIssue[] {
  const issues: DbmlExampleIssue[] = []
  const enums = new Map((schema?.enums || []).flatMap((item) => [[item.qualifiedName.toLowerCase(), item], [item.name.toLowerCase(), item]]))
  rows.forEach((row, rowIndex) => table.columns.forEach((column) => {
    const value = row.values[column.name]
    if (empty(value)) {
      if (column.notNull || column.primaryKey) issues.push({ rowId: row.id, rowIndex, column: column.name, message: 'A value is required.' })
      return
    }
    const enumType = enums.get(column.dataType.toLowerCase())
    if (enumType && !enumType.values.some((candidate) => candidate.name === value)) {
      issues.push({ rowId: row.id, rowIndex, column: column.name, message: `Use one of: ${enumType.values.map((candidate) => candidate.name).join(', ')}.` })
      return
    }
    const message = scalarIssue(column.dataType, value)
    if (message) issues.push({ rowId: row.id, rowIndex, column: column.name, message })
  }))
  const uniqueSets = [
    ...table.columns.filter((column) => column.primaryKey || column.unique).map((column) => [column.name]),
    ...table.indexes.filter((index) => index.unique && index.columns.every((column) => column.type === 'column')).map((index) => index.columns.map((column) => column.value)),
  ]
  uniqueSets.forEach((columns) => {
    const seen = new Map<string, number>()
    rows.forEach((row, rowIndex) => {
      const values = columns.map((column) => row.values[column] || '')
      if (values.some(empty)) return
      const key = JSON.stringify(values)
      const previous = seen.get(key)
      if (previous == null) { seen.set(key, rowIndex); return }
      columns.forEach((column) => issues.push({ rowId: row.id, rowIndex, column, message: `Duplicates row ${previous + 1}; this value must be unique.` }))
    })
  })
  return issues
}

const csvCell = (value: string) => /[",\r\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value

export function exampleRowsToCsv(table: DbmlTable, rows: DbmlExampleRow[]) {
  return [table.columns.map((column) => csvCell(column.name)).join(','), ...rows.map((row) => table.columns.map((column) => csvCell(row.values[column.name] || '')).join(','))].join('\n') + '\n'
}

function parseCsv(source: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  for (let index = 0; index < source.length; index += 1) {
    const character = source[index]
    if (quoted && character === '"' && source[index + 1] === '"') { cell += '"'; index += 1 }
    else if (character === '"') quoted = !quoted
    else if (character === ',' && !quoted) { row.push(cell); cell = '' }
    else if ((character === '\n' || character === '\r') && !quoted) {
      if (character === '\r' && source[index + 1] === '\n') index += 1
      row.push(cell); rows.push(row); row = []; cell = ''
    } else cell += character
  }
  if (quoted) throw new Error('CSV contains an unclosed quoted value.')
  if (cell || row.length) { row.push(cell); rows.push(row) }
  return rows.filter((row, index, all) => row.some((value) => value !== '') || index < all.length - 1)
}

export function importExampleRows(source: string, table: DbmlTable, format: 'csv' | 'json'): DbmlExampleRow[] {
  if (format === 'json') {
    const parsed = JSON.parse(source) as unknown
    if (!Array.isArray(parsed)) throw new Error('Example JSON must be an array of objects.')
    assertExampleRowLimit(parsed.length)
    return parsed.map((value, index) => {
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(`JSON row ${index + 1} must be an object.`)
      const record = value as Record<string, unknown>
      return { id: crypto.randomUUID(), values: Object.fromEntries(table.columns.map((column) => [column.name, record[column.name] == null ? '' : String(record[column.name])])) }
    })
  }
  const records = parseCsv(source)
  if (!records.length) return []
  assertExampleRowLimit(Math.max(0, records.length - 1))
  const headers = records[0].map((value) => value.trim())
  const unknown = headers.filter((header) => header && !table.columns.some((column) => column.name === header))
  if (unknown.length) throw new Error(`CSV contains unknown columns: ${unknown.join(', ')}.`)
  return records.slice(1).map((record) => ({
    id: crypto.randomUUID(),
    values: Object.fromEntries(table.columns.map((column) => [column.name, record[headers.indexOf(column.name)] || ''])),
  }))
}

export function exampleRowsToJson(table: DbmlTable, rows: DbmlExampleRow[]) {
  return JSON.stringify(rows.map((row) => Object.fromEntries(table.columns.map((column) => [column.name, row.values[column.name] || '']))), null, 2) + '\n'
}
