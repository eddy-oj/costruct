import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { TimelineLane } from '../types'
import { timelineLaneTreeRows } from './laneHierarchy'

interface Props {
  lanes: TimelineLane[]
  onAdd: (label: string, parentId?: string | null) => Promise<void>
  onRename: (lane: TimelineLane, label: string) => Promise<void>
  onReorder: (lane: TimelineLane, target: TimelineLane, position: 'before' | 'after' | 'inside') => Promise<void>
  onRemove: (lane: TimelineLane) => Promise<void>
  canRemove?: boolean
  onClose: () => void
}

export function TimelineLanesModal({ lanes, onAdd, onRename, onReorder, onRemove, canRemove = true, onClose }: Props) {
  const rows = useMemo(() => timelineLaneTreeRows(lanes), [lanes])
  const [newLabel, setNewLabel] = useState('')
  const [newParentId, setNewParentId] = useState('')
  const [editingId, setEditingId] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [draggedId, setDraggedId] = useState<string | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const [menu, setMenu] = useState<{ laneId: string | null; x: number; y: number } | null>(null)
  const newInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    newInput.current?.focus()
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') menu ? setMenu(null) : onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [menu, onClose])

  const add = async () => {
    const label = newLabel.trim()
    if (!label || busy) return
    setBusy(true)
    try {
      if (newParentId) await onAdd(label, newParentId)
      else await onAdd(label)
      setNewLabel('')
    } finally { setBusy(false) }
  }
  const remove = async (lane: TimelineLane) => { if (!busy) { setBusy(true); try { await onRemove(lane) } finally { setBusy(false) } } }
  const rename = async (lane: TimelineLane) => {
    const label = draft.trim()
    if (!label || busy) return
    if (label !== lane.label) { setBusy(true); try { await onRename(lane, label) } finally { setBusy(false) } }
    setEditingId(null)
  }
  const reorder = async (lane: TimelineLane, target: TimelineLane, position: 'before' | 'after' | 'inside') => {
    if (busy || lane.id === target.id) return
    setBusy(true)
    try { await onReorder(lane, target, position); setAnnouncement(`${lane.label} moved ${position} ${target.label}`) }
    finally { setBusy(false); setDraggedId(null) }
  }
  const beginAdd = (parentId: string | null) => { setNewParentId(parentId || ''); setMenu(null); requestAnimationFrame(() => newInput.current?.focus()) }

  return createPortal(<div className="timeline-lanes-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose() }}>
    <section className="timeline-lanes-modal" role="dialog" aria-modal="true" aria-labelledby="timeline-lanes-title">
      <header><div><span>Organise hierarchy</span><h2 id="timeline-lanes-title">Edit Lanes</h2><p>Drag between rows to reorder, or onto a row to make it a child lane.</p></div><button type="button" aria-label="Close lane editor" onClick={onClose}>×</button></header>
      <span className="sr-only" aria-live="polite">{announcement}</span>
      <div className="timeline-lanes-list" onContextMenu={(event) => { if (event.target === event.currentTarget) { event.preventDefault(); setMenu({ laneId: null, x: event.clientX, y: event.clientY }) } }}>
        {rows.map(({ lane, depth, hasChildren }, index) => <div className={`timeline-lanes-row${draggedId === lane.id ? ' is-dragging' : ''}`} style={{ paddingLeft: depth * 24 }} key={lane.id} onContextMenu={(event) => { event.preventDefault(); setMenu({ laneId: lane.id, x: event.clientX, y: event.clientY }) }} onDragOver={(event) => { if (draggedId) event.preventDefault() }} onDrop={(event) => { event.preventDefault(); const source = lanes.find((item) => item.id === draggedId); if (!source) return; const bounds = event.currentTarget.getBoundingClientRect(); const ratio = (event.clientY - bounds.top) / Math.max(1, bounds.height); void reorder(source, lane, ratio < .28 ? 'before' : ratio > .72 ? 'after' : 'inside') }}>
          {editingId === lane.id ? <form onSubmit={(event) => { event.preventDefault(); void rename(lane) }}><input aria-label={`New label for ${lane.label}`} value={draft} maxLength={200} onChange={(event) => setDraft(event.target.value)} autoFocus /><button type="submit" disabled={!draft.trim() || busy}>Save</button><button type="button" onClick={() => setEditingId(null)}>Cancel</button></form> : <><button type="button" className="timeline-lane-drag-handle" draggable={!busy} aria-label={`Reorder lane ${lane.label}. Use arrow keys to move or nest.`} title="Drag to reorder or nest" disabled={busy} onDragStart={(event) => { setDraggedId(lane.id); event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', lane.id) }} onDragEnd={() => setDraggedId(null)} onKeyDown={(event) => {
            if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return
            event.preventDefault()
            if (event.key === 'ArrowLeft' && lane.parent_id) { const parent = lanes.find((item) => item.id === lane.parent_id); if (parent) void reorder(lane, parent, 'after'); return }
            if (event.key === 'ArrowRight' && index > 0) { void reorder(lane, rows[index - 1].lane, 'inside'); return }
            const direction = event.key === 'ArrowUp' ? -1 : 1
            const siblings = rows.filter((row) => (row.lane.parent_id || null) === (lane.parent_id || null))
            const siblingIndex = siblings.findIndex((row) => row.lane.id === lane.id)
            const target = siblings[siblingIndex + direction]?.lane
            if (target) void reorder(lane, target, direction < 0 ? 'before' : 'after')
          }}>⠿</button><span><small>{hasChildren ? '▾ ' : '• '}</small>{lane.label}</span><button type="button" aria-label={`Add child lane under ${lane.label}`} title="Add child lane" disabled={busy} onClick={() => beginAdd(lane.id)}>＋</button><button type="button" aria-label={`Edit lane label for ${lane.label}`} title="Edit lane label" disabled={busy} onClick={() => { setEditingId(lane.id); setDraft(lane.label) }}>✎</button><button type="button" aria-label={`Remove lane ${lane.label}`} title={hasChildren ? 'Move or remove child lanes first' : lanes.length <= 1 ? 'A timeline must have at least one lane' : 'Remove lane'} disabled={busy || hasChildren || lanes.length <= 1 || !canRemove} onClick={() => void remove(lane)}>🗑</button></>}
        </div>)}
      </div>
      <form className="timeline-lanes-add" onSubmit={(event) => { event.preventDefault(); void add() }}><label htmlFor="timeline-lanes-new-label">New lane label</label><div><input id="timeline-lanes-new-label" ref={newInput} value={newLabel} maxLength={200} onChange={(event) => setNewLabel(event.target.value)} placeholder="Lane name" /><select aria-label="Parent lane" value={newParentId} onChange={(event) => setNewParentId(event.target.value)}><option value="">Root lane</option>{rows.map(({ lane, depth }) => <option value={lane.id} key={lane.id}>{'— '.repeat(depth)}{lane.label}</option>)}</select><button type="submit" disabled={!newLabel.trim() || busy}>Add lane</button></div></form>
      <footer><button type="button" onClick={() => beginAdd(null)}>＋ Root lane</button><button type="button" onClick={onClose}>Done</button></footer>
    </section>
    {menu && <div className="timeline-lanes-context" role="menu" style={{ left: menu.x, top: menu.y }}><button role="menuitem" onClick={() => beginAdd(null)}>Add root lane</button>{menu.laneId && <button role="menuitem" onClick={() => beginAdd(menu.laneId)}>Add child lane</button>}</div>}
  </div>, document.body)
}
