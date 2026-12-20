import { useEffect, useMemo, useState, type ClipboardEvent } from 'react'
import { useStore } from '@nanostores/react'
import type { CanvasStore } from '../canvas/engine/store'
import { dbmlTableNodes } from './canvas'
import { downloadText, type DbmlColumn, type DbmlExampleRow, type DbmlSchema } from './domain'
import { assertExampleRowLimit, exampleRowsToCsv, exampleRowsToJson, importExampleRows, MAX_DBML_EXAMPLE_ROWS_PER_TABLE, validateExampleRows } from './exampleData'

interface Props {
  store: CanvasStore
  databaseId: string
  schema: DbmlSchema | null
  canEdit: boolean
  initialTableId?: string
}

const exampleRows = (value: unknown): DbmlExampleRow[] => Array.isArray(value)
  ? value.filter((row): row is DbmlExampleRow => Boolean(row && typeof row === 'object' && typeof row.id === 'string' && row.values && typeof row.values === 'object'))
  : []

const cleanDefault = (value: string) => value.replace(/^['"]|['"]$/g, '')

function generatedValue(column: DbmlColumn, rowNumber: number) {
  const name = column.name.toLowerCase()
  const type = column.dataType.toLowerCase()
  if (column.defaultValue) return cleanDefault(column.defaultValue)
  if (column.increment || column.primaryKey && /int|serial|number|decimal/.test(type)) return String(rowNumber)
  if (name.includes('email')) return `person${rowNumber}@example.com`
  if (name === 'name' || name.endsWith('_name')) return `Example ${rowNumber}`
  if (name.includes('status')) return rowNumber % 2 ? 'active' : 'pending'
  if (name.endsWith('_id')) return '1'
  if (/bool/.test(type)) return rowNumber % 2 ? 'true' : 'false'
  if (/timestamp|datetime/.test(type)) return `2026-01-${String(Math.min(rowNumber, 28)).padStart(2, '0')}T09:00:00Z`
  if (/\bdate\b/.test(type)) return `2026-01-${String(Math.min(rowNumber, 28)).padStart(2, '0')}`
  if (/uuid/.test(type)) return `00000000-0000-4000-8000-${String(rowNumber).padStart(12, '0')}`
  if (/int|serial|number|decimal|numeric|float|double/.test(type)) return String(rowNumber * 10)
  return `${column.name}_${rowNumber}`
}

export function DbmlInstanceDesigner({ store, databaseId, schema, canEdit, initialTableId }: Props) {
  const revision = useStore(store.$revision)
  const tables = useMemo(() => dbmlTableNodes(store.doc.board, databaseId)
    .sort((left, right) => String(left.payload.dbmlQualifiedName).localeCompare(String(right.payload.dbmlQualifiedName))), [databaseId, revision, store])
  const [selectedTableId, setSelectedTableId] = useState(initialTableId || tables[0]?.id || '')
  const [dataMessage, setDataMessage] = useState('')

  useEffect(() => {
    if (initialTableId && tables.some((table) => table.id === initialTableId)) setSelectedTableId(initialTableId)
  }, [initialTableId, tables])

  useEffect(() => {
    if (!tables.some((table) => table.id === selectedTableId)) setSelectedTableId(tables[0]?.id || '')
  }, [selectedTableId, tables])

  const table = tables.find((candidate) => candidate.id === selectedTableId)
  const columns = Array.isArray(table?.payload.dbmlColumns) ? table.payload.dbmlColumns as DbmlColumn[] : []
  const rows = exampleRows(table?.payload.dbmlExampleRows)
  const schemaTable = schema?.tables.find((candidate) => candidate.qualifiedName === table?.payload.dbmlQualifiedName)
  const issues = schemaTable ? validateExampleRows(schemaTable, rows, schema) : []
  const issueByCell = new Map(issues.map((issue) => [`${issue.rowId}:${issue.column}`, issue.message]))

  const writeRows = (next: DbmlExampleRow[], coalesce = false) => {
    if (!canEdit || !table) return
    try { assertExampleRowLimit(next.length) }
    catch (reason) { setDataMessage((reason as Error).message); return }
    store.actions.updateDbmlExamples(table.id, next, coalesce)
  }

  const addRow = (generated: boolean) => {
    const rowNumber = rows.length + 1
    writeRows([...rows, {
      id: crypto.randomUUID(),
      values: Object.fromEntries(columns.map((column) => [column.name, generated ? generatedValue(column, rowNumber) : ''])),
    }])
  }

  const updateCell = (rowIndex: number, columnName: string, value: string) => {
    writeRows(rows.map((row, index) => index === rowIndex ? { ...row, values: { ...row.values, [columnName]: value } } : row), true)
  }

  const pasteCells = (event: ClipboardEvent<HTMLInputElement>, rowIndex: number, columnIndex: number) => {
    if (!canEdit) return
    const text = event.clipboardData.getData('text/plain')
    if (!text.includes('\t') && !text.includes('\n')) return
    event.preventDefault()
    const block = text.replace(/\r\n/g, '\n').split('\n').filter((line, index, lines) => line.length || index < lines.length - 1).map((line) => line.split('\t'))
    const next = rows.map((row) => ({ ...row, values: { ...row.values } }))
    block.forEach((cells, rowOffset) => {
      const targetIndex = rowIndex + rowOffset
      while (next.length <= targetIndex) next.push({ id: crypto.randomUUID(), values: {} })
      cells.forEach((value, cellOffset) => {
        const column = columns[columnIndex + cellOffset]
        if (column) next[targetIndex].values[column.name] = value
      })
    })
    writeRows(next)
  }

  const importRows = async (file: File) => {
    if (!schemaTable) return
    try {
      const format = file.name.toLowerCase().endsWith('.json') ? 'json' : 'csv'
      const imported = importExampleRows(await file.text(), schemaTable, format)
      writeRows(imported)
      setDataMessage(`Imported ${imported.length} example row${imported.length === 1 ? '' : 's'} from ${file.name}.`)
    } catch (reason) { setDataMessage((reason as Error).message) }
  }

  const exportRows = (format: 'csv' | 'json') => {
    if (!schemaTable) return
    const name = schemaTable.qualifiedName.replace(/[^A-Za-z0-9_.-]+/g, '_')
    downloadText(`${name}.examples.${format}`, format === 'csv' ? exampleRowsToCsv(schemaTable, rows) : exampleRowsToJson(schemaTable, rows), format === 'csv' ? 'text/csv' : 'application/json')
    setDataMessage(`Exported ${rows.length} example row${rows.length === 1 ? '' : 's'} as ${format.toUpperCase()}.`)
  }

  return <div className="dbml-instance-designer" data-testid="dbml-instance-designer">
    <aside className="dbml-instance-designer__tables" aria-label="Database tables">
      <header><span>Example data</span><strong>{tables.length} table{tables.length === 1 ? '' : 's'}</strong></header>
      {tables.map((candidate) => {
        const count = exampleRows(candidate.payload.dbmlExampleRows).length
        return <button key={candidate.id} type="button" className={candidate.id === selectedTableId ? 'active' : ''} onClick={() => setSelectedTableId(candidate.id)} data-testid={`dbml-instance-table-${candidate.id}`}>
          <span><b>{String(candidate.payload.dbmlTableName || candidate.label.text)}</b><small>{String(candidate.payload.dbmlSchemaName || 'public')}</small></span>
          <i>{count}</i>
        </button>
      })}
    </aside>

    <section className="dbml-instance-designer__workspace">
      {!table ? <div className="dbml-instance-designer__empty"><strong>No tables available</strong><span>Add a table in the DBML editor before creating example instances.</span></div> : <>
        <header className="dbml-instance-designer__header">
          <div className="dbml-instance-designer__title-actions"><div><span>Table instances</span><h3>{String(table.payload.dbmlQualifiedName || table.label.text)}</h3><small>{rows.length} example row{rows.length === 1 ? '' : 's'} · saved with this board</small></div><div><button type="button" disabled={!canEdit || !columns.length || rows.length >= MAX_DBML_EXAMPLE_ROWS_PER_TABLE} onClick={() => addRow(false)}>＋ Blank row</button><button type="button" className="primary-button" disabled={!canEdit || !columns.length || rows.length >= MAX_DBML_EXAMPLE_ROWS_PER_TABLE} onClick={() => addRow(true)} data-testid="dbml-add-example-row">＋ Example row</button></div></div>
          <div className="dbml-instance-designer__file-actions"><label className="dbml-example-file-button">Import<input type="file" accept=".csv,.json,text/csv,application/json" disabled={!canEdit || !schemaTable} onChange={(event) => { const file = event.target.files?.[0]; if (file) void importRows(file); event.target.value = '' }} /></label><label>Export<select aria-label="Export example data" defaultValue="" disabled={!schemaTable} onChange={(event) => { if (event.target.value) exportRows(event.target.value as 'csv' | 'json'); event.target.value = '' }}><option value="" disabled>Choose…</option><option value="csv">CSV</option><option value="json">JSON</option></select></label></div>
        </header>
        {schemaTable?.note && <details key={schemaTable.qualifiedName} className="dbml-instance-designer__docs">
          <summary>Details</summary>
          <p>{schemaTable.note}</p>
        </details>}
        {dataMessage && <p className="dbml-instance-designer__note" role="status">{dataMessage}</p>}
        {!!issues.length && <p className="dbml-message dbml-message--error" role="alert">{issues.length} example value{issues.length === 1 ? '' : 's'} need attention before this data is treated as valid.</p>}
        {!columns.length ? <div className="dbml-instance-designer__empty"><strong>This table has no columns</strong><span>Add columns in the DBML source before creating instances.</span></div> : !rows.length ? <div className="dbml-instance-designer__empty"><strong>No example instances yet</strong><span>Add a blank row, generate a sensible example, or paste tab-separated cells into the grid.</span><button type="button" disabled={!canEdit} onClick={() => addRow(true)}>Add the first example</button></div> : <div className="dbml-instance-grid" role="region" aria-label={`${table.label.text} example instances`}>
          <table>
            <thead><tr><th aria-label="Row number">#</th>{columns.map((column) => <th key={column.name}><span>{column.name}</span><small>{column.dataType}{column.primaryKey ? ' · PK' : column.notNull ? ' · required' : ''}</small></th>)}<th aria-label="Row actions" /></tr></thead>
            <tbody>{rows.map((row, rowIndex) => <tr key={row.id}>
              <th>{rowIndex + 1}</th>
              {columns.map((column, columnIndex) => { const issue = issueByCell.get(`${row.id}:${column.name}`); return <td key={column.name}><input className={issue ? 'invalid' : ''} aria-invalid={Boolean(issue)} title={issue || ''} aria-label={`${column.name}, example row ${rowIndex + 1}`} value={row.values[column.name] ?? ''} placeholder={column.notNull ? 'Required' : 'NULL'} readOnly={!canEdit} onPaste={(event) => pasteCells(event, rowIndex, columnIndex)} onChange={(event) => updateCell(rowIndex, column.name, event.target.value)} /></td> })}
              <td><button type="button" disabled={!canEdit || rows.length >= MAX_DBML_EXAMPLE_ROWS_PER_TABLE} aria-label={`Duplicate example row ${rowIndex + 1}`} title="Duplicate row" onClick={() => writeRows([...rows.slice(0, rowIndex + 1), { id: crypto.randomUUID(), values: { ...row.values } }, ...rows.slice(rowIndex + 1)])}>⧉</button><button type="button" className="danger" disabled={!canEdit} aria-label={`Delete example row ${rowIndex + 1}`} title="Delete row" onClick={() => writeRows(rows.filter((candidate) => candidate.id !== row.id))}>×</button></td>
            </tr>)}</tbody>
          </table>
        </div>}
        <footer><span>Design examples only — these rows do not modify a live database.</span><span>Tip: paste rows copied from a spreadsheet.</span></footer>
      </>}
    </section>
  </div>
}
