import { afterEach, describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../../types'
import { createCanvasStore } from './store'

const placement = (id: string): CanvasNode => ({
  id, board_id: 'board', node_type: 'timeline', x: 0, y: 0, width: 720, height: 320,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: { timelineId: 'timeline' }, sort_order: 0, revision: 0,
})

const first = placement('placement-a')
const second = placement('placement-b')
const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: { [first.id]: first, [second.id]: second }, edges: {}, order: [first.id, second.id],
}

afterEach(() => sessionStorage.clear())

describe('timeline dependency visibility state', () => {
  it('replaces the active placement scope and persists it for the board session', () => {
    const store = createCanvasStore(board)
    store.actions.setDependencyVisibility({ kind: 'timeline', timelineNodeId: first.id, timelineId: 'timeline' })
    expect(store.$dependencyVisibility.get()).toEqual({ kind: 'timeline', timelineNodeId: first.id, timelineId: 'timeline' })

    store.actions.setDependencyVisibility({ kind: 'activity', timelineNodeId: second.id, timelineId: 'timeline', timelineTaskId: 'activity-b' })
    expect(store.$dependencyVisibility.get()).toEqual({ kind: 'activity', timelineNodeId: second.id, timelineId: 'timeline', timelineTaskId: 'activity-b' })
    expect(store.$showDependencies.get()).toBe(true)

    const restored = createCanvasStore(board)
    expect(restored.$dependencyVisibility.get()).toEqual({ kind: 'activity', timelineNodeId: second.id, timelineId: 'timeline', timelineTaskId: 'activity-b' })
    restored.actions.setDependencyVisibility(null)
    expect(restored.$showDependencies.get()).toBe(false)
    expect(sessionStorage.getItem('costruct-dependency-visibility:board')).toBeNull()
  })

  it('tracks the placement that owns a selected activity', () => {
    const store = createCanvasStore(board)
    store.actions.setTimelineTaskSelection(['activity-a'], 'activity-a', first.id)
    expect(store.$timelineTaskSelectionNodeId.get()).toBe(first.id)
    store.actions.setTimelineTaskSelection(['activity-a'], 'activity-a', second.id)
    expect(store.$timelineTaskSelectionNodeId.get()).toBe(second.id)
    store.actions.setTimelineTaskSelection([])
    expect(store.$timelineTaskSelectionNodeId.get()).toBeNull()
  })
})
