import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge } from '../types'
import {
  bpmnExternalLabelTop,
  bpmnNodeRenderedLabel,
  bpmnParticipantBoundaryLabel,
  bpmnNodeUsesExternalLabel,
  buildStarterBpmnProcess,
  isBpmnDataItemNode,
  isBpmnFlowNode,
  isBpmnNode,
  makeBpmnNode,
  validateBpmnProcess,
} from './bpmn'
import { buildBpmnDrawioXml, buildBpmnXml } from './bpmnExport'
import { parseDrawioVisualXml } from './bpmnImport'
import { createCanvasStore } from './engine/store'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

function ioBoard() {
  const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Activity IO', participantName: 'Operations team', centerX: 500, centerY: 320 })
  const lane = starter.lanes[0]
  const nodes = [
    ...starter.lanes,
    makeBpmnNode({ id: 'start', boardId: 'board', kind: 'bpmnStartEvent', label: 'Start', x: 150, y: 180, parentId: lane.id, processId: starter.process.id, laneId: lane.id }),
    makeBpmnNode({ id: 'task', boardId: 'board', kind: 'bpmnTask', label: 'Review', x: 330, y: 160, parentId: lane.id, processId: starter.process.id, laneId: lane.id }),
    makeBpmnNode({ id: 'end', boardId: 'board', kind: 'bpmnEndEvent', label: 'End', x: 600, y: 180, parentId: lane.id, processId: starter.process.id, laneId: lane.id }),
    makeBpmnNode({ id: 'external', boardId: 'board', kind: 'bpmnDataObject', label: 'Order', x: 250, y: 290, parentId: lane.id, processId: starter.process.id, laneId: lane.id }),
    makeBpmnNode({ id: 'input', boardId: 'board', kind: 'bpmnDataInput', label: 'Review input', x: 355, y: 285, parentId: lane.id, processId: starter.process.id, laneId: lane.id, payload: { bpmn_io_owner_key: 'task' } }),
    makeBpmnNode({ id: 'output', boardId: 'board', kind: 'bpmnDataOutput', label: 'Review result', x: 490, y: 285, parentId: lane.id, processId: starter.process.id, laneId: lane.id, payload: { bpmn_io_owner_key: 'task' } }),
  ]
  const edge = (id: string, source: string, target: string, flowKind: string): CanvasEdge => ({
    id, board_id: 'board', source_node_id: source, target_node_id: target,
    source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep',
    style: { bpmnFlow: true, bpmnFlowKind: flowKind, ...(flowKind.startsWith('data_') ? { lineStyle: 'dotted' } : {}) },
    label: '', directed: true, rewirable: true, sort_order: 20, revision: 0,
  })
  const edges = [
    edge('start-task', 'start', 'task', 'sequence'),
    edge('task-end', 'task', 'end', 'sequence'),
    edge('input-association', 'external', 'input', 'data_input'),
    edge('output-association', 'output', 'external', 'data_output'),
  ]
  const allNodes = [starter.process, ...nodes]
  const board: BoardDocument = {
    id: 'board', name: 'IO board', revision: 0, camera, layers: [],
    nodes: Object.fromEntries(allNodes.map((node) => [node.id, node])),
    edges: Object.fromEntries(edges.map((item) => [item.id, item])),
    order: [...allNodes.map((node) => node.id), ...edges.map((item) => item.id)],
  }
  return { board, process: starter.process }
}

describe('BPMN Activity DataInput/DataOutput canvas projection', () => {
  it('keeps an empty annotation visually empty instead of exposing its internal type', () => {
    expect(bpmnNodeRenderedLabel({
      node_type: 'bpmnAnnotation',
      label: { text: '', anchor: 'inside', fontSize: 16 },
    })).toBe('')
    expect(bpmnNodeRenderedLabel({
      node_type: 'bpmnTask',
      label: { text: '', anchor: 'inside', fontSize: 16 },
    })).toBe('bpmnTask')
  })

  it('keeps the process title separate from its participant boundary label', () => {
    const process = makeBpmnNode({
      boardId: 'board', kind: 'bpmnContainer', label: 'Invoice approval', x: 0, y: 0,
      payload: { bpmn_participant_name: 'Client roles' },
    })
    expect(bpmnNodeRenderedLabel(process)).toBe('Invoice approval')
    expect(bpmnParticipantBoundaryLabel(process)).toBe('Client roles')
    process.payload = { bpmn_participant_binding: { participant_family: 'client_organisation' } }
    expect(bpmnParticipantBoundaryLabel(process)).toBe('Client organisation')
    process.payload = {}
    expect(bpmnParticipantBoundaryLabel(process)).toBe('Participant')
  })

  it('recognises shaped IO nodes as movable BPMN data items, not token-flow nodes', () => {
    const { board } = ioBoard()
    for (const id of ['input', 'output']) {
      expect(isBpmnNode(board.nodes[id])).toBe(true)
      expect(isBpmnDataItemNode(board.nodes[id])).toBe(true)
      expect(isBpmnFlowNode(board.nodes[id])).toBe(false)
    }
    expect(board.nodes.input).toMatchObject({ width: 120, height: 90 })
    const store = createCanvasStore(board)
    store.actions.moveNode('input', board.nodes.input.x + 25, board.nodes.input.y + 15)
    expect(store.doc.board.nodes.input).toMatchObject({ x: board.nodes.input.x + 25, y: board.nodes.input.y + 15 })
  })

  it('keeps each data-item label below, and therefore clear of, its folded-document glyph', () => {
    const { board } = ioBoard()
    for (const id of ['external', 'input', 'output']) {
      const node = board.nodes[id]
      expect(bpmnNodeUsesExternalLabel(node)).toBe(true)
      expect(bpmnExternalLabelTop(node)).toBe(node.y + node.height + 8)
      expect(bpmnExternalLabelTop(node)).toBeGreaterThan(node.y + node.height)
    }
  })

  it('does not treat data associations or participant message endpoints as sequence-token endpoints', () => {
    const { board, process } = ioBoard()
    const participant = makeBpmnNode({ id: 'participant', boardId: board.id, kind: 'bpmnPool', label: 'Supplier', x: 100, y: 500, parentId: process.id, processId: process.id })
    board.nodes[participant.id] = participant
    board.order.push(participant.id)
    board.edges.message = {
      id: 'message', board_id: board.id, source_node_id: 'task', target_node_id: participant.id,
      source: { port: 'bottom' }, target: { port: 'top' }, waypoints: [], routing: 'smoothstep',
      style: { bpmnFlow: true, bpmnFlowKind: 'message', lineStyle: 'dashed' }, label: '',
      directed: true, rewirable: true, sort_order: 30, revision: 0,
    }
    board.order.push('message')

    const codes = validateBpmnProcess(board, process.id).map((issue) => issue.code)
    expect(codes).not.toContain('invalid_flow_endpoint')
    expect(codes).not.toContain('missing_incoming')
    expect(codes).not.toContain('missing_outgoing')
  })

  it('round-trips IO kinds and data-association kinds through the Draw.io visual adapter', () => {
    const { board, process } = ioBoard()
    const xml = buildBpmnDrawioXml(board, process.id)
    expect(xml).toContain('data-node-type="bpmnDataInput"')
    expect(xml).toContain('bpmnTransferType=input')
    expect(xml).toContain('data-node-type="bpmnDataOutput"')
    expect(xml).toContain('bpmnTransferType=output')
    expect(xml).toContain('data-bpmn-flow-kind="data_input"')
    expect(xml).toContain('data-bpmn-flow-kind="data_output"')
    expect(xml).toContain('dashPattern=1 5')
    expect(xml).toContain('endArrow=open;endFill=0')

    const empty: BoardDocument = { id: 'target', name: 'Target', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] }
    const imported = parseDrawioVisualXml(xml, { board: empty, centerX: 900, centerY: 600 })
    expect(imported.nodes.map((node) => node.node_type)).toEqual(expect.arrayContaining(['bpmnDataInput', 'bpmnDataOutput']))
    expect(imported.edges.map((item) => item.style.bpmnFlowKind)).toEqual(expect.arrayContaining(['data_input', 'data_output']))
    expect(imported.edges.filter((item) => String(item.style.bpmnFlowKind).startsWith('data_')))
      .toEqual(expect.arrayContaining([expect.objectContaining({ directed: true, style: expect.objectContaining({ lineStyle: 'dotted' }) })]))
  })

  it('fails closed instead of flattening Activity IO into the deprecated local BPMN XML builder', () => {
    const { board, process } = ioBoard()
    expect(() => buildBpmnXml(board, process.id)).toThrow(/stored canonical BPMN definition/)
  })
})
