import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge } from '../types'
import { BPMN_LANE_GAP, BPMN_LANE_START_Y, createBpmnPoolReorderSession, makeBpmnNode } from './bpmn'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

const edge = (source: string, target: string): CanvasEdge => ({
  id: `${source}-${target}`, board_id: 'board', source_node_id: source, target_node_id: target,
  source: {}, target: {}, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true },
  label: '', directed: true, rewirable: true, sort_order: 0, revision: 0,
})

function fixture() {
  const process = makeBpmnNode({ id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 20, y: 30 })
  process.width = 900
  process.height = 800
  const primaryA = makeBpmnNode({ id: 'primary-a', boardId: 'board', kind: 'bpmnLane', label: 'Primary A', x: 36, y: 78, parentId: process.id, processId: process.id, sortOrder: 1 })
  primaryA.height = 100
  const primaryB = makeBpmnNode({ id: 'primary-b', boardId: 'board', kind: 'bpmnLane', label: 'Primary B', x: 36, y: 186, parentId: process.id, processId: process.id, sortOrder: 2 })
  primaryB.height = 120
  const primaryTask = makeBpmnNode({ id: 'primary-task', boardId: 'board', kind: 'bpmnTask', label: 'Primary task', x: 220, y: 112, parentId: primaryA.id, processId: process.id, laneId: primaryA.id, sortOrder: 10 })
  const poolA = makeBpmnNode({ id: 'pool-a', boardId: 'board', kind: 'bpmnPool', label: 'Pool A', x: 44, y: 314, parentId: process.id, processId: process.id, sortOrder: 3 })
  poolA.height = 190
  const poolALane = makeBpmnNode({ id: 'pool-a-lane', boardId: 'board', kind: 'bpmnLane', label: 'Pool A lane', x: 60, y: 362, parentId: poolA.id, processId: process.id, sortOrder: 11 })
  const poolATask = makeBpmnNode({ id: 'pool-a-task', boardId: 'board', kind: 'bpmnTask', label: 'Pool A task', x: 230, y: 395, parentId: poolALane.id, processId: process.id, laneId: poolALane.id, sortOrder: 12 })
  const poolB = makeBpmnNode({ id: 'pool-b', boardId: 'board', kind: 'bpmnPool', label: 'Pool B', x: 44, y: 512, parentId: process.id, processId: process.id, sortOrder: 4 })
  poolB.height = 160
  const poolBLane = makeBpmnNode({ id: 'pool-b-lane', boardId: 'board', kind: 'bpmnLane', label: 'Pool B lane', x: 60, y: 560, parentId: poolB.id, processId: process.id, sortOrder: 13 })
  const poolBTask = makeBpmnNode({ id: 'pool-b-task', boardId: 'board', kind: 'bpmnTask', label: 'Pool B task', x: 230, y: 590, parentId: poolBLane.id, processId: process.id, laneId: poolBLane.id, sortOrder: 14 })
  const nodes = [process, primaryA, primaryB, primaryTask, poolA, poolALane, poolATask, poolB, poolBLane, poolBTask]
  const edges = [edge(primaryTask.id, poolATask.id), edge(poolATask.id, poolBTask.id)]
  const board: BoardDocument = {
    id: 'board', name: 'Board', revision: 0, camera, layers: [],
    nodes: Object.fromEntries(nodes.map((node) => [node.id, node])),
    edges: Object.fromEntries(edges.map((item) => [item.id, item])),
    order: [...nodes.map((node) => node.id), ...edges.map((item) => item.id)],
  }
  return { board, process, primaryA, primaryB, primaryTask, poolA, poolATask, poolB, poolBTask }
}

describe('BPMN pool participant reorder planning', () => {
  it('moves an explicit pool and animatable siblings as complete subtrees without mutating the board', () => {
    const { board, process, primaryA, primaryB, primaryTask, poolA, poolATask, poolB, poolBTask } = fixture()
    const before = structuredClone(board)
    const session = createBpmnPoolReorderSession(board, poolB.id)!
    const plan = session.plan(0)!

    expect(session.participants.map((item) => item.id)).toEqual([process.id, poolA.id, poolB.id])
    expect(plan.orderedParticipantIds).toEqual([poolB.id, process.id, poolA.id])
    const firstY = process.y + BPMN_LANE_START_Y
    const primaryY = firstY + poolB.height + BPMN_LANE_GAP
    const poolAY = primaryY + (primaryB.y + primaryB.height - primaryA.y) + BPMN_LANE_GAP
    expect(plan.positions.get(poolB.id)?.y).toBe(firstY)
    expect(plan.positions.get(primaryA.id)?.y).toBe(primaryY)
    expect(plan.positions.get(poolA.id)?.y).toBe(poolAY)
    expect(plan.positions.get(poolBTask.id)!.y - plan.positions.get(poolB.id)!.y).toBe(poolBTask.y - poolB.y)
    expect(plan.positions.get(primaryTask.id)!.y - plan.positions.get(primaryA.id)!.y).toBe(primaryTask.y - primaryA.y)
    expect(plan.positions.get(poolATask.id)!.y - plan.positions.get(poolA.id)!.y).toBe(poolATask.y - poolA.y)
    expect(new Set(plan.incidentEdgeIds)).toEqual(new Set(['primary-task-pool-a-task', 'pool-a-task-pool-b-task']))
    expect(board).toEqual(before)
  })

  it('moves the primary participant lanes as one group while the process stays fixed', () => {
    const { board, process, primaryA, primaryB, primaryTask, poolA, poolB } = fixture()
    const plan = createBpmnPoolReorderSession(board, process.id)!.plan(2)!

    expect(plan.orderedParticipantIds).toEqual([poolA.id, poolB.id, process.id])
    expect(plan.movingNodeIds).toEqual(expect.arrayContaining([primaryA.id, primaryB.id, primaryTask.id]))
    expect(plan.movingNodeIds).not.toContain(process.id)
    expect(plan.positions.get(process.id)).toEqual({ x: process.x, y: process.y })
    expect(plan.positions.get(primaryB.id)!.y - plan.positions.get(primaryA.id)!.y).toBe(primaryB.y - primaryA.y)
    expect(plan.patches.get(poolA.id)?.sort_order).toBeLessThan(plan.patches.get(poolB.id)?.sort_order || 0)
    expect(plan.patches.get(poolB.id)?.sort_order).toBeLessThan(plan.patches.get(primaryA.id)?.sort_order || 0)
  })

  it('moves an empty collapsed pool to the first participant slot and opens space for every sibling group', () => {
    const { board, process, primaryA, poolA, poolB } = fixture()
    const supplier = makeBpmnNode({
      id: 'supplier', boardId: 'board', kind: 'bpmnPool', label: 'Supplier',
      x: 44, y: 690, parentId: process.id, processId: process.id, sortOrder: 5,
    })
    supplier.height = 80
    board.nodes[supplier.id] = supplier
    board.order.push(supplier.id)
    const before = structuredClone(board)

    const session = createBpmnPoolReorderSession(board, supplier.id)!
    const plan = session.plan(0)!
    const firstY = process.y + BPMN_LANE_START_Y

    expect(session.participants.map((item) => item.id)).toEqual([process.id, poolA.id, poolB.id, supplier.id])
    expect(session.movingNodeIds).toEqual([supplier.id])
    expect(plan.orderedParticipantIds).toEqual([supplier.id, process.id, poolA.id, poolB.id])
    expect(plan.positions.get(supplier.id)?.y).toBe(firstY)
    expect(plan.positions.get(primaryA.id)?.y).toBe(firstY + supplier.height + BPMN_LANE_GAP)
    expect(session.processId).toBe(process.id)
    expect(board.nodes[supplier.id].parent_node_id).toBe(process.id)
    expect(board).toEqual(before)
  })

  it('returns no plan for the current slot and rejects locked participants', () => {
    const { board, process, poolA } = fixture()
    expect(createBpmnPoolReorderSession(board, poolA.id)?.plan(1)).toBeNull()
    board.nodes[poolA.id].locked = true
    expect(createBpmnPoolReorderSession(board, poolA.id)).toBeNull()
    board.nodes[process.id].locked = true
    expect(createBpmnPoolReorderSession(board, process.id)).toBeNull()
  })
})
