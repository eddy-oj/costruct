import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge } from '../types'
import { makeBpmnNode } from './bpmn'
import { BPMN_EDGE_RECONNECTION_INVALID_MESSAGE, bpmnEdgeReconnectionPolicy } from './bpmnEdgeReconnection'
import { createCanvasStore } from './engine/store'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

function fixture() {
  const firstProcess = makeBpmnNode({ id: 'process-a', boardId: 'board', kind: 'bpmnContainer', label: 'A', x: 0, y: 0 })
  const secondProcess = makeBpmnNode({ id: 'process-b', boardId: 'board', kind: 'bpmnContainer', label: 'B', x: 900, y: 0 })
  const source = makeBpmnNode({ id: 'source', boardId: 'board', kind: 'bpmnTask', label: 'Source', x: 100, y: 100, parentId: firstProcess.id, processId: firstProcess.id })
  const originalTarget = makeBpmnNode({ id: 'original-target', boardId: 'board', kind: 'bpmnTask', label: 'Original', x: 350, y: 100, parentId: firstProcess.id, processId: firstProcess.id })
  const nextTarget = makeBpmnNode({ id: 'next-target', boardId: 'board', kind: 'bpmnGateway', label: 'Next', x: 600, y: 100, parentId: firstProcess.id, processId: firstProcess.id })
  const annotation = makeBpmnNode({ id: 'annotation', boardId: 'board', kind: 'bpmnAnnotation', label: 'Note', x: 350, y: 240, parentId: firstProcess.id, processId: firstProcess.id })
  const externalTarget = makeBpmnNode({ id: 'external-target', boardId: 'board', kind: 'bpmnTask', label: 'External', x: 1000, y: 100, parentId: secondProcess.id, processId: secondProcess.id })
  const nodes = [firstProcess, secondProcess, source, originalTarget, nextTarget, annotation, externalTarget]
  const edge: CanvasEdge = {
    id: 'flow', board_id: 'board', source_node_id: source.id, target_node_id: originalTarget.id,
    source: { port: 'right', offset: 0.5 }, target: { port: 'left', offset: 0.5 },
    waypoints: [{ x: 300, y: 145 }], routing: 'smoothstep', style: { bpmnFlow: true, bpmnFlowKind: 'sequence', manualRoute: true },
    label: '', directed: true, rewirable: false, sort_order: nodes.length, revision: 0,
  }
  const board: BoardDocument = {
    id: 'board', name: 'Board', revision: 0, camera, layers: [],
    nodes: Object.fromEntries(nodes.map((node) => [node.id, node])), edges: { [edge.id]: edge }, order: [...nodes.map((node) => node.id), edge.id],
  }
  return { board, edge, source, originalTarget, nextTarget, annotation, externalTarget }
}

describe('BPMN edge reconnection', () => {
  it('accepts another flow node in the same process and rejects invalid destinations', () => {
    const { board, source, nextTarget, annotation, externalTarget } = fixture()

    expect(bpmnEdgeReconnectionPolicy(board, source.id, nextTarget.id)).toEqual({ allowed: true })
    expect(bpmnEdgeReconnectionPolicy(board, source.id, annotation.id)).toEqual({ allowed: false, reason: BPMN_EDGE_RECONNECTION_INVALID_MESSAGE })
    expect(bpmnEdgeReconnectionPolicy(board, source.id, externalTarget.id)).toEqual({ allowed: false, reason: BPMN_EDGE_RECONNECTION_INVALID_MESSAGE })
    expect(bpmnEdgeReconnectionPolicy(board, source.id, source.id)).toEqual({ allowed: false, reason: BPMN_EDGE_RECONNECTION_INVALID_MESSAGE })
  })

  it('rewires a managed BPMN edge but preserves it and reports an invalid replacement', () => {
    const { board, edge, nextTarget, annotation } = fixture()
    const store = createCanvasStore(board)

    expect(store.actions.updateEdge(edge.id, {
      target_node_id: nextTarget.id,
      target: { port: 'left', offset: 0.5 },
      waypoints: [],
      style: { ...edge.style, manualRoute: false },
    })).toBe(true)
    expect(store.doc.board.edges[edge.id]).toMatchObject({ target_node_id: nextTarget.id, waypoints: [] })

    expect(store.actions.updateEdge(edge.id, { target_node_id: annotation.id, target: { port: 'left', offset: 0.5 } })).toBe(false)
    expect(store.doc.board.edges[edge.id].target_node_id).toBe(nextTarget.id)
    expect(store.$status.get()).toBe(BPMN_EDGE_RECONNECTION_INVALID_MESSAGE)
  })
})
