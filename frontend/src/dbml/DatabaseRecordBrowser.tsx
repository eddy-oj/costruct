import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { DatabaseInstance, DatabaseRecordPage, DatabaseTable, ModelObject } from '../types'

const displayValue = (value: unknown) => value == null ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value)

export function DatabaseRecordBrowser({
  projectId,
  instance,
  table,
  modelTable,
  mode = 'create',
  onClose,
  onCreated,
}: {
  projectId: string
  instance: DatabaseInstance
  table: DatabaseTable
  modelTable?: ModelObject
  mode?: 'create' | 'replace' | 'select'
  onClose: () => void
  onCreated: (items: ModelObject[]) => void
}) {
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<DatabaseRecordPage | null>(null)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [loading, setLoading] = useState(true)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const roleMapping = (instance.role_table_mappings || []).find((mapping) => (
    (mapping.schema_name || 'main') === (table.schema_name || 'main')
    && mapping.table_name === table.table_name
  ))
  useEffect(() => {
    let cancelled = false
    setLoading(true)
    const timer = window.setTimeout(() => {
      void api.databaseRecords(projectId, instance.id, table, query, offset).then((result) => {
        if (cancelled) return
        setPage(result); setSelected(new Set()); setError('')
      }).catch((reason: Error) => { if (!cancelled) setError(reason.message) }).finally(() => { if (!cancelled) setLoading(false) })
    }, query ? 250 : 0)
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [projectId, instance.id, table.schema_name, table.table_name, query, offset])
  const selectedRows = useMemo(() => page ? [...selected].sort((a, b) => a - b).map((index) => page.rows[index]).filter(Boolean) : [], [page, selected])
  const canLink = Boolean(selectedRows.length && page?.primary_key.length)
  const toggleSelected = (index: number) => setSelected((current) => {
    if (mode !== 'create') return new Set([index])
    const next = new Set(current)
    next.has(index) ? next.delete(index) : next.add(index)
    return next
  })
  const create = async () => {
    if (!page || !canLink) return
    setWorking(true)
    try {
      const items = await Promise.all(selectedRows.map((row) => {
        const primaryKey = Object.fromEntries(page.primary_key.map((key) => [key, row[key]]))
        const keyLabel = Object.values(primaryKey).map(displayValue).join(' · ')
        const roleName = roleMapping ? displayValue(row[roleMapping.display_name_column]) : ''
        return api.createLinkedRecord(projectId, instance.id, {
          schema_name: table.schema_name,
          table_name: table.table_name,
          primary_key: primaryKey,
          snapshot: row,
          display_name: roleMapping ? roleName : `${table.table_name} ${keyLabel}`.trim(),
          model_table_model_object_id: modelTable?.id || null,
          role_kind: roleMapping?.role_kind || null,
        })
      }))
      onCreated(items)
    } catch (reason) {
      setError((reason as Error).message); setWorking(false)
    }
  }
  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section className="database-record-browser" role="dialog" aria-modal="true" aria-labelledby="record-browser-title">
      <header><div><span>{roleMapping ? roleMapping.role_kind === 'business_role' ? 'Business role table' : 'Application role table' : `${instance.environment} instance`}</span><h2 id="record-browser-title">{mode === 'replace' ? 'Change database record' : mode === 'select' ? 'Select database record' : `Browse ${table.qualified_name}`}</h2><p>{instance.name} · {mode === 'replace' ? 'Select the replacement record. Existing canvas connections will be preserved.' : mode === 'select' ? 'Select one record to link to the BPMN lane.' : roleMapping ? 'Select rows to save as reusable roles in the Model Explorer.' : 'Select one or more database records to place on the canvas.'}</p></div><button type="button" aria-label="Close record browser" onClick={onClose}>×</button></header>
      <div className="database-record-browser__toolbar"><label>Search records<input autoFocus={shouldAutoFocusModalInput()} value={query} onChange={(event) => { setQuery(event.target.value); setOffset(0) }} placeholder="Search across available columns…" /></label><span>{page ? `${page.total} record${page.total === 1 ? '' : 's'}` : ''}</span></div>
      <div className="database-record-browser__grid-wrap">
        {loading && <p className="database-record-browser__state">Loading records…</p>}
        {error && <p className="database-record-browser__state database-record-browser__state--error">{error}</p>}
        {!loading && !error && page && <table><thead><tr><th className="database-record-browser__select-column">Select</th>{page.columns.map((column) => <th key={column.name}>{column.primary_key && <i title="Primary key">⌘</i>}{column.name}<small>{column.data_type}</small></th>)}</tr></thead><tbody>
          {page.rows.map((candidate, index) => <tr key={index} className={selected.has(index) ? 'selected' : ''} onClick={() => toggleSelected(index)} tabIndex={0} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggleSelected(index) } }}><td className="database-record-browser__select-column"><input type={mode === 'create' ? 'checkbox' : 'radio'} aria-label={`Select record ${index + 1}`} checked={selected.has(index)} readOnly tabIndex={-1} /></td>{page.columns.map((column) => <td key={column.name} title={displayValue(candidate[column.name])}>{displayValue(candidate[column.name])}</td>)}</tr>)}
        </tbody></table>}
        {!loading && !error && page && !page.rows.length && <p className="database-record-browser__state">No records match this search.</p>}
      </div>
      <div className="database-record-browser__pagination"><button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>← Previous</button><span>{page?.total ? `${offset + 1}–${Math.min(offset + 50, page.total)} of ${page.total}` : 'No results'}</span><button type="button" disabled={!page || offset + 50 >= page.total} onClick={() => setOffset(offset + 50)}>Next →</button></div>
      {!page?.primary_key.length && page && <p className="database-record-browser__warning">This table has no primary key, so records can be previewed but not linked reliably.</p>}
      <footer><span>{selectedRows.length ? `${selectedRows.length} record${selectedRows.length === 1 ? '' : 's'} selected` : mode === 'replace' ? 'Select the replacement record.' : mode === 'select' ? 'Select one record.' : 'Select one or more records.'}</span><div><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" type="button" disabled={!canLink || working} onClick={() => void create()}>{working ? (mode === 'replace' ? 'Changing…' : mode === 'select' ? 'Selecting…' : roleMapping ? 'Saving roles…' : 'Adding…') : mode === 'replace' ? 'Change record' : mode === 'select' ? 'Select record' : roleMapping ? selectedRows.length > 1 ? `Save ${selectedRows.length} roles` : 'Save role' : selectedRows.length > 1 ? `Add ${selectedRows.length} to canvas` : 'Add to canvas'}</button></div></footer>
    </section>
  </div>
}
