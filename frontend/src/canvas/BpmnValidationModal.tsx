import { useEffect, useRef, useState } from 'react'
import { useStore } from '@nanostores/react'
import { bpmnDraftStates } from '../bpmnDrafts'
import type { BpmnEditTarget } from './bpmn'
import { bpmnProcessDraft, bpmnProcessIssues, type BpmnContainerIssue } from './bpmnContainerState'
import { bpmnIssueEditTarget, canEditBpmnNode, canHighlightBpmnIssue, highlightBpmnIssue } from './bpmnIssueActions'
import type { CanvasStore } from './engine/store'
import './BpmnValidationModal.css'

export type BpmnValidationRun =
  | { processId: string; runId: number; phase: 'checking' }
  | { processId: string; runId: number; phase: 'done'; savedProcess: 'validated' | 'needs_attention' | 'not_checked' }
  | { processId: string; runId: number; phase: 'failed'; message: string }

const PAGE = 50
const LAYOUT_CODES = /overlap|spacing|header|outside|clearance|bounds|^di_|attachment/
const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`

export function BpmnValidationModal({ store, run, readOnly = false, onValidateAgain, onEdit, onRepairLayout, onClose }: {
  store: CanvasStore
  run: BpmnValidationRun
  readOnly?: boolean
  onValidateAgain: () => void
  onEdit?: (nodeId: string, target: BpmnEditTarget) => void
  onRepairLayout?: () => void
  onClose: () => void
}) {
  const revision = useStore(store.$revision)
  useStore(store.$dataRevision)
  const drafts = useStore(bpmnDraftStates)
  const [limit, setLimit] = useState(PAGE)
  const [checkedRevision, setCheckedRevision] = useState<number | null>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const process = store.doc.board.nodes[run.processId]
  // Local checks follow live edits; saved-draft findings describe the checked state only.
  const changedSinceCheck = checkedRevision !== null && revision !== checkedRevision
  const draft = process ? bpmnProcessDraft(store.doc.board, store.data.snapshot, drafts, process) : undefined
  const savedDraft = Boolean(draft?.requires_validation)
  const issues = process ? bpmnProcessIssues(store.doc.board, process, savedDraft && !changedSinceCheck ? draft?.validation?.findings : []) : []
  const errors = issues.filter(issue => issue.severity === 'error'), warnings = issues.filter(issue => issue.severity === 'warning')
  const shown = [...errors, ...warnings].slice(0, limit)
  const editable = Boolean(process && canEditBpmnNode(store, process, readOnly))
  const name = process?.label.text?.trim() || 'BPMN process'

  useEffect(() => { closeRef.current?.focus() }, [])
  useEffect(() => { setLimit(PAGE) }, [run.runId])
  useEffect(() => { setCheckedRevision(run.phase === 'done' ? store.$revision.get() : null) }, [run.runId, run.phase, store])
  useEffect(() => {
    const keyboard = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); onClose() } }
    window.addEventListener('keydown', keyboard)
    return () => window.removeEventListener('keydown', keyboard)
  }, [onClose])

  const title = run.phase === 'checking' ? 'Checking process'
    : run.phase === 'failed' ? 'Validation could not finish'
    : issues.length ? 'Validation results'
    : run.savedProcess === 'validated' ? 'Process passed validation' : 'No issues found'
  const summary = run.phase === 'checking' ? 'Saving your latest changes and checking the process…'
    : run.phase === 'failed' ? run.message || 'Your saved drafts are still available. Try again.'
    : issues.length ? [errors.length && plural(errors.length, 'error'), warnings.length && plural(warnings.length, 'warning')].filter(Boolean).join(' and ') + ' found.'
    : run.savedProcess === 'validated' ? 'The saved process passed validation.' : 'No problems were found in this process.'
  const note = run.phase !== 'done' ? null
    : changedSinceCheck ? 'You have changed the diagram since this check. Validate again to refresh the results.'
    : run.savedProcess === 'needs_attention' ? 'Your edits are still saved. You can keep editing.'
    : issues.length ? 'These issues do not stop you editing or saving.' : null
  const layoutIssues = issues.some(issue => LAYOUT_CODES.test(issue.code))

  const highlight = (issue: BpmnContainerIssue) => { highlightBpmnIssue(store, issue); onClose() }
  const edit = (issue: BpmnContainerIssue) => {
    const target = bpmnIssueEditTarget(store, issue, readOnly)
    if (!target || !onEdit) return
    highlightBpmnIssue(store, issue); onClose(); onEdit(target.node.id, target.target)
  }
  const row = (issue: BpmnContainerIssue) => <li key={issue.key} className={`bpmn-validation__issue bpmn-validation__issue--${issue.severity}`}>
    <span className="bpmn-validation__severity">{issue.severity === 'error' ? 'Error' : 'Warning'}</span>
    <p>{issue.message}</p>
    <div>
      <button type="button" onClick={() => highlight(issue)} disabled={!canHighlightBpmnIssue(store, issue)}>Show on canvas</button>
      {onEdit && editable && bpmnIssueEditTarget(store, issue, readOnly) && <button type="button" onClick={() => edit(issue)}>Edit element</button>}
    </div>
  </li>
  const visibleErrors = shown.filter(issue => issue.severity === 'error'), visibleWarnings = shown.filter(issue => issue.severity === 'warning')

  return <div className="dialog-backdrop" onMouseDown={event => event.target === event.currentTarget && onClose()}>
    <section className="bpmn-validation" role="dialog" aria-modal="true" aria-labelledby="bpmn-validation-title" aria-describedby="bpmn-validation-summary" aria-busy={run.phase === 'checking'}>
      <header>
        <div><span>Validate · {name}</span><h2 id="bpmn-validation-title">{title}</h2><p id="bpmn-validation-summary" role="status">{summary}</p></div>
        <button ref={closeRef} type="button" aria-label="Close validation results" onClick={onClose}>×</button>
      </header>
      {run.phase === 'done' && <div className="bpmn-validation__body">
        {note && <p className="bpmn-validation__note">{note}</p>}
        {visibleErrors.length > 0 && <section aria-label="Errors"><h3>Errors <small>{errors.length}</small></h3><ul>{visibleErrors.map(row)}</ul></section>}
        {visibleWarnings.length > 0 && <section aria-label="Warnings"><h3>Warnings <small>{warnings.length}</small></h3><ul>{visibleWarnings.map(row)}</ul></section>}
        {issues.length > limit && <button type="button" className="bpmn-validation__more" onClick={() => setLimit(value => value + PAGE)}>Show {Math.min(PAGE, issues.length - limit)} more</button>}
      </div>}
      <footer>
        {run.phase === 'done' && layoutIssues && !savedDraft && onRepairLayout && editable && <button type="button" onClick={() => { onClose(); onRepairLayout() }}>Repair layout</button>}
        {editable && <button type="button" disabled={run.phase === 'checking'} onClick={onValidateAgain}>{run.phase === 'checking' ? 'Checking…' : 'Validate again'}</button>}
        <button type="button" className="bpmn-validation__primary" onClick={onClose}>Close</button>
      </footer>
    </section>
  </div>
}
