import { useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import type { DbmlSchema, DbmlTable, DbmlTableGroup } from './domain'

interface Props {
  schema: DbmlSchema | null
  canEdit: boolean
  focusedTableName?: string
  onNewGroup: () => void
  onEditGroup: (group: DbmlTableGroup) => void
  onDissolveGroup: (group: DbmlTableGroup) => void
  onSource: (object: DbmlTable | DbmlTableGroup) => void
  onMetadata: (table: DbmlTable) => void
  onSharedStructure: (table: DbmlTable) => void
  sharedStructureStatus?: (table: DbmlTable) => string
  onExamples: (table: DbmlTable) => void
  onCanvas: (table: DbmlTable) => void
  onAddTable: (name: string) => void
  onAddColumn: (table: DbmlTable, name: string, dataType: string) => void
  onRemoveTable: (table: DbmlTable) => void
  onRemoveColumn: (table: DbmlTable, name: string) => void
  onSetGroup: (table: DbmlTable, group: string) => void
}

export function DbmlSchemaBrowser({ schema, canEdit, focusedTableName, ...actions }: Props) {
  const browserRef = useRef<HTMLDivElement>(null)
  const [search, setSearch] = useState('')
  const [groupFilter, setGroupFilter] = useState('')
  const [newTable, setNewTable] = useState(false)
  const [tableName, setTableName] = useState('')
  const groupsByTable = useMemo(() => new Map(schema?.tableGroups.flatMap((group) => group.tableNames.map((name) => [name, group] as const))), [schema])
  const tables = (schema?.tables || []).filter((table) => table.qualifiedName.toLowerCase().includes(search.toLowerCase())
    && (!groupFilter || (groupFilter === '__ungrouped' ? !groupsByTable.has(table.qualifiedName) : groupsByTable.get(table.qualifiedName)?.qualifiedName === groupFilter)))

  useEffect(() => {
    if (!focusedTableName) return
    setSearch('')
    setGroupFilter('')
    const timer = window.setTimeout(() => {
      const card = [...(browserRef.current?.querySelectorAll<HTMLDetailsElement>('[data-dbml-table-name]') || [])]
        .find((candidate) => candidate.dataset.dbmlTableName === focusedTableName)
      if (!card) return
      card.open = true
      card.scrollIntoView?.({ block: 'nearest' })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [focusedTableName])

  return <div ref={browserRef} className="dbml-browser dbml-scroll-view">
    <header className="dbml-view-heading"><div><h3>Tables &amp; groups</h3><p>Tables organise your data. Open a table to explore its fields.</p></div>
      {canEdit && <button type="button" onClick={() => setNewTable((current) => !current)} aria-expanded={newTable}>Add table</button>}
    </header>
    {newTable && <form className="dbml-inline-form" onSubmit={(event) => { event.preventDefault(); if (tableName.trim()) { actions.onAddTable(tableName.trim()); setNewTable(false); setTableName('') } }}>
      <label>Table name<input value={tableName} onChange={(event) => setTableName(event.target.value)} placeholder="e.g. invoices" required /></label>
      <button type="button" onClick={() => setNewTable(false)}>Cancel</button><button type="submit" className="primary-button" disabled={!tableName.trim()}>Create table</button>
    </form>}
    <div className="dbml-browse-controls">
      <label>Find a table<input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search table names…" /></label>
      <label>Group<select value={groupFilter} onChange={(event) => setGroupFilter(event.target.value)}><option value="">All tables</option><option value="__ungrouped">Without a group</option>{schema?.tableGroups.map((group) => <option key={group.qualifiedName} value={group.qualifiedName}>{group.name}</option>)}</select></label>
    </div>
    <details className="dbml-secondary-section dbml-groups-section"><summary><span className="dbml-disclosure" aria-hidden="true">›</span><strong>Table groups</strong><span className="dbml-table-count">{schema?.tableGroups.length || 0}</span></summary><div>
      <div className="dbml-section-intro"><p>Groups keep related tables together on the canvas.</p>{canEdit && <button type="button" onClick={actions.onNewGroup}>New group</button>}</div>
      {schema?.tableGroups.map((group) => <section className="dbml-group-card" key={group.qualifiedName} style={{ '--dbml-group-color': group.color || '#a78bfa' } as CSSProperties}>
        <header><strong>{group.name}</strong><span>{group.tableNames.length} tables</span></header><p>{group.note || 'A collection of related tables.'}</p>
        {!group.tableNames.length && <p>Empty group — add tables here or drag them into the group on the canvas.</p>}
        <div className="dbml-action-row"><button type="button" onClick={() => { setGroupFilter(group.qualifiedName); setSearch(''); browserRef.current?.scrollTo({ top: 0, behavior: 'smooth' }) }}>Browse tables</button><button type="button" onClick={() => actions.onSource(group)}>View DBML</button>{canEdit && <details className="dbml-action-menu"><summary>Group actions</summary><div><button type="button" onClick={() => actions.onEditGroup(group)}>Edit group</button><button type="button" onClick={() => actions.onDissolveGroup(group)}>Dissolve group</button></div></details>}</div>
      </section>)}
    </div></details>
    <section className="dbml-table-list" aria-label="Database tables">
      <div className="dbml-section-caption"><span>{tables.length} of {schema?.tables.length || 0} tables</span><span>{schema?.relationships.length || 0} relationship{schema?.relationships.length === 1 ? '' : 's'}</span></div>
      {tables.map((table) => <details className={`dbml-table-card${table.qualifiedName === focusedTableName ? ' is-context' : ''}`} data-dbml-table-name={table.qualifiedName} key={table.qualifiedName}>
        <summary><span className="dbml-disclosure" aria-hidden="true">›</span><span className="dbml-table-identity"><strong>{table.qualifiedName}</strong><span>{groupsByTable.get(table.qualifiedName)?.name || 'No group'}{actions.sharedStructureStatus?.(table) ? ` · ${actions.sharedStructureStatus(table)}` : ''}</span></span><span className="dbml-table-count">{table.columns.length} fields</span></summary>
        <div className="dbml-table-body">
          {table.note && <p>{table.note}</p>}
          <div className="dbml-action-row"><button type="button" onClick={() => actions.onMetadata(table)}>Table metadata</button><button type="button" onClick={() => actions.onSharedStructure(table)}>Shared structure</button><button type="button" onClick={() => actions.onCanvas(table)}>Show on canvas</button><button type="button" onClick={() => actions.onExamples(table)}>View examples</button><button type="button" onClick={() => actions.onSource(table)}>View DBML</button></div>
          <div className="dbml-fields-scroll"><table className="dbml-fields-table"><thead><tr><th scope="col">Field</th><th scope="col">Data type</th><th scope="col">Rules</th></tr></thead><tbody>{table.columns.map((column) => <tr key={`${column.sourcePartialName}:${column.name}`}><th scope="row">{column.name}{column.note && <span className="dbml-field-description">{column.note}</span>}</th><td><code>{column.dataType}</code></td><td>{[column.primaryKey ? 'Primary key' : '', column.notNull ? 'Required' : '', column.unique ? 'Unique' : '', column.sourcePartialName ? `From ${column.sourcePartialName}` : ''].filter(Boolean).join(' · ') || '—'}</td></tr>)}</tbody></table></div>
          {canEdit && <details className="dbml-secondary-section"><summary><span className="dbml-disclosure" aria-hidden="true">›</span>Edit table</summary><div className="dbml-edit-table">
            <p>Changes are added to your DBML draft for review before they update the canvas.</p>
            <AddColumnForm onAdd={(name, type) => actions.onAddColumn(table, name, type)} />
            <label>Move to group<select aria-label={`Table group for ${table.qualifiedName}`} value={groupsByTable.get(table.qualifiedName)?.qualifiedName || ''} onChange={(event) => actions.onSetGroup(table, event.target.value)}><option value="">No group</option>{schema?.tableGroups.map((group) => <option key={group.qualifiedName} value={group.qualifiedName}>{group.name}</option>)}</select></label>
            <details className="dbml-secondary-section"><summary><span className="dbml-disclosure" aria-hidden="true">›</span>Remove fields or table</summary><div className="dbml-remove-fields">{table.columns.filter((column) => !column.sourcePartialName).map((column) => <div key={column.name}><span>{column.name}</span><button type="button" aria-label={`Remove ${table.qualifiedName}.${column.name}`} onClick={() => actions.onRemoveColumn(table, column.name)}>Remove field</button></div>)}<button type="button" className="danger" onClick={() => actions.onRemoveTable(table)}>Remove table</button></div></details>
          </div></details>}
        </div>
      </details>)}
      {!tables.length && <p className="dbml-empty-state">{schema?.tables.length ? 'No tables match your search. Try another name or group.' : 'No tables yet. Add a table to start describing your data.'}</p>}
    </section>
    {!!(schema?.enums.length || schema?.tablePartials.length) && <details className="dbml-secondary-section"><summary><span className="dbml-disclosure" aria-hidden="true">›</span>Reusable definitions</summary><div><p>Allowed value lists and shared field definitions used by these tables.</p>{schema.enums.map((item) => <p key={item.qualifiedName}><strong>{item.qualifiedName}</strong> · {item.values.map((value) => value.name).join(', ')}</p>)}{schema.tablePartials.map((item) => <p key={item.name}><strong>{item.name}</strong> · {item.columns.map((column) => column.name).join(', ')}</p>)}</div></details>}
  </div>
}

function AddColumnForm({ onAdd }: { onAdd: (name: string, type: string) => void }) {
  const [name, setName] = useState('')
  const [type, setType] = useState('varchar')
  const typesId = useId()
  return <form className="dbml-inline-form" onSubmit={(event) => { event.preventDefault(); if (name.trim() && type.trim()) onAdd(name.trim(), type.trim()) }}><label>New field name<input value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. invoice_date" required /></label><label>Data type<input value={type} onChange={(event) => setType(event.target.value)} list={typesId} required /><datalist id={typesId}><option value="varchar" /><option value="integer" /><option value="uuid" /><option value="date" /><option value="timestamp" /><option value="boolean" /><option value="decimal" /></datalist></label><button type="submit" disabled={!name.trim() || !type.trim()}>Add field</button></form>
}
