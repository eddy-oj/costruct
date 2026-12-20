import { describe, expect, it, vi } from 'vitest'
import { buildStarterBpmnProcess, makeBpmnNode } from './bpmn'
import {
  BPMN_ELEMENT_TOOLTIP_DELAY_MS,
  BpmnElementTooltipController,
  bpmnElementTooltipTarget,
  bpmnElementTypeLabel,
} from './bpmnElementTooltip'

describe('BPMN element tooltip', () => {
  it.each([
    ['bpmnTask', {}, 'Task'],
    ['bpmnSubProcess', {}, 'Subprocess'],
    ['bpmnCallActivity', {}, 'Call activity'],
    ['bpmnStartEvent', { bpmn_event_definition: 'message' }, 'Message start event'],
    ['bpmnBoundaryEvent', { bpmn_event_definition: 'timer' }, 'Timer boundary event'],
    ['bpmnIntermediateEvent', { bpmn_event_definition: 'signal' }, 'Signal intermediate event'],
    ['bpmnEndEvent', { bpmn_event_definition: 'error' }, 'Error end event'],
    ['bpmnGateway', { bpmn_gateway_type: 'exclusive' }, 'Exclusive gateway'],
    ['bpmnDataObject', {}, 'Data object'],
    ['bpmnDataStore', {}, 'Data store'],
    ['bpmnDataInput', {}, 'Data input'],
    ['bpmnDataOutput', {}, 'Data output'],
    ['bpmnAnnotation', {}, 'Annotation'],
    ['bpmnGroup', {}, 'Group'],
    ['bpmnConversation', {}, 'Conversation'],
    ['bpmnSubConversation', {}, 'Sub-conversation'],
    ['bpmnCallConversation', {}, 'Call conversation'],
  ])('names %s elements clearly', (node_type, payload, expected) => {
    expect(bpmnElementTypeLabel({ node_type, payload } as never)).toBe(expected)
  })

  it('uses friendly subtype names for flow elements', () => {
    const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Invoice approval', participantName: 'Finance team', centerX: 400, centerY: 300 })
    const lane = starter.lanes[0]
    const task = makeBpmnNode({ boardId: 'board', kind: 'bpmnTask', label: 'Match invoice', x: 200, y: 200, parentId: lane.id, processId: starter.process.id, laneId: lane.id, payload: { bpmn_task_type: 'serviceTask' } })
    const gateway = makeBpmnNode({ boardId: 'board', kind: 'bpmnGateway', label: 'Within tolerance?', x: 400, y: 200, parentId: lane.id, processId: starter.process.id, laneId: lane.id, payload: { bpmn_gateway_type: 'event_based' } })
    const event = makeBpmnNode({ boardId: 'board', kind: 'bpmnBoundaryEvent', label: 'Timeout', x: 500, y: 200, parentId: task.id, processId: starter.process.id, laneId: lane.id, payload: { bpmn_event_definition: 'timer' } })
    expect(bpmnElementTypeLabel(task)).toBe('Service task')
    expect(bpmnElementTypeLabel(gateway)).toBe('Event based gateway')
    expect(bpmnElementTypeLabel(event)).toBe('Timer boundary event')
  })

  it('includes full name, lane and primary participant context', () => {
    const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Invoice approval', participantName: 'Finance team', centerX: 400, centerY: 300 })
    starter.process.payload.bpmn_participant_name = 'Managed Service Provider'
    const lane = starter.lanes[0]
    lane.label.text = 'Invoice reviewer'
    const task = makeBpmnNode({ boardId: 'board', kind: 'bpmnTask', label: 'Confirm extracted invoice fields', x: 200, y: 200, parentId: lane.id, processId: starter.process.id, laneId: lane.id })
    const starterNodes = [starter.process, ...starter.lanes]
    const board = { id: 'board', order: [...starterNodes.map((node) => node.id), task.id], nodes: Object.fromEntries([...starterNodes, task].map((node) => [node.id, node])), edges: {} } as never
    expect(bpmnElementTooltipTarget(board, task, { x: 12, y: 34 })).toMatchObject({
      id: task.id,
      name: 'Confirm extracted invoice fields',
      type: 'Task',
      lane: 'Invoice reviewer',
      pool: 'Managed Service Provider',
      x: 12,
      y: 34,
    })
  })

  it('excludes structural and unnamed elements', () => {
    const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Invoice approval', participantName: 'Finance team', centerX: 400, centerY: 300 })
    const starterNodes = [starter.process, ...starter.lanes]
    const board = { id: 'board', order: starterNodes.map((node) => node.id), nodes: Object.fromEntries(starterNodes.map((node) => [node.id, node])), edges: {} } as never
    expect(bpmnElementTooltipTarget(board, starter.process, { x: 0, y: 0 })).toBeNull()
    const annotation = makeBpmnNode({ boardId: 'board', kind: 'bpmnAnnotation', label: ' ', x: 0, y: 0, processId: starter.process.id })
    expect(bpmnElementTooltipTarget(board, annotation, { x: 0, y: 0 })).toBeNull()
  })

  it('uses an explicit pool and tolerates missing parents', () => {
    const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Invoice approval', participantName: 'Finance team', centerX: 400, centerY: 300 })
    const pool = makeBpmnNode({ boardId: 'board', kind: 'bpmnPool', label: 'Supplier', x: 100, y: 500, processId: starter.process.id, parentId: starter.process.id })
    const lane = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Supplier operator', x: 116, y: 548, processId: starter.process.id, parentId: pool.id })
    const task = makeBpmnNode({ boardId: 'board', kind: 'bpmnTask', label: 'Send invoice', x: 220, y: 580, processId: starter.process.id, parentId: lane.id, laneId: lane.id })
    const nodes = [starter.process, pool, lane, task]
    const board = { id: 'board', order: nodes.map((node) => node.id), nodes: Object.fromEntries(nodes.map((node) => [node.id, node])), edges: {} } as never
    expect(bpmnElementTooltipTarget(board, task, { x: 0, y: 0 })).toMatchObject({ lane: 'Supplier operator', pool: 'Supplier' })
    expect(bpmnElementTooltipTarget({ id: 'board', order: [task.id], nodes: { [task.id]: task }, edges: {} } as never, task, { x: 0, y: 0 })).toMatchObject({ name: 'Send invoice', type: 'Task' })
  })

  it('opens after the shared near-instant delay and cancels cleanly', () => {
    vi.useFakeTimers()
    const show = vi.fn()
    const hide = vi.fn()
    const controller = new BpmnElementTooltipController(show, hide)
    controller.hover({ id: 'task', name: 'Task', type: 'Task', x: 1, y: 2 })
    vi.advanceTimersByTime(BPMN_ELEMENT_TOOLTIP_DELAY_MS - 1)
    expect(show).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(show).toHaveBeenCalledOnce()
    controller.clear()
    expect(hide).toHaveBeenCalledOnce()
    vi.useRealTimers()
  })
})
