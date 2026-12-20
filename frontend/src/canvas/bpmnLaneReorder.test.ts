import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge } from '../types'
import {
  BPMN_LANE_GAP,
  BPMN_LANE_INSET_X,
  BPMN_LANE_START_Y,
  createBpmnLaneReorderSession,
  makeBpmnNode,
} from './bpmn'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

const connect = (id: string, sourceNodeId: string, targetNodeId: string): CanvasEdge => ({
  id,
  board_id: 'board',
  source_node_id: sourceNodeId,
  target_node_id: targetNodeId,
  source: {},
  target: {},
  waypoints: [],
  routing: 'smoothstep',
  style: { bpmnFlow: true },
  label: '',
  directed: true,
  rewirable: true,
  sort_order: 0,
  revision: 0,
})

function reorderBoard() {
  const process = makeBpmnNode({
    id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0,
  })
  process.width = 760
  process.height = 300
  const pool = makeBpmnNode({
    id: 'pool', boardId: 'board', kind: 'bpmnPool', label: 'Pool', x: 40, y: 80,
    parentId: process.id, processId: process.id, sortOrder: 1,
  })
  pool.width = 620
  pool.height = 180
  const laneA = makeBpmnNode({
    id: 'lane-a', boardId: 'board', kind: 'bpmnLane', label: 'A', x: 56, y: 128,
    parentId: pool.id, processId: process.id, laneId: 'lane-a', sortOrder: 10,
  })
  laneA.width = 588
  laneA.height = 90
  const laneB = makeBpmnNode({
    id: 'lane-b', boardId: 'board', kind: 'bpmnLane', label: 'B', x: 56, y: 234,
    parentId: pool.id, processId: process.id, laneId: 'lane-b', sortOrder: 20,
  })
  laneB.width = 588
  laneB.height = 140
  const laneC = makeBpmnNode({
    id: 'lane-c', boardId: 'board', kind: 'bpmnLane', label: 'C', x: 56, y: 390,
    parentId: pool.id, processId: process.id, laneId: 'lane-c', sortOrder: 30,
  })
  laneC.width = 588
  laneC.height = 110
  const taskA = makeBpmnNode({
    id: 'task-a', boardId: 'board', kind: 'bpmnTask', label: 'A task', x: 180, y: 150,
    parentId: laneA.id, processId: process.id, laneId: laneA.id, sortOrder: 40,
  })
  const noteA = makeBpmnNode({
    id: 'note-a', boardId: 'board', kind: 'bpmnAnnotation', label: 'Nested note', x: 370, y: 160,
    parentId: taskA.id, processId: process.id, laneId: laneA.id, sortOrder: 41,
  })
  const taskB = makeBpmnNode({
    id: 'task-b', boardId: 'board', kind: 'bpmnTask', label: 'B task', x: 180, y: 260,
    parentId: laneB.id, processId: process.id, laneId: laneB.id, sortOrder: 42,
  })
  const taskC = makeBpmnNode({
    id: 'task-c', boardId: 'board', kind: 'bpmnTask', label: 'C task', x: 180, y: 420,
    parentId: laneC.id, processId: process.id, laneId: laneC.id, sortOrder: 43,
  })
  const outside = makeBpmnNode({
    id: 'outside', boardId: 'board', kind: 'bpmnTask', label: 'Outside', x: 680, y: 40,
    parentId: process.id, processId: process.id, sortOrder: 44,
  })
  const other = makeBpmnNode({
    id: 'other', boardId: 'board', kind: 'bpmnTask', label: 'Other', x: 680, y: 160,
    parentId: process.id, processId: process.id, sortOrder: 45,
  })
  const edges = [
    connect('shared', taskA.id, taskB.id),
    connect('nested-out', noteA.id, outside.id),
    connect('lane-self', laneA.id, laneA.id),
    connect('pool-edge', pool.id, outside.id),
    connect('unrelated', outside.id, other.id),
  ]
  const nodes = [process, pool, laneA, laneB, laneC, taskA, noteA, taskB, taskC, outside, other]
  const board: BoardDocument = {
    id: 'board', name: 'Board', revision: 0, camera, layers: [],
    nodes: Object.fromEntries(nodes.map((node) => [node.id, node])),
    edges: Object.fromEntries(edges.map((edge) => [edge.id, edge])),
    order: [...nodes.map((node) => node.id), ...edges.map((edge) => edge.id)],
  }
  return { board, process, pool, lanes: [laneA, laneB, laneC], taskA, noteA, taskB, taskC }
}

describe('BPMN lane reorder planning', () => {
  it('plans a downward reorder with exact sibling, descendant, ancestor, sort-order and edge patches without mutation', () => {
    const { board, process, pool, lanes, taskA, noteA, taskB, taskC } = reorderBoard()
    const before = structuredClone(board)
    const plan = createBpmnLaneReorderSession(board, lanes[0].id)?.plan(2)

    expect(plan).not.toBeNull()
    expect(plan!.orderedLaneIds).toEqual(['lane-b', 'lane-c', 'lane-a'])
    expect(plan!.affectedLaneIds).toEqual(['lane-b', 'lane-c', 'lane-a'])
    expect(new Set(plan!.affectedDescendantIds)).toEqual(new Set([taskA.id, noteA.id, taskB.id, taskC.id]))
    expect(plan!.resizedContainerIds).toEqual([pool.id, process.id])

    const firstY = pool.y + BPMN_LANE_START_Y
    const secondY = firstY + lanes[1].height + BPMN_LANE_GAP
    const thirdY = secondY + lanes[2].height + BPMN_LANE_GAP
    expect(plan!.positions.get(lanes[1].id)).toEqual({ x: pool.x + BPMN_LANE_INSET_X, y: firstY })
    expect(plan!.positions.get(lanes[2].id)).toEqual({ x: pool.x + BPMN_LANE_INSET_X, y: secondY })
    expect(plan!.positions.get(lanes[0].id)).toEqual({ x: pool.x + BPMN_LANE_INSET_X, y: thirdY })
    expect(plan!.positions.get(taskB.id)).toEqual({ x: taskB.x, y: firstY + taskB.y - lanes[1].y })
    expect(plan!.positions.get(taskC.id)).toEqual({ x: taskC.x, y: secondY + taskC.y - lanes[2].y })
    expect(plan!.positions.get(taskA.id)).toEqual({ x: taskA.x, y: thirdY + taskA.y - lanes[0].y })
    expect(plan!.positions.get(noteA.id)).toEqual({ x: noteA.x, y: thirdY + noteA.y - lanes[0].y })

    expect(plan!.patches.get(lanes[1].id)?.sort_order).toBe(10)
    expect(plan!.patches.get(lanes[2].id)?.sort_order).toBe(11)
    expect(plan!.patches.get(lanes[0].id)?.sort_order).toBe(12)
    const expectedPoolHeight = thirdY + lanes[0].height + BPMN_LANE_GAP - pool.y
    expect(plan!.patches.get(pool.id)?.height).toBe(expectedPoolHeight)
    expect(plan!.patches.get(process.id)?.height).toBe(pool.y + expectedPoolHeight + BPMN_LANE_GAP - process.y)
    expect(plan!.incidentEdgeIds).toHaveLength(new Set(plan!.incidentEdgeIds).size)
    expect(new Set(plan!.incidentEdgeIds)).toEqual(new Set(['shared', 'nested-out', 'lane-self', 'pool-edge']))
    expect(plan!.incidentEdgeIds).not.toContain('unrelated')
    expect(board).toEqual(before)
  })

  it('plans an upward reorder and keeps every descendant at its original lane-relative offset', () => {
    const { board, pool, lanes, taskA, noteA, taskB, taskC } = reorderBoard()
    const plan = createBpmnLaneReorderSession(board, lanes[2].id)?.plan(0)

    expect(plan).not.toBeNull()
    expect(plan!.orderedLaneIds).toEqual(['lane-c', 'lane-a', 'lane-b'])
    const firstY = pool.y + BPMN_LANE_START_Y
    const secondY = firstY + lanes[2].height + BPMN_LANE_GAP
    const thirdY = secondY + lanes[0].height + BPMN_LANE_GAP
    expect(plan!.positions.get(taskC.id)!.y - plan!.positions.get(lanes[2].id)!.y).toBe(taskC.y - lanes[2].y)
    expect(plan!.positions.get(taskA.id)!.y - plan!.positions.get(lanes[0].id)!.y).toBe(taskA.y - lanes[0].y)
    expect(plan!.positions.get(noteA.id)!.y - plan!.positions.get(lanes[0].id)!.y).toBe(noteA.y - lanes[0].y)
    expect(plan!.positions.get(taskB.id)!.y - plan!.positions.get(lanes[1].id)!.y).toBe(taskB.y - lanes[1].y)
    expect(plan!.positions.get(lanes[2].id)?.y).toBe(firstY)
    expect(plan!.positions.get(lanes[0].id)?.y).toBe(secondY)
    expect(plan!.positions.get(lanes[1].id)?.y).toBe(thirdY)
  })

  it('returns no plan for a clamped no-op and keeps a session rooted in its captured geometry', () => {
    const { board, process, pool, lanes, taskA, noteA, taskB, taskC } = reorderBoard()
    const session = createBpmnLaneReorderSession(board, lanes[1].id)!

    expect(new Set(session.affectedNodeIds)).toEqual(new Set([
      ...lanes.map((lane) => lane.id),
      taskA.id,
      noteA.id,
      taskB.id,
      taskC.id,
      pool.id,
      process.id,
    ]))
    expect(new Set(session.incidentEdgeIds)).toEqual(new Set(['shared', 'nested-out', 'lane-self', 'pool-edge']))
    expect(session.plan(1.4)).toBeNull()
    const original = session.plan(0)
    board.nodes[lanes[0].id].height = 900
    const repeated = session.plan(0)
    expect(repeated?.positions).toEqual(original?.positions)
    expect(repeated?.patches).toEqual(original?.patches)
  })
})
