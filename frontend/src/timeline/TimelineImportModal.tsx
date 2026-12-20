import { useEffect, useMemo } from 'react'
import { createPortal } from 'react-dom'
import type { TimelineImportReport } from './xlsx'

interface Props {
  fileName: string
  report: TimelineImportReport
  applying: boolean
  onClose: () => void
  onImport: () => void
}

export function TimelineImportModal({ fileName, report, applying, onClose, onImport }: Props) {
  const groups = useMemo(() => {
    const result = new Map<string, TimelineImportReport['issues']>()
    for (const issue of report.issues) {
      const key = `${issue.severity}:${issue.category}`
      result.set(key, [...(result.get(key) || []), issue])
    }
    return [...result.entries()].map(([key, issues]) => ({ key, severity: issues[0].severity, category: issues[0].category, issues }))
      .sort((a, b) => (a.severity === b.severity ? a.category.localeCompare(b.category) : a.severity === 'error' ? -1 : 1))
  }, [report.issues])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !applying) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [applying, onClose])

  const summary = report.summary
  const applied = !report.dryRun
  return createPortal(<div className="timeline-import-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget && !applying) onClose()
  }}>
    <section className="timeline-import-modal" role="dialog" aria-modal="true" aria-labelledby="timeline-import-title">
      <header>
        <span className={`timeline-import-modal__mark ${applied ? 'complete' : ''}`} aria-hidden="true">{applied ? '✓' : '⇧'}</span>
        <div>
          <span>{applied ? 'Import complete' : 'Import review'}</span>
          <h2 id="timeline-import-title">{fileName}</h2>
          <p>{applied ? 'The timeline has been updated.' : 'Review automatic matches, amendments, and unresolved rows before importing.'}</p>
        </div>
        <button type="button" aria-label="Close import report" disabled={applying} onClick={onClose}>×</button>
      </header>

      <div className="timeline-import-summary" aria-label="Import summary">
        <div><strong>{summary.acceptedRows}</strong><span>{applied ? 'Imported' : 'Ready'}</span></div>
        <div><strong>{summary.createdActivities}</strong><span>New activities</span></div>
        <div><strong>{summary.updatedActivities}</strong><span>Updates</span></div>
        <div><strong>{summary.skippedRows}</strong><span>Skipped</span></div>
      </div>

      <div className="timeline-import-details">
        {!!(summary.createdLanes || summary.createdAssignments || summary.createdDependencies) && <p className="timeline-import-secondary-summary">
          {summary.createdLanes} lane{summary.createdLanes === 1 ? '' : 's'}, {summary.createdAssignments} assignment{summary.createdAssignments === 1 ? '' : 's'}, and {summary.createdDependencies} dependenc{summary.createdDependencies === 1 ? 'y' : 'ies'} will be {applied ? 'created' : 'added'}.
        </p>}
        {!groups.length && <div className="timeline-import-clean"><strong>No issues found</strong><span>All rows and references were resolved without amendments.</span></div>}
        {groups.map((group) => <details key={group.key} className={`timeline-import-group timeline-import-group--${group.severity}`} open={group.severity === 'error'}>
          <summary><span>{group.severity === 'error' ? '!' : '△'}</span><strong>{group.category}</strong><i>{group.issues.length}</i></summary>
          <ul>{group.issues.map((issue, index) => <li key={`${issue.rowNumber}:${index}`}>
            {issue.rowNumber && <span>Row {issue.rowNumber}</span>}<p>{issue.message}</p>
          </li>)}</ul>
        </details>)}
      </div>

      <footer>
        <span>{summary.totalRows} workbook row{summary.totalRows === 1 ? '' : 's'} analysed</span>
        <div>
          {!applied && <button type="button" disabled={applying} onClick={onClose}>Cancel</button>}
          <button className="timeline-import-confirm" type="button" disabled={applying || (!applied && !report.canImport)} onClick={applied ? onClose : onImport}>
            {applied ? 'Close' : applying ? 'Importing…' : `Import ${summary.acceptedRows} row${summary.acceptedRows === 1 ? '' : 's'}`}
          </button>
        </div>
      </footer>
    </section>
  </div>, document.body)
}
