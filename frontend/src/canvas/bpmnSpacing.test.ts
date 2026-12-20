import { describe, expect, it } from 'vitest'
import type { BoardDocument } from '../types'
import { BPMN_LANE_CONTENT_LEFT_INSET, buildStarterBpmnProcess, makeBpmnNode } from './bpmn'
import { bpmnContentBounds, bpmnSpacingFindings, bpmnSpacingFingerprint, calculateBpmnSpacingRepair } from './bpmnSpacing'
import { createCanvasStore } from './engine/store'

export function spacingBoard() {
  const { process, lanes } = buildStarterBpmnProcess({ boardId: 'board', label: 'Migration', participantName: 'Migration team', centerX: 500, centerY: 400 })
  const lane = lanes[0]
  const start = { ...makeBpmnNode({ id: 'start', boardId: 'board', kind: 'bpmnStartEvent', label: 'Template preparation required', x: lane.x + 100, y: lane.y + 32, parentId: lane.id, processId: process.id, laneId: lane.id }), width: 36, height: 36 }
  const task = makeBpmnNode({ id: 'task', boardId: 'board', kind: 'bpmnTask', label: 'Prepare template', x: lane.x + 280, y: lane.y + 32, parentId: lane.id, processId: process.id, laneId: lane.id })
  const boundary = { ...makeBpmnNode({ id: 'boundary', boardId: 'board', kind: 'bpmnBoundaryEvent', label: 'Timeout', x: task.x + task.width - 18, y: task.y + task.height - 18, parentId: task.id, processId: process.id, laneId: lane.id }), width: 36, height: 36 }
  const nodes = [process, ...lanes, start, task, boundary]
  const board: BoardDocument = { id: 'board', name: 'Migration', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: Object.fromEntries(nodes.map((node) => [node.id, node])), order: nodes.map((node) => node.id), edges: {} }
  return { board, process, lane, lanes, start, task, boundary }
}

describe('BPMN header clearance', () => {
  it('detects a label collision even when the event shape clears the rail', () => {
    const { board, process, start, lane } = spacingBoard()
    expect(start.x).toBeGreaterThan(lane.x + 74)
    expect(bpmnContentBounds(start).x).toBeLessThan(lane.x + BPMN_LANE_CONTENT_LEFT_INSET)
    expect(bpmnSpacingFindings(board, process.id)).toEqual(expect.arrayContaining([expect.objectContaining({ nodeId: start.id, code: 'lane_header_collision' })]))
    const key = bpmnSpacingFingerprint(bpmnSpacingFindings(board, process.id))
    board.camera.panX = -1500; board.camera.zoom = .2
    expect(bpmnSpacingFingerprint(bpmnSpacingFindings(board, process.id))).toBe(key)
  })

  it('previews without mutation, aligns sibling lanes and applies one undoable repair', () => {
    const { board, process, lanes, task, boundary } = spacingBoard()
    const original = structuredClone(board)
    expect(calculateBpmnSpacingRepair(board, process.id).patches.size).toBeGreaterThan(0)
    expect(board).toEqual(original)
    const store = createCanvasStore(board)
    const offset = boundary.x - task.x
    expect(store.actions.repairBpmnSpacing(process.id)).toBe(true)
    expect(bpmnSpacingFindings(store.doc.board, process.id)).toEqual([])
    expect(new Set(lanes.map((lane) => store.doc.board.nodes[lane.id].width)).size).toBe(1)
    expect(store.doc.board.nodes.boundary.x - store.doc.board.nodes.task.x).toBe(offset)
    expect(store.actions.repairBpmnSpacing(process.id)).toBe(false)
    store.actions.undo()
    expect(store.doc.board.nodes.start.x).toBe(original.nodes.start.x)
    expect(store.doc.board.nodes.task.x).toBe(original.nodes.task.x)
  })

  it('does not offer repair for content that clears the actual header', () => {
    const { board, process, start, lane } = spacingBoard()
    start.x += lane.x + BPMN_LANE_CONTENT_LEFT_INSET + 2 - bpmnContentBounds(start).x
    expect(bpmnSpacingFindings(board, process.id)).toEqual([])
    expect(calculateBpmnSpacingRepair(board, process.id).patches.size).toBe(0)
  })

  it('corrects spacing automatically with Auto layout and retains boundary attachment', () => {
    const { board, process, task, boundary } = spacingBoard()
    const dx = boundary.x - task.x; const dy = boundary.y - task.y
    const store = createCanvasStore(board)
    store.actions.autoLayoutBpmn(process.id)
    expect(bpmnSpacingFindings(store.doc.board, process.id)).toEqual([])
    expect(store.doc.board.nodes.boundary.x - store.doc.board.nodes.task.x).toBe(dx)
    expect(store.doc.board.nodes.boundary.y - store.doc.board.nodes.task.y).toBe(dy)
    store.actions.undo()
    expect(store.doc.board.nodes.start.x).toBe(board.nodes.start.x)
  })

  it('repairs governed spacing without replacing the canonical content layout', () => {
    const { board, process, start } = spacingBoard()
    const originalPosition = { x: start.x, y: start.y }
    const store = createCanvasStore(board)

    expect(store.actions.autoLayoutBpmn(process.id, false, true)).toBe(true)
    expect(store.doc.board.nodes.start).toMatchObject(originalPosition)
    expect(bpmnSpacingFindings(store.doc.board, process.id)).toEqual([])
  })

  it('does not silently move locked content', () => {
    const { board, process, start } = spacingBoard()
    start.locked = true
    const repair = calculateBpmnSpacingRepair(board, process.id)
    expect(repair.blockedIds).toContain(start.id)
    expect(repair.patches.size).toBe(0)
    expect(calculateBpmnSpacingRepair(board, process.id, true).patches.size).toBeGreaterThan(0)
  })
})
