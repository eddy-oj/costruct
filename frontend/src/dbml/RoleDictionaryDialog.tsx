import { useEffect, useMemo, useState } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { DatabaseInstance, DatabaseRoleTableMapping, DatabaseTable } from '../types'

export function RoleDictionaryDialog({ instances, instanceTables, onLoadTables, onUpdate, onClose }: {
  instances: DatabaseInstance[]
  instanceTables: Record<string, { loading: boolean; tables: DatabaseTable[]; error: string }>
  onLoadTables: (instance: DatabaseInstance) => void
  onUpdate: (instance: DatabaseInstance, mappings: DatabaseRoleTableMapping[]) => Promise<DatabaseInstance>
  onClose: () => void
}) {
  const [instanceId, setInstanceId] = useState(instances[0]?.id || '')
  const [roleKind, setRoleKind] = useState<DatabaseRoleTableMapping['role_kind']>('business_role')
  const [tableName, setTableName] = useState('')
  const [displayColumn, setDisplayColumn] = useState('')
  const [query, setQuery] = useState('')
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const selectedInstance = instances.find((item) => item.id === instanceId)
  const tableState = selectedInstance ? instanceTables[selectedInstance.id] : undefined
  const selectedTable = tableState?.tables.find((table) => table.qualified_name === tableName)
  const currentMappings = selectedInstance?.role_table_mappings || []
  const configuredKeys = new Set(currentMappings.map((mapping) => `${mapping.schema_name || 'main'}:${mapping.table_name}`))
  const availableTables = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    return (tableState?.tables || []).filter((table) => (
      !configuredKeys.has(`${table.schema_name || 'main'}:${table.table_name}`)
      && (!needle || table.qualified_name.toLocaleLowerCase().includes(needle))
    ))
  }, [tableState?.tables, query, currentMappings])

  useEffect(() => {
    if (selectedInstance && !tableState) onLoadTables(selectedInstance)
  }, [selectedInstance, tableState, onLoadTables])

  const add = async () => {
    if (!selectedInstance || !selectedTable || !displayColumn) return
    setWorking(true); setError('')
    try {
      await onUpdate(selectedInstance, [...currentMappings, {
        schema_name: selectedTable.schema_name || 'main',
        table_name: selectedTable.table_name,
        role_kind: roleKind,
        display_name_column: displayColumn,
      }])
      setTableName(''); setDisplayColumn(''); setQuery('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setWorking(false)
    }
  }

  const remove = async (instance: DatabaseInstance, mapping: DatabaseRoleTableMapping) => {
    setWorking(true); setError('')
    try {
      await onUpdate(instance, (instance.role_table_mappings || []).filter((candidate) => candidate !== mapping && !(
        (candidate.schema_name || 'main') === (mapping.schema_name || 'main')
        && candidate.table_name === mapping.table_name
      )))
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setWorking(false)
    }
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !working && onClose()}>
    <section className="role-dictionary-dialog" role="dialog" aria-modal="true" aria-labelledby="role-dictionary-title">
      <header><div><span>Role Dictionary</span><h2 id="role-dictionary-title">Connect role tables</h2><p>Choose only the tables that contain reusable business or application roles. Other database tables remain unchanged.</p></div><button type="button" aria-label="Close role table setup" disabled={working} onClick={onClose}>×</button></header>
      <div className="role-dictionary-dialog__body">
        {!instances.length ? <p>No live database connections are available. Connect a database before adding a role table.</p> : <>
          <section className="role-dictionary-dialog__connect">
            <h3>Add a role table</h3>
            <div className="role-dictionary-dialog__fields">
              <label>Database connection<select value={instanceId} onChange={(event) => { setInstanceId(event.target.value); setTableName(''); setDisplayColumn('') }}>{instances.map((instance) => <option key={instance.id} value={instance.id}>{instance.name} · {instance.environment}</option>)}</select></label>
              <label>Role type<select value={roleKind} onChange={(event) => setRoleKind(event.target.value as DatabaseRoleTableMapping['role_kind'])}><option value="business_role">Business roles</option><option value="application_role">Application roles</option></select></label>
              <label>Find table<input autoFocus={shouldAutoFocusModalInput()} value={query} onChange={(event) => { setQuery(event.target.value); setTableName(''); setDisplayColumn('') }} placeholder="Search table names…" /></label>
              <label>Table<select value={tableName} disabled={!tableState || tableState.loading} onChange={(event) => { setTableName(event.target.value); setDisplayColumn('') }}><option value="">{tableState?.loading ? 'Loading tables…' : 'Select a table…'}</option>{availableTables.map((table) => <option key={table.qualified_name} value={table.qualified_name}>{table.qualified_name}</option>)}</select></label>
              <label>Role display name<select value={displayColumn} disabled={!selectedTable} onChange={(event) => setDisplayColumn(event.target.value)}><option value="">Select a column…</option>{selectedTable?.columns.map((column) => <option key={column.name} value={column.name}>{column.name}</option>)}</select></label>
            </div>
            {tableState?.error && <p className="error" role="alert">{tableState.error}</p>}
            {selectedTable && !selectedTable.primary_key.length && <p className="error" role="alert">This table has no primary key, so its rows cannot be reusable roles.</p>}
            <button className="primary-button" type="button" disabled={working || !selectedTable?.primary_key.length || !displayColumn} onClick={() => void add()}>{working ? 'Saving…' : 'Connect table'}</button>
          </section>
          <section className="role-dictionary-dialog__mappings">
            <h3>Connected role tables</h3>
            {instances.flatMap((instance) => (instance.role_table_mappings || []).map((mapping) => ({ instance, mapping }))).map(({ instance, mapping }) => <article key={`${instance.id}:${mapping.schema_name}:${mapping.table_name}`}>
              <span className={`role-table-kind role-table-kind--${mapping.role_kind}`}>{mapping.role_kind === 'business_role' ? 'BR' : 'AR'}</span>
              <div><strong>{mapping.schema_name && mapping.schema_name !== 'main' ? `${mapping.schema_name}.` : ''}{mapping.table_name}</strong><small>{instance.name} · display name: {mapping.display_name_column}</small></div>
              <button type="button" disabled={working} onClick={() => void remove(instance, mapping)}>Remove</button>
            </article>)}
            {!instances.some((instance) => instance.role_table_mappings?.length) && <p>No role tables connected yet.</p>}
          </section>
        </>}
        {error && <p className="error" role="alert">{error}</p>}
      </div>
      <footer><span>Rows are loaded only when someone browses a connected table.</span><button type="button" disabled={working} onClick={onClose}>Done</button></footer>
    </section>
  </div>
}
