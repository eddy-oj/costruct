import { useEffect, useRef, useState } from 'react'
import type { DefinitionSource } from './types'

interface Props {
  sources: DefinitionSource[]
  syncingSourceIds: ReadonlySet<string>
  onSyncSource: (source: DefinitionSource) => void
  onSyncAll: () => void
  onManage: () => void
}

const syncIconPath = 'M21 12a9 9 0 0 1-15.4 6.4L3 16m0 5v-5h5M3 12a9 9 0 0 1 15.4-6.4L21 8m0-5v5h-5'
const sourceNeedsAttention = (source: DefinitionSource) => Boolean(source.last_error || (source.last_attempted_at && source.verification_state === 'cannot_verify'))

const sourceStatus = (source: DefinitionSource) => {
  if (sourceNeedsAttention(source)) return 'Needs attention'
  if (!source.last_succeeded_at) return 'Not yet synchronised'
  const value = new Date(source.last_succeeded_at)
  return Number.isNaN(value.valueOf()) ? 'Synchronised' : `Last synchronised ${value.toLocaleString()}`
}

export function ExplorerSourceSyncMenu({ sources, syncingSourceIds, onSyncSource, onSyncAll, onManage }: Props) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const firstActionRef = useRef<HTMLButtonElement>(null)
  const anySyncing = syncingSourceIds.size > 0
  const needsAttention = sources.some(sourceNeedsAttention)

  useEffect(() => {
    if (!open) return
    firstActionRef.current?.focus()

    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (event.target instanceof Node && rootRef.current?.contains(event.target)) return
      setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setOpen(false)
      triggerRef.current?.focus()
    }

    window.addEventListener('pointerdown', closeOnOutsidePointer)
    window.addEventListener('keydown', closeOnEscape)
    return () => {
      window.removeEventListener('pointerdown', closeOnOutsidePointer)
      window.removeEventListener('keydown', closeOnEscape)
    }
  }, [open])

  const runAndKeepOpen = (action: () => void) => action()
  const manage = () => {
    setOpen(false)
    onManage()
  }

  return <div className="workspace-navigation-source-sync" ref={rootRef}>
    <button
      ref={triggerRef}
      className={`${anySyncing ? 'is-syncing ' : ''}${needsAttention ? 'needs-attention' : ''}`.trim() || undefined}
      type="button"
      aria-label={`Synchronise connected sources${needsAttention ? ', attention required' : ''}`}
      aria-haspopup="dialog"
      aria-expanded={open}
      aria-controls="workspace-navigation-source-sync-panel"
      data-tooltip="Connected sources"
      onClick={() => setOpen((current) => !current)}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d={syncIconPath} /></svg>
      {needsAttention && <i aria-hidden="true" />}
    </button>
    {open && <section id="workspace-navigation-source-sync-panel" className="workspace-navigation-source-sync__panel" role="dialog" aria-label="Connected sources">
      <header><div><strong>Connected sources</strong><small>{sources.length} active {sources.length === 1 ? 'source' : 'sources'}</small></div></header>
      <div className="workspace-navigation-source-sync__sources">
        {sources.map((source, index) => {
          const syncing = syncingSourceIds.has(source.id)
          return <article className={sourceNeedsAttention(source) ? 'needs-attention' : undefined} key={source.id}>
            <span aria-hidden="true">{source.name.trim().slice(0, 1).toUpperCase() || 'S'}</span>
            <div><strong>{source.name}</strong><small>{syncing ? 'Synchronising…' : sourceStatus(source)}</small></div>
            <button
              ref={index === 0 ? firstActionRef : undefined}
              className={syncing ? 'is-syncing' : undefined}
              type="button"
              disabled={syncing}
              aria-label={`Synchronise ${source.name}`}
              title={`Synchronise ${source.name}`}
              onClick={() => runAndKeepOpen(() => onSyncSource(source))}
            ><svg viewBox="0 0 24 24" aria-hidden="true"><path d={syncIconPath} /></svg></button>
          </article>
        })}
      </div>
      <footer>
        {sources.length > 1 && <button type="button" disabled={anySyncing} onClick={() => runAndKeepOpen(onSyncAll)}>Synchronise all</button>}
        <button type="button" onClick={manage}>Manage connections</button>
      </footer>
    </section>}
  </div>
}
