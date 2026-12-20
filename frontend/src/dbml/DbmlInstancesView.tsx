import { useEffect, useMemo, useState } from 'react'
import { api, type DatabaseDbmlImport } from '../api'
import type { DatabaseInstance, DatabaseTable } from '../types'
import type { CanvasStore } from '../canvas/engine/store'
import type { DbmlSchema } from './domain'
import { DbmlInstanceDesigner } from './DbmlInstanceDesigner'
import { DatabaseInstanceDialog } from './DatabaseInstanceDialog'

interface Props {
  store: CanvasStore
  projectId: string
  databaseId: string
  databaseModelObjectId?: string | null
  schema: DbmlSchema | null
  canEdit: boolean
  initialTableId?: string
  onImportLiveDbml: (content: string, report: DatabaseDbmlImport) => void
}

export function DbmlInstancesView({ store, projectId, databaseId, databaseModelObjectId, schema, canEdit, initialTableId, onImportLiveDbml }: Props) {
  const [modeOverride, setModeOverride] = useState<'live' | 'examples' | null>(null)
  const [instances, setInstances] = useState<DatabaseInstance[]>([])
  const [instanceId, setInstanceId] = useState('')
  const [tables, setTables] = useState<DatabaseTable[]>([])
  const [loading, setLoading] = useState(true)
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState('')
  const [report, setReport] = useState<DatabaseDbmlImport | null>(null)
  const [editingInstance, setEditingInstance] = useState<DatabaseInstance | null>(null)
  const selected = useMemo(() => instances.find((instance) => instance.id === instanceId), [instanceId, instances])
  const mode: 'live' | 'examples' = modeOverride || (instances.length ? 'live' : 'examples')

  useEffect(() => { setModeOverride(null) }, [databaseId, databaseModelObjectId])

  useEffect(() => {
    let cancelled = false
    setLoading(true); setError('')
    void api.databaseInstances(projectId).then((rows) => {
      if (cancelled) return
      const relevant = rows.filter((instance) => !databaseModelObjectId || instance.database_model_object_id === databaseModelObjectId)
      setInstances(relevant)
      setInstanceId((current) => relevant.some((instance) => instance.id === current) ? current : relevant[0]?.id || '')
    }).catch((reason: Error) => { if (!cancelled) setError(reason.message) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [databaseModelObjectId, projectId])

  const refresh = async () => {
    if (!instanceId) return
    setLoading(true); setError(''); setReport(null)
    try { setTables((await api.databaseInstanceTables(projectId, instanceId)).tables) }
    catch (reason) { setTables([]); setError((reason as Error).message) }
    finally { setLoading(false) }
  }

  useEffect(() => { if (mode === 'live' && instanceId) void refresh() }, [instanceId, mode])

  const importSchema = async () => {
    if (!instanceId) return
    setImporting(true); setError('')
    try {
      const next = await api.databaseInstanceDbml(projectId, instanceId)
      setReport(next)
      onImportLiveDbml(next.content, next)
    } catch (reason) { setError((reason as Error).message) }
    finally { setImporting(false) }
  }

  return <div className="dbml-instances-view">
    <header className="dbml-instances-view__heading"><div><strong>Instances</strong><span>{mode === 'live' ? 'Read-only connected database schema' : 'Designed example records'}</span></div><div className="dbml-instances-view__actions"><button type="button" className={mode === 'live' ? 'active' : ''} disabled={!instances.length} onClick={() => setModeOverride('live')}>Live database{instances.length ? ` ${instances.length}` : ''}</button><button type="button" className={mode === 'examples' ? 'active' : ''} onClick={() => setModeOverride('examples')}>Example data</button>{mode === 'live' && <><button type="button" disabled={!instanceId || loading} onClick={() => void refresh()}>Refresh</button><button type="button" disabled={!canEdit || !selected} onClick={() => selected && setEditingInstance(selected)}>Edit connection</button><button type="button" className="primary-button" disabled={!canEdit || !instanceId || importing} onClick={() => void importSchema()}>{importing ? 'Importing…' : 'Import schema to draft'}</button></>}</div></header>
    {mode === 'examples' ? <DbmlInstanceDesigner store={store} databaseId={databaseId} schema={schema} canEdit={canEdit} initialTableId={initialTableId} /> : <div className="dbml-live-instance">
      <label>Connected instance<select aria-label="Connected database instance" value={instanceId} onChange={(event) => setInstanceId(event.target.value)}>{instances.map((instance) => <option value={instance.id} key={instance.id}>{instance.name} · {instance.environment} · {instance.engine}</option>)}</select></label>
      {selected && <dl className="dbml-live-instance__summary"><div><dt>Status</dt><dd className={`is-${selected.status}`}>{selected.status.replace('_', ' ')}</dd></div><div><dt>Location</dt><dd>{selected.location}</dd></div><div><dt>Database</dt><dd>{selected.database_name}</dd></div><div><dt>Tables</dt><dd>{tables.length}</dd></div></dl>}
      {loading && <p className="dbml-live-instance__empty">Reading the live schema…</p>}
      {!loading && !tables.length && !error && <p className="dbml-live-instance__empty">No tables were returned by this connection.</p>}
      {!!tables.length && <div className="dbml-live-instance__tables">{tables.map((table) => <details key={table.qualified_name}><summary><strong>{table.qualified_name}</strong><small>{table.columns.length} columns · {table.primary_key.length ? `PK ${table.primary_key.join(', ')}` : 'no primary key'}</small></summary>{table.columns.map((column) => <div key={column.name}><span>{column.primary_key ? '◆' : '·'}</span><strong>{column.name}</strong><code>{column.data_type}</code><small>{column.nullable ? 'nullable' : 'required'}</small></div>)}</details>)}</div>}
      {report && <section className="dbml-live-import-report" role="status"><header><strong>{report.table_count} tables imported to the draft</strong><span>Review before applying to the canvas.</span></header><details open><summary>Captured capabilities</summary><p>{report.capabilities.map((capability) => capability.replaceAll('_', ' ')).join(' · ')}</p></details><details><summary>Limitations and review notes</summary><ul>{report.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}</ul></details></section>}
      {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
    </div>}
    {editingInstance && <DatabaseInstanceDialog
      projectId={projectId}
      databases={[]}
      editingInstance={editingInstance}
      onClose={() => setEditingInstance(null)}
      onCreated={() => undefined}
      onUpdated={(instance) => {
        setInstances((current) => current.map((candidate) => candidate.id === instance.id ? instance : candidate))
        setEditingInstance(null)
        void refresh()
      }}
    />}
  </div>
}
