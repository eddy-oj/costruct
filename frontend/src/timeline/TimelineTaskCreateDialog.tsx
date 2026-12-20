import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { TimelineLane } from '../types'

export interface TimelineTaskCreateValues {
  name: string
  startDate: string
  finishDate: string
  laneId: string
  isMilestone: boolean
}

interface Props {
  initialValues: TimelineTaskCreateValues
  lanes: TimelineLane[]
  laneLocked: boolean
  parentBounds?: { startDate: string; finishDate: string }
  onClose: () => void
  onSubmit: (values: TimelineTaskCreateValues) => Promise<void>
}

export function TimelineTaskCreateDialog({ initialValues, lanes, laneLocked, parentBounds, onClose, onSubmit }: Props) {
  const titleId = useId()
  const dialogRef = useRef<HTMLFormElement>(null)
  const nameRef = useRef<HTMLInputElement>(null)
  const [values, setValues] = useState(initialValues)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (shouldAutoFocusModalInput()) nameRef.current?.focus()
    else dialogRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !saving) onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose, saving])

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    const name = values.name.trim()
    if (!name) return setError('Task name is required.')
    if (!values.startDate || !values.finishDate) return setError('Start and finish dates are required.')
    if (values.finishDate < values.startDate) return setError('Finish must be on or after start.')
    if (!values.laneId) return setError('Choose a lane.')
    if (parentBounds && (values.startDate < parentBounds.startDate || values.finishDate > parentBounds.finishDate)) {
      return setError(`Dates must stay within the parent schedule (${parentBounds.startDate} to ${parentBounds.finishDate}).`)
    }
    setError('')
    setSaving(true)
    try {
      await onSubmit({ ...values, name })
    } catch (submitError) {
      setError((submitError as Error).message || 'The task could not be created.')
      setSaving(false)
    }
  }

  return createPortal(<div className="react-dialog-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget && !saving) onClose()
  }}>
    <form ref={dialogRef} className="react-dialog timeline-task-create-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} onSubmit={submit}>
      <header className="react-dialog__header">
        <span className="react-dialog__mark" aria-hidden="true">＋</span>
        <div><h2 id={titleId}>New task</h2><p>Add an activity to this timeline and its work breakdown structure.</p></div>
      </header>
      <div className="react-dialog__fields">
        <label>Task name<input ref={nameRef} name="name" value={values.name} placeholder="Task name" disabled={saving} onChange={(event) => setValues((current) => ({ ...current, name: event.target.value }))} /></label>
        <div className="timeline-task-create-dialog__dates">
          <label>Start<input name="start" type="date" value={values.startDate} disabled={saving} onChange={(event) => setValues((current) => ({ ...current, startDate: event.target.value }))} /></label>
          <label>Finish<input name="finish" type="date" value={values.finishDate} disabled={saving} onChange={(event) => setValues((current) => ({ ...current, finishDate: event.target.value }))} /></label>
        </div>
        <label>Lane<select name="lane" aria-label="Lane" value={values.laneId} disabled={laneLocked || saving} aria-describedby={laneLocked ? `${titleId}-lane-help` : undefined} onChange={(event) => setValues((current) => ({ ...current, laneId: event.target.value }))}>
          {lanes.map((lane) => <option key={lane.id} value={lane.id}>{lane.label}</option>)}
          {!lanes.length && <option value="__create_work_lane__">Work (created automatically)</option>}
        </select>{laneLocked && <small id={`${titleId}-lane-help`}>Sibling tasks inherit the selected task's lane.</small>}</label>
        <label>Type<select name="type" value={values.isMilestone ? 'milestone' : 'standard'} disabled={saving} onChange={(event) => setValues((current) => ({ ...current, isMilestone: event.target.value === 'milestone' }))}><option value="standard">Standard</option><option value="milestone">Milestone</option></select></label>
      </div>
      {error && <p className="react-dialog__error" role="alert">{error}</p>}
      <footer><button type="button" disabled={saving} onClick={onClose}>Cancel</button><button className="react-dialog__confirm confirm-action" disabled={saving}>{saving ? 'Creating…' : 'Create task'}</button></footer>
    </form>
  </div>, document.body)
}
