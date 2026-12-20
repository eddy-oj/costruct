import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { applyTimelineImportMapping, TIMELINE_ASSIGNMENT_COLUMNS, TIMELINE_FIXED_COLUMNS } from './xlsx'
import type { MissingDateStrategy, TimelineDeliverableImportRow, TimelineDeliverablesImportMode, TimelineImportReport, TimelineImportRow, TimelineImportTarget, TimelineWorkbookInspection } from './xlsx'

interface Props {
  fileName: string
  inspection: TimelineWorkbookInspection
  onClose: () => void
  onPreview: (rows: TimelineImportRow[], strategy: MissingDateStrategy, clientRequestId: string, deliverables: TimelineDeliverableImportRow[] | null, deliverablesMode: TimelineDeliverablesImportMode, contract: TimelineWorkbookInspection['contract']) => Promise<TimelineImportReport>
  onImport: (rows: TimelineImportRow[], strategy: MissingDateStrategy, clientRequestId: string, deliverables: TimelineDeliverableImportRow[] | null, deliverablesMode: TimelineDeliverablesImportMode, contract: TimelineWorkbookInspection['contract']) => Promise<TimelineImportReport>
}

const TARGET_OPTIONS: Array<{ value: TimelineImportTarget; label: string }> = [
  ...TIMELINE_FIXED_COLUMNS.map((column) => ({ value: column.key as TimelineImportTarget, label: column.label })),
  ...TIMELINE_ASSIGNMENT_COLUMNS.map((column) => ({ value: `assignment:${column.key}` as TimelineImportTarget, label: `Assignment · ${column.label}` })),
  { value: 'metadata', label: 'Metadata · Keep as custom field' },
  { value: 'ignore', label: 'Do not import' },
]

const strategyCopy: Record<MissingDateStrategy, { title: string; description: string }> = {
  closest_parent: { title: 'Inherit nearest parent', description: 'Use the closest parent’s start and finish dates. Root rows use the timeline fallback.' },
  timeline_fallback: { title: 'Use timeline fallback', description: 'Use the timeline start, or the earliest date found in the workbook, without inheriting parent dates.' },
  skip_row: { title: 'Skip incomplete rows', description: 'Do not import rows missing either Start or Finish. They will be listed as errors in the review.' },
}

export function TimelineImportWizard({ fileName, inspection, onClose, onPreview, onImport }: Props) {
  const [step, setStep] = useState<'mapping' | 'rules' | 'review' | 'complete'>('mapping')
  const [mappings, setMappings] = useState<Record<number, TimelineImportTarget>>(() => Object.fromEntries(inspection.columns.map((column) => [column.index, column.suggestedTarget])))
  const [manualMappings, setManualMappings] = useState<Set<number>>(new Set())
  const [missingDateStrategy, setMissingDateStrategy] = useState<MissingDateStrategy>('closest_parent')
  const [deliverablesMode, setDeliverablesMode] = useState<TimelineDeliverablesImportMode>('merge')
  const [report, setReport] = useState<TimelineImportReport | null>(null)
  const [rows, setRows] = useState<TimelineImportRow[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [clientRequestId] = useState(() => crypto.randomUUID())

  const mappedTargets = Object.values(mappings).filter((target) => target !== 'metadata' && target !== 'ignore')
  const duplicateTargets = [...new Set(mappedTargets.filter((target, index) => mappedTargets.indexOf(target) !== index))]
  const hasActivity = mappedTargets.includes('activity')
  const canContinueMapping = hasActivity && !duplicateTargets.length
  const groups = useMemo(() => {
    const result = new Map<string, TimelineImportReport['issues']>()
    for (const issue of report?.issues || []) {
      const key = `${issue.severity}:${issue.category}`
      result.set(key, [...(result.get(key) || []), issue])
    }
    return [...result.entries()].map(([key, issues]) => ({ key, severity: issues[0].severity, category: issues[0].category, issues }))
      .sort((a, b) => (a.severity === b.severity ? a.category.localeCompare(b.category) : a.severity === 'error' ? -1 : 1))
  }, [report])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, onClose])

  const preview = async () => {
    const mappedRows = applyTimelineImportMapping(inspection, mappings)
    if (!mappedRows.length) {
      setError('No populated activity rows were found with this mapping.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const nextReport = await onPreview(mappedRows, missingDateStrategy, clientRequestId, inspection.deliverables ?? null, deliverablesMode, inspection.contract)
      setRows(mappedRows)
      setReport(nextReport)
      setStep('review')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const apply = async () => {
    setBusy(true)
    setError('')
    try {
      setReport(await onImport(rows, missingDateStrategy, clientRequestId, inspection.deliverables ?? null, deliverablesMode, inspection.contract))
      setStep('complete')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const stepNumber = step === 'mapping' ? 1 : step === 'rules' ? 2 : 3
  const summary = report?.summary
  return createPortal(<div className="timeline-import-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget && !busy) onClose()
  }}>
    <section className="timeline-import-wizard" role="dialog" aria-modal="true" aria-labelledby="timeline-import-wizard-title">
      <header>
        <span className={`timeline-import-modal__mark ${step === 'complete' ? 'complete' : ''}`} aria-hidden="true">{step === 'complete' ? '✓' : '⇧'}</span>
        <div>
          <span>{step === 'complete' ? 'Import complete' : `Import wizard · Step ${stepNumber} of 3`}</span>
          <h2 id="timeline-import-wizard-title">{fileName}</h2>
          <p>{step === 'mapping' ? 'Match workbook columns to Costruct fields.' : step === 'rules' ? 'Choose how incomplete workbook values are handled.' : step === 'complete' ? 'The timeline has been updated.' : 'Review the dry-run analysis before applying changes.'}</p>
        </div>
        <button type="button" aria-label="Close import wizard" disabled={busy} onClick={onClose}>×</button>
      </header>

      {step !== 'complete' && <nav className="timeline-import-steps" aria-label="Import progress">
        {['Map columns', 'Import rules', 'Review'].map((label, index) => <span key={label} className={index + 1 === stepNumber ? 'active' : index + 1 < stepNumber ? 'complete' : ''}><b>{index + 1 < stepNumber ? '✓' : index + 1}</b>{label}</span>)}
      </nav>}

      <div className="timeline-import-wizard__body">
        {step === 'mapping' && <>
          <div className="timeline-mapping-intro"><strong>{inspection.columns.length} columns detected</strong><span>{inspection.rows.length} workbook rows · Suggestions use aliases, token similarity, and edit distance.</span></div>
          <div className="timeline-mapping-table" role="table" aria-label="Workbook column mappings">
            <div className="timeline-mapping-table__header" role="row"><span>Workbook column</span><span>Sample values</span><span>Import as</span><span>Match</span></div>
            {inspection.columns.map((column) => {
              const isManual = manualMappings.has(column.index)
              const confidenceLabel = isManual ? 'Manual' : column.suggestedTarget === 'metadata' ? 'Custom' : column.confidence >= .85 ? 'High' : column.confidence >= .65 ? 'Medium' : 'Low'
              return <div className="timeline-mapping-row" role="row" key={column.index}>
                <strong title={column.header}>{column.header}</strong>
                <span title={column.samples.join(' · ')}>{column.samples.length ? column.samples.join(' · ') : 'No values'}</span>
                <select aria-label={`Import mapping for ${column.header}`} value={mappings[column.index]} onChange={(event) => {
                  const target = event.target.value as TimelineImportTarget
                  setMappings((current) => ({ ...current, [column.index]: target }))
                  setManualMappings((current) => new Set(current).add(column.index))
                }}>{TARGET_OPTIONS.map((option) => <option value={option.value} key={option.value}>{option.label}</option>)}</select>
                <i className={`timeline-mapping-confidence timeline-mapping-confidence--${confidenceLabel.toLowerCase()}`}>{confidenceLabel}</i>
              </div>
            })}
          </div>
          {!hasActivity && <p className="timeline-import-wizard__validation" role="alert">Map one workbook column to Activity before continuing.</p>}
          {!!duplicateTargets.length && <p className="timeline-import-wizard__validation" role="alert">Each Costruct field can only be mapped once: {duplicateTargets.join(', ')}.</p>}
        </>}

        {step === 'rules' && <>
          <div className="timeline-rules-heading"><strong>Missing date handling</strong><span>Dates are required by the timeline model. Choose what happens when a workbook Start or Finish cell is empty or invalid.</span></div>
          <fieldset className="timeline-date-strategies">
            <legend className="sr-only">Missing date strategy</legend>
            {(Object.entries(strategyCopy) as Array<[MissingDateStrategy, typeof strategyCopy[MissingDateStrategy]]>).map(([value, copy]) => <label key={value} className="timeline-import-rule"><input type="radio" name="missing-date-strategy" checked={missingDateStrategy === value} onChange={() => setMissingDateStrategy(value)} /><span><strong>{copy.title}</strong><small>{copy.description}</small></span></label>)}
          </fieldset>
          <div className="timeline-import-rule-note"><b>Hierarchy matching</b><span>Parent rows are identified from dotted Outline values such as 1, 1.1 and 1.1.1. Parent rows are processed before their children.</span></div>
          <div className="timeline-import-rule-note"><b>Dependency matching</b><span>Dependencies use comma-separated predecessor Outline IDs, optionally followed by a relationship and lag, such as 1 FS+2d or 2.1 SS-1d. Matching links are created automatically.</span></div>
          {inspection.deliverables !== undefined && inspection.deliverables !== null && <fieldset className="timeline-date-strategies">
            <legend>Structured deliverables · {inspection.deliverables.length} rows</legend>
            <label className="timeline-import-rule"><input type="radio" name="deliverables-mode" checked={deliverablesMode === 'merge'} onChange={() => setDeliverablesMode('merge')} /><span><strong>Merge deliverables</strong><small>Create or update matching keys and preserve structured deliverables omitted from the workbook.</small></span></label>
            <label className="timeline-import-rule"><input type="radio" name="deliverables-mode" checked={deliverablesMode === 'replace'} onChange={() => setDeliverablesMode('replace')} /><span><strong>Replace all timeline deliverables</strong><small>Remove existing deliverables not present in the Deliverables sheet. This must be selected explicitly.</small></span></label>
          </fieldset>}
        </>}

        {(step === 'review' || step === 'complete') && report && summary && <>
          <div className="timeline-import-summary" aria-label="Import summary">
            <div><strong>{summary.acceptedRows}</strong><span>{step === 'complete' ? 'Imported' : 'Ready'}</span></div>
            <div><strong>{summary.createdActivities}</strong><span>New activities</span></div>
            <div><strong>{summary.updatedActivities}</strong><span>Updates</span></div>
            <div><strong>{summary.skippedRows}</strong><span>Skipped</span></div>
            {(inspection.deliverables?.length || 0) > 0 && <div><strong>{(summary.createdDeliverables || 0) + (summary.updatedDeliverables || 0)}</strong><span>Deliverables changed</span></div>}
          </div>
          <div className="timeline-import-review-details">
            {!groups.length && <div className="timeline-import-clean"><strong>No issues found</strong><span>All rows and references were resolved without amendments.</span></div>}
            {groups.map((group) => <details key={group.key} className={`timeline-import-group timeline-import-group--${group.severity}`} open={group.severity === 'error'}>
              <summary><span>{group.severity === 'error' ? '!' : '△'}</span><strong>{group.category}</strong><i>{group.issues.length}</i></summary>
              <ul>{group.issues.map((issue, index) => <li key={`${issue.rowNumber}:${index}`}>{issue.rowNumber && <span>Row {issue.rowNumber}</span>}<p>{issue.message}</p></li>)}</ul>
            </details>)}
          </div>
        </>}
        {error && <p className="timeline-import-wizard__validation" role="alert">{error}</p>}
      </div>

      <footer>
        <span>{step === 'mapping' ? 'Unknown columns are kept as metadata by default.' : step === 'rules' ? strategyCopy[missingDateStrategy].title : `${summary?.totalRows || rows.length} workbook rows analysed`}</span>
        <div>
          {step === 'mapping' && <><button type="button" onClick={onClose}>Cancel</button><button className="timeline-import-confirm" type="button" disabled={!canContinueMapping} onClick={() => setStep('rules')}>Continue</button></>}
          {step === 'rules' && <><button type="button" onClick={() => setStep('mapping')}>Back</button><button className="timeline-import-confirm" type="button" disabled={busy} onClick={() => void preview()}>{busy ? 'Analysing…' : 'Preview import'}</button></>}
          {step === 'review' && <><button type="button" disabled={busy} onClick={() => setStep('rules')}>Back</button><button className="timeline-import-confirm" type="button" disabled={busy || !report?.canImport} onClick={() => void apply()}>{busy ? 'Importing…' : `Import ${summary?.acceptedRows || 0} rows`}</button></>}
          {step === 'complete' && <button className="timeline-import-confirm" type="button" onClick={onClose}>Close</button>}
        </div>
      </footer>
    </section>
  </div>, document.body)
}
