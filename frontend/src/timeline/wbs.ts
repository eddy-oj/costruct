import type { Assignment, TimelineHierarchyFilter, TimelineSortMode, TimelineTask } from '../types'

export interface WbsRow {
  item: TimelineTask
  id: string
  parentId: string | null
  depth: number
  path: number[]
  code: string
}

export interface ResolvedTimelineView {
  rows: WbsRow[]
  schedules: TimelineTask[]
  matchingRowIds: Set<string>
  contextRowIds: Set<string>
  matchingCount: number
}

function safeParents(items: TimelineTask[]): Map<string, string | null> {
  const ids = new Set(items.map((item) => item.id))
  const parents = new Map(items.map((item) => [item.id, item.parent_id && item.parent_id !== item.id && ids.has(item.parent_id) ? item.parent_id : null]))
  for (const id of ids) {
    const seen = new Set([id])
    let cursor = parents.get(id)
    while (cursor) {
      if (seen.has(cursor)) {
        parents.set(id, null)
        break
      }
      seen.add(cursor)
      cursor = parents.get(cursor)
    }
  }
  return parents
}

export function buildWbsRows(items: TimelineTask[], laneOrder: string[] = []): WbsRow[] {
  const parents = safeParents(items)
  const lanePosition = new Map(laneOrder.map((id, index) => [id, index]))
  const fallback = new Map([...items].sort((a, b) =>
    (lanePosition.get(a.lane_id) ?? Number.MAX_SAFE_INTEGER) - (lanePosition.get(b.lane_id) ?? Number.MAX_SAFE_INTEGER) ||
    a.stack_index - b.stack_index ||
    a.start_date.localeCompare(b.start_date) ||
    a.id.localeCompare(b.id),
  ).map((item, index) => [item.id, index]))
  const children = new Map<string, TimelineTask[]>()
  for (const item of items) {
    const key = parents.get(item.id) || '__root__'
    const values = children.get(key) || []
    values.push(item)
    children.set(key, values)
  }
  for (const siblings of children.values()) siblings.sort((a, b) => a.sibling_order - b.sibling_order || (fallback.get(a.id)! - fallback.get(b.id)!))
  const rows: WbsRow[] = []
  const visited = new Set<string>()
  const visit = (parentId: string | null, prefix: number[]) => {
    for (const [index, item] of (children.get(parentId || '__root__') || []).entries()) {
      if (visited.has(item.id)) continue
      visited.add(item.id)
      const path = [...prefix, index + 1]
      rows.push({ item, id: item.id, parentId, depth: path.length - 1, path, code: path.join('.') })
      visit(item.id, path)
    }
  }
  visit(null, [])
  for (const item of items) {
    if (!visited.has(item.id)) {
      const path = [rows.filter((row) => row.depth === 0).length + 1]
      rows.push({ item, id: item.id, parentId: null, depth: 0, path, code: path.join('.') })
    }
  }
  return rows
}

function sortedWbsRows(rows: WbsRow[], sortMode: TimelineSortMode): WbsRow[] {
  if (sortMode === 'outline') return rows
  const children = new Map<string, WbsRow[]>()
  for (const row of rows) {
    const key = row.parentId || '__root__'
    children.set(key, [...(children.get(key) || []), row])
  }
  const direction = sortMode === 'start_desc' ? -1 : 1
  const compare = (left: WbsRow, right: WbsRow) =>
    left.item.start_date.localeCompare(right.item.start_date) * direction ||
    left.item.finish_date.localeCompare(right.item.finish_date) * direction ||
    left.item.sibling_order - right.item.sibling_order ||
    left.id.localeCompare(right.id)
  const ordered: WbsRow[] = []
  const visit = (parentId: string | null) => {
    for (const row of [...(children.get(parentId || '__root__') || [])].sort(compare)) {
      ordered.push(row)
      visit(row.id)
    }
  }
  visit(null)
  return ordered
}

function rowAndAncestorIds(rows: WbsRow[], requestedIds: Set<string>): Set<string> {
  const byId = new Map(rows.map((row) => [row.id, row]))
  const included = new Set<string>()
  for (const requestedId of requestedIds) {
    let row = byId.get(requestedId)
    while (row && !included.has(row.id)) {
      included.add(row.id)
      row = row.parentId ? byId.get(row.parentId) : undefined
    }
  }
  return included
}

export function resolveTimelineView(
  items: TimelineTask[],
  laneOrder: string[],
  hierarchyFilter: TimelineHierarchyFilter,
  expanded: Set<string>,
  selectedItemId: string | null = null,
  assignments: Assignment[] = [],
  userFilterIds: string[] = [],
  sortMode: TimelineSortMode = 'outline',
): ResolvedTimelineView {
  const fullRows = buildWbsRows(items, laneOrder)
  const orderedRows = sortedWbsRows(fullRows, sortMode)
  const selectedUsers = new Set(userFilterIds)
  const matchingTaskIds = new Set(assignments
    .filter((assignment) => assignment.user_id && selectedUsers.has(assignment.user_id))
    .map((assignment) => assignment.task_id))
  const matchingRowIds = new Set(fullRows.filter((row) => matchingTaskIds.has(row.item.task_id)).map((row) => row.id))
  const filterActive = selectedUsers.size > 0

  let rows: WbsRow[]
  let contextRowIds = new Set<string>()
  if (filterActive) {
    const requestedIds = new Set(matchingRowIds)
    if (selectedItemId) requestedIds.add(selectedItemId)
    const includedIds = rowAndAncestorIds(fullRows, requestedIds)
    rows = orderedRows.filter((row) => includedIds.has(row.id))
    contextRowIds = new Set(rows.filter((row) => !matchingRowIds.has(row.id)).map((row) => row.id))
  } else if (isLaneSummaryHierarchyFilter(hierarchyFilter)) {
    rows = orderedRows
  } else {
    rows = filteredWbsRows(orderedRows, hierarchyFilter, expanded, selectedItemId)
  }

  const visibleItems = rows.map((row) => row.item)
  const displayStacks = new Map<string, Map<string, number>>()
  for (const laneId of laneOrder) {
    const laneItems = visibleItems.filter((item) => item.lane_id === laneId)
    displayStacks.set(laneId, new Map(laneItems.map((item, index) => [item.id, index])))
  }
  const schedules = visibleItems.map((item) => ({
    ...item,
    stack_index: displayStacks.get(item.lane_id)?.get(item.id) ?? item.stack_index,
  }))
  return { rows, schedules, matchingRowIds, contextRowIds, matchingCount: filterActive ? matchingRowIds.size : items.length }
}

export function visibleWbsRows(rows: WbsRow[], expanded: Set<string>): WbsRow[] {
  const hiddenParents = new Set<string>()
  const result: WbsRow[] = []
  for (const row of rows) {
    if (row.parentId && hiddenParents.has(row.parentId)) hiddenParents.add(row.id)
    else result.push(row)
    if (!expanded.has(row.id)) hiddenParents.add(row.id)
  }
  return result
}

export function hierarchyFilterDepth(filter: TimelineHierarchyFilter): number | null {
  if (filter === 'all') return null
  const depth = Number(filter.slice('level:'.length))
  return Number.isInteger(depth) && depth > 0 ? depth : 1
}

export function isTimelineHierarchyFilter(value: string): value is TimelineHierarchyFilter {
  return value === 'all' || /^level:-?[1-9]\d*$/.test(value)
}

export function isLaneSummaryHierarchyFilter(value: TimelineHierarchyFilter): boolean {
  return /^level:-[1-9]\d*$/.test(value)
}

export function canToggleWbsBranch(rowDepth: number, filter: TimelineHierarchyFilter): boolean {
  if (isLaneSummaryHierarchyFilter(filter)) return false
  const visibleDepth = hierarchyFilterDepth(filter)
  return visibleDepth === null || rowDepth >= visibleDepth - 1
}

function depthFilteredWbsRows(rows: WbsRow[], visibleDepth: number, expanded: Set<string>): WbsRow[] {
  const hiddenParents = new Set<string>()
  const result: WbsRow[] = []
  for (const row of rows) {
    if (row.parentId && hiddenParents.has(row.parentId)) hiddenParents.add(row.id)
    else result.push(row)
    const includedByDepth = row.depth < visibleDepth - 1
    if (!includedByDepth && !expanded.has(row.id)) hiddenParents.add(row.id)
  }
  return result
}

export function filteredWbsRows(
  rows: WbsRow[],
  hierarchyFilter: TimelineHierarchyFilter,
  expanded: Set<string>,
  selectedItemId: string | null = null,
): WbsRow[] {
  const visibleDepth = hierarchyFilterDepth(hierarchyFilter)
  const baseRows = visibleDepth === null ? visibleWbsRows(rows, expanded) : depthFilteredWbsRows(rows, visibleDepth, expanded)
  if (!selectedItemId || baseRows.some((row) => row.id === selectedItemId)) return baseRows

  const selectedPath = new Set<string>()
  let selectedRow = rows.find((row) => row.id === selectedItemId)
  while (selectedRow) {
    selectedPath.add(selectedRow.id)
    selectedRow = selectedRow.parentId ? rows.find((row) => row.id === selectedRow?.parentId) : undefined
  }
  const baseIds = new Set(baseRows.map((row) => row.id))
  return rows.filter((row) => baseIds.has(row.id) || selectedPath.has(row.id))
}

export function visibleTimelineTasks(
  items: TimelineTask[],
  laneOrder: string[],
  hierarchyFilter: TimelineHierarchyFilter,
  expanded: Set<string>,
  selectedItemId: string | null = null,
  assignments: Assignment[] = [],
  userFilterIds: string[] = [],
  sortMode: TimelineSortMode = 'outline',
): TimelineTask[] {
  return resolveTimelineView(items, laneOrder, hierarchyFilter, expanded, selectedItemId, assignments, userFilterIds, sortMode).schedules
}
