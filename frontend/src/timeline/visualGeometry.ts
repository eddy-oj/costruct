import type { BoardDocument, BoardSnapshot, CanvasNode, TimelineMode } from '../types'
import { dbmlTableVisualHeight } from '../dbml/canvas'
import { inclusiveDays, layoutLanes, MINIMUM_TIMELINE_TABLE_HEIGHT, resolveRange, tableHeight, timelineDayWidth, TIMELINE_GEOMETRY } from './geometry'
import { timelineTableContentWidth } from './tableGeometry'

export interface TimelineVisualGeometry {
  width: number
  contentWidth: number
  contentChartWidth: number
  chartHeight: number
  contentChartHeight: number
  contentTableHeight: number
  attachedTableHeight: number
  totalHeight: number
  dayWidth: number
  mode: TimelineMode
}

export function timelineVisualGeometry(node: CanvasNode, snapshot: BoardSnapshot): TimelineVisualGeometry | null {
  if (node.node_type !== 'timeline') return null
  const timelineId = String(node.payload.timelineId || '')
  const timeline = snapshot.timelines.find((item) => item.id === timelineId)
  if (!timeline) return null
  const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
  const lanes = snapshot.lanes.filter((item) => item.timeline_id === timelineId)
  const milestoneIds = new Set(snapshot.tasks.filter((task) => task.is_milestone).map((task) => task.id))
  const range = resolveRange(timeline, schedules, milestoneIds)
  const dayWidth = timelineDayWidth(timeline, node.payload.dayWidth)
  const layouts = layoutLanes(lanes, schedules)
  const requiredChartHeight = (layouts.at(-1)?.y || TIMELINE_GEOMETRY.headerHeight) + (layouts.at(-1)?.height || TIMELINE_GEOMETRY.baseLaneHeight) + 12
  const configuredChartHeight = Number(node.payload.chartHeight || timeline.display_config.chartHeight) || requiredChartHeight
  const chartHeight = node.payload.chartHeightMode === 'fixed'
    ? Math.max(TIMELINE_GEOMETRY.headerHeight + TIMELINE_GEOMETRY.baseLaneHeight, configuredChartHeight)
    : requiredChartHeight
  const mode = (node.payload.displayMode || timeline.display_config.mode || 'both') as TimelineMode
  const dateContentWidth = 170 + inclusiveDays(range.start, range.finish) * dayWidth
  const tableContentWidth = mode === 'timeline' ? 0 : timelineTableContentWidth(snapshot, timeline)
  const contentWidth = Math.max(TIMELINE_GEOMETRY.minimumChartWidth, dateContentWidth, tableContentWidth)
  const width = node.payload.widthMode === 'auto' ? contentWidth : Math.max(TIMELINE_GEOMETRY.minimumChartWidth, node.width)
  const contentTableHeight = mode === 'timeline' ? 0 : tableHeight(schedules.length) + TIMELINE_GEOMETRY.tableLaneStripHeight
  const configuredTableHeight = Number(node.payload.tableHeight) || contentTableHeight
  const attachedTableHeight = mode === 'timeline' ? 0 : node.payload.tableHeightMode === 'fixed'
    ? Math.max(MINIMUM_TIMELINE_TABLE_HEIGHT, configuredTableHeight)
    : contentTableHeight
  return {
    width,
    contentWidth,
    contentChartWidth: Math.max(TIMELINE_GEOMETRY.minimumChartWidth, dateContentWidth),
    chartHeight,
    contentChartHeight: requiredChartHeight,
    contentTableHeight,
    attachedTableHeight,
    totalHeight: chartHeight + (attachedTableHeight ? attachedTableHeight + 2 : 0),
    dayWidth,
    mode,
  }
}

const dbmlNodeIndexes = new WeakMap<BoardSnapshot, Pick<BoardDocument, 'nodes'>>()

export function nodeVisualSize(node: CanvasNode, snapshot: BoardSnapshot, board?: BoardDocument): { width: number; height: number } {
  if (node.node_type === 'dbmlTable') {
    let index = board || dbmlNodeIndexes.get(snapshot)
    if (!index) {
      index = { nodes: Object.fromEntries(snapshot.nodes.map((item) => [item.id, item])) }
      dbmlNodeIndexes.set(snapshot, index)
    }
    return { width: node.width, height: dbmlTableVisualHeight(index, node) }
  }
  const timeline = timelineVisualGeometry(node, snapshot)
  return timeline ? { width: timeline.width, height: timeline.totalHeight } : { width: node.width, height: node.height }
}

export function nodeVisualSizeForTransientGeometry(
  node: CanvasNode,
  snapshot: BoardSnapshot,
  board: BoardDocument,
  transient?: { width?: number; height?: number },
) {
  const visual = nodeVisualSize(node, snapshot, board)
  return {
    width: transient?.width ?? visual.width,
    height: transient?.height ?? visual.height,
  }
}
