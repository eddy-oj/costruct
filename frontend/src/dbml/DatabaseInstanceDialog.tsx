import { FormEvent, useEffect, useMemo, useState } from 'react'
import { api, type DatabaseDbmlImport } from '../api'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { DatabaseConnectionConfig, DatabaseEngine, DatabaseEnvironment, DatabaseInstance, ModelObject } from '../types'
import { parseDbml } from './domain'
import './DatabaseInstanceDialog.css'

const ENGINES: Array<{ value: DatabaseEngine; label: string; port: number | null }> = [
  { value: 'postgresql', label: 'PostgreSQL', port: 5432 },
  { value: 'mysql', label: 'MySQL', port: 3306 },
  { value: 'sqlserver', label: 'SQL Server', port: 1433 },
  { value: 'sqlite', label: 'SQLite', port: null },
]

const DIALECTS: Record<DatabaseEngine, string> = {
  postgresql: 'postgres',
  mysql: 'mysql',
  sqlserver: 'mssql',
  sqlite: 'sqlite',
}

const initialConfig = (engine: DatabaseEngine): DatabaseConnectionConfig => ({
  host: 'localhost',
  port: ENGINES.find((candidate) => candidate.value === engine)?.port || null,
  database: '',
  username: '',
  password: '',
  ssl: engine !== 'sqlite',
  file_path: '',
  driver: 'ODBC Driver 18 for SQL Server',
  trust_server_certificate: false,
})

export interface LiveDatabaseImportValue {
  name: string
  dialect: string
  content: string
  report: DatabaseDbmlImport
  instance: {
    name: string
    environment: DatabaseEnvironment
    engine: DatabaseEngine
    config: DatabaseConnectionConfig
  }
}

export function DatabaseInstanceDialog({
  projectId,
  databases,
  initialDatabaseId,
  onClose,
  onCreated,
  onImport,
  editingInstance,
  onUpdated,
}: {
  projectId: string
  databases: ModelObject[]
  initialDatabaseId?: string
  onClose: () => void
  onCreated: (instance: DatabaseInstance) => void
  onImport?: (value: LiveDatabaseImportValue) => void
  editingInstance?: DatabaseInstance
  onUpdated?: (instance: DatabaseInstance) => void
}) {
  const canImport = Boolean(onImport)
  const [workflow, setWorkflow] = useState<'import' | 'attach'>(() => initialDatabaseId || !canImport ? 'attach' : 'import')
  const [databaseId, setDatabaseId] = useState(initialDatabaseId || databases[0]?.id || '')
  const [modelName, setModelName] = useState('Imported database')
  const [name, setName] = useState(editingInstance?.name || 'Local development')
  const [environment, setEnvironment] = useState<DatabaseEnvironment>(editingInstance?.environment || 'local')
  const [engine, setEngine] = useState<DatabaseEngine>(editingInstance?.engine || 'postgresql')
  const [config, setConfig] = useState<DatabaseConnectionConfig>(() => initialConfig(editingInstance?.engine || 'postgresql'))
  const [recordBrowsingEnabled, setRecordBrowsingEnabled] = useState(Boolean(editingInstance?.record_browsing_enabled))
  const [recordBrowsingPolicy, setRecordBrowsingPolicy] = useState(() => JSON.stringify(editingInstance?.record_browsing_policy || {}, null, 2))
  const [allowedEngines, setAllowedEngines] = useState<DatabaseEngine[]>(() => ENGINES.map((candidate) => candidate.value))
  const [loadingConfig, setLoadingConfig] = useState(Boolean(editingInstance))
  const [preview, setPreview] = useState<DatabaseDbmlImport | null>(null)
  const [availableTables, setAvailableTables] = useState<string[]>([])
  const [selectedTables, setSelectedTables] = useState<string[]>([])
  const [testing, setTesting] = useState(false)
  const [inspecting, setInspecting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null)
  const connectionValid = useMemo(
    () => Boolean(name.trim() && (engine === 'sqlite' ? config.file_path.trim() : config.database.trim())),
    [name, engine, config],
  )
  const valid = !editingInstance && workflow === 'import'
    ? Boolean(canImport && modelName.trim() && connectionValid)
    : Boolean((editingInstance || databaseId) && connectionValid)
  const selectionDirty = Boolean(preview && (
    preview.selected_tables.length !== selectedTables.length
    || preview.selected_tables.some((table) => !selectedTables.includes(table))
  ))

  useEffect(() => {
    let active = true
    void api.databaseInstanceCapabilities(projectId).then((result) => {
      if (!active || !result.allowed_engines.length) return
      setAllowedEngines(result.allowed_engines)
      setEngine((current) => {
        if (result.allowed_engines.includes(current)) return current
        const next = result.allowed_engines[0]
        setConfig(initialConfig(next))
        return next
      })
    }).catch(() => undefined)
    return () => { active = false }
  }, [projectId])

  useEffect(() => {
    if (!editingInstance) return
    let active = true
    setLoadingConfig(true)
    void api.databaseInstanceConfig(projectId, editingInstance.id).then((result) => {
      if (!active) return
      setEngine(result.engine)
      setConfig(result.config)
      setRecordBrowsingEnabled(Boolean(result.record_browsing_enabled))
      setRecordBrowsingPolicy(JSON.stringify(result.record_browsing_policy || {}, null, 2))
    }).catch((error: Error) => {
      if (active) setNotice({ tone: 'danger', text: error.message })
    }).finally(() => { if (active) setLoadingConfig(false) })
    return () => { active = false }
  }, [editingInstance, projectId])

  const invalidatePreview = () => {
    setPreview(null)
    setAvailableTables([])
    setSelectedTables([])
    setNotice(null)
  }
  const updateConfig = (patch: Partial<DatabaseConnectionConfig>) => {
    setConfig((current) => ({ ...current, ...patch }))
    invalidatePreview()
  }
  const changeEngine = (value: DatabaseEngine) => {
    setEngine(value)
    setConfig(initialConfig(value))
    invalidatePreview()
  }
  const changeWorkflow = (value: 'import' | 'attach') => {
    setWorkflow(value)
    setNotice(null)
  }
  const test = async () => {
    setTesting(true)
    setNotice(null)
    try {
      const result = await api.testDatabaseInstance(projectId, { engine, config })
      setNotice({ tone: 'success', text: result.message })
    } catch (error) {
      setNotice({ tone: 'danger', text: (error as Error).message })
    } finally {
      setTesting(false)
    }
  }
  const inspectSchema = async () => {
    if (!valid || workflow !== 'import') return
    setInspecting(true)
    setPreview(null)
    setNotice(null)
    try {
      const result = await api.previewDatabaseImport(projectId, {
        engine,
        config,
        model_name: modelName.trim(),
        ...(availableTables.length ? { selected_tables: selectedTables } : {}),
      })
      setPreview(result)
      setAvailableTables(result.available_tables)
      setSelectedTables(result.selected_tables)
      setNotice({ tone: 'success', text: `Connected and generated DBML for ${result.table_count} table${result.table_count === 1 ? '' : 's'}. Review it below before placing the model.` })
    } catch (error) {
      setNotice({ tone: 'danger', text: (error as Error).message })
    } finally {
      setInspecting(false)
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!valid) return
    setSaving(true)
    setNotice(null)
    try {
      let browsingPolicy: Record<string, string[]> = {}
      try {
        browsingPolicy = JSON.parse(recordBrowsingPolicy || '{}') as Record<string, string[]>
        if (!browsingPolicy || Array.isArray(browsingPolicy) || typeof browsingPolicy !== 'object' || Object.values(browsingPolicy).some((columns) => !Array.isArray(columns) || columns.some((column) => typeof column !== 'string'))) throw new Error()
      } catch {
        setNotice({ tone: 'danger', text: 'Record browsing policy must be a JSON object mapping table names to approved column-name arrays.' })
        setSaving(false)
        return
      }
      if (editingInstance) {
        const instance = await api.patchDatabaseInstance(projectId, editingInstance.id, {
          name: name.trim(), environment, engine, config,
          record_browsing_enabled: recordBrowsingEnabled,
          record_browsing_policy: browsingPolicy,
        })
        onUpdated?.(instance)
        return
      }
      if (workflow === 'import') {
        if (!preview || !onImport) return setSaving(false)
        await parseDbml(preview.content)
        onImport({
          name: modelName.trim(),
          dialect: DIALECTS[engine],
          content: preview.content,
          report: preview,
          instance: { name: name.trim(), environment, engine, config: { ...config } },
        })
        return
      }
      const instance = await api.createDatabaseInstance(projectId, {
        database_model_object_id: databaseId,
        name: name.trim(),
        environment,
        engine,
        config,
        record_browsing_enabled: recordBrowsingEnabled,
        record_browsing_policy: browsingPolicy,
      })
      onCreated(instance)
    } catch (error) {
      setNotice({ tone: 'danger', text: (error as Error).message })
      setSaving(false)
    }
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <form className="database-instance-dialog" role="dialog" aria-modal="true" aria-labelledby="database-instance-title" onSubmit={(event) => void submit(event)}>
      <header>
        <div><span>Database instance</span><h2 id="database-instance-title">{editingInstance ? 'Edit live database connection' : 'Connect a live database'}</h2><p>{editingInstance ? 'Update and re-test the existing connection without changing its identity or linked records.' : workflow === 'import' ? 'Inspect its schema, review the generated model, then place and connect it.' : 'Attach a read-only live database to its canonical model.'}</p></div>
        <button type="button" aria-label="Close database connection" onClick={onClose}>×</button>
      </header>
      <div className="database-instance-dialog__body">
        {!editingInstance && canImport && Boolean(databases.length) && <label>Connection workflow<select aria-label="Connection workflow" value={workflow} onChange={(event) => changeWorkflow(event.target.value as 'import' | 'attach')}>
          <option value="import">Import a new model from this database</option>
          <option value="attach">Attach to an existing model</option>
        </select></label>}
        {!editingInstance && workflow === 'import' ? <label>Model name<input autoFocus={shouldAutoFocusModalInput()} value={modelName} onChange={(event) => { setModelName(event.target.value); invalidatePreview() }} placeholder="e.g. Orders database" required /></label> : !editingInstance ? <div className="database-instance-dialog__row">
          <label>Database model<select value={databaseId} onChange={(event) => setDatabaseId(event.target.value)} required>
            {databases.map((database) => <option key={database.id} value={database.id}>{database.name}</option>)}
          </select></label>
          <label>Environment<select value={environment} onChange={(event) => setEnvironment(event.target.value as DatabaseEnvironment)}>
            <option value="local">Local</option><option value="development">Development</option><option value="test">Test</option><option value="staging">Staging</option><option value="production">Production</option>
          </select></label>
        </div> : null}
        {(editingInstance || workflow === 'import') && <label>Environment<select value={environment} onChange={(event) => setEnvironment(event.target.value as DatabaseEnvironment)}>
          <option value="local">Local</option><option value="development">Development</option><option value="test">Test</option><option value="staging">Staging</option><option value="production">Production</option>
        </select></label>}
        <label>Instance name<input value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Local development" required /></label>
        <label>Database type<select value={engine} disabled={loadingConfig} onChange={(event) => changeEngine(event.target.value as DatabaseEngine)}>
          {ENGINES.filter((candidate) => allowedEngines.includes(candidate.value)).map((candidate) => <option key={candidate.value} value={candidate.value}>{candidate.label}</option>)}
        </select></label>
        {engine === 'sqlite' ? <label>Database file path<input value={config.file_path} onChange={(event) => updateConfig({ file_path: event.target.value })} placeholder="/absolute/path/to/database.sqlite" required /></label> : <>
          <div className="database-instance-dialog__row database-instance-dialog__row--host">
            <label>Host<input value={config.host} onChange={(event) => updateConfig({ host: event.target.value })} required /></label>
            <label>Port<input type="number" min="1" max="65535" value={config.port || ''} onChange={(event) => updateConfig({ port: Number(event.target.value) || null })} required /></label>
          </div>
          <label>Database name<input value={config.database} onChange={(event) => updateConfig({ database: event.target.value })} required /></label>
          <div className="database-instance-dialog__row">
            <label>Username<input autoComplete="username" value={config.username} onChange={(event) => updateConfig({ username: event.target.value })} /></label>
            <label>Password<input type="password" autoComplete="new-password" value={config.password} onChange={(event) => updateConfig({ password: event.target.value })} /></label>
          </div>
          {engine === 'sqlserver' && <label>ODBC driver<input value={config.driver} onChange={(event) => updateConfig({ driver: event.target.value })} /><small>Microsoft ODBC Driver 18 is recommended.</small></label>}
          <div className="database-instance-dialog__checks">
            <label><input type="checkbox" checked={config.ssl} onChange={(event) => updateConfig({ ssl: event.target.checked })} /> Encrypt connection</label>
            {engine === 'sqlserver' && <label><input type="checkbox" checked={config.trust_server_certificate} onChange={(event) => updateConfig({ trust_server_certificate: event.target.checked })} /> Trust server certificate</label>}
          </div>
        </>}
        <p className="database-instance-dialog__security">Credentials are encrypted at rest only after you place the model. Inspection and browsing use read-only queries; use a database account with read-only permissions.</p>
        {(editingInstance || workflow === 'attach') && <fieldset className="database-instance-dialog__tables">
          <legend>Live record access</legend>
          <label><input type="checkbox" checked={recordBrowsingEnabled} onChange={(event) => setRecordBrowsingEnabled(event.target.checked)} /> Allow project administrators to browse approved columns</label>
          <label>Approved tables and columns (JSON)<textarea aria-label="Approved database record columns" value={recordBrowsingPolicy} onChange={(event) => setRecordBrowsingPolicy(event.target.value)} spellCheck={false} placeholder={'{"users": ["id", "display_name"]}'} /></label>
          <small>Record browsing remains disabled for viewers and editors. An omitted table or column cannot be read.</small>
        </fieldset>}
        {notice && <p className={`database-instance-dialog__notice database-instance-dialog__notice--${notice.tone}`} role="status">{notice.text}</p>}
        {workflow === 'import' && preview && <section className="database-instance-dialog__preview">
          <header><div><strong>Generated DBML</strong><span>{preview.table_count} table{preview.table_count === 1 ? '' : 's'} found</span></div><small>Editable before placement</small></header>
          <textarea aria-label="Generated DBML preview" value={preview.content} onChange={(event) => setPreview({ ...preview, content: event.target.value })} spellCheck={false} />
          {!!availableTables.length && <fieldset className="database-instance-dialog__tables"><legend>Tables to import</legend><div><button type="button" onClick={() => setSelectedTables([...availableTables])}>Select all</button><button type="button" onClick={() => setSelectedTables([])}>Select none</button><span>{selectedTables.length} of {availableTables.length} selected</span></div><div>{availableTables.map((table) => <label key={table}><input type="checkbox" checked={selectedTables.includes(table)} onChange={(event) => setSelectedTables((current) => event.target.checked ? [...current, table] : current.filter((value) => value !== table))} />{table}</label>)}</div>{selectionDirty && <small>Update the generated model to apply this table selection.</small>}</fieldset>}
          <details><summary>Captured schema features</summary><p>{preview.capabilities.map((item) => item.replaceAll('_', ' ')).join(' · ')}</p></details>
          <details><summary>Review limitations</summary><ul>{preview.limitations.map((item) => <li key={item}>{item}</li>)}</ul></details>
        </section>}
      </div>
      <footer>
        <button type="button" onClick={onClose}>Cancel</button>
        <button type="button" disabled={!connectionValid || testing || inspecting || saving || loadingConfig} onClick={() => void test()}>{testing ? 'Testing…' : 'Test connection'}</button>
        {!editingInstance && workflow === 'import' && <button type="button" disabled={!valid || testing || inspecting || saving || (availableTables.length > 0 && selectedTables.length === 0)} onClick={() => void inspectSchema()}>{inspecting ? 'Inspecting…' : selectionDirty ? 'Update selected model' : preview ? 'Inspect again' : 'Inspect schema'}</button>}
        <button className="primary-button" disabled={!valid || saving || loadingConfig || (!editingInstance && workflow === 'import' && (!preview || selectionDirty))}>{saving ? (editingInstance ? 'Saving…' : workflow === 'import' ? 'Preparing…' : 'Connecting…') : editingInstance ? 'Save connection' : workflow === 'import' ? 'Choose placement' : 'Save instance'}</button>
      </footer>
    </form>
  </div>
}
