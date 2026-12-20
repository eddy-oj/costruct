import { describe, expect, it } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasNode } from '../types'
import { visualGroupMemberHasExited } from './visualGroups'

const node = (id: string, patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 100, height: 60,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})

const group = node('group', {
  node_type: 'container', x: 100, y: 100, width: 300, height: 220,
  payload: { visualGroup: true },
})
const member = node('member', { x: 140, y: 150, width: 120, height: 80, parent_node_id: group.id })
const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: { group, member }, edges: {}, order: [group.id, member.id],
}
const snapshot = { tasks: [], timelines: [], timeline_placements: [], timeline_schedules: [] } as unknown as BoardSnapshot

describe('visual group exit detection', () => {
  it('keeps a member grouped while its centre remains inside the boundary', () => {
    expect(visualGroupMemberHasExited(board, snapshot, member.id, { x: 330, y: 150 })).toBe(false)
  })

  it('detects a member whose centre crossed the boundary', () => {
    expect(visualGroupMemberHasExited(board, snapshot, member.id, { x: 350, y: 150 })).toBe(true)
  })
})
