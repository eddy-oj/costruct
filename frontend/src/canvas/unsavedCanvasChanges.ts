import type { BoardDocument } from '../types'
import { rebaseBoardChanges } from '../boardSync'
import { jsonEqual } from './jsonEqual'
import { restorePendingBpmnChanges } from './bpmnRecoveryPatches'
import { restoreRemovalView } from './bpmnRemovalRecovery'

// Stored per signed-in user and board. Only failed drafts use browser storage;
// ordinary successful edits never serialize an additional board copy here.
export function keepUnsavedCanvasChanges(key: string, baseline: BoardDocument, current: BoardDocument, bpmnCreation?: unknown | null): boolean {
  try {
    // Keep an ambiguous creation request and its visible draft in one atomic
    // storage record. Pagehide and other ordinary draft writes retain it.
    if (bpmnCreation === undefined) {
      const previous = localStorage.getItem(key)
      if (previous) {
        try {
          const saved = JSON.parse(previous)
          if (saved.baseline?.id === baseline.id && saved.current?.id === current.id) bpmnCreation = saved.bpmnCreation
        } catch { /* Replace an unreadable old board draft. */ }
      }
    }
    // A plain draft keeps only what changed. Copying both whole boards exceeded the
    // browser's storage limit on large boards (a DBML database alone can hold
    // megabytes of schema), so their failed saves were lost on reload. A BPMN
    // recovery record keeps whole boards because its restore reads the full view.
    const draft = bpmnCreation ? { baseline, current } : compactCanvasDraft(baseline, current)
    localStorage.setItem(key, JSON.stringify({ ...draft, ...(bpmnCreation ? { bpmnCreation } : {}) }))
    return true
  } catch { return false }
}

const NESTED_FIELDS = new Set(['style', 'label', 'payload', 'source', 'target'])

function compactEntity(before: Record<string, unknown>, after: Record<string, unknown>) {
  const previous: Record<string, unknown> = { id: before.id }
  const next: Record<string, unknown> = { id: after.id }
  for (const field of new Set([...Object.keys(before), ...Object.keys(after)])) {
    if (field === 'id' || jsonEqual(before[field], after[field])) continue
    const left = before[field], right = after[field]
    if (NESTED_FIELDS.has(field) && left && right && typeof left === 'object' && typeof right === 'object' && !Array.isArray(left) && !Array.isArray(right)) {
      const leftObject = left as Record<string, unknown>, rightObject = right as Record<string, unknown>
      const keys = [...new Set([...Object.keys(leftObject), ...Object.keys(rightObject)])].filter((key) => !jsonEqual(leftObject[key], rightObject[key]))
      previous[field] = Object.fromEntries(keys.filter((key) => key in leftObject).map((key) => [key, leftObject[key]]))
      next[field] = Object.fromEntries(keys.filter((key) => key in rightObject).map((key) => [key, rightObject[key]]))
    } else {
      if (field in before) previous[field] = left
      if (field in after) next[field] = right
    }
  }
  return [previous, next] as const
}

/** The smallest baseline/current pair that rebaseBoardChanges turns back into the same edits. */
export function compactCanvasDraft(baseline: BoardDocument, current: BoardDocument): { baseline: BoardDocument; current: BoardDocument } {
  const shell = (board: BoardDocument): BoardDocument => ({ ...board, nodes: {}, edges: {}, order: [] })
  const compactBaseline = shell(baseline), compactCurrent = shell(current)
  for (const field of ['nodes', 'edges'] as const) {
    const before = baseline[field] as Record<string, unknown>, after = current[field] as Record<string, unknown>
    const target = { before: compactBaseline[field] as Record<string, unknown>, after: compactCurrent[field] as Record<string, unknown> }
    for (const [id, item] of Object.entries(after)) {
      const previous = before[id]
      if (!previous) { target.after[id] = item; continue }
      if (jsonEqual(previous, item)) continue
      const [left, right] = compactEntity(previous as Record<string, unknown>, item as Record<string, unknown>)
      target.before[id] = left
      target.after[id] = right
    }
    for (const id of Object.keys(before)) if (!(id in after)) target.before[id] = { id }
  }
  return { baseline: compactBaseline, current: compactCurrent }
}
export function restoreUnsavedCanvasChanges(key: string, authoritative: BoardDocument): BoardDocument | null {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return null
    const { baseline, current, bpmnCreation } = JSON.parse(raw)
    if (baseline.id !== authoritative.id || current.id !== authoritative.id || !baseline.nodes || !current.nodes || !baseline.edges || !current.edges) return null
    const restored = rebaseBoardChanges(authoritative, baseline, current)
    // An undone, unacknowledged creation is absent from both the original
    // baseline and current draft. The ordinary diff cannot express that Undo
    // when the server accepted the creation before its reply was lost.
    if (bpmnCreation?.request?.board_id === authoritative.id) {
      if (bpmnCreation.mode === 'remove' && Array.isArray(bpmnCreation.nodes) && Array.isArray(bpmnCreation.edges)) {
        restoreRemovalView(restored, current, bpmnCreation, authoritative)
        return restored
      }
      if (bpmnCreation.mode === 'change' && Array.isArray(bpmnCreation.changes)) restorePendingBpmnChanges(restored, current, bpmnCreation.changes)
      for (const field of ['nodes', 'edges'] as const) {
        const rows = bpmnCreation[field]
        if (!Array.isArray(rows)) continue
        for (const row of rows) if (row?.board_id === authoritative.id && typeof row.id === 'string'
            && !Object.hasOwn(current[field], row.id)) delete restored[field][row.id]
      }
      restored.order = restored.order.filter(id => restored.nodes[id] || restored.edges[id])
    }
    return restored
  } catch { return null }
}
export function clearUnsavedCanvasChanges(key: string) {
  try { localStorage.removeItem(key) } catch { /* Storage can be unavailable. */ }
}
