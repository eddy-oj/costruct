import { describe, expect, it } from 'vitest'
import { createCanvasStore } from './engine/store'
import type { BoardDocument, BoardSnapshot, BpmnDefinition, CanvasEdge, CanvasNode, NodeKind } from '../types'
import { diffBoards, type CanvasOperation } from './engine/diff'
import { applyBpmnCanvasReceipt } from './bpmnCanvasReceipt'
import { createBpmnCanvasRecovery, type PendingBpmnCreation } from './bpmnCreationRecovery'
import type { BpmnNormativeMutationResult } from '../types'
import { planNodeMoves, edgeWaypointsForNodePositions } from './engine/nodeMovePlan'
import { buildBpmnRouteMutationRequest, governedDefinitionForProcess, isGovernedBpmnProcess, partitionBpmnRouteOperations, partitionGovernedBpmnOperations } from './bpmnRouteSync'

it('splits a governed drag and simultaneous font/colour changes without rejecting either', () => {
  const baseline = board(), current = structuredClone(baseline)
  current.nodes.source.x += 50
  current.nodes.source.label.fontSize = 22
  current.nodes.source.style.fill = '#abcdef'
  const result = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations[0]).toMatchObject({ kind: 'move_di_shape', x: current.nodes.source.x })
  expect(result.genericOperations).toEqual([{ entity: 'node', action: 'update', id: 'source', data: { label: current.nodes.source.label, style: current.nodes.source.style } }])
})

it.each(['route', 'rewire', 'label'])('keeps simultaneous connector appearance changes separate from %s', mode => {
  const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve')), current = structuredClone(baseline)
  current.edges.flow.style.stroke = '#aabbcc'
  if (mode === 'route') { current.edges.flow.waypoints = [{ x: 240, y: 140 }]; current.edges.flow.style.manualRoute = true }
  if (mode === 'rewire') { current.edges.flow.source_node_id = 'target'; current.edges.flow.target_node_id = 'source' }
  if (mode === 'label') current.edges.flow.label = 'Changed label'
  const result = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations[0].kind).toBe(mode === 'route' ? 'set_di_edge_route' : mode === 'rewire' ? 'rewire_flow' : 'edit_flow_label')
  expect(result.genericOperations).toEqual([{ entity: 'edge', action: 'update', id: 'flow', data: { style: current.edges.flow.style } }])
})

it.each(['reset', 'rewire'])('does not turn generated elbows into manual anchors during %s', mode => {
  const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve')), current = structuredClone(baseline)
  baseline.edges.flow.waypoints = [{ x: 140, y: 90 }, { x: 140, y: 130 }]
  current.edges.flow.waypoints = structuredClone(baseline.edges.flow.waypoints)
  if (mode === 'reset') { baseline.edges.flow.style.manualRoute = true; baseline.edges.flow.waypoints = [{ x: 500, y: 500 }] }
  else { current.edges.flow.source_node_id = 'target'; current.edges.flow.target_node_id = 'source' }
  const result = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations[0]).toMatchObject({ waypoints: [] })
})

const GRAPH_SHA = 'a'.repeat(64)

const node = (
  id: string,
  node_type: NodeKind,
  parent_node_id: string | null,
  model_object_id: string | null = null,
): CanvasNode => ({
  id,
  model_object_id,
  board_id: 'board',
  node_type,
  x: 0,
  y: 0,
  width: 160,
  height: 80,
  style: {},
  label: { text: id },
  layer_index: 0,
  lift: 0,
  parent_node_id,
  locked: false,
  hidden: false,
  payload: {},
  sort_order: 0,
  revision: 0,
})

const edge = (id: string, source: string, target: string, semanticKey?: string): CanvasEdge => ({
  id,
  board_id: 'board',
  source_node_id: source,
  target_node_id: target,
  source: { port: 'right' },
  target: { port: 'left' },
  waypoints: [],
  routing: 'smoothstep',
  style: semanticKey
    ? { bpmnFlow: true, bpmnFlowKind: 'sequence', bpmn_semantic_key: semanticKey, stroke: '#fff' }
    : { stroke: '#fff' },
  label: '',
  directed: true,
  rewirable: true,
  sort_order: 0,
  revision: 0,
})

const definition = (authority: BpmnDefinition['normativeAuthority'] = {
  format: 'costruct.bpmn.normative-document.v1',
  occurrenceCount: 12,
  semanticSha256: 'b'.repeat(64),
  diagramSha256: 'c'.repeat(64),
  graphSha256: GRAPH_SHA,
}): BpmnDefinition => ({
  id: 'definition',
  processModelObjectId: 'process-model',
  standardVersion: '2.0.2',
  conformanceClass: 'process_modeling',
  revision: 7,
  semanticDocument: {},
  normativeAuthority: authority,
  canonicalXml: '<definitions />',
  validationReport: {},
  validatedVersionId: null,
  updatedAt: '2026-08-25T00:00:00Z',
})

const board = (...edges: CanvasEdge[]): BoardDocument => {
  const process = node('process', 'bpmnContainer', null, 'process-model')
  const lane = node('lane', 'bpmnLane', process.id)
  const source = node('source', 'bpmnTask', lane.id)
  const target = node('target', 'bpmnTask', lane.id)
  process.payload.bpmn_semantic_key = 'Process'
  lane.payload = { bpmn_semantic_key: 'Lane_Main', bpmn_process_container_id: process.id }
  source.payload = { bpmn_semantic_key: 'Activity_Source', bpmn_process_container_id: process.id, bpmn_lane_id: lane.id }
  target.payload = { bpmn_semantic_key: 'Activity_Target', bpmn_process_container_id: process.id, bpmn_lane_id: lane.id }
  return {
    id: 'board',
    name: 'Process',
    revision: 12,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 0, distance: 1000, panX: 0, panY: 0, yaw: 0 },
    layers: [{ id: 'ground', name: 'Ground' }],
    nodes: Object.fromEntries([process, lane, source, target].map((item) => [item.id, item])),
    edges: Object.fromEntries(edges.map((item) => [item.id, item])),
    order: [process.id, lane.id, source.id, target.id],
  }
}

const snapshot = (value: BoardDocument, bpmnDefinition = definition()): BoardSnapshot => ({
  board: {
    id: value.id,
    project_id: 'project',
    name: value.name,
    camera: value.camera,
    layers: value.layers,
    revision: 12,
  },
  nodes: Object.values(value.nodes),
  edges: Object.values(value.edges),
  relationships: [],
  timelinePlacements: [],
  timelines: [],
  lanes: [],
  timelineTasks: [],
  timelineDependencies: [],
  tasks: [],
  assignments: [],
  bpmnDefinitions: [bpmnDefinition],
})

describe('BPMN route sync partition', () => {
  it('recognises only a uniquely matched process with canonical graph authority as governed', () => {
    const value = board()
    const process = value.nodes.process

    expect(governedDefinitionForProcess(snapshot(value), process)?.id).toBe('definition')
    expect(governedDefinitionForProcess(snapshot(value, definition(null)), process)).toBeNull()
    const ambiguous = { ...snapshot(value), bpmnDefinitions: [definition(), definition()] }
    expect(governedDefinitionForProcess(ambiguous, process)).toBeNull()
    expect(isGovernedBpmnProcess(ambiguous, process)).toBe(true)
  })

  it('extracts a route-only governed edge update through process ancestry', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    current.edges.flow.source = { port: 'bottom', offset: 0.25 }
    current.edges.flow.target = { port: 'top', offset: 0.75 }
    current.edges.flow.waypoints = [{ x: 80, y: 160 }, { x: 320, y: 160 }]
    current.edges.flow.style.manualRoute = true

    const partition = partitionBpmnRouteOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))

    expect(partition.genericOperations).toEqual([])
    expect(partition.routeMutationGroups).toEqual([{
      key: 'definition:process',
      edgeIds: ['flow'],
      projectId: 'project',
      definitionId: 'definition',
      processId: 'process',
      boardId: 'board',
      expectedBoardRevision: 12,
      expectedDefinitionRevision: 7,
      expectedGraphSha256: GRAPH_SHA,
      operations: [{
        kind: 'set_di_edge_route',
        semantic_edge_key: 'Flow_Approve',
        source_side: 'bottom',
        source_offset: 0.25,
        target_side: 'top',
        target_offset: 0.75,
        waypoints: [{ x: 80, y: 160 }, { x: 320, y: 160 }],
      }],
    }])
  })

  it('extracts a governed BPMN endpoint reattachment as a semantic rewire', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const alternate = node('alternate', 'bpmnGateway', 'lane')
    alternate.payload = {
      bpmn_semantic_key: 'Gateway_Alternate',
      bpmn_process_container_id: 'process',
      bpmn_lane_id: 'lane',
    }
    baseline.nodes.alternate = alternate
    baseline.order.push(alternate.id)
    const current = structuredClone(baseline)
    current.edges.flow.target_node_id = alternate.id
    current.edges.flow.target = { port: 'left', offset: 0.75 }

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({
      mode: 'rewire',
      edgeIds: ['flow'],
      operations: [{
        kind: 'rewire_flow',
        semantic_edge_key: 'Flow_Approve',
        source_node_key: 'Activity_Source',
        target_node_key: 'Gateway_Alternate',
        source_side: 'right',
        source_offset: 0.5,
        target_side: 'left',
        target_offset: 0.75,
        waypoints: [],
      }],
    })
  })

  it('routes governed BPMN connector creation away from generic canvas writes', () => {
    const baseline = board()
    const current = structuredClone(baseline)
    const created = edge('11111111-1111-4111-8111-111111111111', 'source', 'target')
    created.style = { bpmnFlow: true, bpmnFlowKind: 'sequence', stroke: '#e9e3d6' }
    current.edges[created.id] = created
    const partition = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({ mode: 'create', edgeIds: [created.id], operations: [{ kind: 'create_flow', client_edge_id: created.id, flow_kind: 'sequence', source_node_key: 'Activity_Source', target_node_key: 'Activity_Target', source_side: 'right', source_offset: 0.5, target_side: 'left', target_offset: 0.5, waypoints: [], label: '' }] })
  })

  it('groups routes by definition/process and leaves ordinary updates generic', () => {
    const first = edge('first', 'source', 'target', 'Flow_First')
    const second = edge('second', 'target', 'source', 'Flow_Second')
    const ordinary = edge('ordinary', 'source', 'target')
    const baseline = board(first, second, ordinary)
    const current = structuredClone(baseline)
    current.edges.first.waypoints = [{ x: 200, y: 40 }]
    current.edges.first.style.manualRoute = true
    current.edges.second.waypoints = [{ x: 280, y: 80 }]
    current.edges.second.style.manualRoute = true
    current.edges.ordinary.label = 'documents'

    const partition = partitionBpmnRouteOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))

    expect(partition.routeMutationGroups).toHaveLength(1)
    expect(partition.routeMutationGroups[0].operations.map((operation) => operation.semantic_edge_key))
      .toEqual(['Flow_First', 'Flow_Second'])
    expect(partition.routeMutationGroups[0].operations[0]).toMatchObject({ source_offset: 0.5, target_offset: 0.5 })
    expect(partition.genericOperations).toHaveLength(1)
    expect(partition.genericOperations[0]).toMatchObject({ entity: 'edge', action: 'update', id: 'ordinary' })
  })

  it('leaves updates with non-route changes or missing normative authority generic', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    current.edges.flow.waypoints = [{ x: 200, y: 40 }]
    current.edges.flow.label = 'also changed'
    current.edges.flow.style.manualRoute = true
    const operations = diffBoards(baseline, current)

    expect(partitionBpmnRouteOperations(baseline, current, snapshot(baseline), operations))
      .toMatchObject({ genericOperations: operations, routeMutationGroups: [] })

    const routeOnly = structuredClone(baseline)
    routeOnly.edges.flow.waypoints = [{ x: 200, y: 40 }]
    routeOnly.edges.flow.style.manualRoute = true
    expect(partitionBpmnRouteOperations(
      baseline,
      routeOnly,
      snapshot(baseline, definition(null)),
      diffBoards(baseline, routeOnly),
    )).toMatchObject({ routeMutationGroups: [] })
  })

  it('keeps unbounded, unsnapped, duplicate, and non-update operations generic', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    current.edges.flow.waypoints = Array.from({ length: 21 }, (_, index) => ({ x: index, y: 40 }))
    current.edges.flow.style.manualRoute = true
    const update = diffBoards(baseline, current)[0]
    const duplicate: CanvasOperation = { ...update, data: { ...update.data } }

    expect(partitionBpmnRouteOperations(baseline, current, snapshot(baseline), [update, duplicate]))
      .toMatchObject({ genericOperations: [update, duplicate], routeMutationGroups: [] })

    current.edges.flow.waypoints = [{ x: 200, y: 40 }]
    current.edges.flow.source = { port: 'diagonal' } as unknown as CanvasEdge['source']
    const unsnapped = diffBoards(baseline, current)
    expect(partitionBpmnRouteOperations(baseline, current, snapshot(baseline), unsnapped))
      .toMatchObject({ genericOperations: unsnapped, routeMutationGroups: [] })

    const created = edge('new-flow', 'source', 'target', 'Flow_New')
    const withCreate = structuredClone(baseline)
    withCreate.edges[created.id] = created
    const creates = diffBoards(baseline, withCreate)
    expect(partitionBpmnRouteOperations(baseline, withCreate, snapshot(baseline), creates))
      .toMatchObject({ genericOperations: creates, routeMutationGroups: [] })
  })

  it('builds the exact normative request envelope without mutating its group', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    current.edges.flow.waypoints = [{ x: 200, y: 40 }]
    current.edges.flow.style.manualRoute = true
    const [group] = partitionBpmnRouteOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    ).routeMutationGroups

    const request = buildBpmnRouteMutationRequest(group, 'route-attempt-1', {
      expectedBoardRevision: 13,
      versionLabel: 'Route approval flow',
    })

    expect(request).toEqual({
      format: 'costruct.bpmn.normative-mutation-request.v1',
      board_id: 'board',
      process_id: 'process',
      client_request_id: 'route-attempt-1',
      expected_board_revision: 13,
      expected_definition_revision: 7,
      expected_graph_sha256: GRAPH_SHA,
      version_label: 'Route approval flow',
      operations: group.operations,
    })
    request.operations[0].waypoints[0].x = 999
    expect(group.operations[0].waypoints[0].x).toBe(200)
  })

  it('partitions governed BPMN element movement into a public DI shape operation', () => {
    const baseline = board()
    const current = structuredClone(baseline)
    current.nodes.source.x = 240
    current.nodes.source.y = 140

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({
      mode: 'shape',
      nodeIds: ['source'],
      operations: [{
        kind: 'move_di_shape',
        semantic_node_key: 'Activity_Source',
        x: 240,
        y: 140,
        width: 160,
        height: 80,
        target_lane_key: 'Lane_Main',
      }],
    })
  })

  it('saves governed auto-layout as one shape batch with server-owned incident routes', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    baseline.edges.flow.waypoints = [{ x: 180, y: 120 }]
    baseline.edges.flow.style.manualRoute = true
    const current = structuredClone(baseline)
    current.nodes.source.x = 220
    current.nodes.source.y = 120
    current.nodes.target.x = 520
    current.nodes.target.y = 120
    current.edges.flow.waypoints = []
    delete current.edges.flow.style.manualRoute

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups.map((group) => group.mode)).toEqual(['shape'])
    expect(partition.mutationGroups.find((group) => group.mode === 'shape')).toMatchObject({
      nodeIds: ['source', 'target'],
      operations: [
        { kind: 'move_di_shape', semantic_node_key: 'Activity_Source', x: 220, y: 120 },
        { kind: 'move_di_shape', semantic_node_key: 'Activity_Target', x: 520, y: 120 },
      ],
    })
  })

  it('collapses a whole imported process drag to one aggregate translation', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    Object.values(current.nodes).forEach((item) => {
      item.x += 480
      item.y += 320
    })

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({
      mode: 'shape',
      nodeIds: expect.arrayContaining(['process', 'lane', 'source', 'target']),
      edgeIds: ['flow'],
      operations: [{
        kind: 'translate_di_aggregate',
        semantic_root_key: 'Process',
        dx: 480,
        dy: 320,
      }],
    })
  })

  it('groups an ordinary governed node and its incident flow into one canonical deletion', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    delete current.nodes.source
    delete current.edges.flow

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({
      mode: 'remove',
      nodeIds: ['source'],
      edgeIds: ['flow'],
      operations: [
        { kind: 'remove_bpmn_element', semantic_element_key: 'Flow_Approve', element_kind: 'edge' },
        { kind: 'remove_bpmn_element', semantic_element_key: 'Activity_Source', element_kind: 'node' },
      ],
    })
  })

  it('partitions a plain lane cascade into one native subtree deletion', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
    const current = structuredClone(baseline)
    delete current.nodes.lane
    delete current.nodes.source
    delete current.nodes.target
    delete current.edges.flow

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({
      mode: 'remove',
      nodeIds: expect.arrayContaining(['lane', 'source', 'target']),
      edgeIds: ['flow'],
      operations: [{
        kind: 'remove_bpmn_element',
        semantic_element_key: 'Lane_Main', element_kind: 'node',
      }],
    })
  })

  it('partitions a pool-only deletion that retains its child lane', () => {
    const baseline = board()
    const pool = node('pool', 'bpmnPool', 'process')
    const poolLane = node('pool-lane', 'bpmnLane', pool.id)
    pool.payload = { bpmn_semantic_key: 'Participant_Supplier', bpmn_process_container_id: 'process' }
    poolLane.payload = { bpmn_semantic_key: 'Lane_Supplier', bpmn_process_container_id: 'process' }
    baseline.nodes.pool = pool
    baseline.nodes['pool-lane'] = poolLane
    baseline.order.push(pool.id, poolLane.id)
    const current = structuredClone(baseline)
    delete current.nodes.pool
    current.nodes['pool-lane'].parent_node_id = 'process'
    current.nodes.process.height += 100

    const partition = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0]).toMatchObject({
      operations: [{ kind: 'delete_pool', semantic_pool_key: 'Participant_Supplier', keep_contents: true }],
      historyDeletion: { nodeIds: ['pool'] },
    })
  })

  it('partitions a pool cascade as one canonical deletion', () => {
    const baseline = board()
    const pool = node('pool', 'bpmnPool', 'process')
    const poolLane = node('pool-lane', 'bpmnLane', pool.id)
    const poolTask = node('pool-task', 'bpmnTask', poolLane.id)
    pool.payload = { bpmn_semantic_key: 'Participant_Supplier', bpmn_process_container_id: 'process' }
    poolLane.payload = { bpmn_semantic_key: 'Lane_Supplier', bpmn_process_container_id: 'process' }
    poolTask.payload = { bpmn_semantic_key: 'Task_Supplier', bpmn_process_container_id: 'process', bpmn_lane_id: poolLane.id }
    baseline.nodes.pool = pool
    baseline.nodes['pool-lane'] = poolLane
    baseline.nodes['pool-task'] = poolTask
    baseline.order.push(pool.id, poolLane.id, poolTask.id)
    const current = structuredClone(baseline)
    delete current.nodes.pool
    delete current.nodes['pool-lane']
    delete current.nodes['pool-task']

    const partition = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    expect(partition.mutationGroups[0].operations).toEqual([
      { kind: 'delete_pool', semantic_pool_key: 'Participant_Supplier', keep_contents: false },
    ])
  })

  it('recognises boundary-event detachment as a governed semantic conversion', () => {
    const baseline = board()
    const boundary = node('boundary', 'bpmnBoundaryEvent', 'source')
    boundary.width = 36
    boundary.height = 36
    boundary.payload = {
      bpmn_semantic_key: 'Error_Boundary',
      bpmn_process_container_id: 'process',
      bpmn_lane_id: 'lane',
      bpmn_kind: 'boundaryEvent',
      bpmn_attached_to_key: 'Activity_Source',
      bpmn_cancel_activity: true,
      bpmn_event_definition: 'error',
    }
    baseline.nodes.boundary = boundary
    baseline.order.push(boundary.id)
    const current = structuredClone(baseline)
    current.nodes.boundary.node_type = 'bpmnIntermediateEvent'
    current.nodes.boundary.parent_node_id = 'lane'
    current.nodes.boundary.payload = {
      ...current.nodes.boundary.payload,
      bpmn_kind: 'intermediateCatchEvent',
      bpmn_event_behavior: 'catch',
      bpmn_attached_to_key: undefined,
      bpmn_cancel_activity: undefined,
    }

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups[0]).toMatchObject({
      mode: 'shape',
      nodeIds: ['boundary'],
      operations: [{
        kind: 'detach_boundary_event',
        semantic_node_key: 'Error_Boundary',
        target_lane_key: 'Lane_Main',
      }],
    })
  })

  it('persists a boundary-event perimeter drag as move_di_shape without detaching it', () => {
    const timeout = edge('timeout', 'boundary', 'target', 'Flow_Timeout')
    timeout.source = { port: 'bottom', x: 160, y: 98 }
    timeout.target = { port: 'top', x: 80, y: 0 }
    timeout.waypoints = [{ x: 160, y: 150 }]
    timeout.style.manualRoute = true
    const baseline = board(timeout)
    const boundary = node('boundary', 'bpmnBoundaryEvent', 'source')
    boundary.x = 142
    boundary.y = 62
    boundary.width = 36
    boundary.height = 36
    boundary.payload = {
      bpmn_semantic_key: 'Timer_Boundary',
      bpmn_process_container_id: 'process',
      bpmn_lane_id: 'lane',
      bpmn_kind: 'boundaryEvent',
      bpmn_attached_to_key: 'Activity_Source',
      bpmn_cancel_activity: true,
      bpmn_event_definition: 'timer',
    }
    baseline.nodes.boundary = boundary
    baseline.order.push(boundary.id)
    const current = structuredClone(baseline)
    current.nodes.boundary.x = 62
    current.nodes.boundary.y = 22
    current.edges.timeout.source = { port: 'right', offset: 0.5 }
    current.edges.timeout.target = { port: 'top', offset: 0.5 }
    current.edges.timeout.waypoints = []
    delete current.edges.timeout.style.manualRoute

    const partition = partitionGovernedBpmnOperations(
      baseline,
      current,
      snapshot(baseline),
      diffBoards(baseline, current),
    )

    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups.find((group) => group.mode === 'shape')).toMatchObject({
      mode: 'shape',
      nodeIds: ['boundary'],
      operations: [{
        kind: 'move_di_shape',
        semantic_node_key: 'Timer_Boundary',
        x: 62,
        y: 22,
      }],
    })
    expect(partition.mutationGroups.some((group) => group.mode === 'route')).toBe(false)
    expect(partition.mutationGroups.flatMap((group) => group.operations)).not.toContainEqual(expect.objectContaining({ kind: 'detach_boundary_event' }))
  })
})


it('persists Reset route through canonical BPMN operations', () => {
  const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
  Object.assign(baseline.edges.flow, { source: { port: 'right', offset: .25 }, target: { port: 'left', offset: .75 }, waypoints: [{ x: 100, y: 160 }], style: { ...baseline.edges.flow.style, manualRoute: true } })
  const current = structuredClone(baseline)
  current.edges.flow.source.offset = .5
  current.edges.flow.target.offset = .5
  current.edges.flow.waypoints = []
  delete current.edges.flow.style.manualRoute
  const result = partitionBpmnRouteOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
  expect(result.genericOperations).toEqual([])
  expect(result.routeMutationGroups).toHaveLength(1)
  expect(result.routeMutationGroups[0].operations).toEqual([expect.objectContaining({ kind: 'set_di_edge_route', source_offset: .5, target_offset: .5, waypoints: [] })])
})


describe('canonical BPMN connector labels', () => {
  it('saves the label through a semantic operation instead of generic canvas edits', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_1'))
    const current = structuredClone(baseline)
    current.edges.flow.label = 'Approved'
    const result = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
    expect(result.genericOperations).toEqual([])
    expect(result.mutationGroups).toHaveLength(1)
    expect(result.mutationGroups[0].operations).toEqual([{ kind: 'edit_flow_label', semantic_edge_key: 'Flow_1', name: 'Approved' }])
  })
  it('keeps both label and route intent when they change before autosave', () => {
    const baseline = board(edge('flow', 'source', 'target', 'Flow_1'))
    const current = structuredClone(baseline)
    current.edges.flow.label = 'Approved'
    current.edges.flow.waypoints = [{ x: 180, y: 40 }, { x: 180, y: 100 }]
    current.edges.flow.style.manualRoute = true
    const result = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
    expect(result.genericOperations).toEqual([])
    expect(result.mutationGroups.flatMap(group => group.operations.map(op => op.kind))).toEqual(['edit_flow_label', 'set_di_edge_route'])
  })
})


it('collapses a 500-shape drag without exceeding a public operation limit',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'))
  for(let index=0;index<500;index++){
    const item=node('extra-'+index,'bpmnTask','lane');item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Extra_'+index};baseline.nodes[item.id]=item;baseline.order.push(item.id)
  }
  const current=structuredClone(baseline);Object.values(current.nodes).forEach(n=>{n.x+=180;n.y+=90})
  const groups=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(1);expect(groups[0].operations).toEqual([{kind:'translate_di_aggregate',semantic_root_key:'Process',dx:180,dy:90}])
  expect(groups[0].nodeIds).toHaveLength(504)
})

it('keeps a manually edited bend as an explicit override alongside a process translation',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'));baseline.edges.flow.style.manualRoute=true;baseline.edges.flow.waypoints=[{x:200,y:120}]
  const current=structuredClone(baseline);Object.values(current.nodes).forEach(n=>{n.x+=180;n.y+=90});current.edges.flow.waypoints=[{x:900,y:700}]
  const groups=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(1);expect(groups[0].operations).toMatchObject([
    {kind:'translate_di_aggregate',dx:180,dy:90},
    {kind:'set_di_edge_route',semantic_edge_key:'Flow_Approve',waypoints:[{x:900,y:700}]},
  ])
})

it('keeps a uniformly moved manual route inside the single process intent',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'));baseline.edges.flow.style.manualRoute=true;baseline.edges.flow.waypoints=[{x:200,y:120}]
  const current=structuredClone(baseline);Object.values(current.nodes).forEach(n=>{n.x+=180;n.y+=90});current.edges.flow.waypoints=[{x:380,y:210}]
  const groups=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(1);expect(groups[0].operations).toHaveLength(1)
})


it('collapses a 500-child lane drag while leaving the process frame and other lane alone',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'))
  const other=node('otherLane','bpmnLane','process');other.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'OtherLane'};baseline.nodes[other.id]=other
  baseline.edges.flow.style.manualRoute=true;baseline.edges.flow.waypoints=[{x:200,y:120}]
  for(let index=0;index<500;index++){
    const item=node('extra-'+index,'bpmnTask','lane');item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Extra_'+index};baseline.nodes[item.id]=item
  }
  const current=structuredClone(baseline)
  Object.values(current.nodes).filter(n=>n.id!=='process'&&n.id!=='otherLane').forEach(n=>{n.x+=80;n.y+=40})
  current.edges.flow.waypoints=[{x:280,y:160}]
  const groups=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(1);expect(groups[0].operations).toEqual([{kind:'translate_di_aggregate',semantic_root_key:'Lane_Main',dx:80,dy:40}])
  expect(groups[0].nodeIds).toHaveLength(503);expect(groups[0].nodeIds).not.toContain('process');expect(groups[0].nodeIds).not.toContain('otherLane')
})

it('keeps separate sibling lane movements and their cross-lane manual route in one request',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'))
  const other=node('otherLane','bpmnLane','process');other.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'OtherLane'};baseline.nodes[other.id]=other
  baseline.nodes.target.parent_node_id=other.id;baseline.nodes.target.payload.bpmn_lane_id=other.id
  baseline.edges.flow.style.manualRoute=true;baseline.edges.flow.waypoints=[{x:200,y:120}]
  const current=structuredClone(baseline)
  for(const id of ['lane','source']){current.nodes[id].x+=80;current.nodes[id].y+=40}
  for(const id of ['otherLane','target']){current.nodes[id].x+=120;current.nodes[id].y+=60}
  current.edges.flow.waypoints=[{x:500,y:300}]
  const groups=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(1);expect(groups[0].operations).toMatchObject([
    {kind:'translate_di_aggregate',semantic_root_key:'Lane_Main',dx:80,dy:40},
    {kind:'translate_di_aggregate',semantic_root_key:'OtherLane',dx:120,dy:60},
    {kind:'set_di_edge_route',semantic_edge_key:'Flow_Approve',waypoints:[{x:500,y:300}]},
  ])
})

it('does not move children implicitly when only the lane bounds changed',()=>{
  const baseline=board(),current=structuredClone(baseline);current.nodes.lane.x+=80;current.nodes.lane.height+=20
  const group=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups[0]
  expect(group.operations).toEqual([{kind:'move_di_shape',semantic_node_key:'Lane_Main',x:80,y:0,width:160,height:100,target_lane_key:null}])
})

it('keeps equal semantic keys scoped to their own governed process',()=>{
  const baseline=board()
  const root=node('process2','bpmnContainer',null,'process-model-2');root.payload={bpmn_semantic_key:'Process'}
  const lane2=node('lane2','bpmnLane',root.id);lane2.payload={bpmn_semantic_key:'Lane_Main',bpmn_process_container_id:root.id}
  const task2=node('task2','bpmnTask',lane2.id);task2.payload={bpmn_semantic_key:'Activity_Source',bpmn_process_container_id:root.id,bpmn_lane_id:lane2.id}
  for(const item of [root,lane2,task2])baseline.nodes[item.id]=item
  const snap=snapshot(baseline);snap.bpmnDefinitions!.push({...definition(),id:'definition2',processModelObjectId:root.model_object_id!})
  const current=structuredClone(baseline)
  for(const item of Object.values(current.nodes)){item.x+=item.id==='process2'||item.parent_node_id==='process2'||item.id==='task2'?120:80}
  const groups=partitionGovernedBpmnOperations(baseline,current,snap,diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(2)
  expect(groups.find(g=>g.processId==='process')?.operations).toEqual([{kind:'translate_di_aggregate',semantic_root_key:'Process',dx:80,dy:0}])
  expect(groups.find(g=>g.processId==='process2')?.operations).toEqual([{kind:'translate_di_aggregate',semantic_root_key:'Process',dx:120,dy:0}])
})

it('saves a 500-child nested subprocess drag as one draft intent using the actual move plan',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'))
  baseline.nodes.lane.width=3000;baseline.nodes.lane.height=2000
  const sub=node('sub','bpmnSubProcess','lane');sub.x=100;sub.y=100;sub.width=1800;sub.height=1200
  sub.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Sub'}
  const deep=node('deep','bpmnSubProcess',sub.id);deep.x=300;deep.y=300;deep.width=1200;deep.height=600
  deep.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Deep'}
  const boundary=node('boundary','bpmnBoundaryEvent',sub.id);boundary.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Boundary',bpmn_attached_to_key:'Sub'}
  for(const item of [sub,deep,boundary])baseline.nodes[item.id]=item
  for(const id of ['source','target'])baseline.nodes[id].parent_node_id=deep.id
  baseline.edges.flow.style.manualRoute=true;baseline.edges.flow.waypoints=[{x:200,y:120}]
  for(let index=0;index<500;index++){
    const item=node('extra-'+index,'bpmnTask',deep.id);item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Extra_'+index};baseline.nodes[item.id]=item
  }
  const plan=planNodeMoves(baseline,[{id:sub.id,x:180,y:140}]),current=structuredClone(baseline)
  for(const move of plan.moves)Object.assign(current.nodes[move.id],{x:move.x,y:move.y})
  for(const e of Object.values(current.edges))e.waypoints=edgeWaypointsForNodePositions(baseline,baseline.edges[e.id],plan.positions)
  expect(plan.moves).toHaveLength(505)
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations).toEqual([{kind:'translate_di_aggregate',semantic_root_key:'Sub',dx:80,dy:40}])
  expect(result.mutationGroups[0].nodeIds).not.toContain('lane')
  expect(result.mutationGroups[0].nodeIds).not.toContain('process')
})


it('sends a manual lane reassignment as a draft move while the local task changes immediately',()=>{
  const baseline=board(edge('flow','source','target','Flow_Approve'))
  Object.assign(baseline.nodes.process,{x:0,y:0,width:1000,height:500})
  Object.assign(baseline.nodes.lane,{x:0,y:50,width:1000,height:200})
  Object.assign(baseline.nodes.source,{x:180,y:100,width:120,height:80})
  Object.assign(baseline.nodes.target,{x:380,y:100,width:120,height:80})
  const other=node('secondLane','bpmnLane','process');Object.assign(other,{x:0,y:250,width:1000,height:200})
  other.payload={bpmn_semantic_key:'Lane_Second',bpmn_process_container_id:'process'}
  baseline.nodes[other.id]=other;baseline.order.push(other.id)
  const store=createCanvasStore(structuredClone(baseline))
  expect(store.actions.reparentBpmnNode('source',other.id)).toBe(true)
  expect(store.doc.board.nodes.source.parent_node_id).toBe(other.id)
  expect(store.doc.board.nodes.source.payload.bpmn_lane_id).toBe(other.id)
  const partition=partitionGovernedBpmnOperations(baseline,store.doc.board,snapshot(baseline),diffBoards(baseline,store.doc.board))
  expect(partition.mutationGroups.flatMap(group=>group.operations)).toContainEqual(expect.objectContaining({kind:'move_di_shape',semantic_node_key:'Activity_Source',target_lane_key:'Lane_Second'}))
  expect(partition.genericOperations.some(operation=>operation.id==='source')).toBe(false)
})


it.each([false, true])('keeps authored connector bends with a shape move when equal style fields arrive in a different order (changed bends: %s)', changed => {
  const baseline = board(edge('flow', 'source', 'target', 'Flow_Approve'))
  baseline.edges.flow.style.manualRoute = true
  baseline.edges.flow.style.stroke = '#aabbcc'
  baseline.edges.flow.waypoints = [{ x: 200, y: 120 }]
  const current = structuredClone(baseline)
  current.nodes.target.x += 35
  current.edges.flow.style = Object.fromEntries(Object.entries(current.edges.flow.style).reverse())
  if (changed) current.edges.flow.waypoints = [{ x: 250, y: 140 }]
  const result = partitionGovernedBpmnOperations(baseline, current, snapshot(baseline), diffBoards(baseline, current))
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations).toEqual([expect.objectContaining({
    kind: 'move_di_shape', semantic_node_key: 'Activity_Target',
    edge_routes: [expect.objectContaining({ kind: 'set_di_edge_route', semantic_edge_key: 'Flow_Approve', waypoints: current.edges.flow.waypoints })],
  })])
})


it('creates new subprocess parents before their children even when the board rows arrive child first', () => {
  const baseline=board(), current=structuredClone(baseline)
  const sub=node('newSub','bpmnSubProcess','lane'), deep=node('newDeep','bpmnSubProcess',sub.id), task=node('newTask','bpmnTask',deep.id)
  for(const item of [task,deep,sub]) { item.payload={bpmn_process_container_id:'process',bpmn_kind:item.node_type.slice(4)};current.nodes[item.id]=item;current.order.push(item.id) }
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations).toMatchObject([
    {kind:'create_node',client_node_id:sub.id,node_type:'bpmnSubProcess',parent_node_key:'Lane_Main'},
    {kind:'create_node',client_node_id:deep.id,node_type:'bpmnSubProcess',parent_node_key:'Node_newSub'},
    {kind:'create_node',client_node_id:task.id,node_type:'bpmnTask',parent_node_key:'Node_newDeep'},
  ])
})

it('restores a subprocess parent before nested nodes independently of Undo row order', () => {
  const baseline=board(), current=structuredClone(baseline)
  const sub=node('sub','bpmnSubProcess','lane','sub-model'), task=node('child','bpmnTask',sub.id,'child-model')
  for(const [item,key] of [[task,'NestedTask'],[sub,'Sub']] as const) { item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:key};current.nodes[item.id]=item;current.order.push(item.id) }
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups[0].operations).toEqual([{kind:'restore_node',client_node_id:sub.id},{kind:'restore_node',client_node_id:task.id}])
})

it('includes a deleted nested subprocess and all incident flows in the durable removal footprint', () => {
  const baseline=board()
  const sub=node('sub','bpmnSubProcess','lane','sub-model'), task=node('child','bpmnTask',sub.id,'child-model')
  for(const [item,key] of [[sub,'Sub'],[task,'NestedTask']] as const) { item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:key};baseline.nodes[item.id]=item;baseline.order.push(item.id) }
  baseline.edges.inside=edge('inside',sub.id,task.id,'InnerFlow')
  baseline.edges.outside=edge('outside',task.id,'target','OuterFlow')
  const current=structuredClone(baseline)
  delete current.nodes.sub;delete current.nodes.child;delete current.edges.inside;delete current.edges.outside
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].mode).toBe('remove')
  expect(result.mutationGroups[0].nodeIds.sort()).toEqual(['child','sub'])
  expect(result.mutationGroups[0].operations).toEqual([{kind:'remove_bpmn_element',semantic_element_key:'Sub',element_kind:'node'}])
  expect(result.mutationGroups[0].edgeIds.sort()).toEqual(['inside','outside'])
})


it('batches a 1025-child subprocess restoration within the public request limit while retaining dependency order', () => {
  const baseline=board(),current=structuredClone(baseline)
  const sub=node('sub','bpmnSubProcess','lane','sub-model');sub.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Sub'}
  for(let index=0;index<1025;index++) {
    const item=node('child'+index,'bpmnTask',sub.id,'model'+index);item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Task'+index}
    current.nodes[item.id]=item;current.order.push(item.id)
  }
  current.nodes[sub.id]=sub;current.order.push(sub.id)
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups.map(group=>group.operations.length)).toEqual([256,256,256,256,2])
  expect(result.mutationGroups[0].operations[0]).toEqual({kind:'restore_node',client_node_id:sub.id})
  expect(new Set(result.mutationGroups.flatMap(group=>group.nodeIds)).size).toBe(1026)
})

it('sends one subprocess deletion for 500 children while retaining every row in its recovery footprint', () => {
  const baseline=board()
  const sub=node('sub','bpmnSubProcess','lane','sub-model');sub.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Sub'}
  baseline.nodes[sub.id]=sub;baseline.order.push(sub.id)
  for(let index=0;index<500;index++) {
    const item=node('child'+index,'bpmnTask',sub.id,'model'+index);item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Task'+index}
    baseline.nodes[item.id]=item;baseline.order.push(item.id)
  }
  const current=structuredClone(baseline)
  for(const item of Object.values(baseline.nodes)) if(item.id===sub.id||item.parent_node_id===sub.id)delete current.nodes[item.id]
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations).toEqual([{kind:'remove_bpmn_element',semantic_element_key:'Sub',element_kind:'node'}])
  expect(result.mutationGroups[0].nodeIds).toHaveLength(501)
})


it('creates new lane partitions before their nested lanes and tasks', () => {
  const baseline=board(), current=structuredClone(baseline)
  const outer=node('newLane','bpmnLane','process'), inner=node('nestedLane','bpmnLane',outer.id), task=node('newMember','bpmnTask',inner.id)
  for(const item of [task,inner,outer]) { item.payload={bpmn_process_container_id:'process',bpmn_kind:item.node_type.slice(4)};current.nodes[item.id]=item;current.order.push(item.id) }
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups).toHaveLength(1)
  expect(result.mutationGroups[0].operations).toMatchObject([
    {kind:'create_node',client_node_id:outer.id,node_type:'bpmnLane',parent_node_key:null},
    {kind:'create_node',client_node_id:inner.id,node_type:'bpmnLane',parent_node_key:'Node_newLane'},
    {kind:'create_node',client_node_id:task.id,node_type:'bpmnTask',parent_node_key:'Node_nestedLane'},
  ])
})


it('moves an existing task into a lane created in the same save', () => {
  const baseline=board(), current=structuredClone(baseline)
  const lane=node('newLane','bpmnLane','process');lane.payload={bpmn_process_container_id:'process',bpmn_kind:'lane'}
  current.nodes[lane.id]=lane;current.order.push(lane.id)
  current.nodes.source.parent_node_id=lane.id;current.nodes.source.payload.bpmn_lane_id=lane.id
  current.nodes.source.x+=120
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  const moves=result.mutationGroups.flatMap(group=>group.operations).filter(operation=>operation.kind==='move_di_shape')
  expect(moves).toMatchObject([{semantic_node_key:'Activity_Source',target_lane_key:'Node_newLane'}])
})

it('keeps specialised recovery for a lane containing a linked source element', () => {
  const baseline=board(), current=structuredClone(baseline)
  baseline.nodes.source.source_model_object_id='linked-source'
  delete current.nodes.lane;delete current.nodes.source;delete current.nodes.target
  const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
  expect(result.genericOperations).toEqual([])
  expect(result.mutationGroups).toMatchObject([{mode:'shape',historyDeletion:{nodeIds:expect.arrayContaining(['lane','source','target'])},operations:[{kind:'delete_lanes',semantic_lane_keys:['Lane_Main']}]}])
})


it('acknowledges a 520-node Undo in one bounded restoration while formatting stays unsaved', () => {
  const baseline=board(), desired=structuredClone(baseline)
  const ids=Array.from({length:520},(_,index)=>`restore_${index}`)
  for(const id of ids) {
    const child=node(id,'bpmnTask','lane',`${id}_model`)
    child.payload={bpmn_semantic_key:`Activity_${id}`,bpmn_process_container_id:'process',bpmn_lane_id:'lane'}
    desired.nodes[id]=child;desired.order.push(id)
  }
  desired.nodes.source.label.fontSize=27
  const store=createCanvasStore(desired,snapshot(baseline)), recovery=createBpmnCanvasRecovery('partial-receipt','project','board')
  let batches=0
  while(ids.some(id=>!baseline.nodes[id])) {
    const captured=structuredClone(store.doc.board)
    const partition=partitionGovernedBpmnOperations(baseline,captured,store.data.snapshot,diffBoards(baseline,captured))
    const group=partition.mutationGroups.find(item=>item.mode==='create')!
    expect(group).toBeDefined();expect(group.operations.length).toBeLessThanOrEqual(256)
    expect(partition.genericOperations.some(operation=>operation.id==='source')).toBe(true)
    expect(group.operations).toEqual([{kind:'restore_elements',node_ids:ids,flows:[]}])
    const entry:PendingBpmnCreation={projectId:'project',definitionId:'definition',request:buildBpmnRouteMutationRequest(group,`batch-${batches}`),nodes:group.nodeIds.map(id=>structuredClone(captured.nodes[id])),edges:[]}
    recovery.prepare(entry,baseline,store.doc.board)
    const accepted=entry.nodes.map(item=>({...structuredClone(item),revision:1,payload:{...item.payload,bpmn_draft_restored_from:`origin-${item.id}`}}))
    const result:BpmnNormativeMutationResult={format:'costruct.bpmn.draft-edit-result.v1',project_id:'project',definition_id:'definition',process_id:'process',board_id:'board',board_revision:baseline.revision+1,definition_revision:7,operation:'draft_canvas_patch',requires_validation:true,changed_nodes:accepted,changed_edges:[],deleted_node_ids:[],deleted_edge_ids:[],base_graph_sha256:GRAPH_SHA,result_graph_sha256:GRAPH_SHA,semantic_sha256:'b'.repeat(64),diagram_sha256:'c'.repeat(64),current_version_id:'version',canvas_changed:true,project_sequence:batches+1}
    if(batches===0)store.actions.updateNode(ids[0],{x:80,label:{text:ids[0],fontSize:31}})
    expect(applyBpmnCanvasReceipt(store,baseline,captured,recovery.pending()!,result)).toBe(true)
    recovery.complete(baseline,store.doc.board)
    expect(recovery.hasPending()).toBe(false)
    expect(store.doc.board.nodes.source.label.fontSize).toBe(27)
    expect(Object.keys(store.doc.board.nodes)).toHaveLength(Object.keys(desired.nodes).length)
    batches++;expect(batches).toBeLessThan(5)
  }
  expect(batches).toBe(1)
  expect(store.doc.board.nodes[ids[0]]).toMatchObject({x:80,label:{fontSize:31}})
  expect(baseline.nodes[ids[0]].x).toBe(0)
  expect(baseline.nodes.source.label.fontSize).toBeUndefined()
  expect(diffBoards(baseline,store.doc.board).map(operation=>operation.id).sort()).toEqual([ids[0],'source'].sort())
  store.actions.undo()
  expect(Object.keys(store.doc.board.nodes)).toHaveLength(Object.keys(desired.nodes).length)
  expect(store.doc.board.nodes[ids[0]].x).toBe(0)
  localStorage.removeItem('partial-receipt')
})

it.each(['node','edge','removed-node','removed-edge','project','board','definition','process'] as const)('rejects an incomplete or unrelated %s acknowledgement without changing the canvas', missing => {
  const baseline=board(), captured=structuredClone(baseline)
  const child=node('created','bpmnTask','lane','created-model');child.payload={bpmn_semantic_key:'Created',bpmn_process_container_id:'process'}
  const flow=edge('newFlow','source',child.id,'NewFlow')
  const removing=missing.startsWith('removed')
  if(removing){baseline.nodes[child.id]=child;baseline.edges[flow.id]=flow;baseline.order.push(child.id,flow.id)}
  else{captured.nodes[child.id]=child;captured.edges[flow.id]=flow;captured.order.push(child.id,flow.id)}
  const store=createCanvasStore(structuredClone(captured),snapshot(baseline))
  const entry:PendingBpmnCreation={projectId:'project',definitionId:'definition',mode:removing?'remove':undefined,nodes:[child],edges:[flow],request:{format:'costruct.bpmn.normative-mutation-request.v1',board_id:'board',process_id:'process',client_request_id:'partial',expected_board_revision:baseline.revision,expected_definition_revision:7,expected_graph_sha256:GRAPH_SHA,operations:removing?[{kind:'remove_bpmn_element',semantic_element_key:'Created',element_kind:'node'}]:[{kind:'restore_node',client_node_id:child.id}]}}
  const result={project_id:'project',definition_id:'definition',process_id:'process',board_id:'board',board_revision:baseline.revision+1,operation:'draft_canvas_patch',requires_validation:true,changed_nodes:removing?[]:[child],changed_edges:removing?[]:[flow],deleted_node_ids:removing?[child.id]:[],deleted_edge_ids:removing?[flow.id]:[]} as unknown as BpmnNormativeMutationResult
  if(missing==='node')result.changed_nodes=[]
  else if(missing==='edge')result.changed_edges=[]
  else if(missing==='removed-node')result.deleted_node_ids=[]
  else if(missing==='removed-edge')result.deleted_edge_ids=[]
  else result[`${missing}_id` as 'project_id'|'board_id'|'definition_id'|'process_id']='another-scope'
  const before=structuredClone({baseline,captured,board:store.doc.board,snapshot:store.data.snapshot})
  expect(applyBpmnCanvasReceipt(store,baseline,captured,entry,result)).toBe(false)
  expect({baseline,captured,board:store.doc.board,snapshot:store.data.snapshot}).toEqual(before)
})

it('groups a large restored subtree and its connectors in one bounded request', () => {
  const baseline=board(),current=structuredClone(baseline)
  const sub=node('sub','bpmnSubProcess','lane','sub-model');sub.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Sub'}
  current.nodes.sub=sub;current.order.push(sub.id)
  for(let index=0;index<200;index++) {
    const item=node('child'+index,'bpmnTask',sub.id,'model'+index)
    item.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Task'+index}
    current.nodes[item.id]=item;current.order.push(item.id)
    if(index) {const flow=edge('flow'+index,'child'+(index-1),item.id,'Flow'+index);current.edges[flow.id]=flow}
  }
  const groups=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current)).mutationGroups
  expect(groups).toHaveLength(1);expect(groups[0].operations).toHaveLength(1)
  const operation=groups[0].operations[0]
  expect(operation.kind).toBe('restore_elements')
  if(operation.kind!=='restore_elements')throw new Error('Expected grouped Undo')
  expect(operation.node_ids[0]).toBe('sub');expect(operation.node_ids).toHaveLength(201)
  expect(operation.flows).toHaveLength(199);expect(operation.flows.every(flow=>flow.kind==='create_flow')).toBe(true)
  expect(groups[0].nodeIds).toEqual(operation.node_ids)
  expect(new Set(groups[0].edgeIds)).toEqual(new Set(operation.flows.map(flow=>flow.client_edge_id)))
})

describe('BPMN Group (stage box) native drafts', () => {
  it('lists Group as a native create and remove kind', async () => {
    const { NATIVE_NEW_NODE_KINDS, NATIVE_REMOVABLE_NODE_KINDS } = await import('./bpmnRouteSync')
    expect(NATIVE_NEW_NODE_KINDS.has('bpmnGroup')).toBe(true)
    expect(NATIVE_REMOVABLE_NODE_KINDS.has('bpmnGroup')).toBe(true)
  })

  it('creates a new group on the process with its stage name', () => {
    const baseline=board(), current=structuredClone(baseline)
    const group=node('newGroup','bpmnGroup','process');Object.assign(group,{x:20,y:20,width:420,height:300})
    group.label={...group.label,text:'Capture'};group.payload={bpmn_process_container_id:'process',bpmn_kind:'group'}
    current.nodes[group.id]=group;current.order.push(group.id)
    const result=partitionGovernedBpmnOperations(baseline,current,snapshot(baseline),diffBoards(baseline,current))
    expect(result.genericOperations).toEqual([])
    expect(result.mutationGroups[0].operations).toMatchObject([{kind:'create_node',client_node_id:group.id,node_type:'bpmnGroup',name:'Capture',parent_node_key:null,width:420,height:300}])
  })

  it('moves, resizes and removes an existing group without a lane target', () => {
    const baseline=board()
    const group=node('group','bpmnGroup','process','group-model');Object.assign(group,{x:20,y:20,width:420,height:300})
    group.label={...group.label,text:'Group_Checks'};group.payload={bpmn_process_container_id:'process',bpmn_semantic_key:'Group_Checks',bpmn_category_value:'Checks'}
    baseline.nodes[group.id]=group;baseline.order.push(group.id)
    const moved=structuredClone(baseline);Object.assign(moved.nodes.group,{x:60,width:500})
    const move=partitionGovernedBpmnOperations(baseline,moved,snapshot(baseline),diffBoards(baseline,moved))
    expect(move.mutationGroups.flatMap(item=>item.operations)).toEqual([expect.objectContaining({kind:'move_di_shape',semantic_node_key:'Group_Checks',x:60,width:500,target_lane_key:null})])
    const removed=structuredClone(baseline);delete removed.nodes.group;removed.order=removed.order.filter(id=>id!=='group')
    const removal=partitionGovernedBpmnOperations(baseline,removed,snapshot(baseline),diffBoards(baseline,removed))
    expect(removal.genericOperations).toEqual([])
    expect(removal.mutationGroups[0].operations).toEqual([{kind:'remove_bpmn_element',semantic_element_key:'Group_Checks',element_kind:'node'}])
  })
})
