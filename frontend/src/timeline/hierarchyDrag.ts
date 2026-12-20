import type { TimelineTask } from '../types'

export const DRAG_FOLD_THRESHOLD = 20

export function timelineDescendants(rootId: string, items: TimelineTask[]): TimelineTask[] {
  const children = new Map<string, TimelineTask[]>()
  for (const item of items) {
    if (!item.parent_id) continue
    children.set(item.parent_id, [...(children.get(item.parent_id) || []), item])
  }
  const result: TimelineTask[] = []
  const queue = [...(children.get(rootId) || [])]
  while (queue.length) {
    const item = queue.shift()!
    result.push(item)
    queue.push(...(children.get(item.id) || []))
  }
  return result
}

export const shouldFoldDragBranch = (descendantCount: number) => descendantCount > DRAG_FOLD_THRESHOLD

export function fallsOutsideParent(item: TimelineTask, startDate: string, finishDate: string, items: TimelineTask[]) {
  const parent = item.parent_id ? items.find((candidate) => candidate.id === item.parent_id) : undefined
  return Boolean(parent && (startDate < parent.start_date || finishDate > parent.finish_date))
}
