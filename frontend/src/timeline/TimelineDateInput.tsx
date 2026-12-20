import { useEffect, useRef, useState } from 'react'
import { formatTimelineDate, parseTimelineDate } from './dateFormat'

interface Props {
  label: string
  value: string
  onCommit: (isoDate: string) => void
  disabled?: boolean
}

export function TimelineDateInput({ label, value, onCommit, disabled = false }: Props) {
  const [draft, setDraft] = useState(() => formatTimelineDate(value))
  const [invalid, setInvalid] = useState(false)
  const pickerRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    setDraft(formatTimelineDate(value))
    setInvalid(false)
  }, [value])

  const commit = () => {
    const parsed = parseTimelineDate(draft)
    if (!parsed) {
      setInvalid(true)
      return
    }
    setInvalid(false)
    setDraft(formatTimelineDate(parsed))
    if (parsed !== value) onCommit(parsed)
  }

  const openPicker = () => {
    if (disabled) return
    const picker = pickerRef.current
    if (!picker) return
    try {
      if (typeof picker.showPicker === 'function') picker.showPicker()
      else picker.click()
    } catch {
      picker.click()
    }
  }

  return <span className="timeline-date-field">
    <input
      className="timeline-date-input"
      type="text"
      inputMode="text"
      aria-label={label}
      aria-invalid={invalid}
      title={invalid ? 'Enter a valid date such as 20-Mar-26' : 'Click for calendar or type DD-MMM-YY'}
      placeholder="20-Mar-26"
      spellCheck={false}
      disabled={disabled}
      value={draft}
      onClick={openPicker}
      onChange={(event) => { setDraft(event.target.value); if (invalid) setInvalid(false) }}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur()
        if (event.key === 'Escape') {
          setDraft(formatTimelineDate(value))
          setInvalid(false)
          event.currentTarget.blur()
        }
      }}
    />
    <button type="button" className="timeline-date-picker-button" aria-label={`Open calendar for ${label}`} title="Open calendar" disabled={disabled} onPointerDown={(event) => event.preventDefault()} onClick={openPicker}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3v3m10-3v3M4 9h16M5 5h14a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z" /></svg>
    </button>
    <input
      ref={pickerRef}
      className="timeline-native-date-picker"
      type="date"
      tabIndex={-1}
      aria-hidden="true"
      disabled={disabled}
      value={value}
      onChange={(event) => {
        const picked = event.target.value
        if (!picked) return
        setDraft(formatTimelineDate(picked))
        setInvalid(false)
        if (picked !== value) onCommit(picked)
      }}
    />
  </span>
}
