import { useEffect, useRef, useState } from 'react'
import './CombinedTimelineView.css'

export function TimelineSettingPopover({ label, valueLabel, value, options, shared, canShare, hasPersonalOverride, onApply, onUseShared, ariaPrefix = 'Combined timeline' }: {
  label: string
  valueLabel: string
  value: string
  options: Array<{ value: string; label: string }>
  shared: string
  canShare: boolean
  hasPersonalOverride: boolean
  onApply: (value: string, scope: 'personal' | 'project') => Promise<void>
  onUseShared: () => Promise<void>
  ariaPrefix?: string
}) {
  const [draft, setDraft] = useState(value)
  const [share, setShare] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const details = useRef<HTMLDetailsElement>(null)
  useEffect(() => setDraft(value), [value])

  const apply = async () => {
    setBusy(true); setError('')
    try {
      await onApply(draft, share ? 'project' : 'personal')
      details.current?.removeAttribute('open')
      setShare(false)
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <details className="combined-timeline-setting" ref={details}>
    <summary><span>{label}</span><strong>{valueLabel}</strong></summary>
    <div className="combined-timeline-setting__popover">
      <label><span>{label}</span><select aria-label={`${ariaPrefix} ${label.toLocaleLowerCase()}`} value={draft} onChange={(event) => setDraft(event.target.value)}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select></label>
      {canShare && <label className="combined-timeline-setting__share"><input type="checkbox" checked={share} onChange={(event) => setShare(event.target.checked)} />Set for everyone</label>}
      <small>Shared setting: {options.find((option) => option.value === shared)?.label || shared}</small>
      {error && <p role="alert">{error}</p>}
      <footer>
        {hasPersonalOverride ? <button type="button" disabled={busy} onClick={() => void onUseShared()}>Use shared setting</button> : <span />}
        <button type="button" disabled={busy} onClick={() => void apply()}>{busy ? 'Saving…' : 'Apply'}</button>
      </footer>
    </div>
  </details>
}

