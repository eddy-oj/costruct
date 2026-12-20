import type { WbsRow } from './wbs'

export type RowMovePosition = 'before' | 'after' | 'root_before' | 'root_after'
export interface RowDropPlan {
  sourceIds: string[]
  targetId: string
  position: RowMovePosition
  markerId: string
  edge: 'before' | 'after'
}

/** Resolve a visual insertion against the full outline, including collapsed children. */
export function planRowDrop(rows: WbsRow[], visibleRows: WbsRow[], sourceIds: string[], targetId: string, edge: 'before' | 'after', outsideRows = false): RowDropPlan | null {
  const byId = new Map(rows.map((row) => [row.id, row]))
  const selected = new Set(sourceIds)
  const ancestors = (row: WbsRow): WbsRow[] => {
    const result: WbsRow[] = []
    let parent = row.parentId ? byId.get(row.parentId) : undefined
    while (parent && !result.includes(parent)) {
      result.push(parent)
      parent = parent.parentId ? byId.get(parent.parentId) : undefined
    }
    return result
  }
  const sources = rows.filter((row) => selected.has(row.id) && !ancestors(row).some((parent) => selected.has(parent.id)))
  const hovered = byId.get(targetId)
  if (!sources.length || !hovered) return null
  const sourceSet = new Set(sources.map((row) => row.id))
  const parentId = sources[0].parentId
  const sameParent = sources.every((row) => row.parentId === parentId)
  const parent = parentId ? byId.get(parentId) : undefined
  // A pointer over a sibling remains inside the group, even at the last
  // sibling's lower edge. Blank space below the table is outside the group.
  const insideParent = sameParent && parent && !outsideRows && ancestors(hovered).some((row) => row.id === parent.id)
  let target: WbsRow | undefined
  let position: RowMovePosition
  if (insideParent) {
    target = [hovered, ...ancestors(hovered)].find((row) => row.parentId === parentId)
    position = edge
  } else {
    target = [...ancestors(hovered)].pop() || hovered
    position = parentId || !sameParent ? `root_${edge}` : edge
  }
  if (!target || sourceSet.has(target.id) || ancestors(target).some((row) => sourceSet.has(row.id))) return null
  const marker = edge === 'after'
    ? visibleRows.filter((row) => row.id === target.id || ancestors(row).some((parent) => parent.id === target.id)).at(-1)
    : target
  return { sourceIds: sources.map((row) => row.id), targetId: target.id, position, markerId: marker?.id || target.id, edge }
}
