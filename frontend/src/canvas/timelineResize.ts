import type { CanvasNode } from '../types'
import { MINIMUM_TIMELINE_TABLE_HEIGHT, TIMELINE_GEOMETRY } from '../timeline/geometry'

export type TimelineResizeAxis = 'width' | 'height' | 'both'

export function timelineResizePatch(node: CanvasNode, axis: TimelineResizeAxis, startWidth: number, startChartHeight: number, deltaX: number, deltaY: number): Partial<CanvasNode> {
  const width = Math.max(TIMELINE_GEOMETRY.minimumChartWidth, startWidth + deltaX)
  const chartHeight = Math.max(TIMELINE_GEOMETRY.headerHeight + TIMELINE_GEOMETRY.baseLaneHeight, startChartHeight + deltaY)
  const patch: Partial<CanvasNode> = {}
  const payload = { ...node.payload }
  if (axis !== 'height') {
    patch.width = width
    payload.widthMode = 'fixed'
  }
  if (axis !== 'width') {
    patch.height = chartHeight
    payload.chartHeight = chartHeight
    payload.chartHeightMode = 'fixed'
  }
  patch.payload = payload
  return patch
}

export function timelineAutoFitPatch(node: CanvasNode, contentWidth: number, contentChartHeight: number): Partial<CanvasNode> {
  return {
    width: contentWidth,
    height: contentChartHeight,
    payload: {
      ...node.payload,
      chartHeight: contentChartHeight,
      widthMode: 'auto',
      chartHeightMode: 'auto',
    },
  }
}

export function timelineTableResizePatch(node: CanvasNode, startTableHeight: number, deltaY: number): Partial<CanvasNode> {
  const tableHeight = Math.max(MINIMUM_TIMELINE_TABLE_HEIGHT, startTableHeight + deltaY)
  return {
    payload: {
      ...node.payload,
      tableHeight,
      tableHeightMode: 'fixed',
    },
  }
}

export function timelineTableAutoFitPatch(node: CanvasNode, contentTableHeight: number): Partial<CanvasNode> {
  return {
    payload: {
      ...node.payload,
      tableHeight: contentTableHeight,
      tableHeightMode: 'auto',
    },
  }
}
