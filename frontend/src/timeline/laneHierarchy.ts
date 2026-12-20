import type { Task, TimelineHierarchyFilter, TimelineLane, TimelineLaneHierarchyFilter, TimelineTask } from '../types'

export interface TimelineLaneTreeRow {
  lane: TimelineLane
  depth: number
  hasChildren: boolean
}

export interface TimelineLaneSummaryGroup {
  lane: TimelineLane
  nodes: TimelineLane[]
  synthetic: boolean
}

const laneRank = (lane: TimelineLane) => lane.sibling_order ?? lane.sort_order

export function timelineLaneTreeRows(lanes: TimelineLane[], filter: TimelineLaneHierarchyFilter = 'all', respectCollapsed = false): TimelineLaneTreeRow[] {
  const ids = new Set(lanes.map((lane) => lane.id))
  const byParent = new Map<string | null, TimelineLane[]>()
  for (const lane of lanes) {
    const parentId = lane.parent_id && ids.has(lane.parent_id) ? lane.parent_id : null
    byParent.set(parentId, [...(byParent.get(parentId) || []), lane])
  }
  for (const siblings of byParent.values()) siblings.sort((left, right) => laneRank(left) - laneRank(right) || left.sort_order - right.sort_order || left.id.localeCompare(right.id))
  const maxDepth = filter === 'all' ? null : Math.max(0, Number(filter.slice(6)) - 1)
  const rows: TimelineLaneTreeRow[] = []
  const visited = new Set<string>()
  const visit = (parentId: string | null, depth: number) => {
    for (const lane of byParent.get(parentId) || []) {
      if (visited.has(lane.id) || (maxDepth != null && depth > maxDepth)) continue
      visited.add(lane.id)
      const hasChildren = Boolean(byParent.get(lane.id)?.length)
      rows.push({ lane, depth, hasChildren })
      if (!(respectCollapsed && lane.collapsed)) visit(lane.id, depth + 1)
    }
  }
  visit(null, 0)
  for (const lane of [...lanes].sort((left, right) => left.sort_order - right.sort_order)) {
    if (!visited.has(lane.id) && (!lane.parent_id || !ids.has(lane.parent_id))) rows.push({ lane, depth: 0, hasChildren: false })
  }
  return rows
}

export function timelineLaneDescendantIds(lanes: TimelineLane[], laneId: string): Set<string> {
  const byParent = new Map<string, string[]>()
  for (const lane of lanes) if (lane.parent_id) byParent.set(lane.parent_id, [...(byParent.get(lane.parent_id) || []), lane.id])
  const result = new Set<string>([laneId])
  const pending = [laneId]
  while (pending.length) {
    for (const child of byParent.get(pending.pop()!) || []) if (!result.has(child)) { result.add(child); pending.push(child) }
  }
  return result
}

export function timelineLaneSummaryLevel(filter: TimelineHierarchyFilter): number | null {
  const match = /^level:-([1-9]\d*)$/.exec(filter)
  return match ? Number(match[1]) : null
}

export function timelineLaneSummaryGroups(lanes: TimelineLane[], level: number): TimelineLaneSummaryGroup[] {
  const ordered = timelineLaneTreeRows(lanes)
  const roots = ordered.filter((row) => row.depth === 0).map((row) => row.lane)
  if (level <= 1) {
    const first = roots[0] || lanes[0]
    return first ? [{
      lane: { ...first, id: '__lane_summary_root__', parent_id: null, label: 'Lanes', sort_order: 0, sibling_order: 0, collapsed: false, base_height: 56 },
      nodes: roots,
      synthetic: true,
    }] : []
  }
  const byParent = new Map<string, TimelineLane[]>()
  for (const row of ordered) {
    if (!row.lane.parent_id) continue
    byParent.set(row.lane.parent_id, [...(byParent.get(row.lane.parent_id) || []), row.lane])
  }
  let frontier = roots
  let groups: TimelineLaneSummaryGroup[] = []
  for (let depth = 2; depth <= level; depth += 1) {
    groups = frontier.map((lane) => ({ lane, nodes: [lane, ...(byParent.get(lane.id) || [])], synthetic: false }))
    frontier = frontier.flatMap((lane) => byParent.get(lane.id)?.length ? byParent.get(lane.id)! : [lane])
  }
  return groups
}

export function timelineLaneSummary(lanes: TimelineLane[], schedules: TimelineTask[], laneId: string, tasks: Task[] = [], includeDescendants = true) {
  const ids = includeDescendants ? timelineLaneDescendantIds(lanes, laneId) : new Set([laneId])
  const included = schedules.filter((item) => ids.has(item.lane_id))
  if (!included.length) return null
  const taskById = new Map(tasks.map((task) => [task.id, task]))
  return {
    start: included.reduce((value, item) => item.start_date < value ? item.start_date : value, included[0].start_date),
    finish: included.reduce((value, item) => item.finish_date > value ? item.finish_date : value, included[0].finish_date),
    taskCount: included.length,
    completedTaskCount: included.filter((item) => taskById.get(item.task_id)?.status === 'complete').length,
  }
}
