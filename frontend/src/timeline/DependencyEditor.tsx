import { useMemo, useState } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { BoardSnapshot } from '../types'
import { buildWbsRows } from './wbs'

interface Props {
  snapshot: BoardSnapshot
  timelineId: string
  targetId: string
  onAdd: (predecessorId: string, successorId: string) => Promise<void>
  onRemove: (dependencyId: string) => Promise<void>
  onClose: () => void
}

export function DependencyEditor({ snapshot, timelineId, targetId, onAdd, onRemove, onClose }: Props) {
  const [query, setQuery] = useState('')
  const [adding, setAdding] = useState(false)
  const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
  const lanes = snapshot.lanes.filter((item) => item.timeline_id === timelineId).sort((a, b) => a.sort_order - b.sort_order)
  const rows = useMemo(() => buildWbsRows(schedules, lanes.map((lane) => lane.id)), [schedules, lanes])
  const taskById = new Map(snapshot.tasks.map((task) => [task.id, task]))
  const itemById = new Map(schedules.map((item) => [item.id, item]))
  const target = itemById.get(targetId)
  const targetName = target ? taskById.get(target.task_id)?.title || 'activity' : 'activity'
  const existing = (snapshot.timelineDependencies || []).filter((item) => item.timeline_id === timelineId && item.successor_id === targetId)
  const existingIds = new Set(existing.map((item) => item.predecessor_id))
  const rowById = new Map(rows.map((row) => [row.id, row]))
  const normalized = query.trim().toLowerCase()
  const candidates = rows.filter((row) => {
    if (row.id === targetId || existingIds.has(row.id)) return false
    const name = taskById.get(row.item.task_id)?.title || ''
    return !normalized || name.toLowerCase().includes(normalized) || row.code.includes(normalized)
  }).slice(0, 8)

  return <aside className="dependency-editor" role="dialog" aria-modal="false" aria-label={`Manage dependencies for ${targetName}`}>
    <header>
      <div><span>Dependencies for</span><strong>{targetName}</strong></div>
      <button aria-label="Close dependency editor" onClick={onClose}>×</button>
    </header>
    <section className="dependency-editor__existing">
      <h3>Predecessors <span>{existing.length}</span></h3>
      <div className="dependency-editor__existing-list">
        {existing.map((dependency) => {
          const item = itemById.get(dependency.predecessor_id)
          const name = item ? taskById.get(item.task_id)?.title || 'Untitled activity' : 'Unavailable activity'
          const code = rowById.get(dependency.predecessor_id)?.code
          return <div key={dependency.id}><span><strong>{code ? `${code} · ` : ''}{name}</strong><small>Finish-to-start{dependency.lag_days ? ` · ${dependency.lag_days}d lag` : ''}</small></span><button aria-label={`Remove ${name} dependency`} onClick={() => void onRemove(dependency.id)}>Remove</button></div>
        })}
        {!existing.length && <p>No predecessors have been added yet.</p>}
      </div>
    </section>
    <button
      type="button"
      className={`dependency-editor__add${adding ? ' is-open' : ''}`}
      aria-expanded={adding}
      aria-controls="dependency-editor-add-panel"
      onClick={() => {
        setAdding((current) => !current)
        if (adding) setQuery('')
      }}
    >
      <i aria-hidden="true">＋</i>
      <span><strong>Add predecessor</strong><small>{adding ? 'Hide activity search' : 'Search or pick from the timeline'}</small></span>
    </button>
    {adding && <section id="dependency-editor-add-panel" className="dependency-editor__add-panel" aria-label="Add predecessor">
      <p>Search below or click an activity directly on the timeline.</p>
      <label className="dependency-editor__search">
        <span>Search activities</span>
        <input autoFocus={shouldAutoFocusModalInput()} type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Type an activity name or WBS code…" aria-autocomplete="list" aria-controls="dependency-editor-search-results" />
      </label>
      <div id="dependency-editor-search-results" className="dependency-editor__results" aria-label="Dependency search results">
        {candidates.map((row) => {
          const name = taskById.get(row.item.task_id)?.title || 'Untitled activity'
          return <button key={row.id} onClick={() => void onAdd(row.id, targetId)}><span>{row.code}</span><strong>{name}</strong><i>＋ Add</i></button>
        })}
        {!candidates.length && <p>No matching activities are available.</p>}
      </div>
    </section>}
    <footer><button onClick={onClose}>Done</button></footer>
  </aside>
}
