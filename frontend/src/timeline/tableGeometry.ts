import type { BoardSnapshot, Timeline, TimelineTablePreferences } from '../types'
import { buildWbsRows } from './wbs'
import { timelineMetadataKeys } from './xlsx'

export const TIMELINE_ROW_HANDLE_WIDTH = 32
export const MIN_TIMELINE_COLUMN_WIDTH = 72
export const MAX_TIMELINE_COLUMN_WIDTH = 460

export interface TimelineColumnGeometry {
  key: string
  label: string
  defaultWidth: number
  minimumWidth?: number
  metadataKey?: string
}

export function orderedTimelineTableColumns(
  columns: TimelineColumnGeometry[],
  columnOrder: string[] = [],
): TimelineColumnGeometry[] {
  const normalizedOrder = [...columnOrder]
  if (columns.some((column) => column.key === 'notes') && !normalizedOrder.includes('notes')) {
    const statusIndex = normalizedOrder.indexOf('status')
    const progressIndex = normalizedOrder.indexOf('progress')
    if (statusIndex >= 0) normalizedOrder.splice(statusIndex + 1, 0, 'notes')
    else if (progressIndex >= 0) normalizedOrder.splice(progressIndex, 0, 'notes')
  }
  const byKey = new Map(columns.map((column) => [column.key, column]))
  const ordered = normalizedOrder.flatMap((key) => {
    const column = byKey.get(key)
    if (!column) return []
    byKey.delete(key)
    return [column]
  })
  return [...ordered, ...columns.filter((column) => byKey.has(column.key))]
}

export const clampTimelineColumnWidth = (width: number, minimum = MIN_TIMELINE_COLUMN_WIDTH) => Number.isFinite(width)
  ? Math.min(MAX_TIMELINE_COLUMN_WIDTH, Math.max(minimum, Math.round(width)))
  : minimum

export function timelineTableColumns(snapshot: BoardSnapshot, timeline: Timeline): TimelineColumnGeometry[] {
  const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id)
  const laneOrder = snapshot.lanes
    .filter((lane) => lane.timeline_id === timeline.id)
    .sort((left, right) => left.sort_order - right.sort_order)
    .map((lane) => lane.id)
  const rows = buildWbsRows(schedules, laneOrder)
  const outlineWidth = clampTimelineColumnWidth(rows.reduce((width, row) => {
    const estimatedCodeWidth = Math.max(16, Math.min(130, row.code.length * 7))
    return Math.max(width, 152 + row.depth * 16 + estimatedCodeWidth)
  }, 198), 188)
  const metadataKeys = timelineMetadataKeys(schedules, snapshot.tasks)
  return [
    { key: 'outline', label: 'Outline', defaultWidth: outlineWidth, minimumWidth: 188 },
    { key: 'activity', label: 'Activity', defaultWidth: 220, minimumWidth: 140 },
    { key: 'type', label: 'Type', defaultWidth: 126, minimumWidth: 108 },
    { key: 'lane', label: 'Lane', defaultWidth: 130, minimumWidth: 100 },
    { key: 'start', label: 'Start', defaultWidth: 124, minimumWidth: 108 },
    { key: 'finish', label: 'Finish', defaultWidth: 124, minimumWidth: 108 },
    { key: 'status', label: 'Status', defaultWidth: 122, minimumWidth: 96 },
    { key: 'notes', label: 'Notes', defaultWidth: 280, minimumWidth: 180 },
    { key: 'progress', label: 'Progress', defaultWidth: 88 },
    { key: 'assignments', label: 'Assignments', defaultWidth: 170, minimumWidth: 110 },
    { key: 'dependencies', label: 'Dependencies', defaultWidth: 150, minimumWidth: 110 },
    { key: 'deliverables', label: 'Deliverables', defaultWidth: 230, minimumWidth: 160 },
    ...metadataKeys.map((key) => ({ key: `metadata:${key}`, label: key.toLocaleLowerCase() === 'deliverables' ? 'Deliverables (legacy metadata)' : key, defaultWidth: 150, minimumWidth: 96, metadataKey: key })),
  ]
}

export function timelineTableContentWidth(
  snapshot: BoardSnapshot,
  timeline: Timeline,
  preferences?: TimelineTablePreferences,
): number {
  return timelineTableColumns(snapshot, timeline).reduce((width, column) => width + clampTimelineColumnWidth(
    preferences?.columnWidths[column.key] ?? column.defaultWidth,
    column.minimumWidth,
  ), TIMELINE_ROW_HANDLE_WIDTH)
}
