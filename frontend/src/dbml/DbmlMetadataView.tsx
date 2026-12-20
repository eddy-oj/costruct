import { useEffect, useId, useRef, useState, type CSSProperties, type FormEvent } from 'react'
import { DBML_CELL_PLACEMENTS, DBML_CELL_WRITE_POLICIES, DBML_CLASSIFICATIONS, DBML_DATA_CATEGORIES, DBML_SYNCHRONIZATION_METHODS, DBML_SYNCHRONIZATION_SCOPES, DBML_SYSTEMS_OF_RECORD, DBML_UPWARD_POLICIES, type DbmlSchema, type DbmlTable, type DbmlTableGovernance } from './domain'
import { DATA_CATEGORY_PRESENTATION, SENSITIVITY_PRESENTATION, governanceBadges, metadataLabel, type GovernanceBadgePresentation } from './governancePresentation'

const LABEL_DESCRIPTIONS: Record<string, string> = {
  'Reference': 'Shared standards or lists; check who maintains them before changing values.',
  'Master data': 'Core business records; coordinate ownership and changes across services.',
  'Configuration': 'Settings that affect service behaviour; review changes before applying them.',
  'Transactions': 'Business activity; review accuracy, access and the relevant retention policy.',
  'Evidence': 'Records that may support an audit or decision; review access and retention with the owner.',
  'Calculated data': 'Derived results; check whether they can be recalculated before storing or sharing them.',
  'Service activity': 'Operational records; review who needs them and how long they remain useful.',
  'Public': 'Intended for public sharing; confirm that the content is approved for release.',
  'Internal': 'Intended for the organisation; review before sharing outside it.',
  'Confidential': 'Flag for restricted-access review. This label does not itself enforce permissions.',
  'Personal data': 'Flag for privacy and access review. This label does not itself apply protections.',
  'Payroll': 'Employee pay data; review access, privacy and retention with the responsible team.',
  'Sensitive financial data': 'Financial details; review access and safe handling before sharing.',
  'Health data': 'Health information; review applicable privacy and access requirements.',
  'Restricted research': 'Research data; check sharing permissions and access restrictions.',
  'Secret': 'Highly restricted information; confirm the strongest appropriate access controls.',
}

export function DbmlMetadataBadges({ table, only }: { table: Pick<DbmlTable, 'governance' | 'effectiveClassification'>; only?: 'category' | 'sensitivity' }) {
  const tooltipId = useId()
  const icon = (badge: GovernanceBadgePresentation) => <svg className="dbml-metadata-badge__icon" viewBox="0 0 24 24" aria-hidden="true"><path d={badge.iconPath} /></svg>
  return <span className="dbml-metadata-badges">{governanceBadges(table.governance, table.effectiveClassification).filter((_, index) => !only || index === (only === 'category' ? 0 : 1)).map((badge) => <span className="dbml-metadata-badge" key={badge.label} style={{ '--badge-color': badge.color } as CSSProperties} tabIndex={0} aria-label={badge.label} aria-describedby={`${tooltipId}-${badge.label.replace(/\s+/g, '-')}`}>{icon(badge)}{badge.label}<span className="dbml-metadata-tooltip" role="tooltip" id={`${tooltipId}-${badge.label.replace(/\s+/g, '-')}`}>{LABEL_DESCRIPTIONS[badge.label]}</span></span>)}</span>
}

export function DbmlMetadataView({ schema, canEdit, focusedTableName, onOpen, onSource, onCanvas }: {
  schema: DbmlSchema | null
  canEdit: boolean
  focusedTableName?: string
  onOpen: (table: DbmlTable) => void
  onSource: (table: DbmlTable) => void
  onCanvas: (table: DbmlTable) => void
}) {
  const listRef = useRef<HTMLElement>(null)
  const [filters, setFilters] = useState({ search: '', category: '', sensitivity: '', retention: '', record: '', placement: '', synchronization: '' })
  const setFilter = (key: keyof typeof filters, value: string) => setFilters((current) => ({ ...current, [key]: value }))
  const tables = schema?.tables || []
  const labelled = tables.filter((table) => table.governance).length
  const retentionKeys = [...new Set(tables.flatMap((table) => table.governance?.retention_policy_key ? [table.governance.retention_policy_key] : []))].sort()
  const visible = tables.filter((table) => {
    const g = table.governance
    return (!filters.search || `${table.qualifiedName} ${g?.retention_policy_key || ''}`.toLowerCase().includes(filters.search.toLowerCase()))
      && (!filters.category || (filters.category === '__missing' ? !g : g?.data_category === filters.category))
      && (!filters.sensitivity || table.effectiveClassification === filters.sensitivity)
      && (!filters.retention || g?.retention_policy_key === filters.retention)
      && (!filters.record || g?.system_of_record === filters.record)
      && (!filters.placement || g?.cell_placement === filters.placement)
      && (!filters.synchronization || g?.synchronization_to_others === filters.synchronization)
  })
  const filtered = Object.values(filters).some(Boolean)
  useEffect(() => {
    if (!focusedTableName) return
    setFilters({ search: '', category: '', sensitivity: '', retention: '', record: '', placement: '', synchronization: '' })
    const timer = window.setTimeout(() => {
      const card = [...(listRef.current?.querySelectorAll<HTMLElement>('[data-dbml-table-name]') || [])]
        .find((candidate) => candidate.dataset.dbmlTableName === focusedTableName)
      card?.scrollIntoView?.({ block: 'nearest' })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [focusedTableName])
  return <div className="dbml-metadata-view dbml-scroll-view">
    <header className="dbml-view-heading"><div><h3>Table metadata</h3><p>Review what your data is, its sensitivity and the policy name associated with it.</p></div></header>
    <div className="dbml-metadata-overview"><span><strong>{labelled}</strong> with labels</span><span><strong>{tables.length - labelled}</strong> need labels</span><span className="dbml-proposed-label">Proposed · for review</span></div>
    <p className="dbml-metadata-explanation">These are proposed design labels. A retention policy name is for review; it does not set a deletion date or approve a schedule.</p>
    <div className="dbml-metadata-controls">
      <label>Find a table<input type="search" value={filters.search} onChange={(event) => setFilter('search', event.target.value)} placeholder="Table name or retention policy…" /></label>
      <label>Data category<select value={filters.category} onChange={(event) => setFilter('category', event.target.value)}><option value="">All categories</option><option value="__missing">Needs labels</option>{DBML_DATA_CATEGORIES.map((value) => <option key={value} value={value}>{DATA_CATEGORY_PRESENTATION[value].label}</option>)}</select></label>
      <label>Sensitivity<select value={filters.sensitivity} onChange={(event) => setFilter('sensitivity', event.target.value)}><option value="">All sensitivities</option><option value="unclassified">Not labelled</option>{DBML_CLASSIFICATIONS.map((value) => <option key={value} value={value}>{SENSITIVITY_PRESENTATION[value].label}</option>)}</select></label>
    </div>
    <details className="dbml-secondary-section dbml-metadata-more"><summary><span className="dbml-disclosure" aria-hidden="true">›</span>More filters{[filters.retention, filters.record, filters.placement, filters.synchronization].filter(Boolean).length > 0 && <span> · {[filters.retention, filters.record, filters.placement, filters.synchronization].filter(Boolean).length} active</span>}</summary><div className="dbml-form-grid">
      <label>Retention policy name<select value={filters.retention} onChange={(event) => setFilter('retention', event.target.value)}><option value="">All policy names</option>{retentionKeys.map((key) => <option key={key} value={key}>{key}</option>)}</select></label>
      <label>Authoritative source<select value={filters.record} onChange={(event) => setFilter('record', event.target.value)}><option value="">All sources</option>{DBML_SYSTEMS_OF_RECORD.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
      <label>Storage location<select value={filters.placement} onChange={(event) => setFilter('placement', event.target.value)}><option value="">All locations</option>{DBML_CELL_PLACEMENTS.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
      <label>Data shared elsewhere<select value={filters.synchronization} onChange={(event) => setFilter('synchronization', event.target.value)}><option value="">All sharing rules</option>{DBML_SYNCHRONIZATION_SCOPES.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
    </div></details>
    <div className="dbml-section-caption"><span>{visible.length} of {tables.length} tables</span>{filtered && <button type="button" onClick={() => setFilters({ search: '', category: '', sensitivity: '', retention: '', record: '', placement: '', synchronization: '' })}>Clear filters</button>}</div>
    <section ref={listRef} className="dbml-metadata-list" aria-label="Proposed table metadata">{visible.map((table) => <article className={`dbml-metadata-card${table.qualifiedName === focusedTableName ? ' is-context' : ''}`} data-dbml-table-name={table.qualifiedName} key={table.qualifiedName} aria-label={table.qualifiedName}>
      <header><h4>{table.qualifiedName}</h4><button type="button" onClick={() => onOpen(table)}>{canEdit ? table.governance ? 'Review labels' : 'Add labels' : 'View details'}</button></header>
      {table.governance ? <dl><div><dt>Data category</dt><dd><DbmlMetadataBadges table={table} only="category" /></dd></div><div><dt>Sensitivity</dt><dd><DbmlMetadataBadges table={table} only="sensitivity" /></dd></div></dl> : <p className="dbml-metadata-missing">No labels yet. Open this table to review its labels.</p>}
      <footer><button type="button" onClick={() => onCanvas(table)}>Show on canvas</button><button type="button" onClick={() => onSource(table)}>View DBML</button></footer>
    </article>)}</section>
    {!visible.length && <p className="dbml-empty-state">{tables.length ? 'No tables match these filters.' : 'Add tables in Schema to start describing your data.'}</p>}
  </div>
}

export function DbmlGovernanceDialog({ table, canEdit, onClose, onSave }: {
  table: DbmlTable
  canEdit: boolean
  onClose: () => void
  onSave: (governance: DbmlTableGovernance | null) => void
}) {
  const [governance, setGovernance] = useState<DbmlTableGovernance>(table.governance || {
    data_category: 'master', system_of_record: 'client_cell', cell_placement: 'client_cells_only',
    synchronization_to_others: 'none', synchronization_method: 'none', cell_write_policy: 'authoritative_local',
    local_extensions_allowed: false, upward_policy: 'none', classification: 'internal', retention_policy_key: '', source_reference: null,
  })
  const [error, setError] = useState('')
  const dialogRef = useRef<HTMLFormElement>(null)
  const titleId = useId()
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    const dialog = dialogRef.current
    dialog?.querySelector<HTMLButtonElement>('button')?.focus()
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onCloseRef.current() }
      if (event.key !== 'Tab' || !dialog) return
      const elements = [...dialog.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), summary, [tabindex="0"]')].filter((element) => element.getClientRects().length)
      const first = elements[0], last = elements[elements.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
    }
    dialog?.addEventListener('keydown', keyboard)
    return () => { dialog?.removeEventListener('keydown', keyboard); if (previous?.isConnected) previous.focus() }
  }, [])
  const hasColumnOverrides = table.columns.some((column) => column.classificationOverride || column.retentionPolicyOverride)
  const effectiveClassification = [governance.classification, ...table.columns.map((column) => column.classificationOverride)].filter(Boolean).sort((left, right) => DBML_CLASSIFICATIONS.indexOf(right as typeof DBML_CLASSIFICATIONS[number]) - DBML_CLASSIFICATIONS.indexOf(left as typeof DBML_CLASSIFICATIONS[number]))[0]
  const field = <K extends keyof DbmlTableGovernance>(key: K, value: DbmlTableGovernance[K]) => setGovernance((current) => ({ ...current, [key]: value }))
  const submit = (event: FormEvent) => { event.preventDefault(); setError(''); try { onSave(governance) } catch (reason) { setError((reason as Error).message) } }
  return <div className="dialog-backdrop dbml-commit-backdrop"><form ref={dialogRef} className="dbml-label-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} onSubmit={submit}>
    <header><div><span className="dbml-proposed-label">Proposed table metadata</span><h2 id={titleId}>{table.qualifiedName}</h2></div><button type="button" aria-label="Close table metadata" onClick={onClose}>×</button></header>
    <div className="dbml-label-dialog__body">
      {table.note && <p className="dbml-table-description">{table.note}</p>}
      {!table.governance && <p className="dbml-metadata-missing">{canEdit ? 'No labels have been saved for this table. Review the suggested starting values below.' : 'No labels have been saved for this table.'}</p>}
      {(table.governance || canEdit) && <>
        <details className="dbml-secondary-section dbml-data-labels" open><summary><span className="dbml-disclosure" aria-hidden="true">›</span>Data labels</summary><div className="dbml-form-grid">
          <label>Data category<select disabled={!canEdit} value={governance.data_category} onChange={(event) => field('data_category', event.target.value as DbmlTableGovernance['data_category'])}>{DBML_DATA_CATEGORIES.map((value) => <option key={value} value={value}>{DATA_CATEGORY_PRESENTATION[value].label}</option>)}</select><small>{LABEL_DESCRIPTIONS[DATA_CATEGORY_PRESENTATION[governance.data_category].label]}</small></label>
          <label>Sensitivity<select disabled={!canEdit} value={governance.classification} onChange={(event) => field('classification', event.target.value as DbmlTableGovernance['classification'])}>{DBML_CLASSIFICATIONS.map((value) => <option key={value} value={value}>{SENSITIVITY_PRESENTATION[value].label}</option>)}</select><small>{LABEL_DESCRIPTIONS[SENSITIVITY_PRESENTATION[governance.classification].label]}</small></label>
          <label className="dbml-form-wide">Retention policy name<input disabled={!canEdit} value={governance.retention_policy_key} onChange={(event) => field('retention_policy_key', event.target.value)} onInvalid={(event) => { const section = event.currentTarget.closest('details'); if (section) section.open = true }} placeholder="e.g. client-payment-policy" required maxLength={160} /><small>A policy name for review. This does not set a deletion date or approve a retention schedule.</small></label>
        </div></details>
        {effectiveClassification !== governance.classification && <p className="dbml-metadata-missing">A field in this table needs stronger protection. Overall sensitivity: <strong>{SENSITIVITY_PRESENTATION[effectiveClassification as DbmlTableGovernance['classification']].label}</strong>.</p>}
        {hasColumnOverrides && <details className="dbml-secondary-section"><summary><span className="dbml-disclosure" aria-hidden="true">›</span>Labels on individual fields</summary><div>{table.columns.filter((column) => column.classificationOverride || column.retentionPolicyOverride).map((column) => <p key={column.name}><strong>{column.name}</strong>{column.classificationOverride && ` · ${SENSITIVITY_PRESENTATION[column.classificationOverride].label}`}{column.retentionPolicyOverride && ` · Retention: ${column.retentionPolicyOverride}`}</p>)}</div></details>}
        <details className="dbml-secondary-section"><summary><span className="dbml-disclosure" aria-hidden="true">›</span>Storage &amp; sharing</summary><div><p>Where the main records live and what may be shared with other systems.</p><div className="dbml-form-grid">
          <label>Authoritative source<select disabled={!canEdit} value={governance.system_of_record} onChange={(event) => field('system_of_record', event.target.value as DbmlTableGovernance['system_of_record'])}>{DBML_SYSTEMS_OF_RECORD.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select><small>The system responsible for the original records.</small></label>
          <label>Storage location<select disabled={!canEdit} value={governance.cell_placement} onChange={(event) => field('cell_placement', event.target.value as DbmlTableGovernance['cell_placement'])}>{DBML_CELL_PLACEMENTS.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
          <label>Data shared elsewhere<select disabled={!canEdit} value={governance.synchronization_to_others} onChange={(event) => field('synchronization_to_others', event.target.value as DbmlTableGovernance['synchronization_to_others'])}>{DBML_SYNCHRONIZATION_SCOPES.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
          <label>Transfer method<select disabled={!canEdit} value={governance.synchronization_method} onChange={(event) => field('synchronization_method', event.target.value as DbmlTableGovernance['synchronization_method'])}>{DBML_SYNCHRONIZATION_METHODS.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
          <label>How local records are managed<select disabled={!canEdit} value={governance.cell_write_policy} onChange={(event) => field('cell_write_policy', event.target.value as DbmlTableGovernance['cell_write_policy'])}>{DBML_CELL_WRITE_POLICIES.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
          <label>Information sent to supervising services<select disabled={!canEdit} value={governance.upward_policy} onChange={(event) => field('upward_policy', event.target.value as DbmlTableGovernance['upward_policy'])}>{DBML_UPWARD_POLICIES.map((value) => <option key={value} value={value}>{metadataLabel(value)}</option>)}</select></label>
        </div><label className="dbml-checkbox-label"><input type="checkbox" disabled={!canEdit} checked={governance.local_extensions_allowed} onChange={(event) => field('local_extensions_allowed', event.target.checked)} />Allow local additions to this data</label></div></details>
        <label className="dbml-source-reference">Source or reason for these labels<input disabled={!canEdit} value={governance.source_reference || ''} onChange={(event) => field('source_reference', event.target.value || null)} placeholder="Document, decision or reference (optional)" /></label>
      </>}
      {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
    </div>
    <footer>{canEdit && table.governance && <button type="button" className="dbml-remove-labels" disabled={hasColumnOverrides} title={hasColumnOverrides ? 'Remove field overrides in DBML before removing table labels.' : undefined} onClick={() => onSave(null)}>Remove labels</button>}<button type="button" onClick={onClose}>{canEdit ? 'Cancel' : 'Close'}</button>{canEdit && <button type="submit" className="primary-button">Save to draft</button>}</footer>
  </form></div>
}

export function DbmlMetadataChanges({ changes }: { changes: import('./domain').DbmlTableChange[] }) {
  const fields: Array<[keyof DbmlTableGovernance, string]> = [
    ['data_category', 'Data category'], ['classification', 'Sensitivity'], ['retention_policy_key', 'Retention policy name'],
    ['system_of_record', 'Authoritative source'], ['cell_placement', 'Storage location'], ['synchronization_to_others', 'Data shared elsewhere'],
    ['synchronization_method', 'Transfer method'], ['cell_write_policy', 'Local records'], ['upward_policy', 'Information sent to supervising services'],
    ['local_extensions_allowed', 'Local additions'], ['source_reference', 'Source or reason'],
  ]
  const valueLabel = (key: keyof DbmlTableGovernance, value: unknown) => {
    if (value == null || value === '') return 'Not set'
    if (typeof value === 'boolean') return value ? 'Allowed' : 'Not allowed'
    if (key === 'data_category') return DATA_CATEGORY_PRESENTATION[value as DbmlTableGovernance['data_category']].label
    if (key === 'classification') return SENSITIVITY_PRESENTATION[value as DbmlTableGovernance['classification']].label
    return key === 'retention_policy_key' || key === 'source_reference' ? String(value) : metadataLabel(String(value))
  }
  return <>{changes.filter((change) => change.changedFields.includes('table metadata')).map((change) => <section className="dbml-label-changes" key={change.qualifiedName} aria-label={`Label changes for ${change.qualifiedName}`}><h3>{change.qualifiedName}</h3>{fields.filter(([key]) => change.before?.governance?.[key] !== change.after?.governance?.[key]).map(([key, label]) => <div key={key}><span>{label}</span><span><small>Current</small>{valueLabel(key, change.before?.governance?.[key])}</span><span><small>Proposed</small>{valueLabel(key, change.after?.governance?.[key])}</span></div>)}</section>)}</>
}
