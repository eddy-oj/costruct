import type { Timeline, TimelineGridFrequency, TimelineLane, TimelineTask } from '../types'

export const TIMELINE_GEOMETRY = {
  labelGutter: 140,
  titleRowHeight: 44,
  calendarRowHeight: 40,
  headerHeight: 84,
  defaultDayWidth: 32,
  baseLaneHeight: 56,
  minimumChartWidth: 120,
  stackGap: 8,
  tableTitleHeight: 48,
  tableLaneStripHeight: 34,
  tableHeaderHeight: 30,
  tableRowHeight: 32,
} as const

export const MINIMUM_TIMELINE_TABLE_HEIGHT = TIMELINE_GEOMETRY.tableTitleHeight
  + TIMELINE_GEOMETRY.tableLaneStripHeight
  + TIMELINE_GEOMETRY.tableHeaderHeight
  + TIMELINE_GEOMETRY.tableRowHeight
  + 6

const DAY_MS = 86_400_000

export const TIMELINE_GRID_DAY_WIDTH: Record<TimelineGridFrequency, number> = {
  daily: TIMELINE_GEOMETRY.defaultDayWidth,
  weekly: 10,
  fortnightly: 5,
  monthly: 2.4,
}

export function timelineGridFrequency(timeline: Timeline): TimelineGridFrequency {
  const value = timeline.display_config.gridFrequency
  return value === 'weekly' || value === 'fortnightly' || value === 'monthly' ? value : 'daily'
}

export function timelineDayWidth(timeline: Timeline, nodeDayWidth?: unknown): number {
  if (timeline.display_config.gridFrequency) return TIMELINE_GRID_DAY_WIDTH[timelineGridFrequency(timeline)]
  return Number(nodeDayWidth || timeline.display_config.dayWidth) || TIMELINE_GEOMETRY.defaultDayWidth
}

export function automaticTimelineGridFrequency(start: string, finish: string): TimelineGridFrequency {
  const days = inclusiveDays(start, finish)
  if (days <= 90) return 'daily'
  if (days <= 365) return 'weekly'
  if (days <= 730) return 'fortnightly'
  return 'monthly'
}

export function isTimelineGridLine(rangeStart: string, value: string, frequency: TimelineGridFrequency): boolean {
  if (value === rangeStart || frequency === 'daily') return true
  const date = parseUtcDate(value)
  if (frequency === 'monthly') return date.getUTCDate() === 1
  if (date.getUTCDay() !== 1) return false
  if (frequency === 'weekly') return true
  const fortnightEpoch = parseUtcDate('1970-01-05').getTime()
  const weeksSinceEpoch = Math.round((date.getTime() - fortnightEpoch) / (7 * DAY_MS))
  return weeksSinceEpoch % 2 === 0
}

export function parseUtcDate(value: string): Date {
  return new Date(`${value.slice(0, 10)}T00:00:00.000Z`)
}

export function isoDate(value: Date): string {
  return value.toISOString().slice(0, 10)
}

export function addDays(value: string, days: number): string {
  return isoDate(new Date(parseUtcDate(value).getTime() + days * DAY_MS))
}

export function inclusiveDays(start: string, finish: string): number {
  return Math.max(1, Math.round((parseUtcDate(finish).getTime() - parseUtcDate(start).getTime()) / DAY_MS) + 1)
}

export function dateOffset(rangeStart: string, value: string): number {
  return Math.round((parseUtcDate(value).getTime() - parseUtcDate(rangeStart).getTime()) / DAY_MS)
}

export function dateFromX(rangeStart: string, x: number, dayWidth = 32): string {
  return addDays(rangeStart, Math.round((x - TIMELINE_GEOMETRY.labelGutter) / dayWidth))
}

export function xFromDate(rangeStart: string, value: string, dayWidth = 32): number {
  return TIMELINE_GEOMETRY.labelGutter + dateOffset(rangeStart, value) * dayWidth
}

/** Centre of today's date cell, or null when today is outside the range. */
export function todayMarkerX(rangeStart: string, rangeFinish: string, dayWidth = 32, now = new Date()): number | null {
  const today = isoDate(new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate())))
  if (today < rangeStart || today > rangeFinish) return null
  return xFromDate(rangeStart, today, dayWidth) + dayWidth / 2
}

export function activityStartContinuationOffset(
  barX: number,
  barWidth: number,
  chartStartX = TIMELINE_GEOMETRY.labelGutter,
): number | null {
  if (barX >= chartStartX || barX + barWidth <= chartStartX) return null
  return chartStartX - barX
}

export function resolveRange(timeline: Timeline, schedules: TimelineTask[], milestoneTaskIds = new Set<string>()): { start: string; finish: string } {
  const configuredRange = timeline.range_start && timeline.range_end && timeline.range_end >= timeline.range_start
    ? { start: timeline.range_start, finish: timeline.range_end }
    : null
  if (configuredRange && timeline.display_config.rangeMode === 'fixed') return configuredRange
  if (schedules.length) {
    const starts = schedules.map((item) => item.start_date).sort()
    const finishes = schedules.map((item) => item.finish_date).sort()
    const allMilestones = schedules.every((item) => milestoneTaskIds.has(item.task_id))
    const scheduledRange = {
      start: allMilestones ? starts[0] : addDays(starts[0], -1),
      finish: allMilestones ? finishes.at(-1)! : addDays(finishes.at(-1)!, 1),
    }
    return configuredRange ? {
      start: configuredRange.start < scheduledRange.start ? configuredRange.start : scheduledRange.start,
      finish: configuredRange.finish > scheduledRange.finish ? configuredRange.finish : scheduledRange.finish,
    } : scheduledRange
  }
  if (configuredRange) return configuredRange
  const now = new Date()
  const start = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1))
  const finish = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 0))
  return { start: isoDate(start), finish: isoDate(finish) }
}

export interface LaneLayout {
  lane: TimelineLane
  y: number
  height: number
}

export interface TimelineStackPreview {
  timelineTaskId: string
  laneId: string
  stackIndex: number
}

export interface TimelineDropPlacement {
  laneId: string
  stackIndex: number
}

export interface TimelineStackChange {
  timelineTaskId: string
  laneId: string
  stackIndex: number
}

export interface TimelineStructuralDropTarget {
  timelineTaskId: string
  position: 'before' | 'after'
}

export interface TimelineStructuralReorderPlan {
  target: TimelineStructuralDropTarget
  stackChanges: TimelineStackChange[]
}

function timelineBranchIds(rootId: string, schedules: TimelineTask[]): Set<string> {
  const children = new Map<string, string[]>()
  for (const item of schedules) {
    if (!item.parent_id) continue
    children.set(item.parent_id, [...(children.get(item.parent_id) || []), item.id])
  }
  const ids = new Set([rootId])
  const queue = [...(children.get(rootId) || [])]
  while (queue.length) {
    const id = queue.shift()!
    if (ids.has(id)) continue
    ids.add(id)
    queue.push(...(children.get(id) || []))
  }
  return ids
}

export function activityHeight(baseHeight = 56): number {
  return Math.max(18, Math.round(baseHeight / 3))
}

export function layoutLanes(lanes: TimelineLane[], schedules: TimelineTask[], preview?: TimelineStackPreview): LaneLayout[] {
  let y = TIMELINE_GEOMETRY.headerHeight
  return [...lanes].sort((a, b) => a.sort_order - b.sort_order).map((lane) => {
    const maximumStack = schedules
      .filter((item) => item.id !== preview?.timelineTaskId && item.lane_id === lane.id)
      .reduce((maximum, item) => Math.max(maximum, item.stack_index), 0)
    const previewStack = preview?.laneId === lane.id ? Math.max(0, Math.round(preview.stackIndex)) : 0
    const barHeight = activityHeight(lane.base_height)
    const requiredStack = Math.max(maximumStack, previewStack)
    const required = lane.collapsed ? 28 : lane.base_height + requiredStack * (barHeight + TIMELINE_GEOMETRY.stackGap)
    const layout = { lane, y, height: required }
    y += required
    return layout
  })
}

/**
 * Resolve the lane and stack row implied by the vertical position of a dragged
 * activity. The active lane gets first refusal over its newly-expanded band,
 * which prevents a lower lane from stealing the pointer while the source lane
 * grows beneath the activity.
 */
export function timelineDropPlacement(
  lanes: TimelineLane[],
  schedules: TimelineTask[],
  draggedTaskId: string,
  relativeTopY: number,
  draggedHeight: number,
  activeLaneId?: string,
): TimelineDropPlacement | null {
  const draggedBranchIds = timelineBranchIds(draggedTaskId, schedules)
  const remaining = schedules.filter((item) => !draggedBranchIds.has(item.id))
  const layouts = layoutLanes(lanes, remaining)
  const expanded = layouts.filter((layout) => !layout.lane.collapsed)
  if (!expanded.length || !Number.isFinite(relativeTopY)) return null

  const placementIn = (layout: LaneLayout) => {
    const barHeight = activityHeight(layout.lane.base_height)
    const stackStep = barHeight + TIMELINE_GEOMETRY.stackGap
    const firstTop = layout.y + Math.max(7, Math.round((layout.lane.base_height - barHeight) / 2))
    const maximumPersistedStack = remaining
      .filter((item) => item.lane_id === layout.lane.id)
      .reduce((maximum, item) => Math.max(maximum, item.stack_index), -1)
    const maximumDropStack = Math.max(0, maximumPersistedStack + 1)
    const desiredStack = Math.max(0, Math.min(maximumDropStack, Math.round((relativeTopY - firstTop) / stackStep)))
    return {
      laneId: layout.lane.id,
      stackIndex: desiredStack,
      expandedBottom: layout.y + layout.lane.base_height + desiredStack * stackStep,
      populated: maximumPersistedStack >= 0,
    }
  }

  const active = activeLaneId ? expanded.find((layout) => layout.lane.id === activeLaneId) : undefined
  if (active) {
    const placement = placementIn(active)
    if (placement.stackIndex > 0 && relativeTopY >= active.y && relativeTopY < placement.expandedBottom) {
      return { laneId: placement.laneId, stackIndex: placement.stackIndex }
    }
  }

  const centerY = relativeTopY + Math.max(1, draggedHeight) / 2
  const containing = expanded.find((layout) => centerY >= layout.y && centerY <= layout.y + layout.height)
  if (containing) {
    const placement = placementIn(containing)
    return { laneId: placement.laneId, stackIndex: placement.stackIndex }
  }

  const finalLane = expanded.at(-1)!
  const finalPlacement = placementIn(finalLane)
  if (finalPlacement.populated && relativeTopY >= finalLane.y) {
    return { laneId: finalPlacement.laneId, stackIndex: finalPlacement.stackIndex }
  }

  const bottom = finalLane.y + finalLane.height
  if (relativeTopY > bottom && relativeTopY <= bottom + TIMELINE_GEOMETRY.baseLaneHeight) {
    return { laneId: '__new__', stackIndex: 0 }
  }
  return null
}

/**
 * Reorder the manual vertical rows in a lane without leaving holes or duplicate
 * stack indexes. Only the source and destination lanes are touched, keeping the
 * cost proportional to the small lane population rather than the whole canvas.
 */
export function timelineStackReorder(
  schedules: TimelineTask[],
  draggedTaskId: string,
  targetLaneId: string,
  targetStackIndex: number,
): TimelineStackChange[] {
  const dragged = schedules.find((item) => item.id === draggedTaskId)
  if (!dragged) return []
  const affectedLaneIds = new Set([dragged.lane_id, targetLaneId])
  const changes: TimelineStackChange[] = []
  const stableOrder = (left: TimelineTask, right: TimelineTask) => left.stack_index - right.stack_index
    || left.sibling_order - right.sibling_order
    || left.start_date.localeCompare(right.start_date)
    || left.id.localeCompare(right.id)

  for (const laneId of affectedLaneIds) {
    const ordered = schedules
      .filter((item) => item.id !== draggedTaskId && item.lane_id === laneId)
      .sort(stableOrder)
    if (laneId === targetLaneId) ordered.splice(Math.max(0, Math.min(ordered.length, Math.round(targetStackIndex))), 0, dragged)
    ordered.forEach((item, stackIndex) => {
      const nextLaneId = item.id === draggedTaskId ? targetLaneId : laneId
      if (item.lane_id !== nextLaneId || item.stack_index !== stackIndex) {
        changes.push({ timelineTaskId: item.id, laneId: nextLaneId, stackIndex })
      }
    })
  }
  return changes
}

/**
 * Resolve a visible canvas drop to a WBS sibling boundary and the matching
 * live stack preview. A hierarchy branch is always removed and inserted as a
 * single block, so expanded descendants cannot skew the target row.
 */
export function timelineStructuralReorderPlan(
  schedules: TimelineTask[],
  draggedTaskId: string,
  targetLaneId: string,
  targetStackIndex: number,
): TimelineStructuralReorderPlan | null {
  const dragged = schedules.find((item) => item.id === draggedTaskId)
  if (!dragged || dragged.lane_id !== targetLaneId) return null
  const laneOrder = schedules
    .filter((item) => item.lane_id === targetLaneId)
    .sort((left, right) => left.stack_index - right.stack_index || left.sibling_order - right.sibling_order || left.id.localeCompare(right.id))
  const branchIds = timelineBranchIds(draggedTaskId, schedules)
  const branch = laneOrder.filter((item) => branchIds.has(item.id))
  const remaining = laneOrder.filter((item) => !branchIds.has(item.id))
  const siblings = schedules
    .filter((item) => item.id !== draggedTaskId && item.lane_id === targetLaneId && item.parent_id === dragged.parent_id)
    .sort((left, right) => left.sibling_order - right.sibling_order || left.stack_index - right.stack_index || left.id.localeCompare(right.id))
  if (!siblings.length) return null

  const remainingIndex = new Map(remaining.map((item, index) => [item.id, index]))
  const boundaryForSlot = (slot: number) => {
    if (slot <= 0) {
      const firstIds = timelineBranchIds(siblings[0].id, schedules)
      return remaining.findIndex((item) => firstIds.has(item.id))
    }
    const previousIds = timelineBranchIds(siblings[slot - 1].id, schedules)
    let boundary = -1
    for (const id of previousIds) {
      const index = remainingIndex.get(id)
      if (index != null) boundary = Math.max(boundary, index + 1)
    }
    return boundary
  }
  const desiredRow = Math.max(0, Math.min(remaining.length, Math.round(targetStackIndex)))
  const slots = Array.from({ length: siblings.length + 1 }, (_, slot) => ({ slot, boundary: boundaryForSlot(slot) }))
    .filter((candidate) => candidate.boundary >= 0)
  if (!slots.length) return null
  const chosen = slots.reduce((best, candidate) => {
    const distance = Math.abs(candidate.boundary - desiredRow)
    const bestDistance = Math.abs(best.boundary - desiredRow)
    if (distance !== bestDistance) return distance < bestDistance ? candidate : best
    return candidate.boundary <= desiredRow && best.boundary > desiredRow ? candidate : best
  })

  const currentSiblings = [...siblings, dragged].sort((left, right) => left.sibling_order - right.sibling_order || left.id.localeCompare(right.id))
  const currentSlot = currentSiblings.findIndex((item) => item.id === dragged.id)
  if (chosen.slot === currentSlot) return null

  const target = chosen.slot === siblings.length ? siblings.at(-1)! : siblings[chosen.slot]
  const structuralTarget: TimelineStructuralDropTarget = {
    timelineTaskId: target.id,
    position: chosen.slot === siblings.length ? 'after' : 'before',
  }
  const reordered = [...remaining]
  reordered.splice(chosen.boundary, 0, ...branch)
  const stackChanges = reordered.flatMap((item, stackIndex) => item.stack_index === stackIndex ? [] : [{
    timelineTaskId: item.id,
    laneId: targetLaneId,
    stackIndex,
  }])
  return { target: structuralTarget, stackChanges }
}

/** Resolve a canvas stack drop to the neighbouring WBS sibling it represents. */
export function timelineStructuralDropTarget(
  schedules: TimelineTask[],
  draggedTaskId: string,
  targetLaneId: string,
  targetStackIndex: number,
): TimelineStructuralDropTarget | null {
  return timelineStructuralReorderPlan(schedules, draggedTaskId, targetLaneId, targetStackIndex)?.target || null
}

export function tableHeight(rowCount: number): number {
  return TIMELINE_GEOMETRY.tableTitleHeight + TIMELINE_GEOMETRY.tableHeaderHeight + Math.max(1, rowCount) * TIMELINE_GEOMETRY.tableRowHeight + 6
}

export function displayHeight(mode: 'timeline' | 'table' | 'both', chartHeight: number, rowCount: number): number {
  if (mode === 'timeline') return chartHeight
  if (mode === 'table') return tableHeight(rowCount)
  return chartHeight + tableHeight(rowCount)
}
