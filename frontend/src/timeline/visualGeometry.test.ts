import { describe, expect, it } from 'vitest'
import type { BoardSnapshot, CanvasNode } from '../types'
import { timelineTableContentWidth } from './tableGeometry'
import { nodeVisualSize, timelineVisualGeometry } from './visualGeometry'

const node: CanvasNode = {
  id: 'node', board_id: 'board', node_type: 'timeline', x: 0, y: 0, width: 720, height: 320,
  style: {}, label: {}, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
}
const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
  nodes: [node], edges: [], timelinePlacements: [], assignments: [], timelineDependencies: [],
  timelines: [{ id: 'timeline', project_id: 'project', name: 'Plan', range_start: '2026-08-01', range_end: '2026-08-31', display_config: {}, revision: 0 }],
  lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Work', sort_order: 0, collapsed: false, base_height: 56 }],
  tasks: [{ id: 'task', project_id: 'project', title: 'Task', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
  timelineTasks: [{ id: 'item', timeline_id: 'timeline', task_id: 'task', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-04', finish_date: '2026-08-08', revision: 0 }],
}

describe('timeline visual geometry', () => {
  it('keeps the saved container width while exposing wider scrollable content', () => {
    const visual = timelineVisualGeometry(node, snapshot)!
    expect(visual.width).toBe(720)
    expect(visual.contentWidth).toBe(timelineTableContentWidth(snapshot, snapshot.timelines[0]))
    expect(visual.contentWidth).toBeGreaterThan(visual.width)
    expect(visual.attachedTableHeight).toBeGreaterThan(0)
    expect(nodeVisualSize(node, snapshot)).toEqual({ width: visual.width, height: visual.totalHeight })
  })

  it('only expands to content after an explicit fit-contents action', () => {
    const autoWidth = { ...node, payload: { ...node.payload, widthMode: 'auto' } }
    const visual = timelineVisualGeometry(autoWidth, snapshot)!
    expect(visual.width).toBe(visual.contentWidth)
  })

  it('removes the attached table contribution in timeline-only mode', () => {
    const timelineOnly = { ...node, payload: { ...node.payload, displayMode: 'timeline' } }
    expect(timelineVisualGeometry(timelineOnly, snapshot)?.attachedTableHeight).toBe(0)
  })

  it('auto-fits legacy chart heights while preserving explicitly resized heights', () => {
    const oversized = { ...node, height: 680, payload: { ...node.payload, chartHeight: 680 } }
    const autoHeight = timelineVisualGeometry(oversized, snapshot)!.chartHeight
    expect(autoHeight).toBeLessThan(680)
    expect(timelineVisualGeometry({
      ...oversized,
      payload: { ...oversized.payload, chartHeightMode: 'fixed' },
    }, snapshot)?.chartHeight).toBe(680)
  })

  it('honours independently fixed container width and table height', () => {
    const fixed = {
      ...node,
      width: 640,
      payload: { ...node.payload, widthMode: 'fixed', tableHeightMode: 'fixed', tableHeight: 190 },
    }
    const crowdedSnapshot = {
      ...snapshot,
      timelineTasks: [
        ...snapshot.timelineTasks,
        { ...snapshot.timelineTasks[0], id: 'item-2', task_id: 'task-2' },
        { ...snapshot.timelineTasks[0], id: 'item-3', task_id: 'task-3' },
        { ...snapshot.timelineTasks[0], id: 'item-4', task_id: 'task-4' },
      ],
    }
    const visual = timelineVisualGeometry(fixed, crowdedSnapshot)!
    expect(visual.width).toBe(640)
    expect(visual.contentWidth).toBeGreaterThan(640)
    expect(visual.attachedTableHeight).toBe(190)
    expect(visual.contentTableHeight).toBeGreaterThan(190)
  })

  it('allows a fixed chart viewport to be shorter than its lane content', () => {
    const compact = { ...node, height: 140, payload: { ...node.payload, chartHeight: 140, chartHeightMode: 'fixed' } }
    const visual = timelineVisualGeometry(compact, snapshot)!
    expect(visual.chartHeight).toBe(140)
    expect(visual.contentChartHeight).toBeGreaterThan(visual.chartHeight)
  })
})
