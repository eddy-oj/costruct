import { useEffect, useState, type FormEvent } from 'react'
import { createPortal } from 'react-dom'

interface Props {
  range: { start: string; finish: string }
  hasPersonalRange: boolean
  canEditSharedRange: boolean
  onApply: (scope: 'personal' | 'project', start: string, finish: string) => Promise<void>
  onReset: () => Promise<void>
  onClose: () => void
}

export function TimelineRangeModal({ range, hasPersonalRange, canEditSharedRange, onApply, onReset, onClose }: Props) {
  const [scope, setScope] = useState<'personal' | 'project'>('personal')
  const [start, setStart] = useState(range.start)
  const [finish, setFinish] = useState(range.finish)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (finish < start) { setError('Finish must be on or after start.'); return }
    setBusy(true); setError('')
    try { await onApply(scope, start, finish); onClose() }
    catch (caught) { setError((caught as Error).message) }
    finally { setBusy(false) }
  }

  const reset = async () => {
    setBusy(true); setError('')
    try { await onReset(); onClose() }
    catch (caught) { setError((caught as Error).message) }
    finally { setBusy(false) }
  }

  return createPortal(<div className="timeline-range-modal" role="presentation" onPointerDown={(event) => event.stopPropagation()} onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <form role="dialog" aria-modal="true" aria-labelledby="timeline-range-title" onSubmit={submit}>
      <header><div><span>Visible calendar</span><h2 id="timeline-range-title">Timeline date range</h2><p>Choose a personal working window or update the shared project range.</p></div><button type="button" aria-label="Close timeline date range" disabled={busy} onClick={onClose}>×</button></header>
      {error && <p className="timeline-range-modal__error" role="alert">{error}</p>}
      <div className="timeline-range-modal__dates"><label>Start date<input type="date" value={start} required onChange={(event) => setStart(event.target.value)} /></label><label>Finish date<input type="date" value={finish} required onChange={(event) => setFinish(event.target.value)} /></label></div>
      <fieldset><legend>Who should see this range?</legend><label className="timeline-range-modal__scope"><input type="radio" name="scope" value="personal" checked={scope === 'personal'} onChange={() => setScope('personal')} /><span><strong>Only me</strong><small>Save this as your personal timeline window. Project dates are unchanged.</small></span></label><label className="timeline-range-modal__scope is-shared"><input type="radio" name="scope" value="project" checked={scope === 'project'} disabled={!canEditSharedRange} onChange={() => setScope('project')} /><span><strong>All project users</strong><small>{canEditSharedRange ? 'Update the canonical range and immediately clear every personal window.' : 'Requires a Project Editor, Administrator or Owner role.'}</small></span></label></fieldset>
      <footer>{hasPersonalRange ? <button type="button" className="timeline-range-modal__reset" disabled={busy} onClick={() => void reset()}>Reset to shared range</button> : <span />}<div><button type="button" disabled={busy} onClick={onClose}>Cancel</button><button type="submit" disabled={busy}>{busy ? 'Applying…' : scope === 'personal' ? 'Apply for me' : 'Apply for everyone'}</button></div></footer>
    </form>
  </div>, document.body)
}
