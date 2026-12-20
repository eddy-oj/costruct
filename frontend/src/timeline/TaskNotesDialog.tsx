import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { Task, TaskNotesIntent } from '../types'
import { formatBlockerNotes, parseBlockerNotes } from './blockerNotes'

interface Props {
  task: Task
  canEdit: boolean
  intent: TaskNotesIntent
  onSave: (description: string) => Promise<void>
  onClose: () => void
}

export function TaskNotesDialog({ task, canEdit, intent, onSave, onClose }: Props) {
  const [description, setDescription] = useState(task.description)
  const initialBlockerNotes = parseBlockerNotes(task.description)
  const [blocker, setBlocker] = useState(initialBlockerNotes.blocker)
  const [supportingNotes, setSupportingNotes] = useState(initialBlockerNotes.supportingNotes)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const isBlockTransition = intent === 'block'
  const isBlockedContext = isBlockTransition || intent === 'blocked-notes'

  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])

  const save = async () => {
    if (isBlockedContext && !blocker.trim()) {
      setError('Enter the blocker before saving this activity as blocked.')
      return
    }
    setBusy(true)
    setError('')
    try {
      await onSave(isBlockedContext ? formatBlockerNotes(blocker, supportingNotes) : description)
      onClose()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const title = isBlockedContext ? `Blocker notes · ${task.title}` : `Notes · ${task.title}`
  return createPortal(<div className="task-notes-dialog-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className={`task-notes-dialog${isBlockedContext ? ' task-notes-dialog--blocked' : ''}`} role="dialog" aria-modal="true" aria-labelledby="task-notes-dialog-title">
      <header>
        <div><span>{isBlockedContext ? 'Blocked activity' : 'Activity context'}</span><h2 id="task-notes-dialog-title">{title}</h2><p>{isBlockedContext ? 'State the blocker first. It will appear as an isolated BLOCKED line in the timeline; put evidence and recovery detail underneath.' : 'Keep the context, decisions, and constraints for this activity in one place.'}</p></div>
        <button type="button" aria-label="Close activity notes" disabled={busy} onClick={onClose}>×</button>
      </header>
      <div className="task-notes-dialog__body">
        {isBlockedContext ? <>
          <label htmlFor="task-notes-blocker">Blocker <small>Required</small></label>
          {canEdit ? <input
            id="task-notes-blocker"
            aria-label={`Blocker for ${task.title}`}
            autoFocus={shouldAutoFocusModalInput()}
            maxLength={500}
            value={blocker}
            onChange={(event) => setBlocker(event.target.value)}
            placeholder="What specifically prevents completion?"
          /> : <p className="task-notes-dialog__readonly task-notes-dialog__readonly--blocker" aria-label={`Blocker for ${task.title}`}>{blocker ? `BLOCKED — ${blocker}` : 'BLOCKED — reason missing'}</p>}
          <label htmlFor="task-notes-supporting">Supporting notes <small>Optional</small></label>
          {canEdit ? <textarea
            id="task-notes-supporting"
            aria-label={`Supporting notes for ${task.title}`}
            maxLength={19_490}
            rows={7}
            value={supportingNotes}
            onChange={(event) => setSupportingNotes(event.target.value)}
            placeholder="Evidence, owner, recovery action, or decision needed"
          /> : <p className="task-notes-dialog__readonly" aria-label={`Supporting notes for ${task.title}`}>{supportingNotes || 'No supporting notes have been added.'}</p>}
        </> : <>
          <label htmlFor="task-notes-description">Notes</label>
          {canEdit ? <textarea
            id="task-notes-description"
            aria-label={`Notes for ${task.title}`}
            autoFocus={shouldAutoFocusModalInput()}
            maxLength={20_000}
            rows={9}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="Add activity notes"
          /> : <p className="task-notes-dialog__readonly" aria-label={`Notes for ${task.title}`}>{description || 'No notes have been added.'}</p>}
        </>}
        {error && <p className="task-notes-dialog__error" role="alert">{error}</p>}
      </div>
      <footer>
        <span />
        {canEdit ? <><button type="button" disabled={busy} onClick={onClose}>Cancel</button><button className="primary-button" type="button" disabled={busy} onClick={() => void save()}>{busy ? 'Saving…' : isBlockTransition ? 'Mark blocked' : isBlockedContext ? 'Save blocker notes' : 'Save notes'}</button></> : <button type="button" onClick={onClose}>Close</button>}
      </footer>
    </section>
  </div>, document.body)
}
