import { describe, expect, it } from 'vitest'
import { deflateSync, strToU8 } from 'fflate'
import type { BoardDocument, CanvasEdge } from '../types'
import {
  BPMN_CONTROLS_ATTR,
  BPMN_EVENT_LABEL_WIDTH,
  BPMN_LANE_INSET_X,
  bpmnContainerTitleFontSize,
  bpmnCanvasPaintOrder,
  bpmnEventMarker,
  bpmnNodeSize,
  bpmnNodeUsesExternalLabel,
  bpmnParentAt,
  bpmnControls,
  buildStarterBpmnProcess,
  calculateBpmnAutoLayout,
  calculateBpmnLanePlacement,
  makeBpmnControl,
  makeBpmnNode,
  projectBoundaryEventToActivityPerimeter,
  isBpmnFlowNode,
  isBpmnNodeKind,
  validateBpmnProcess,
} from './bpmn'
import { buildBpmnDrawioXml, buildBpmnXml } from './bpmnExport'
import { parseBpmnXml } from './bpmnImport'
import { createCanvasStore } from './engine/store'
import { createNodeMoveSession } from './engine/nodeMovePlan'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

function compressedDrawio(graphXml: string) {
  const compressed = deflateSync(strToU8(encodeURIComponent(graphXml)))
  let binary = ''
  for (let offset = 0; offset < compressed.length; offset += 16_384) binary += String.fromCharCode(...compressed.subarray(offset, offset + 16_384))
  return `<mxfile><diagram name="Compressed">${btoa(binary)}</diagram></mxfile>`
}

function processBoard() {
  const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Order to cash', participantName: 'Sales team', centerX: 360, centerY: 200 })
  const nodes = [starter.process, ...starter.lanes]
  const board: BoardDocument = {
    id: 'board', name: 'Board', revision: 0, camera, layers: [],
    nodes: Object.fromEntries(nodes.map((node) => [node.id, node])), edges: {}, order: nodes.map((node) => node.id),
  }
  return { board, ...starter }
}

describe('BPMN canvas model', () => {
  it('uses a larger default font for process container titles', () => {
    const { process } = processBoard()
    const task = makeBpmnNode({ boardId: 'board', kind: 'bpmnTask', label: 'Review', x: 0, y: 0 })

    expect(process.label.fontSize).toBe(50)
    expect(task.label.fontSize).toBe(16)
    expect(bpmnContainerTitleFontSize(18)).toBe(50)
    expect(bpmnContainerTitleFontSize(64)).toBe(64)
  })

  it('creates a linked lane and expands its parent as one undoable history action', () => {
    const { board, process } = processBoard()
    const originalHeight = process.height
    const lane = makeBpmnNode({ id: 'linked-lane', boardId: board.id, kind: 'bpmnLane', label: 'Treasury', x: process.x + BPMN_LANE_INSET_X, y: process.y + process.height + 12, parentId: process.id, processId: process.id })
    lane.source_model_object_id = 'source-item'
    const store = createCanvasStore(board)

    store.actions.createNodeWithUpdates(lane, [{ id: process.id, patch: { height: originalHeight + lane.height + 28 } }])
    expect(store.doc.board.nodes[lane.id]).toMatchObject({ source_model_object_id: 'source-item', parent_node_id: process.id })
    expect(store.doc.board.nodes[process.id].height).toBeGreaterThan(originalHeight)
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes[lane.id]).toBeUndefined()
    expect(store.doc.board.nodes[process.id].height).toBe(originalHeight)
    expect(store.actions.undo()).toBeNull()
  })

  it('classifies the production-sized boundary timer as an event with an external label', () => {
    const event = {
      ...makeBpmnNode({
        id: 'deadline', boardId: 'board', kind: 'bpmnBoundaryEvent',
        label: 'Provider response or Client Approver deadline exceeded', x: 546.105555, y: 662,
        parentId: 'activity', payload: { bpmn_event_definition: 'timer', bpmn_cancel_activity: true },
      }),
      width: 36,
      height: 36,
    }

    expect(isBpmnNodeKind('bpmnBoundaryEvent')).toBe(true)
    expect(isBpmnNodeKind('bpmnSubProcess')).toBe(true)
    expect(isBpmnNodeKind('bpmnCallActivity')).toBe(true)
    expect(isBpmnFlowNode(event)).toBe(true)
    expect(bpmnNodeUsesExternalLabel(event)).toBe(true)
    expect(bpmnNodeSize('bpmnBoundaryEvent')).toEqual({ width: 64, height: 64 })
    expect(bpmnEventMarker(event)).toBe('timer')
    expect(BPMN_EVENT_LABEL_WIDTH).toBe(180)
  })

  it('projects boundary-event drags onto every activity edge and prefers the current edge at a corner tie', () => {
    const activity = { x: 100, y: 100, width: 250, height: 80 }
    const event = { x: 140, y: 82, width: 36, height: 36 }
    expect(projectBoundaryEventToActivityPerimeter(activity, event, { x: 180, y: 20 })).toMatchObject({ x: 180, y: 82, side: 'top' })
    expect(projectBoundaryEventToActivityPerimeter(activity, event, { x: 390, y: 120 })).toMatchObject({ x: 332, y: 120, side: 'right' })
    expect(projectBoundaryEventToActivityPerimeter(activity, event, { x: 180, y: 220 })).toMatchObject({ x: 180, y: 162, side: 'bottom' })
    expect(projectBoundaryEventToActivityPerimeter(activity, event, { x: 20, y: 120 })).toMatchObject({ x: 82, y: 120, side: 'left' })
    expect(projectBoundaryEventToActivityPerimeter(activity, event, { x: 332, y: 82 })).toMatchObject({ x: 332, y: 82, side: 'top' })
  })

  it('snaps an independently dragged boundary event without reparenting and carries it with its activity', () => {
    const { board, process, lanes } = processBoard()
    const activity = makeBpmnNode({ id: 'activity', boardId: board.id, kind: 'bpmnTask', label: 'Approve', x: 200, y: 120, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const boundary = { ...makeBpmnNode({ id: 'boundary', boardId: board.id, kind: 'bpmnBoundaryEvent', label: 'Timeout', x: 250, y: 178, parentId: activity.id, processId: process.id, laneId: lanes[0].id, payload: { bpmn_event_definition: 'timer', bpmn_attached_to_key: 'Activity' } }), width: 36, height: 36 }
    board.nodes.activity = activity; board.nodes.boundary = boundary; board.order.push(activity.id, boundary.id)

    const eventPlan = createNodeMoveSession(board, [boundary.id]).plan([{ id: boundary.id, x: 800, y: 140 }])
    expect(eventPlan.roots).toEqual([{ id: boundary.id, x: 342, y: 140 }])
    expect(board.nodes.boundary.parent_node_id).toBe(activity.id)

    const activityPlan = createNodeMoveSession(board, [activity.id]).plan([{ id: activity.id, x: 300, y: 220 }])
    expect(activityPlan.positions.get(boundary.id)).toEqual({ x: 350, y: 278 })
  })

  it('resets an incident boundary route in the same undoable move', () => {
    const { board, process, lanes } = processBoard()
    const activity = makeBpmnNode({ id: 'activity', boardId: board.id, kind: 'bpmnTask', label: 'Approve', x: 200, y: 120, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const boundary = { ...makeBpmnNode({ id: 'boundary', boardId: board.id, kind: 'bpmnBoundaryEvent', label: 'Timeout', x: 250, y: 178, parentId: activity.id, processId: process.id, laneId: lanes[0].id }), width: 36, height: 36 }
    const target = makeBpmnNode({ id: 'target', boardId: board.id, kind: 'bpmnTask', label: 'Escalate', x: 500, y: 300, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const timeout: CanvasEdge = {
      id: 'timeout', board_id: board.id, source_node_id: boundary.id, target_node_id: target.id,
      source: { port: 'bottom', x: 268, y: 214 }, target: { port: 'top', x: 580, y: 300 },
      waypoints: [{ x: 268, y: 260 }], routing: 'smoothstep', style: { bpmnFlow: true, manualRoute: true },
      label: 'Timeout', directed: true, rewirable: true, sort_order: 20, revision: 0,
    }
    Object.assign(board.nodes, { activity, boundary, target }); board.edges.timeout = timeout
    board.order.push(activity.id, boundary.id, target.id, timeout.id)
    const store = createCanvasStore(board)

    expect(store.actions.moveNodes([{ id: boundary.id, x: 600, y: 140 }])).toBe(0)
    expect(store.doc.board.nodes.boundary).toMatchObject({ x: 342, y: 140, parent_node_id: activity.id })
    expect(store.doc.board.edges.timeout.waypoints).toEqual([])
    expect(store.doc.board.edges.timeout.style.manualRoute).toBeUndefined()
    expect(store.doc.board.edges.timeout.source).toEqual({ port: 'right', offset: 0.5 })
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.edges.timeout.waypoints).toEqual([{ x: 268, y: 260 }])
    expect(store.actions.redo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes.boundary.parent_node_id).toBe(activity.id)
  })

  it('exports boundary-event notation and its independent label width to Draw.io', () => {
    const { board, process, lanes } = processBoard()
    const activity = makeBpmnNode({ id: 'activity', boardId: board.id, kind: 'bpmnTask', label: 'Approve', x: 200, y: 120, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const boundary = makeBpmnNode({ id: 'boundary', boardId: board.id, kind: 'bpmnBoundaryEvent', label: 'Provider response or Client Approver deadline exceeded', x: 250, y: 178, parentId: activity.id, processId: process.id, laneId: lanes[0].id, payload: { bpmn_event_definition: 'timer', bpmn_cancel_activity: false } })
    board.nodes.activity = activity; board.nodes.boundary = boundary; board.order.push(activity.id, boundary.id)

    const xml = buildBpmnDrawioXml(board, process.id)
    expect(xml).toContain('data-node-type="bpmnBoundaryEvent"')
    expect(xml).toContain('bpmnShape=boundaryEvent;double=1;dashed=1;')
    expect(xml).toContain('symbol=timer;')
    expect(xml).toContain(`labelWidth=${BPMN_EVENT_LABEL_WIDTH};`)
  })
  it('creates a process map with fitted, parented starter lanes', () => {
    const { process, lanes } = processBoard()
    expect(lanes).toHaveLength(2)
    expect(lanes.every((lane) => lane.parent_node_id === process.id)).toBe(true)
    expect(lanes.every((lane) => lane.width === process.width - BPMN_LANE_INSET_X * 2)).toBe(true)
    expect(lanes[1].y).toBeGreaterThan(lanes[0].y + lanes[0].height)
  })

  it('paints structural backgrounds below flows and BPMN content', () => {
    const { board, process, lanes } = processBoard()
    const task = makeBpmnNode({
      id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Review',
      x: lanes[0].x + 90, y: lanes[0].y + 40,
      parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id,
    })
    const edge: CanvasEdge = {
      id: 'flow', board_id: board.id, source_node_id: task.id, target_node_id: null,
      source: {}, target: { x: task.x + 200, y: task.y }, waypoints: [], routing: 'smoothstep',
      style: { bpmnFlow: true }, label: '', directed: true, rewirable: true, sort_order: 4, revision: 0,
    }
    board.nodes.task = task
    board.edges.flow = edge
    board.order.push(task.id, edge.id)

    for (const structuralId of [process.id, lanes[0].id]) {
      expect(bpmnCanvasPaintOrder(board, structuralId, edge.id)).toBeLessThan(0)
      expect(bpmnCanvasPaintOrder(board, structuralId, task.id)).toBeLessThan(0)
      expect(bpmnCanvasPaintOrder(board, edge.id, structuralId)).toBeGreaterThan(0)
      expect(bpmnCanvasPaintOrder(board, task.id, structuralId)).toBeGreaterThan(0)
    }
  })

  it('keeps even an unmarked edge above a BPMN lane background', () => {
    const { board, lanes } = processBoard()
    board.edges.edge = {
      id: 'edge', board_id: board.id, source_node_id: null, target_node_id: null,
      source: { x: 100, y: 100 }, target: { x: 300, y: 100 }, waypoints: [], routing: 'curved',
      style: {}, label: '', directed: true, rewirable: true, sort_order: 4, revision: 0,
    }

    expect(bpmnCanvasPaintOrder(board, lanes[0].id, 'edge')).toBeLessThan(0)
  })

  it('auto-layouts flow nodes by dependency rank and keeps lane geometry structural', () => {
    const { board, process, lanes } = processBoard()
    const start = makeBpmnNode({ id: 'start', boardId: board.id, kind: 'bpmnStartEvent', label: 'Start', x: 40, y: 40, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const task = makeBpmnNode({ id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Approve', x: 50, y: 60, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    board.nodes.start = start; board.nodes.task = task; board.order.push(start.id, task.id)
    const edge: CanvasEdge = { id: 'flow', board_id: board.id, source_node_id: start.id, target_node_id: task.id, source: {}, target: {}, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true }, label: '', directed: true, rewirable: true, sort_order: 5, revision: 0 }
    board.edges.flow = edge; board.order.push(edge.id)

    const result = calculateBpmnAutoLayout(board, process.id)!
    expect(Number(result.patches.get(task.id)?.x)).toBeGreaterThan(Number(result.patches.get(start.id)?.x))
    expect(result.patches.get(lanes[0].id)?.width).toBe(Number(result.patches.get(process.id)?.width) - BPMN_LANE_INSET_X * 2)
  })

  it('leaves route clearance after a wide node instead of creating coincident endpoints', () => {
    const { board, process, lanes } = processBoard()
    const first = makeBpmnNode({ id: 'first', boardId: board.id, kind: 'bpmnTask', label: 'Wide task', x: 40, y: 40, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const second = makeBpmnNode({ id: 'second', boardId: board.id, kind: 'bpmnTask', label: 'Next task', x: 50, y: 60, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    first.width = 210
    board.nodes.first = first; board.nodes.second = second; board.order.push(first.id, second.id)
    board.edges.flow = { id: 'flow', board_id: board.id, source_node_id: first.id, target_node_id: second.id, source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true }, label: '', directed: true, rewirable: true, sort_order: 5, revision: 0 }
    board.order.push('flow')

    const result = calculateBpmnAutoLayout(board, process.id)!
    const firstX = Number(result.patches.get(first.id)?.x)
    const secondX = Number(result.patches.get(second.id)?.x)
    expect(secondX - (firstX + first.width)).toBeGreaterThanOrEqual(50)
  })

  it('preserves an authored cyclic process instead of flattening its return path', () => {
    const { board, process, lanes } = processBoard()
    const first = makeBpmnNode({ id: 'first', boardId: board.id, kind: 'bpmnTask', label: 'Validate', x: 500, y: 100, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const second = makeBpmnNode({ id: 'second', boardId: board.id, kind: 'bpmnTask', label: 'Correct', x: 800, y: 100, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    board.nodes.first = first; board.nodes.second = second; board.order.push(first.id, second.id)
    const flow = (id: string, source: string, target: string): CanvasEdge => ({ id, board_id: board.id, source_node_id: source, target_node_id: target, source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true, bpmnFlowKind: 'sequence' }, label: '', directed: true, rewirable: true, sort_order: 5, revision: 0 })
    board.edges.forward = flow('forward', first.id, second.id)
    board.edges.return = flow('return', second.id, first.id)

    const layout = calculateBpmnAutoLayout(board, process.id)
    expect(layout?.preserveAuthoredLayout).toBe(true)
    expect(layout?.patches.size).toBeGreaterThan(0)
  })

  it('preserves an authored connector corridor instead of replacing it with a straight route', () => {
    const { board, process, lanes } = processBoard()
    const first = makeBpmnNode({ id: 'first', boardId: board.id, kind: 'bpmnTask', label: 'Prepare', x: 500, y: 100, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const second = makeBpmnNode({ id: 'second', boardId: board.id, kind: 'bpmnTask', label: 'Review', x: 800, y: 100, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    board.nodes.first = first; board.nodes.second = second; board.order.push(first.id, second.id)
    board.edges.flow = { id: 'flow', board_id: board.id, source_node_id: first.id, target_node_id: second.id, source: { port: 'right' }, target: { port: 'left' }, waypoints: [{ x: 620, y: 140 }, { x: 680, y: 140 }, { x: 680, y: 180 }, { x: 800, y: 180 }], routing: 'smoothstep', style: { bpmnFlow: true, bpmnFlowKind: 'sequence' }, label: '', directed: true, rewirable: true, sort_order: 5, revision: 0 }

    expect(calculateBpmnAutoLayout(board, process.id)?.preserveAuthoredLayout).toBe(true)
  })

  it('reparents BPMN content and deletes a process subtree with its flows', () => {
    const { board, process, lanes } = processBoard()
    const task = makeBpmnNode({ id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Review', x: lanes[0].x + 90, y: lanes[0].y + 40, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    board.nodes.task = task; board.order.push(task.id)
    const store = createCanvasStore(board)

    expect(store.actions.reparentBpmnNode(task.id, lanes[1].id)).toBe(true)
    expect(store.doc.board.nodes.task.parent_node_id).toBe(lanes[1].id)
    expect(store.doc.board.nodes.task.payload.bpmn_lane_id).toBe(lanes[1].id)

    store.actions.setSelection([process.id])
    store.actions.deleteSelection()
    expect(Object.keys(store.doc.board.nodes)).toEqual([])
  })

  it('deletes a pool while keeping and structurally reparenting its contents', () => {
    const { board, process, lanes } = processBoard()
    const pool = makeBpmnNode({ id: 'pool', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: process.x + 24, y: lanes[1].y + lanes[1].height, parentId: process.id, processId: process.id })
    const poolLane = makeBpmnNode({ id: 'pool-lane', boardId: board.id, kind: 'bpmnLane', label: 'Supplier role', x: pool.x + 16, y: pool.y + 48, parentId: pool.id, processId: process.id })
    const task = makeBpmnNode({ id: 'pool-task', boardId: board.id, kind: 'bpmnTask', label: 'Supply', x: poolLane.x + 100, y: poolLane.y + 30, parentId: poolLane.id, processId: process.id, laneId: poolLane.id })
    for (const item of [pool, poolLane, task]) { board.nodes[item.id] = item; board.order.push(item.id) }
    const store = createCanvasStore(board)

    expect(store.actions.deleteBpmnPool(pool.id, true)).toBe(true)
    expect(store.doc.board.nodes.pool).toBeUndefined()
    expect(store.doc.board.nodes['pool-lane'].parent_node_id).toBe(process.id)
    expect(store.doc.board.nodes['pool-task'].parent_node_id).toBe(poolLane.id)
    expect(store.doc.board.nodes['pool-lane'].y).toBe(store.doc.board.nodes[lanes[1].id].y + store.doc.board.nodes[lanes[1].id].height)
  })

  it('deletes a pool and its complete subtree when contents are not retained', () => {
    const { board, process } = processBoard()
    const pool = makeBpmnNode({ id: 'pool', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: 20, y: 600, parentId: process.id, processId: process.id })
    const lane = makeBpmnNode({ id: 'pool-lane', boardId: board.id, kind: 'bpmnLane', label: 'Supplier role', x: 36, y: 648, parentId: pool.id, processId: process.id })
    const task = makeBpmnNode({ id: 'pool-task', boardId: board.id, kind: 'bpmnTask', label: 'Supply', x: 160, y: 690, parentId: lane.id, processId: process.id, laneId: lane.id })
    for (const item of [pool, lane, task]) { board.nodes[item.id] = item; board.order.push(item.id) }
    const store = createCanvasStore(board)

    expect(store.actions.deleteBpmnPool(pool.id, false)).toBe(true)
    expect(store.doc.board.nodes.pool).toBeUndefined()
    expect(store.doc.board.nodes['pool-lane']).toBeUndefined()
    expect(store.doc.board.nodes['pool-task']).toBeUndefined()
  })

  it('expands a destination lane and process around content dropped beyond their bounds', () => {
    const { board, process, lanes } = processBoard()
    const task = makeBpmnNode({
      id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Review',
      x: process.x + process.width + 180,
      y: lanes[0].y + lanes[0].height + 70,
      parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id,
    })
    board.nodes.task = task; board.order.push(task.id)
    const originalLowerLaneY = lanes[1].y
    const originalLaneHeight = lanes[0].height
    const originalProcessWidth = process.width
    const originalProcessHeight = process.height
    const droppedPosition = { x: task.x, y: task.y }
    const store = createCanvasStore(board)

    expect(store.actions.reparentBpmnNode(task.id, lanes[0].id)).toBe(true)
    expect(store.doc.board.nodes.task).toMatchObject({ ...droppedPosition, parent_node_id: lanes[0].id })
    expect(store.doc.board.nodes[lanes[0].id].height).toBeGreaterThan(originalLaneHeight)
    expect(store.doc.board.nodes[lanes[1].id].y).toBeGreaterThan(originalLowerLaneY)
    expect(store.doc.board.nodes[process.id].width).toBeGreaterThan(originalProcessWidth)
    expect(store.doc.board.nodes[process.id].height).toBeGreaterThan(originalProcessHeight)
    expect(store.doc.board.nodes[lanes[1].id].width).toBe(store.doc.board.nodes[lanes[0].id].width)
  })

  it('resolves the destination lane by row when a dragged node is beyond its right edge', () => {
    const { board, process, lanes } = processBoard()
    const task = makeBpmnNode({ id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Review', x: lanes[0].x + 100, y: lanes[0].y + 40, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    board.nodes.task = task; board.order.push(task.id)

    expect(bpmnParentAt(board, task, { x: process.x + process.width + 300, y: lanes[1].y + lanes[1].height / 2 })?.id).toBe(lanes[1].id)
  })

  it('resizes lanes structurally by shifting lower lanes and their content', () => {
    const { board, process, lanes } = processBoard()
    const task = makeBpmnNode({ id: 'lower-task', boardId: board.id, kind: 'bpmnTask', label: 'Build', x: lanes[1].x + 100, y: lanes[1].y + 30, parentId: lanes[1].id, processId: process.id, laneId: lanes[1].id })
    board.nodes[task.id] = task
    board.order.push(task.id)
    const store = createCanvasStore(board)
    const originalLaneY = lanes[1].y
    const originalTaskY = task.y
    const originalLaneHeight = lanes[0].height
    const originalProcessHeight = process.height

    store.actions.updateNode(lanes[0].id, {
      x: lanes[0].x + 100,
      y: lanes[0].y + 100,
      width: lanes[0].width - 100,
      height: originalLaneHeight + 80,
    })

    expect(store.doc.board.nodes[lanes[0].id]).toMatchObject({
      x: process.x + BPMN_LANE_INSET_X,
      y: lanes[0].y,
      width: process.width - BPMN_LANE_INSET_X * 2,
      height: originalLaneHeight + 80,
    })
    expect(store.doc.board.nodes[lanes[1].id].y).toBe(originalLaneY + 80)
    expect(store.doc.board.nodes[task.id].y).toBe(originalTaskY + 80)
    expect(store.doc.board.nodes[process.id].height).toBeGreaterThanOrEqual(originalProcessHeight + 80)
  })

  it('does not move an individual BPMN lane like a free canvas shape', () => {
    const { board, lanes } = processBoard()
    const store = createCanvasStore(board)
    const original = { x: lanes[0].x, y: lanes[0].y }

    store.actions.moveNode(lanes[0].id, lanes[0].x + 200, lanes[0].y + 200)
    store.actions.moveNodes([{ id: lanes[0].id, x: lanes[0].x + 200, y: lanes[0].y + 200 }])

    expect(store.doc.board.nodes[lanes[0].id]).toMatchObject(original)
  })

  it('reorders lanes as structural rows and carries each lane subtree with it', () => {
    const { board, process, lanes } = processBoard()
    const firstTask = makeBpmnNode({ id: 'first-task', boardId: board.id, kind: 'bpmnTask', label: 'First work', x: lanes[0].x + 100, y: lanes[0].y + 30, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const secondTask = makeBpmnNode({ id: 'second-task', boardId: board.id, kind: 'bpmnTask', label: 'Second work', x: lanes[1].x + 100, y: lanes[1].y + 30, parentId: lanes[1].id, processId: process.id, laneId: lanes[1].id })
    board.nodes[firstTask.id] = firstTask
    board.nodes[secondTask.id] = secondTask
    board.order.push(firstTask.id, secondTask.id)
    const store = createCanvasStore(board)
    const originalFirstOffset = firstTask.y - lanes[0].y
    const originalSecondOffset = secondTask.y - lanes[1].y

    expect(store.actions.reorderBpmnLane(lanes[0].id, 1)).toBe(true)
    const reordered = [store.doc.board.nodes[lanes[1].id], store.doc.board.nodes[lanes[0].id]]
    expect(reordered[0].y).toBe(process.y + 48)
    expect(reordered[1].y).toBe(reordered[0].y + reordered[0].height + 16)
    expect(store.doc.board.nodes[secondTask.id].y - reordered[0].y).toBe(originalSecondOffset)
    expect(store.doc.board.nodes[firstTask.id].y - reordered[1].y).toBe(originalFirstOffset)
  })

  it('packs a new pool at the position of adopted lanes without overlapping process lanes', () => {
    const { board, process, lanes } = processBoard()
    const laneThree = makeBpmnNode({ id: 'lane-three', boardId: board.id, kind: 'bpmnLane', label: 'Lane 3', x: process.x + 16, y: lanes[1].y + lanes[1].height + 16, parentId: process.id, processId: process.id, sortOrder: 3 })
    const laneFour = makeBpmnNode({ id: 'lane-four', boardId: board.id, kind: 'bpmnLane', label: 'Lane 4', x: process.x + 16, y: laneThree.y + laneThree.height + 16, parentId: process.id, processId: process.id, sortOrder: 4 })
    const task = makeBpmnNode({ id: 'lane-four-task', boardId: board.id, kind: 'bpmnTask', label: 'Review', x: laneFour.x + 110, y: laneFour.y + 36, parentId: laneFour.id, processId: process.id, laneId: laneFour.id })
    const pool = makeBpmnNode({ id: 'pool', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: process.x + 24, y: process.y + 48, parentId: process.id, processId: process.id, sortOrder: 3 })
    for (const node of [laneThree, laneFour, task, pool]) { board.nodes[node.id] = node; board.order.push(node.id) }
    const originalTaskOffset = task.y - laneFour.y
    const store = createCanvasStore(board)

    expect(store.actions.reparentBpmnLanes([laneThree.id, laneFour.id], pool.id)).toBe(true)
    const packedPool = store.doc.board.nodes[pool.id]
    const rootLanes = lanes.map((lane) => store.doc.board.nodes[lane.id])
    expect(rootLanes[1].y + rootLanes[1].height).toBeLessThanOrEqual(packedPool.y)
    expect(store.doc.board.nodes[laneThree.id].parent_node_id).toBe(pool.id)
    expect(store.doc.board.nodes[laneFour.id].parent_node_id).toBe(pool.id)
    expect(store.doc.board.nodes[task.id].y - store.doc.board.nodes[laneFour.id].y).toBe(originalTaskOffset)
    expect(packedPool.height).toBeGreaterThanOrEqual(store.doc.board.nodes[laneFour.id].y + store.doc.board.nodes[laneFour.id].height - packedPool.y)
    expect(store.doc.board.nodes[process.id].height).toBeGreaterThanOrEqual(packedPool.y + packedPool.height - process.y)
  })

  it('detaches a pool lane to a chosen process-level position and keeps its source and subtree', () => {
    const { board, process, lanes } = processBoard()
    const pool = makeBpmnNode({ id: 'pool', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: process.x + 24, y: lanes[1].y + lanes[1].height + 16, parentId: process.id, processId: process.id, sortOrder: 3 })
    const poolLane = makeBpmnNode({ id: 'pool-lane', boardId: board.id, kind: 'bpmnLane', label: 'Treasury', x: pool.x + 16, y: pool.y + 48, parentId: pool.id, processId: process.id, sortOrder: 4 })
    poolLane.source_model_object_id = 'treasury-source'
    const task = makeBpmnNode({ id: 'pool-task', boardId: board.id, kind: 'bpmnTask', label: 'Approve', x: poolLane.x + 100, y: poolLane.y + 30, parentId: poolLane.id, processId: process.id, laneId: poolLane.id })
    for (const node of [pool, poolLane, task]) { board.nodes[node.id] = node; board.order.push(node.id) }
    const taskOffset = task.y - poolLane.y
    const store = createCanvasStore(board)
    const preview = calculateBpmnLanePlacement(board, [poolLane.id], process.id, 1)!

    expect(store.actions.reparentBpmnLanes([poolLane.id], process.id, false, 1)).toBe(true)
    const detached = store.doc.board.nodes[poolLane.id]
    expect(detached.parent_node_id).toBe(process.id)
    expect(detached.source_model_object_id).toBe('treasury-source')
    expect(store.doc.board.nodes[task.id].y - detached.y).toBe(taskOffset)
    for (const [id, patch] of preview.patches) expect(store.doc.board.nodes[id]).toMatchObject(patch)
    const structures = [detached, store.doc.board.nodes[lanes[0].id], store.doc.board.nodes[lanes[1].id], store.doc.board.nodes[pool.id]].sort((left, right) => left.y - right.y)
    expect(structures.every((node, index) => index === 0 || structures[index - 1].y + structures[index - 1].height <= node.y)).toBe(true)
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes[poolLane.id].parent_node_id).toBe(pool.id)
  })

  it('auto-layouts unlaned content and nested pool content in one process action', () => {
    const { board, process, lanes } = processBoard()
    const rootTask = makeBpmnNode({ id: 'root-task', boardId: board.id, kind: 'bpmnTask', label: 'Outside lanes', x: 20, y: 20, parentId: process.id, processId: process.id })
    const pool = makeBpmnNode({ id: 'pool', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: process.x + 20, y: process.y + 500, parentId: process.id, processId: process.id })
    const poolLane = makeBpmnNode({ id: 'pool-lane', boardId: board.id, kind: 'bpmnLane', label: 'Supplier team', x: pool.x + 16, y: pool.y + 48, parentId: pool.id, processId: process.id })
    const poolTask = makeBpmnNode({ id: 'pool-task', boardId: board.id, kind: 'bpmnTask', label: 'Supply', x: 0, y: 0, parentId: poolLane.id, processId: process.id, laneId: poolLane.id })
    for (const node of [rootTask, pool, poolLane, poolTask]) { board.nodes[node.id] = node; board.order.push(node.id) }
    board.edges['manual-flow'] = {
      id: 'manual-flow', board_id: board.id, source_node_id: rootTask.id, target_node_id: poolTask.id,
      source: { port: 'bottom', offset: 0.25 }, target: { port: 'top', offset: 0.75 },
      waypoints: [{ x: 99, y: 123 }], routing: 'smoothstep', style: { bpmnFlow: true, manualRoute: true },
      label: '', directed: true, rewirable: true, sort_order: board.order.length, revision: 0,
    }
    board.order.push('manual-flow')
    const store = createCanvasStore(board)

    expect(store.actions.autoLayoutBpmn(process.id)).toBe(true)
    expect(store.doc.board.nodes['root-task'].y).toBeGreaterThan(lanes[1].y + lanes[1].height)
    expect(store.doc.board.nodes['pool-task'].x).toBeGreaterThan(pool.x)
    expect(store.doc.board.nodes[process.id].height).toBeGreaterThanOrEqual(pool.y + store.doc.board.nodes.pool.height - process.y)
    expect(store.doc.board.edges['manual-flow']).toMatchObject({
      source: { port: 'bottom', offset: 0.5 }, target: { port: 'top', offset: 0.5 }, waypoints: [],
    })
    expect(store.doc.board.edges['manual-flow'].style.manualRoute).toBeUndefined()
  })

  it('stores financial controls on task payloads', () => {
    const control = makeBpmnControl(0)
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnTask', label: 'Task', x: 0, y: 0,
      payload: { [BPMN_CONTROLS_ATTR]: [{
        ...control, status: 'active',
        _costruct_governance_release: {
          version: 1, elementXmlId: 'Task_Approve', controlKey: 'procurement.purchase.client-approval-threshold',
          controlVersion: 1, processVersion: '1.0.0', parameterReleaseId: 'release-id',
          parameterSha256: `sha256:${'a'.repeat(64)}`, effectiveFrom: '2026-08-29T00:00:00Z',
          effectiveTo: '2027-08-29T00:00:00Z', parameterSchema: { type: 'object' },
          parameterValues: { threshold_minor_units: 1_000_000, currency: 'GBP' },
        },
      }] },
    })
    expect(bpmnControls(node)).toMatchObject([{
      control_id: 'CTRL-001', status: 'active',
      _costruct_governance_release: {
        controlKey: 'procurement.purchase.client-approval-threshold',
        parameterValues: { threshold_minor_units: 1_000_000, currency: 'GBP' },
      },
    }])
  })

  it('validates flow continuity, gateway conditions, and control identifiers', () => {
    const { board, process, lanes } = processBoard()
    const start = makeBpmnNode({ id: 'start', boardId: board.id, kind: 'bpmnStartEvent', label: 'Start', x: 100, y: 100, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const gateway = makeBpmnNode({ id: 'gateway', boardId: board.id, kind: 'bpmnGateway', label: 'Approved?', x: 240, y: 100, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    gateway.payload[BPMN_CONTROLS_ATTR] = [{ ...makeBpmnControl(), control_id: '', name: '' }]
    board.nodes.start = start; board.nodes.gateway = gateway; board.order.push(start.id, gateway.id)
    board.edges.flow = { id: 'flow', board_id: board.id, source_node_id: start.id, target_node_id: gateway.id, source: {}, target: {}, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true }, label: '', directed: true, rewirable: true, sort_order: 5, revision: 0 }

    const codes = validateBpmnProcess(board, process.id).map((issue) => issue.code)
    expect(codes).toContain('missing_end_event')
    expect(codes).toContain('gateway_branch_count')
    expect(codes).toContain('incomplete_control')
  })

  it('exports process semantics and diagram geometry as BPMN 2.0 XML', () => {
    const { board, process, lanes } = processBoard()
    const task = makeBpmnNode({ id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Post invoice', x: 180, y: 90, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    task.payload[BPMN_CONTROLS_ATTR] = [{ ...makeBpmnControl(), name: 'Invoice approval' }]
    const pool = makeBpmnNode({ id: 'pool', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: 20, y: 300, parentId: process.id, processId: process.id })
    const supplierTask = makeBpmnNode({ id: 'supplier-task', boardId: board.id, kind: 'bpmnTask', label: 'Confirm supply', x: 80, y: 360, parentId: pool.id, processId: process.id })
    board.nodes.task = task; board.nodes.pool = pool; board.nodes[supplierTask.id] = supplierTask; board.order.push(task.id, pool.id, supplierTask.id)
    board.edges.message = { id: 'message', board_id: board.id, source_node_id: task.id, target_node_id: supplierTask.id, source: {}, target: {}, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true }, label: 'Order', directed: true, rewirable: true, sort_order: 8, revision: 0 }
    const xml = buildBpmnXml(board, process.id)
    expect(xml).toContain('<bpmn:definitions')
    expect(xml).toContain('<bpmn:laneSet')
    expect(xml).toContain('name="Post invoice"')
    expect(xml).toContain('name="Supplier" processRef=')
    expect(xml).toContain(`bpmnElement="Participant_${process.id}"`)
    expect(xml).toContain('<costruct:financialControls>')
    expect(xml).toContain('CTRL-001')
    expect(xml).toContain('<bpmn:messageFlow')
    expect(xml).toContain('<bpmndi:BPMNShape')
    expect(new DOMParser().parseFromString(xml, 'application/xml').querySelector('parsererror')).toBeNull()

    const emptyBoard: BoardDocument = { id: 'import-board', name: 'Import', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] }
    const imported = parseBpmnXml(xml, { board: emptyBoard, centerX: 1000, centerY: 800 })
    const importedTask = imported.nodes.find((node) => node.node_type === 'bpmnTask')
    expect(imported.process.label.text).toBe('Order to cash')
    expect(imported.nodes.some((node) => node.node_type === 'bpmnPool' && node.label.text === 'Supplier')).toBe(true)
    expect(importedTask?.label.text).toBe('Post invoice')
    expect(bpmnControls(importedTask)).toMatchObject([{ control_id: 'CTRL-001', name: 'Invoice approval' }])
    expect(imported.edges).toMatchObject([{ style: { bpmnFlowKind: 'message', lineStyle: 'dashed' } }])
  })

  it('imports BPMN XML without diagram coordinates and creates sequence flows', () => {
    const emptyBoard: BoardDocument = { id: 'import-board', name: 'Import', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] }
    const xml = `<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"><process id="Process_1" name="Simple approval"><startEvent id="Start" name="Start"/><userTask id="Review" name="Review"/><endEvent id="End" name="End"/><sequenceFlow id="Flow_1" sourceRef="Start" targetRef="Review"/><sequenceFlow id="Flow_2" sourceRef="Review" targetRef="End"/></process></definitions>`
    const imported = parseBpmnXml(xml, { board: emptyBoard, centerX: 500, centerY: 400 })
    const positions = imported.nodes.filter((node) => ['bpmnStartEvent', 'bpmnTask', 'bpmnEndEvent'].includes(node.node_type)).map((node) => node.x)

    expect(imported.edges).toHaveLength(2)
    expect(new Set(positions).size).toBe(3)
    expect(imported.nodes.find((node) => node.node_type === 'bpmnTask')?.payload.bpmn_task_type).toBe('userTask')
    expect(imported.report).toMatchObject({ processCount: 1, elementCount: 3, flowCount: 2 })
    expect(imported.report.issues).toMatchObject([{
      code: 'missing_di', severity: 'adjustment', count: 3,
      title: 'Missing diagram positions were generated',
    }])
  })

  it('imports typed draw.io BPMN geometry and connectors without a second model', () => {
    const emptyBoard: BoardDocument = { id: 'import-board', name: 'Import', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] }
    const xml = `<mxfile><diagram name="Approval"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>
      <mxCell id="process" value="Invoice approval" data-node-type="bpmnContainer" vertex="1" parent="1"><mxGeometry x="100" y="80" width="800" height="420" as="geometry"/></mxCell>
      <mxCell id="lane" value="Finance lane" data-node-type="bpmnLane" vertex="1" parent="process"><mxGeometry x="16" y="48" width="768" height="220" as="geometry"/></mxCell>
      <mxCell id="start" value="Start" data-node-type="bpmnStartEvent" vertex="1" parent="lane"><mxGeometry x="40" y="70" width="40" height="40" as="geometry"/></mxCell>
      <mxCell id="review" value="Review invoice" data-node-type="bpmnTask" vertex="1" parent="lane"><mxGeometry x="180" y="50" width="150" height="80" as="geometry"/></mxCell>
      <mxCell id="flow" value="submit" edge="1" source="start" target="review" parent="1"><mxGeometry relative="1" as="geometry"><Array as="points"><mxPoint x="340" y="220"/></Array></mxGeometry></mxCell>
    </root></mxGraphModel></diagram></mxfile>`

    const imported = parseBpmnXml(xml, { board: emptyBoard, centerX: 700, centerY: 500 })
    const lane = imported.nodes.find((node) => node.node_type === 'bpmnLane')!
    const task = imported.nodes.find((node) => node.node_type === 'bpmnTask')!

    expect(imported.process).toMatchObject({ label: { text: 'Invoice approval' }, width: 800, height: 420 })
    expect(lane.parent_node_id).toBe(imported.process.id)
    expect(task.parent_node_id).toBe(lane.id)
    expect(task.payload).toMatchObject({ bpmn_source_id: 'review' })
    expect(imported.edges).toMatchObject([{ label: 'submit', style: { bpmnFlow: true, bpmnFlowKind: 'sequence' } }])
    expect(imported.report).toMatchObject({ processCount: 1, elementCount: 3, flowCount: 1, issues: [] })
  })

  it('round-trips canvas BPMN semantics and nested geometry through draw.io XML', () => {
    const { board, process, lanes } = processBoard()
    lanes[0].source_model_object_id = 'business-role-model-object'
    lanes[0].payload.bpmn_actor_binding = {
      schema_version: 1, actor_kind: 'human', mapping_state: 'verified',
      source_reference: { kind: 'linked_record', model_object_id: 'business-role-model-object', digest: `sha256:${'a'.repeat(64)}` },
      role_release: { release_key: 'finance-roles', version: 1, content_digest: `sha256:${'a'.repeat(64)}` },
      primary_business_role: { role_key: 'invoice-approver', role_version: 1, name: 'Invoice Approver' },
      application_roles: [{
        application_key: 'finance-app', application_version_reference: `sha256:${'b'.repeat(64)}`,
        role_key: 'ap-reviewer', name: 'AP Reviewer', usage_kind: 'supporting', mapping_state: 'verified', display_order: 0,
        source_reference: { kind: 'linked_record', model_object_id: 'application-role-model-object', digest: `sha256:${'b'.repeat(64)}` },
      }],
      secondary_responsibilities: [],
    }
    const start = makeBpmnNode({ id: 'start', boardId: board.id, kind: 'bpmnStartEvent', label: 'Start', x: lanes[0].x + 70, y: lanes[0].y + 80, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    const task = makeBpmnNode({ id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Review invoice', x: lanes[0].x + 210, y: lanes[0].y + 60, parentId: lanes[0].id, processId: process.id, laneId: lanes[0].id })
    board.nodes.start = start; board.nodes.task = task; board.order.push(start.id, task.id)
    board.edges.flow = { id: 'flow', board_id: board.id, source_node_id: start.id, target_node_id: task.id, source: {}, target: {}, waypoints: [{ x: task.x - 20, y: task.y + 40 }], routing: 'smoothstep', style: { bpmnFlow: true, bpmnFlowKind: 'message' }, label: 'submit', directed: true, rewirable: true, sort_order: 8, revision: 0 }

    const xml = buildBpmnDrawioXml(board, process.id)
    const document = new DOMParser().parseFromString(xml, 'application/xml')
    expect(document.querySelector('parsererror')).toBeNull()
    expect(document.documentElement.localName).toBe('mxfile')
    expect(document.querySelector('[data-node-type="bpmnTask"] mxGeometry')?.getAttribute('x')).toBe(String(task.x - lanes[0].x))
    expect(document.querySelector('[data-bpmn-flow-kind="message"]')).not.toBeNull()

    const emptyBoard: BoardDocument = { id: 'import-board', name: 'Import', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] }
    const imported = parseBpmnXml(xml, { board: emptyBoard, centerX: 1000, centerY: 800 })
    const importedLane = imported.nodes.find((node) => node.node_type === 'bpmnLane' && node.label.text === lanes[0].label.text)!
    const importedTask = imported.nodes.find((node) => node.node_type === 'bpmnTask')!
    expect(importedTask.parent_node_id).toBe(importedLane.id)
    expect(importedLane.source_model_object_id).toBe('business-role-model-object')
    expect(importedLane.payload.bpmn_actor_binding).toEqual(lanes[0].payload.bpmn_actor_binding)
    expect(importedTask.x - importedLane.x).toBe(task.x - lanes[0].x)
    expect(importedTask.y - importedLane.y).toBe(task.y - lanes[0].y)
    expect(imported.edges).toMatchObject([{ label: 'submit', style: { bpmnFlowKind: 'message', lineStyle: 'dashed' } }])
    expect(imported.report).toMatchObject({ processCount: 1, elementCount: 4, flowCount: 1, issues: [] })
  })

  it('imports compressed draw.io bodies within the expanded XML boundary', () => {
    const emptyBoard: BoardDocument = { id: 'import-board', name: 'Import', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] }
    const graph = `<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/><mxCell id="process" value="Compressed approval" data-node-type="bpmnContainer" vertex="1" parent="1"><mxGeometry x="0" y="0" width="800" height="420" as="geometry"/></mxCell><mxCell id="task" value="Review" data-node-type="bpmnTask" vertex="1" parent="process"><mxGeometry x="100" y="80" width="150" height="80" as="geometry"/></mxCell></root></mxGraphModel>`
    const imported = parseBpmnXml(compressedDrawio(graph), { board: emptyBoard, centerX: 500, centerY: 400 })
    expect(imported.process.label.text).toBe('Compressed approval')
    expect(imported.nodes).toMatchObject([{ node_type: 'bpmnContainer' }, { node_type: 'bpmnTask', label: { text: 'Review' } }])

    const oversized = `<mxGraphModel><root>${'x'.repeat(10 * 1024 * 1024)}</root></mxGraphModel>`
    expect(() => parseBpmnXml(compressedDrawio(oversized), { board: emptyBoard, centerX: 0, centerY: 0 })).toThrow('Expanded draw.io content must be 10 MB or smaller.')
    expect(() => parseBpmnXml(compressedDrawio('<!DOCTYPE mxGraphModel><mxGraphModel/>'), { board: emptyBoard, centerX: 0, centerY: 0 })).toThrow('DTD or entity declarations')
  })
})


it('reports overlapping items as warnings without changing their authored positions', () => {
  const { board, process, lanes } = processBoard()
  const a = makeBpmnNode({ id: 'overlap-a', boardId: 'board', kind: 'bpmnTask', label: 'Review', x: 200, y: 150, parentId: lanes[0].id, processId: process.id })
  const b = makeBpmnNode({ id: 'overlap-b', boardId: 'board', kind: 'bpmnTask', label: 'Approve', x: 210, y: 160, parentId: lanes[0].id, processId: process.id })
  board.nodes[a.id] = a; board.nodes[b.id] = b
  const before = structuredClone(board)
  expect(validateBpmnProcess(board, process.id)).toContainEqual(expect.objectContaining({ code: 'node_overlap', severity: 'warning' }))
  expect(board).toEqual(before)
})
