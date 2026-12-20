import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import type { CombinedTimelineViewMode } from '../types'
import './CombinedTimelineDialog.css'

export interface CombinedTimelineDialogValue {
  name: string
  sourceIds: string[]
  mode: CombinedTimelineViewMode
  grouping: 'source' | 'none'
}

interface Props {
  title: string
  message: string
  options: Array<{ value: string; label: string }>
  initial: CombinedTimelineDialogValue
  minimumSources: number
  showMode: boolean
  submitLabel?: string
  onCancel: () => void
  onSubmit: (value: CombinedTimelineDialogValue) => void
}

export function CombinedTimelineDialog({ title, message, options, initial, minimumSources, showMode, submitLabel, onCancel, onSubmit }: Props) {
  const [name, setName] = useState(initial.name)
  const [selected, setSelected] = useState(() => new Set(initial.sourceIds))
  const [mode, setMode] = useState(initial.mode)
  const [grouping, setGrouping] = useState(initial.grouping)
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const nameRef = useRef<HTMLInputElement>(null)
  const visible = useMemo(() => options.filter((item) => item.label.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())), [options, query])

  useEffect(() => {
    nameRef.current?.focus()
    const keydown = (event: KeyboardEvent) => { if (event.key === 'Escape') onCancel() }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  }, [onCancel])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim()) return setError('View name is required.')
    if (selected.size < minimumSources) return setError(`Choose at least ${minimumSources} timeline${minimumSources === 1 ? '' : 's'}.`)
    onSubmit({ name: name.trim(), sourceIds: [...selected], mode, grouping })
  }

  return <div className="combined-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onCancel() }}>
    <form className="combined-dialog" role="dialog" aria-modal="true" aria-labelledby="combined-dialog-title" onSubmit={submit}>
      <header><span aria-hidden="true">◆</span><div><h2 id="combined-dialog-title">{title}</h2><p>{message}</p></div></header>
      <div className="combined-dialog__fields">
        <label>View name<input ref={nameRef} value={name} onChange={(event) => setName(event.target.value)} required /></label>
        <fieldset>
          <legend>Source timelines <b>{selected.size} selected</b></legend>
          <input aria-label="Filter source timelines" placeholder="Filter timelines…" value={query} onChange={(event) => setQuery(event.target.value)} />
          <div className="combined-dialog__sources">
            {visible.map((option) => <label key={option.value}>
              <input type="checkbox" checked={selected.has(option.value)} onChange={() => setSelected((current) => {
                const next = new Set(current)
                next.has(option.value) ? next.delete(option.value) : next.add(option.value)
                return next
              })} />
              <span>{option.label}</span>
            </label>)}
            {!visible.length && <p>No matching timelines.</p>}
          </div>
        </fieldset>
        {showMode && <div className="combined-dialog__mode" role="radiogroup" aria-label="View mode">
          <button type="button" role="radio" aria-checked={mode === 'live'} className={mode === 'live' ? 'selected' : ''} onClick={() => setMode('live')}><strong>Live presentation</strong><span>Unchanged activities stay synchronised with their source timelines.</span></button>
          <button type="button" role="radio" aria-checked={mode === 'copy'} className={mode === 'copy' ? 'selected' : ''} onClick={() => setMode('copy')}><strong>PMO working copy</strong><span>Create one independent timeline and retain links for optional propagation.</span></button>
        </div>}
        {showMode && <label>Initial grouping<select value={grouping} onChange={(event) => setGrouping(event.target.value === 'none' ? 'none' : 'source')}><option value="source">Source timeline (recommended)</option><option value="none">No grouping · unified timeline</option></select></label>}
      </div>
      {error && <p className="combined-dialog__error" role="alert">{error}</p>}
      <footer><button type="button" onClick={onCancel}>Cancel</button><button type="submit">{submitLabel || (showMode ? 'Create view' : 'Save timelines')}</button></footer>
    </form>
  </div>
}
