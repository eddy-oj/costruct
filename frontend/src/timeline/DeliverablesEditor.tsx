import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import type { Task, TaskDeliverable, TaskDeliverableKind, TaskDeliverableStatus } from '../types'

type Draft = Partial<TaskDeliverable> & Pick<TaskDeliverable, 'external_key' | 'kind' | 'title' | 'status' | 'sort_order'>
type NativeDeliverableKind = Extract<TaskDeliverableKind, 'project_document' | 'board' | 'bpmn_definition' | 'project_version'>

export interface DeliverableResourceOption {
  kind: NativeDeliverableKind
  id: string
  label: string
  detail: string
}

interface Props {
  task: Task
  deliverables: TaskDeliverable[]
  resourceOptions?: DeliverableResourceOption[]
  resourcesLoading?: boolean
  resourcesError?: string
  onReloadResources?: () => void
  onSave: (deliverables: Draft[]) => Promise<void>
  onClose: () => void
}

const KINDS: Array<{ value: TaskDeliverableKind; label: string }> = [
  { value: 'project_document', label: 'Project document' },
  { value: 'board', label: 'Board' },
  { value: 'bpmn_definition', label: 'BPMN definition' },
  { value: 'project_version', label: 'Project version' },
  { value: 'repository_file', label: 'Repository file' },
  { value: 'ci_run', label: 'CI run' },
  { value: 'external_url', label: 'External URL' },
]
const STATUSES: TaskDeliverableStatus[] = ['planned', 'available', 'verified', 'superseded']
const nativeField: Partial<Record<TaskDeliverableKind, keyof Draft>> = {
  project_document: 'project_document_id', board: 'board_id',
  bpmn_definition: 'bpmn_definition_id', project_version: 'project_version_id',
}
const emptyDraft = (index: number): Draft => ({
  external_key: `deliverable-${index + 1}`, kind: 'external_url', title: '', status: 'planned', sort_order: index,
})

export function DeliverablesEditor({ task, deliverables, resourceOptions = [], resourcesLoading = false, resourcesError = '', onReloadResources, onSave, onClose }: Props) {
  const [drafts, setDrafts] = useState<Draft[]>(() => deliverables.map((item) => ({ ...item })))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])
  const update = (index: number, patch: Partial<Draft>) => setDrafts((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item))
  const save = async () => {
    setBusy(true)
    setError('')
    try {
      await onSave(drafts.map((item, index) => ({ ...item, sort_order: index })))
      onClose()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return createPortal(<div className="deliverables-editor-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className="deliverables-editor" role="dialog" aria-modal="true" aria-labelledby="deliverables-editor-title">
      <header><div><span>Activity outputs</span><h2 id="deliverables-editor-title">Deliverables · {task.title}</h2><p>Attach up to 20 verified project, repository, CI, or external resources.</p></div><button type="button" aria-label="Close deliverables editor" onClick={onClose}>×</button></header>
      <div className="deliverables-editor__body">
        {!drafts.length && <p className="deliverables-editor__empty">No structured deliverables yet.</p>}
        {drafts.map((item, index) => {
          const refField = nativeField[item.kind]
          const nativeOptions = refField ? resourceOptions.filter((option) => option.kind === item.kind) : []
          const currentReference = refField ? String(item[refField] || '') : ''
          const currentReferenceMissing = Boolean(currentReference) && !nativeOptions.some((option) => option.id === currentReference)
          return <fieldset key={item.id || `${index}:${item.external_key}`} className="deliverable-form"><legend>Deliverable {index + 1}</legend>
            <div className="deliverable-form__primary">
              <label>Title<input aria-label={`Title for deliverable ${index + 1}`} required maxLength={300} value={item.title} onChange={(event) => update(index, { title: event.target.value })} /></label>
              <label>Key<input aria-label={`Key for deliverable ${index + 1}`} required maxLength={80} pattern="[A-Za-z0-9][A-Za-z0-9._:-]{0,79}" value={item.external_key} onChange={(event) => update(index, { external_key: event.target.value })} /></label>
              <label>Kind<select aria-label={`Kind for deliverable ${index + 1}`} value={item.kind} onChange={(event) => {
                const kind = event.target.value as TaskDeliverableKind
                update(index, { kind, project_document_id: null, board_id: null, bpmn_definition_id: null, project_version_id: null })
              }}>{KINDS.map((kind) => <option value={kind.value} key={kind.value}>{kind.label}</option>)}</select></label>
              <label>Status<select aria-label={`Status for deliverable ${index + 1}`} value={item.status} onChange={(event) => update(index, { status: event.target.value as TaskDeliverableStatus })}>{STATUSES.map((status) => <option value={status} key={status}>{status}</option>)}</select></label>
            </div>
            {refField && <label>Costruct resource<select aria-label={`Costruct resource for deliverable ${index + 1}`} required disabled={resourcesLoading} value={currentReference} onChange={(event) => update(index, { [refField]: event.target.value || null })}>
              <option value="">{resourcesLoading ? 'Loading project resources…' : `Select ${KINDS.find((kind) => kind.value === item.kind)?.label.toLowerCase()}`}</option>
              {currentReferenceMissing && <option value={currentReference}>Current reference · {currentReference}</option>}
              {nativeOptions.map((option) => <option key={option.id} value={option.id}>{option.label} · {option.detail}</option>)}
            </select></label>}
            {item.kind === 'repository_file' && <div className="deliverable-form__repository">
              <label>Repository<input aria-label={`Repository for deliverable ${index + 1}`} required maxLength={200} placeholder="owner/repository" value={item.repository || ''} onChange={(event) => update(index, { repository: event.target.value })} /></label>
              <label>Source revision<input aria-label={`Source revision for deliverable ${index + 1}`} required minLength={40} maxLength={40} placeholder="40-character commit" value={item.source_revision || ''} onChange={(event) => update(index, { source_revision: event.target.value })} /></label>
              <label>Repository path<input aria-label={`Repository path for deliverable ${index + 1}`} required maxLength={1000} placeholder="evidence/stages/S03/summary.md" value={item.repository_path || ''} onChange={(event) => update(index, { repository_path: event.target.value })} /></label>
              <label>SHA-256<input aria-label={`SHA-256 for deliverable ${index + 1}`} minLength={64} maxLength={64} value={item.sha256 || ''} onChange={(event) => update(index, { sha256: event.target.value })} /></label>
            </div>}
            {(item.kind === 'repository_file' || item.kind === 'ci_run' || item.kind === 'external_url') && <label>URL<input aria-label={`URL for deliverable ${index + 1}`} type="url" required={item.kind !== 'repository_file'} maxLength={2048} value={item.external_url || ''} onChange={(event) => update(index, { external_url: event.target.value })} /></label>}
            <label>Notes<textarea aria-label={`Notes for deliverable ${index + 1}`} maxLength={4000} value={item.notes || ''} onChange={(event) => update(index, { notes: event.target.value })} /></label>
            <button type="button" className="danger" aria-label={`Remove ${item.title || `deliverable ${index + 1}`}`} onClick={() => setDrafts((current) => current.filter((_, itemIndex) => itemIndex !== index))}>Remove</button>
          </fieldset>
        })}
        {resourcesError && <p className="deliverables-editor__error" role="alert">Project resources could not be loaded: {resourcesError}{onReloadResources && <button type="button" onClick={onReloadResources}>Retry</button>}</p>}
        {error && <p className="deliverables-editor__error" role="alert">{error}</p>}
      </div>
      <footer><button type="button" disabled={busy || drafts.length >= 20} onClick={() => setDrafts((current) => [...current, emptyDraft(current.length)])}>＋ Add deliverable</button><span /><button type="button" onClick={onClose} disabled={busy}>Cancel</button><button className="primary-button" type="button" disabled={busy || resourcesLoading || Boolean(resourcesError) || drafts.some((item) => {
        const refField = nativeField[item.kind]
        return !item.title.trim() || !item.external_key.trim() || Boolean(refField && !item[refField])
      })} onClick={() => void save()}>{busy ? 'Saving…' : 'Save deliverables'}</button></footer>
    </section>
  </div>, document.body)
}
