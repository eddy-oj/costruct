import type { BoardSnapshot, CanvasNode, CombinedTimelineActivityLink, CombinedTimelineViewRecord, Timeline, TimelineTask } from '../types'

export interface CombinedTimelineActivityContext {
  view: CombinedTimelineViewRecord | null
  link: CombinedTimelineActivityLink | null
  sourceTimeline: Timeline
  sourceItem: TimelineTask
  displayItem: TimelineTask
}

export function combinedTimelineIds(node: CanvasNode): string[] {
  return Array.isArray(node.payload.combinedTimelineIds)
    ? [...new Set(node.payload.combinedTimelineIds.filter((value): value is string => typeof value === 'string' && Boolean(value)))]
    : []
}

export function combinedViewForNode(node: CanvasNode, snapshot: BoardSnapshot): CombinedTimelineViewRecord | null {
  const id = typeof node.payload.combinedViewId === 'string' ? node.payload.combinedViewId : ''
  return snapshot.combinedTimelineViews?.find((item) => item.id === id || item.canvas_node_id === node.id) || null
}
