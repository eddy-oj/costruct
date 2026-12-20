import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { api } from '../api'
import { sharedStructureApi } from './sharedStructureApi'
import type { ModelObject } from '../types'
import { contractForTable, type SharedDataRole, type SharedStructureAudit, type SharedStructureContract, type SharedStructureMode, type SharedStructureSetupReview, type SharedStructureSetupTarget } from './sharedStructure'
import './DbmlSharedStructureDialog.css'

const roles: Array<[SharedDataRole, string]> = [
  ['unspecified', 'Not specified'],
  ['authoritative', 'Authoritative data'],
  ['read_only_copy', 'Read-only copy'],
]
const roleName = (role: SharedDataRole) => roles.find(([value]) => value === role)?.[1] || role
const modeName = (mode: SharedStructureMode) => mode === 'enforced' ? 'Follows source' : 'Compare only'
const statusName = (status: string) => status === 'aligned' || status === 'in_sync' ? 'In sync' : status === 'missing' ? 'Missing' : 'Different'
const display = (value: unknown) => value == null ? '—' : typeof value === 'string' ? value : JSON.stringify(value)

interface Props {
  projectId: string
  tableId?: string
  tableName?: string
  canEdit: boolean
  audit: SharedStructureAudit
  onRefresh: () => Promise<SharedStructureAudit>
  onApplied?: () => Promise<void>
  onClose: () => void
}

export function DbmlSharedStructureDialog({ projectId, tableId, tableName, canEdit, audit, onRefresh, onApplied, onClose }: Props) {
  const dialogRef = useRef<HTMLElement>(null)
  const [report, setReport] = useState(audit)
  const [objects, setObjects] = useState<ModelObject[]>([])
  const [sourceId, setSourceId] = useState(contractForTable(audit, tableId || '')?.source.tableId || tableId || '')
  const [step, setStep] = useState<'overview' | 'source' | 'targets' | 'review' | 'contract'>(tableId ? contractForTable(audit, tableId) ? 'contract' : 'targets' : 'overview')
  const [search, setSearch] = useState('')
  const [targets, setTargets] = useState<SharedStructureSetupTarget[]>([])
  const [copyDatabaseId, setCopyDatabaseId] = useState('')
  const [copySchema, setCopySchema] = useState('public')
  const [copyName, setCopyName] = useState((tableName || '').split('.').at(-1) || '')
  const [sourceRole, setSourceRole] = useState<SharedDataRole>('unspecified')
  const [review, setReview] = useState<SharedStructureSetupReview | null>(null)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const contract = contractForTable(report, sourceId)
  const source = contract?.source.tableId === sourceId ? contract : undefined
  const sourceObject = objects.find((item) => item.id === sourceId)
  const sourceName = source?.source.name || sourceObject?.name || tableName || 'Table'
  const databaseName = (id?: string | null) => objects.find((item) => item.id === id)?.name || 'Database model'
  const linked = useMemo(() => new Set(report.contracts.flatMap((item) => [item.source.tableId, ...item.members.map((member) => member.tableId)])), [report])
  const databases = objects.filter((item) => item.object_type === 'dbmlDatabase')
  const sourceDatabaseId = source?.source.databaseId || sourceObject?.dbml_database_model_object_id
  const available = objects.filter((item) => item.object_type === 'dbmlTable' && item.id !== sourceId && item.dbml_database_model_object_id !== sourceDatabaseId && (!linked.has(item.id) || source?.members.some((member) => member.tableId === item.id)))
  const grouped = databases.map((database) => ({ database, tables: available.filter((item) => item.dbml_database_model_object_id === database.id && `${item.name} ${database.name}`.toLocaleLowerCase().includes(search.toLocaleLowerCase())) })).filter((group) => group.tables.length)

  useEffect(() => { void api.modelObjects(projectId).then(setObjects).catch((reason: Error) => setError(reason.message)) }, [projectId])
  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    dialogRef.current?.focus()
    return () => previous?.focus()
  }, [])
  const handleDialogKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape') { event.stopPropagation(); onClose(); return }
    if (event.key !== 'Tab') return
    const controls = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), summary, [tabindex="0"]') || [])
    const first = controls[0], last = controls.at(-1)
    if (!first || !last) return
    if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
  }
  useEffect(() => { if (source) setSourceRole(source.sourceDataRole) }, [source?.contractId, source?.sourceDataRole])
  const refresh = async () => setReport(await onRefresh())
  const run = async (action: () => Promise<void>) => {
    setWorking(true); setError('')
    try { await action() } catch (reason) { setError((reason as Error).message) } finally { setWorking(false) }
  }
  const openSource = (id: string) => {
    setSourceId(contractForTable(report, id)?.source.tableId || id); setTargets([]); setReview(null); setError('')
    setCopyName((objects.find((item) => item.id === id)?.name || '').split('.').at(-1) || '')
    setStep(contractForTable(report, id) ? 'contract' : 'targets')
  }
  const addTargets = () => { setTargets([]); setReview(null); setStep('targets') }
  const toggleTable = (id: string) => setTargets((current) => current.some((target) => target.table_id === id)
    ? current.filter((target) => target.table_id !== id)
    : [...current, { table_id: id, mode: source?.members.find((member) => member.tableId === id)?.mode || 'independent',
      data_role: source?.members.find((member) => member.tableId === id)?.dataRole || 'unspecified' }])
  const changeTarget = (index: number, patch: Partial<SharedStructureSetupTarget>) => setTargets((current) => current.map((target, at) => at === index ? { ...target, ...patch } : target))
  const setupRequest = { source_table_id: source?.source.tableId || sourceId, contract_id: source?.contractId || undefined,
    expected_contract_revision: source?.revision, source_data_role: sourceRole, targets }
  const preview = () => void run(async () => { const next = await sharedStructureApi.setupPreview(projectId, setupRequest); setReview(next); setStep('review') })
  const apply = () => void run(async () => {
    if (!review) return
    await sharedStructureApi.setupApply(projectId, { ...setupRequest,
      checked_source: { board_revision: review.source.boardRevision, database_revision: review.source.databaseRevision },
      checked_databases: review.checkedDatabases })
    await onApplied?.()
    await refresh()
    setReview(null)
    setTargets([])
    setStep('contract')
  })
  const memberAction = (action: () => Promise<unknown>) => void run(async () => { await action(); await refresh() })
  const showContract = (item: SharedStructureContract) => openSource(item.source.tableId)

  return <div className="dialog-backdrop dbml-commit-backdrop">
    <section ref={dialogRef} tabIndex={-1} onKeyDown={handleDialogKeyDown} className="dbml-commit-dialog dbml-shared-structure-dialog" role="dialog" aria-modal="true" aria-labelledby="shared-structure-title">
      <header><div><span>DATABASE MODELS</span><h2 id="shared-structure-title">Shared structure</h2><p>{step === 'overview' ? 'Project overview' : sourceName}</p></div><button type="button" aria-label="Close shared structure" onClick={onClose}>×</button></header>
      <div className="dbml-shared-structure-content">
        {step === 'overview' && <>
          <p>Tables linked here are expected to have the same construction. Data ownership is recorded separately.</p>
          {report.contracts.length ? <div className="shared-contract-list">{report.contracts.map((item) => <button type="button" key={item.contractId} onClick={() => showContract(item)}>
            <strong>{item.source.name || item.source.tableId}</strong><span>{databaseName(item.source.databaseId)} · {item.members.length} linked {item.members.length === 1 ? 'table' : 'tables'}</span>
            <span>{item.members.filter((member) => member.status === 'aligned').length} in sync · {item.members.filter((member) => member.status === 'drift').length} different · {item.members.filter((member) => member.status === 'missing').length} missing</span>
          </button>)}</div> : <p>No shared structures yet.</p>}
          {canEdit && <button type="button" className="primary-button" onClick={() => setStep('source')}>Create shared structure</button>}
        </>}
        {step === 'source' && <>
          <h3>Choose source</h3><p>Choose the table whose construction other database models should follow or compare against.</p>
          <div className="shared-source-list">{objects.filter((item) => item.object_type === 'dbmlTable' && !linked.has(item.id)).map((item) => <button type="button" key={item.id} onClick={() => openSource(item.id)}><strong>{item.name}</strong><span>{databaseName(item.dbml_database_model_object_id)}</span></button>)}</div>
        </>}
        {step === 'contract' && source && <>
          <button type="button" onClick={() => setStep('overview')}>All shared structures</button>
          <div className="shared-summary"><strong>Structural source</strong><span>{source.source.name} · {databaseName(source.source.databaseId)}</span>{canEdit ? <label>Source data role<select value={sourceRole} disabled={working} onChange={(event) => { const role = event.target.value as SharedDataRole; setSourceRole(role); memberAction(() => sharedStructureApi.setSourceRole(projectId, source.contractId, role)) }}>{roles.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label> : <span>{roleName(source.sourceDataRole)}</span>}</div>
          <div className="shared-members"><div className="shared-members-heading"><h3>Linked tables</h3>{canEdit && <button type="button" onClick={addTargets}>Add targets</button>}</div>
            {source.members.length ? source.members.map((member) => <article className="shared-member" key={member.tableId}>
              <div className="shared-member-main"><div><strong>{member.name || member.tableId}</strong><span>{databaseName(member.databaseId)}</span></div><span className={`shared-status shared-status--${member.status}`}>{statusName(member.status)}</span></div>
              <div className="shared-member-facts"><span>{modeName(member.mode)}</span><span>{roleName(member.dataRole)}</span></div>
              <details><summary>Field differences and checked revisions</summary><div className="shared-member-details"><p>Source: board revision {source.source.boardRevision ?? '—'}, database revision {source.source.databaseRevision ?? '—'}. This table: board revision {member.boardRevision ?? '—'}, database revision {member.databaseRevision ?? '—'}. Contract revision {source.revision}.</p>
                {member.differences.length ? <ul>{member.differences.map((difference) => <li key={difference.path}><strong>{difference.path}</strong>: source {display(difference.source)}; this table {display(difference.target)}</li>)}</ul> : <p>No structural differences.</p>}</div></details>
              {canEdit && <div className="dbml-action-row">{member.status !== 'missing' && <button type="button" disabled={working} onClick={() => { setTargets([{ table_id: member.tableId, mode: member.mode, data_role: member.dataRole, align: true }]); setReview(null); setStep('targets') }}>Bring into sync…</button>}
                <button type="button" disabled={working} onClick={() => { setTargets([{ table_id: member.tableId, mode: member.mode, data_role: member.dataRole }]); setReview(null); setStep('targets') }}>Change mode or data role…</button>
                <button type="button" disabled={working} onClick={() => memberAction(() => sharedStructureApi.detachMember(projectId, source.contractId, member.tableId))}>Detach</button></div>}
            </article>) : <p>No linked tables yet.</p>}
          </div>
          {canEdit && <button type="button" onClick={() => void run(async () => { await sharedStructureApi.detach(projectId, source.contractId); await refresh(); setStep('overview') })}>Detach entire shared structure</button>}
        </>}
        {step === 'targets' && <>
          <div className="shared-steps" aria-label="Setup steps"><strong>1 Choose targets</strong><span>2 Review</span></div>
          <h3>Choose targets</h3><p>Select tables in other database models. Existing tables start as <strong>Compare only</strong>.</p>
          <label className="shared-search">Search tables<input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Table or database name" /></label>
          <div className="shared-target-picker">{grouped.map(({ database, tables }) => <section key={database.id}><h4>{database.name}</h4>{tables.map((item) => <label key={item.id}><input type="checkbox" checked={targets.some((target) => target.table_id === item.id)} onChange={() => toggleTable(item.id)} /><span>{item.name}</span>{source?.members.some((member) => member.tableId === item.id) && <small>Already linked</small>}</label>)}</section>)}{!grouped.length && <p>No available tables match.</p>}</div>
          <details className="shared-create-copy"><summary>Create copy in another database</summary><p>A new copy starts aligned and <strong>Follows source</strong>.</p><div className="shared-copy-fields"><label>Database model<select value={copyDatabaseId} onChange={(event) => setCopyDatabaseId(event.target.value)}><option value="">Choose database…</option>{databases.filter((item) => item.id !== sourceDatabaseId).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><label>Schema<input value={copySchema} onChange={(event) => setCopySchema(event.target.value)} /></label><label>Table name<input value={copyName} onChange={(event) => setCopyName(event.target.value)} /></label><button type="button" disabled={!copyDatabaseId || !copySchema.trim() || !copyName.trim()} onClick={() => { setTargets((current) => [...current, { database_model_object_id: copyDatabaseId, schema_name: copySchema.trim(), name: copyName.trim(), mode: 'enforced', data_role: 'unspecified' }]); setCopyDatabaseId('') }}>Add copy</button></div></details>
          {targets.length > 0 && <div className="shared-selected"><h4>Selected ({targets.length})</h4>{targets.map((target, index) => <div className="shared-selected-row" key={`${target.table_id || target.database_model_object_id}-${index}`}><strong>{target.table_id ? objects.find((item) => item.id === target.table_id)?.name : `${target.schema_name}.${target.name} · new copy`}</strong><span>{databaseName(target.table_id ? objects.find((item) => item.id === target.table_id)?.dbml_database_model_object_id : target.database_model_object_id)}</span><label>Construction<select aria-label={`Construction for target ${index + 1}`} value={target.mode} onChange={(event) => changeTarget(index, { mode: event.target.value as SharedStructureMode })}><option value="independent">Compare only</option><option value="enforced">{target.table_id ? 'Align and follow source' : 'Follows source'}</option></select></label><label>Data role<select aria-label={`Data role for target ${index + 1}`} value={target.data_role} onChange={(event) => changeTarget(index, { data_role: event.target.value as SharedDataRole })}>{roles.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><button type="button" aria-label={`Remove target ${index + 1}`} onClick={() => setTargets((current) => current.filter((_, at) => at !== index))}>Remove</button></div>)}</div>}
          <label>Source data role<select value={sourceRole} onChange={(event) => setSourceRole(event.target.value as SharedDataRole)}>{roles.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <div className="dbml-action-row">{(source || !tableId) && <button type="button" onClick={() => setStep(source ? 'contract' : 'source')}>Back</button>}<button type="button" className="primary-button" disabled={!targets.length || working || !canEdit} onClick={preview}>Review changes</button></div>
        </>}
        {step === 'review' && review && <>
          <div className="shared-steps" aria-label="Setup steps"><span>1 Choose targets</span><strong>2 Review</strong></div><h3>Review before applying</h3>
          <p>Source: <strong>{review.source.name}</strong>. The selected tables will be linked in one save.</p>
          <div className="shared-review-list">{review.targets.map((target) => <article key={target.key}><div><strong>{target.name}</strong><span>{databaseName(target.databaseId)}</span></div><p>{target.isCopy ? 'Create copy' : target.willChange ? 'Align construction' : 'Link without changing construction'} · {modeName(target.mode)} · {roleName(target.dataRole)} · {statusName(target.status)}</p><details><summary>Exact differences and revisions</summary><p>Board revision {target.boardRevision}; database revision {target.databaseRevision}.</p>{target.differences.length ? <ul>{target.differences.map((difference) => <li key={difference.path}><strong>{difference.path}</strong>: source {display(difference.source)}; target {display(difference.target)}</li>)}</ul> : <p>No structural differences.</p>}</details></article>)}</div>
          <p><strong>Databases to save:</strong> {review.affectedDatabases.length ? review.affectedDatabases.map(databaseName).join(', ') : 'None; only the shared structure link will be saved.'}</p>
          <p>Checked source board revision {review.source.boardRevision}, database revision {review.source.databaseRevision}{review.contractRevision ? `, contract revision ${review.contractRevision}` : ''}. Revisions are checked again when you apply.</p>
          <div className="dbml-action-row"><button type="button" disabled={working} onClick={() => { setReview(null); setStep('targets') }}>Back to targets</button><button type="button" className="primary-button" disabled={working || !canEdit} onClick={apply}>Apply shared structure</button></div>
        </>}
        {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
      </div>
      <footer><button type="button" onClick={onClose}>Close</button></footer>
    </section>
  </div>
}
