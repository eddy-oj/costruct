import { describe, expect, it } from 'vitest'
import type { BpmnProcessGraph, CanvasEdge, CanvasNode } from '../types'
import { instantiateBpmnProcessGraph } from './bpmnCataloguePlacement'

const node = (id: string, nodeType: CanvasNode['node_type'], parentId: string | null, x: number, y: number, payload: Record<string, unknown> = {}): CanvasNode => ({
  id, model_object_id: `model-${id}`, board_id: 'source-board', node_type: nodeType,
  x, y, width: id === 'process' ? 400 : 120, height: id === 'process' ? 200 : 80,
  style: {}, label: { text: id }, layer_index: 3, lift: 0, parent_node_id: parentId,
  locked: false, hidden: false, payload, sort_order: 0, revision: 4,
})

describe('instantiateBpmnProcessGraph', () => {
  it('places a complete independent graph while preserving reusable model links', () => {
    const process = node('process', 'bpmnContainer', null, 100, 80, { bpmn_process_container_id: 'process' })
    const lane = node('lane', 'bpmnLane', 'process', 116, 128, { bpmn_process_container_id: 'process' })
    const task = node('task', 'bpmnTask', 'lane', 180, 150, { bpmn_process_container_id: 'process', bpmn_lane_id: 'lane' })
    const edge: CanvasEdge = {
      id: 'flow', board_id: 'source-board', source_node_id: 'task', target_node_id: 'task',
      source: { port: 'right' }, target: { port: 'left' }, waypoints: [{ x: 250, y: 170 }],
      routing: 'smoothstep', style: { bpmnFlow: true }, label: '', directed: true, rewirable: true,
      sort_order: 3, revision: 2,
    }
    const graph: BpmnProcessGraph = { process, nodes: [process, lane, task], edges: [edge], source_board_id: 'source-board' }

    const placed = instantiateBpmnProcessGraph(graph, {
      boardId: 'target-board', point: { x: 600, y: 500 }, layerIndex: 1, sortOrder: 10,
    })
    const placedLane = placed.nodes.find((item) => item.model_object_id === 'model-lane')!
    const placedTask = placed.nodes.find((item) => item.model_object_id === 'model-task')!

    expect(placed.process).toMatchObject({ board_id: 'target-board', x: 400, y: 400, layer_index: 1, sort_order: 10, revision: 0 })
    expect(placed.process.id).not.toBe(process.id)
    expect(placedLane.parent_node_id).toBe(placed.process.id)
    expect(placedLane.payload.bpmn_process_container_id).toBe(placed.process.id)
    expect(placedTask.parent_node_id).toBe(placedLane.id)
    expect(placedTask.payload).toMatchObject({ bpmn_process_container_id: placed.process.id, bpmn_lane_id: placedLane.id })
    expect(placed.edges[0]).toMatchObject({
      board_id: 'target-board', model_object_id: null,
      source_node_id: placedTask.id, target_node_id: placedTask.id,
      waypoints: [{ x: 550, y: 490 }], sort_order: 13, revision: 0,
    })
  })
})
