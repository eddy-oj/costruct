import { jsonEqual } from './jsonEqual'
import type {
  BoardDocument,
  BoardSnapshot,
  BpmnDefinition,
  BpmnCreateFlowOperation,
  BpmnCreateNodeOperation,
  BpmnRestoreNodeOperation,
  BpmnDeleteLanesOperation,
  BpmnDeletePoolOperation,
  BpmnDetachBoundaryEventOperation,
  BpmnMoveDiShapeOperation,
  BpmnNormativeCanvasOperation,
  BpmnRewireFlowOperation,
  BpmnRemoveElementOperation,
  BpmnNormativeMutationRequest,
  BpmnRouteSide,
  BpmnSetDiEdgeRouteOperation,
  CanvasEdge,
  CanvasEdgeAnchorOffset,
  CanvasNode,
  ID,
} from '../types'
import type { CanvasOperation } from './engine/diff'
import { bpmnEdgeReconnectionPolicy } from './bpmnEdgeReconnection'

const ROUTE_SIDES = new Set<BpmnRouteSide>(['top', 'right', 'bottom', 'left'])
const ANCHOR_OFFSETS = new Set<CanvasEdgeAnchorOffset>([0.25, 0.5, 0.75])
const MAX_ROUTE_WAYPOINTS = 20
const MAX_POINT_COORDINATE = 10_000_000
const EDGE_OPERATION_FIELDS = new Set([
  'source_node_id', 'target_node_id', 'source', 'target', 'waypoints', 'routing', 'style',
  'label', 'directed', 'rewirable', 'sort_order',
])

export interface BpmnRouteMutationGroup {
  key: string
  edgeIds: ID[]
  projectId: ID
  definitionId: ID
  processId: ID
  boardId: ID
  expectedBoardRevision: number
  expectedDefinitionRevision: number
  expectedGraphSha256: string
  operations: BpmnSetDiEdgeRouteOperation[]
}

export interface PartitionedBpmnRouteOperations {
  genericOperations: CanvasOperation[]
  routeMutationGroups: BpmnRouteMutationGroup[]
}

export interface BpmnCanvasMutationGroup {
  key: string
  mode: 'create' | 'route' | 'rewire' | 'shape' | 'remove'
  edgeIds: ID[]
  nodeIds: ID[]
  projectId: ID
  definitionId: ID
  processId: ID
  boardId: ID
  expectedBoardRevision: number
  expectedDefinitionRevision: number
  expectedGraphSha256: string
  operations: BpmnNormativeCanvasOperation[]
  historyDeletion?: { nodeIds: ID[]; edgeIds: ID[] }
}

export interface PartitionedGovernedBpmnOperations {
  genericOperations: CanvasOperation[]
  mutationGroups: BpmnCanvasMutationGroup[]
}

export interface BpmnRouteMutationRequestOptions {
  expectedBoardRevision?: number
  versionLabel?: string
}

// Server and recovery copies may enumerate equal object fields differently.
// Field order is not a new route or modelling change.
const sameJson = jsonEqual

function styleWithoutManualRoute(style: CanvasEdge['style']): CanvasEdge['style'] {
  const value = { ...style }
  delete value.manualRoute
  return value
}

function bpmnProcessFromAncestry(board: BoardDocument, nodeId: ID | null): CanvasNode | null {
  if (!nodeId) return null
  let current = board.nodes[nodeId]
  const seen = new Set<ID>()
  while (current && !seen.has(current.id)) {
    seen.add(current.id)
    if (current.node_type === 'bpmnContainer') return current
    if (!current.node_type.startsWith('bpmn') || !current.parent_node_id) return null
    current = board.nodes[current.parent_node_id]
  }
  return null
}

function endpointSide(endpoint: CanvasEdge['source']): BpmnRouteSide | null {
  const value = endpoint.port
  return typeof value === 'string' && ROUTE_SIDES.has(value as BpmnRouteSide)
    ? value as BpmnRouteSide
    : null
}

function endpointOffset(endpoint: CanvasEdge['source']): CanvasEdgeAnchorOffset | null {
  const value = endpoint.offset
  if (value === undefined) return 0.5
  return ANCHOR_OFFSETS.has(value) ? value : null
}

function boundedWaypoints(edge: CanvasEdge): Array<{ x: number; y: number }> | null {
  if (!Array.isArray(edge.waypoints) || edge.waypoints.length > MAX_ROUTE_WAYPOINTS) return null
  const result: Array<{ x: number; y: number }> = []
  for (const point of edge.waypoints) {
    if (
      !point
      || !Number.isFinite(point.x)
      || !Number.isFinite(point.y)
      || Math.abs(point.x) > MAX_POINT_COORDINATE
      || Math.abs(point.y) > MAX_POINT_COORDINATE
    ) return null
    result.push({ x: point.x, y: point.y })
  }
  return result
}

function onlyRouteChanged(before: CanvasEdge, after: CanvasEdge): boolean {
  const unchanged = before.board_id === after.board_id
    && (before.model_object_id || null) === (after.model_object_id || null)
    && before.source_node_id === after.source_node_id
    && before.target_node_id === after.target_node_id
    && before.routing === after.routing
    && before.label === after.label
    && before.directed === after.directed
    && before.rewirable === after.rewirable
    && before.sort_order === after.sort_order
    && sameJson(styleWithoutManualRoute(before.style), styleWithoutManualRoute(after.style))
  if (!unchanged) return false
  return !sameJson(before.source, after.source)
    || !sameJson(before.target, after.target)
    || !sameJson(before.waypoints, after.waypoints)
    || !sameJson(before.style.manualRoute, after.style.manualRoute)
}

function onlyRewireChanged(before: CanvasEdge, after: CanvasEdge): boolean {
  const endpointChanged = before.source_node_id !== after.source_node_id
    || before.target_node_id !== after.target_node_id
  return endpointChanged
    && before.board_id === after.board_id
    && (before.model_object_id || null) === (after.model_object_id || null)
    && before.routing === after.routing
    && before.label === after.label
    && before.directed === after.directed
    && before.rewirable === after.rewirable
    && before.sort_order === after.sort_order
    && sameJson(styleWithoutManualRoute(before.style), styleWithoutManualRoute(after.style))
}

function operationMatchesCurrentEdge(operation: CanvasOperation, edge: CanvasEdge): boolean {
  if (!operation.data) return false
  for (const [field, value] of Object.entries(operation.data)) {
    if (!EDGE_OPERATION_FIELDS.has(field)) return false
    if (!sameJson(value, edge[field as keyof CanvasEdge])) return false
  }
  return true
}

export function governedDefinitionForProcess(
  snapshot: BoardSnapshot,
  process: CanvasNode,
): BpmnDefinition | null {
  if (!process.model_object_id) return null
  const definitions = (snapshot.bpmnDefinitions || []).filter(
    (definition) => definition.processModelObjectId === process.model_object_id,
  )
  if (definitions.length !== 1) return null
  const definition = definitions[0]
  return /^[0-9a-f]{64}$/.test(definition.normativeAuthority?.graphSha256 || '') ? definition : null
}

export function isGovernedBpmnProcess(snapshot: BoardSnapshot, process: CanvasNode): boolean {
  if (!process.model_object_id) return false
  return (snapshot.bpmnDefinitions || []).some((definition) =>
    definition.processModelObjectId === process.model_object_id
    && /^[0-9a-f]{64}$/.test(definition.normativeAuthority?.graphSha256 || ''),
  )
}

function routeIntentForEdge(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operation: CanvasOperation,
  allowUnchanged = false,
): { definition: BpmnDefinition; process: CanvasNode; operation: BpmnSetDiEdgeRouteOperation } | null {
  if (operation.entity !== 'edge' || operation.action !== 'update') return null
  const before = baseline.edges[operation.id]
  const after = current.edges[operation.id]
  if (!before || !after || !(onlyRouteChanged(before, after) || (allowUnchanged && sameJson({ ...before, revision: 0 }, { ...after, revision: 0 }))) || !operationMatchesCurrentEdge(operation, after)) return null
  if (after.style.bpmnFlow !== true) return null
  const semanticEdgeKey = typeof after.style.bpmn_semantic_key === 'string'
    ? after.style.bpmn_semantic_key
    : ''
  if (!semanticEdgeKey) return null

  const sourceProcess = bpmnProcessFromAncestry(current, after.source_node_id)
  const targetProcess = bpmnProcessFromAncestry(current, after.target_node_id)
  if (!sourceProcess || sourceProcess.id !== targetProcess?.id) return null
  const definition = governedDefinitionForProcess(snapshot, sourceProcess)
  if (!definition) return null

  const sourceSide = endpointSide(after.source)
  const targetSide = endpointSide(after.target)
  const sourceOffset = endpointOffset(after.source)
  const targetOffset = endpointOffset(after.target)
  const waypoints = before.style.manualRoute === true && after.style.manualRoute !== true ? [] : boundedWaypoints(after)
  if (!sourceSide || !targetSide || sourceOffset === null || targetOffset === null || waypoints === null) return null

  return {
    definition,
    process: sourceProcess,
    operation: {
      kind: 'set_di_edge_route',
      semantic_edge_key: semanticEdgeKey,
      source_side: sourceSide,
      source_offset: sourceOffset,
      target_side: targetSide,
      target_offset: targetOffset,
      waypoints,
    },
  }
}

function rewireIntentForEdge(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operation: CanvasOperation,
): { definition: BpmnDefinition; process: CanvasNode; operation: BpmnRewireFlowOperation } | null {
  if (operation.entity !== 'edge' || operation.action !== 'update') return null
  const before = baseline.edges[operation.id]
  const after = current.edges[operation.id]
  if (!before || !after || after.style.bpmnFlow !== true || !onlyRewireChanged(before, after)) return null
  if (!operationMatchesCurrentEdge(operation, after)) return null
  if (!bpmnEdgeReconnectionPolicy(current, after.source_node_id, after.target_node_id).allowed) return null
  const source = after.source_node_id ? current.nodes[after.source_node_id] : null
  const target = after.target_node_id ? current.nodes[after.target_node_id] : null
  const process = bpmnProcessFromAncestry(current, after.source_node_id)
  const definition = process ? governedDefinitionForProcess(snapshot, process) : null
  const semanticEdgeKey = typeof after.style.bpmn_semantic_key === 'string'
    ? after.style.bpmn_semantic_key
    : ''
  const sourceNodeKey = source ? semanticKey(source) : ''
  const targetNodeKey = target ? semanticKey(target) : ''
  const sourceSide = endpointSide(after.source)
  const targetSide = endpointSide(after.target)
  const sourceOffset = endpointOffset(after.source)
  const targetOffset = endpointOffset(after.target)
  const waypoints = after.style.manualRoute === true ? boundedWaypoints(after) : []
  if (
    !definition || !process || !semanticEdgeKey || !sourceNodeKey || !targetNodeKey
    || !sourceSide || !targetSide || sourceOffset === null || targetOffset === null || waypoints === null
  ) return null
  return {
    definition,
    process,
    operation: {
      kind: 'rewire_flow',
      semantic_edge_key: semanticEdgeKey,
      source_node_key: sourceNodeKey,
      target_node_key: targetNodeKey,
      source_side: sourceSide,
      source_offset: sourceOffset,
      target_side: targetSide,
      target_offset: targetOffset,
      waypoints,
    },
  }
}

export const NATIVE_REMOVABLE_NODE_KINDS: ReadonlySet<string> = new Set(['bpmnTask','bpmnGateway','bpmnStartEvent','bpmnIntermediateEvent','bpmnEndEvent','bpmnBoundaryEvent','bpmnDataObject','bpmnAnnotation','bpmnGroup','bpmnSubProcess','bpmnLane'])
export const NATIVE_NEW_NODE_KINDS: ReadonlySet<string> = new Set(['bpmnTask','bpmnGateway','bpmnStartEvent','bpmnIntermediateEvent','bpmnEndEvent','bpmnDataObject','bpmnAnnotation','bpmnGroup','bpmnSubProcess','bpmnLane'])
const NEW_NODE_PAYLOAD = new Set(['bpmn_kind','bpmn_semantic_key','bpmn_process_container_id','bpmn_profile','bpmn_lane_id','bpmn_task_type','bpmn_gateway_type','bpmn_event_definition','bpmn_financial_controls','bpmn_category_value'])
function createIntentForNode(current: BoardDocument, snapshot: BoardSnapshot, operation: CanvasOperation, newKeys: Map<ID,string> = new Map()): {definition:BpmnDefinition;process:CanvasNode;operation:BpmnCreateNodeOperation|BpmnRestoreNodeOperation;nodeKey:string} | null {
  if(operation.entity!=='node'||operation.action!=='create')return null
  const node=current.nodes[operation.id]
  if(!node||node.source_model_object_id||node.locked||node.hidden||!NATIVE_NEW_NODE_KINDS.has(node.node_type)&&node.node_type!=='bpmnBoundaryEvent')return null
  const fields=new Set([...NODE_OPERATION_FIELDS,'model_object_id','source_model_object_id'])
  if(!operation.data||!Object.entries(operation.data).every(([field,value])=>fields.has(field)&&sameJson(value,node[field as keyof CanvasNode])))return null
  const process=bpmnProcessFromAncestry(current,node.id),definition=process?governedDefinitionForProcess(snapshot,process):null
  if(!process||!definition)return null
  const savedKey=semanticKey(node)
  if(savedKey&&(node.model_object_id||savedKey!==`Node_${node.id.replaceAll('-','')}`))return {definition,process,operation:{kind:'restore_node',client_node_id:node.id},nodeKey:savedKey}
  if(!NATIVE_NEW_NODE_KINDS.has(node.node_type)||Object.keys(node.payload).some(key=>key.startsWith('bpmn_')&&!NEW_NODE_PAYLOAD.has(key)))return null
  const parent=node.parent_node_id?current.nodes[node.parent_node_id]:null
  const parentKey=parent&&parent.id!==process.id?(semanticKey(parent)||newKeys.get(parent.id)||null):null
  if(parent&&parent.id!==process.id&&!parentKey)return null
  return {definition,process,nodeKey:`Node_${node.id.replaceAll('-','')}`,operation:{kind:'create_node',client_node_id:node.id,
    node_type:node.node_type as BpmnCreateNodeOperation['node_type'],name:node.node_type==='bpmnGroup'&&typeof node.payload.bpmn_category_value==='string'?node.payload.bpmn_category_value:String(node.label.text||''),
    subtype:String(node.payload.bpmn_task_type||node.payload.bpmn_gateway_type||node.payload.bpmn_event_definition||''),
    parent_node_key:parentKey,x:node.x,y:node.y,width:node.width,height:node.height,
    style:{...node.style},label_style:{...node.label},payload:{...node.payload}}}
}

function createIntentForEdge(current: BoardDocument, snapshot: BoardSnapshot, operation: CanvasOperation, newKeys: Map<ID,string> = new Map()): { definition: BpmnDefinition; process: CanvasNode; operation: BpmnCreateFlowOperation } | null {
  if (operation.entity !== 'edge' || operation.action !== 'create') return null
  const edge = current.edges[operation.id]
  if (!edge || edge.style.bpmnFlow !== true || !operationMatchesCurrentEdge(operation, edge)) return null
  const flowKind = edge.style.bpmnFlowKind
  if (flowKind !== 'sequence' && flowKind !== 'message' && flowKind !== 'association') return null
  const source = edge.source_node_id ? current.nodes[edge.source_node_id] : null
  const target = edge.target_node_id ? current.nodes[edge.target_node_id] : null
  const process = bpmnProcessFromAncestry(current, edge.source_node_id) || bpmnProcessFromAncestry(current, edge.target_node_id)
  const definition = process ? governedDefinitionForProcess(snapshot, process) : null
  const sourceNodeKey = source ? semanticKey(source)||newKeys.get(source.id)||'' : '', targetNodeKey = target ? semanticKey(target)||newKeys.get(target.id)||'' : ''
  const sourceSide = endpointSide(edge.source), targetSide = endpointSide(edge.target)
  const sourceOffset = endpointOffset(edge.source), targetOffset = endpointOffset(edge.target), waypoints = edge.style.manualRoute === true ? boundedWaypoints(edge) : []
  if (!definition || !process || !sourceNodeKey || !targetNodeKey || !sourceSide || !targetSide || sourceOffset === null || targetOffset === null || waypoints === null) return null
  return { definition, process, operation: { kind: 'create_flow', client_edge_id: edge.id, flow_kind: flowKind, source_node_key: sourceNodeKey, target_node_key: targetNodeKey, source_side: sourceSide, source_offset: sourceOffset, target_side: targetSide, target_offset: targetOffset, waypoints, label: edge.label } }
}

/**
 * Remove route-only governed BPMN edge updates from the generic board batch
 * and group their public DI intents by canonical definition and process.
 */
export function partitionBpmnRouteOperations(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operations: readonly CanvasOperation[],
): PartitionedBpmnRouteOperations {
  if (baseline.id !== current.id || current.id !== snapshot.board.id) {
    return { genericOperations: [...operations], routeMutationGroups: [] }
  }
  const operationCountByEdge = new Map<ID, number>()
  for (const operation of operations) {
    if (operation.entity === 'edge') {
      operationCountByEdge.set(operation.id, (operationCountByEdge.get(operation.id) || 0) + 1)
    }
  }

  const genericOperations: CanvasOperation[] = []
  const groups = new Map<string, BpmnRouteMutationGroup>()
  for (const operation of operations) {
    const route = operationCountByEdge.get(operation.id) === 1
      ? routeIntentForEdge(baseline, current, snapshot, operation)
      : null
    if (!route) {
      genericOperations.push(operation)
      continue
    }
    const key = `${route.definition.id}:${route.process.id}`
    const existing = groups.get(key)
    if (existing) {
      existing.edgeIds.push(operation.id)
      existing.operations.push(route.operation)
      continue
    }
    groups.set(key, {
      key,
      edgeIds: [operation.id],
      projectId: snapshot.board.project_id,
      definitionId: route.definition.id,
      processId: route.process.id,
      boardId: snapshot.board.id,
      expectedBoardRevision: snapshot.board.revision,
      expectedDefinitionRevision: route.definition.revision,
      expectedGraphSha256: route.definition.normativeAuthority!.graphSha256!,
      operations: [route.operation],
    })
  }
  return { genericOperations, routeMutationGroups: [...groups.values()] }
}

const NODE_OPERATION_FIELDS = new Set([
  'node_type', 'x', 'y', 'width', 'height', 'style', 'label', 'layer_index', 'lift',
  'parent_node_id', 'locked', 'hidden', 'payload', 'sort_order',
])

const geometryFields = new Set(['x', 'y', 'width', 'height', 'parent_node_id', 'payload'])

interface BpmnLaneDeletionIntent {
  consumedOperationKeys: Set<string>
  deletedNodeIds: Set<ID>
  deletedEdgeIds: Set<ID>
  definition: BpmnDefinition
  process: CanvasNode
  operation: BpmnDeleteLanesOperation
}

interface BpmnPoolDeletionIntent {
  consumedOperationKeys: Set<string>
  deletedNodeIds: Set<ID>
  deletedEdgeIds: Set<ID>
  definition: BpmnDefinition
  process: CanvasNode
  operation: BpmnDeletePoolOperation
}

interface BpmnElementRemovalIntent {
  consumedOperationKeys: Set<string>
  deletedNodeIds: Set<ID>
  deletedEdgeIds: Set<ID>
  definition: BpmnDefinition
  process: CanvasNode
  operations: BpmnRemoveElementOperation[]
}

const canvasOperationKey = (operation: CanvasOperation) => (
  `${operation.entity}:${operation.action}:${operation.id}`
)

function laneDeletionIntents(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operations: readonly CanvasOperation[],
): BpmnLaneDeletionIntent[] {
  if (baseline.id !== current.id || current.id !== snapshot.board.id) return []
  const deletedNodeIds = new Set(operations.flatMap((operation) => (
    operation.entity === 'node' && operation.action === 'delete' ? [operation.id] : []
  )))
  const deletedEdgeIds = new Set(operations.flatMap((operation) => (
    operation.entity === 'edge' && operation.action === 'delete' ? [operation.id] : []
  )))
  const deletedLaneIds = new Set([...deletedNodeIds].filter((id) => (
    baseline.nodes[id]?.node_type === 'bpmnLane'
  )))
  const rootLanes = [...deletedLaneIds].filter((id) => {
    let parentId = baseline.nodes[id]?.parent_node_id || null
    const seen = new Set<ID>()
    while (parentId && !seen.has(parentId)) {
      if (deletedLaneIds.has(parentId)) return false
      seen.add(parentId)
      parentId = baseline.nodes[parentId]?.parent_node_id || null
    }
    return true
  })
  const grouped = new Map<string, BpmnLaneDeletionIntent>()
  for (const laneId of rootLanes) {
    const lane = baseline.nodes[laneId]
    const laneKey = lane ? semanticKey(lane) : ''
    const process = lane ? bpmnProcessFromAncestry(baseline, lane.id) : null
    const definition = process ? governedDefinitionForProcess(snapshot, process) : null
    if (!lane || !laneKey || !process || !definition) continue

    const subtreeIds = new Set<ID>([laneId])
    let changed = true
    while (changed) {
      const before = subtreeIds.size
      for (const node of Object.values(baseline.nodes)) {
        if (node.parent_node_id && subtreeIds.has(node.parent_node_id)) subtreeIds.add(node.id)
      }
      changed = subtreeIds.size !== before
    }
    const governedSubtreeIds = [...subtreeIds].filter((id) => baseline.nodes[id]?.node_type.startsWith('bpmn'))
    if (governedSubtreeIds.some((id) => !deletedNodeIds.has(id) || current.nodes[id])) continue
    const incidentFlowIds = Object.values(baseline.edges).filter((edge) => (
      edge.style.bpmnFlow === true
      && Boolean(edge.style.bpmn_semantic_key)
      && (subtreeIds.has(edge.source_node_id || '') || subtreeIds.has(edge.target_node_id || ''))
    )).map((edge) => edge.id)
    if (incidentFlowIds.some((id) => !deletedEdgeIds.has(id) || current.edges[id])) continue

    const consumedOperationKeys = new Set<string>([
      ...governedSubtreeIds.map((id) => `node:delete:${id}`),
      ...incidentFlowIds.map((id) => `edge:delete:${id}`),
    ])
    const groupKey = `${definition.id}:${process.id}`
    const existing = grouped.get(groupKey)
    if (existing) {
      existing.operation.semantic_lane_keys.push(laneKey)
      consumedOperationKeys.forEach((key) => existing.consumedOperationKeys.add(key))
      governedSubtreeIds.forEach((id) => existing.deletedNodeIds.add(id))
      incidentFlowIds.forEach((id) => existing.deletedEdgeIds.add(id))
    } else {
      grouped.set(groupKey, {
        consumedOperationKeys,
        deletedNodeIds: new Set(governedSubtreeIds),
        deletedEdgeIds: new Set(incidentFlowIds),
        definition,
        process,
        operation: { kind: 'delete_lanes', semantic_lane_keys: [laneKey] },
      })
    }
  }
  return [...grouped.values()]
}

function poolDeletionIntents(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operations: readonly CanvasOperation[],
): BpmnPoolDeletionIntent[] {
  if (baseline.id !== current.id || current.id !== snapshot.board.id) return []
  const operationKeys = new Set(operations.map(canvasOperationKey))
  const deletedNodeIds = new Set(operations.flatMap((operation) => (
    operation.entity === 'node' && operation.action === 'delete' ? [operation.id] : []
  )))
  const deletedEdgeIds = new Set(operations.flatMap((operation) => (
    operation.entity === 'edge' && operation.action === 'delete' ? [operation.id] : []
  )))
  const intents: BpmnPoolDeletionIntent[] = []
  for (const poolId of deletedNodeIds) {
    const pool = baseline.nodes[poolId]
    if (pool?.node_type !== 'bpmnPool') continue
    const poolKey = semanticKey(pool)
    const process = bpmnProcessFromAncestry(baseline, pool.id)
    const definition = process ? governedDefinitionForProcess(snapshot, process) : null
    if (!poolKey || !process || !definition) continue
    const descendants = Object.values(baseline.nodes).filter((candidate) => {
      let parentId = candidate.parent_node_id
      const seen = new Set<ID>()
      while (parentId && !seen.has(parentId)) {
        if (parentId === pool.id) return true
        seen.add(parentId)
        parentId = baseline.nodes[parentId]?.parent_node_id || null
      }
      return false
    })
    const keepContents = descendants.every((candidate) => Boolean(current.nodes[candidate.id]))
    if (!keepContents && descendants.some((candidate) => current.nodes[candidate.id] || !deletedNodeIds.has(candidate.id))) continue
    if (keepContents) {
      const directChildren = descendants.filter((candidate) => candidate.parent_node_id === pool.id)
      if (directChildren.some((candidate) => (
        current.nodes[candidate.id]?.parent_node_id !== pool.parent_node_id
        || !operationKeys.has(`node:update:${candidate.id}`)
      ))) continue
    }
    const removedIds = new Set<ID>([pool.id, ...(keepContents ? [] : descendants.map((candidate) => candidate.id))])
    const incidentFlowIds = Object.values(baseline.edges).filter((edge) => (
      edge.style.bpmnFlow === true
      && Boolean(edge.style.bpmn_semantic_key)
      && (removedIds.has(edge.source_node_id || '') || removedIds.has(edge.target_node_id || ''))
    )).map((edge) => edge.id)
    if (incidentFlowIds.some((edgeId) => !deletedEdgeIds.has(edgeId) || current.edges[edgeId])) continue
    const consumedOperationKeys = new Set<string>([
      ...[...removedIds].map((nodeId) => `node:delete:${nodeId}`),
      ...incidentFlowIds.map((edgeId) => `edge:delete:${edgeId}`),
      ...(keepContents ? operations.flatMap((operation) => {
        if (operation.entity !== 'node' || operation.action !== 'update') return []
        const candidate = baseline.nodes[operation.id]
        return candidate && bpmnProcessFromAncestry(baseline, candidate.id)?.id === process.id
          ? [canvasOperationKey(operation)]
          : []
      }) : []),
    ])
    intents.push({
      consumedOperationKeys,
      deletedNodeIds: removedIds,
      deletedEdgeIds: new Set(incidentFlowIds),
      definition,
      process,
      operation: { kind: 'delete_pool', semantic_pool_key: poolKey, keep_contents: keepContents },
    })
  }
  return intents
}

function elementRemovalIntents(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operations: readonly CanvasOperation[],
  alreadyConsumed: ReadonlySet<string>,
): BpmnElementRemovalIntent[] {
  if (baseline.id !== current.id || current.id !== snapshot.board.id) return []
  const operationKeys = new Set(operations.map(canvasOperationKey))
  const grouped = new Map<string, BpmnElementRemovalIntent>()

  const groupFor = (process: CanvasNode, definition: BpmnDefinition) => {
    const key = `${definition.id}:${process.id}`
    let group = grouped.get(key)
    if (!group) {
      group = {
        consumedOperationKeys: new Set(),
        deletedNodeIds: new Set(),
        deletedEdgeIds: new Set(),
        definition,
        process,
        operations: [],
      }
      grouped.set(key, group)
    }
    return group
  }

  for (const operation of operations) {
    const key = canvasOperationKey(operation)
    if (alreadyConsumed.has(key) || operation.action !== 'delete' || operation.entity !== 'node') continue
    const node = baseline.nodes[operation.id]
    if (
      !node || !node.node_type.startsWith('bpmn')
      || ['bpmnContainer', 'bpmnPool'].includes(node.node_type)
    ) continue
    const semanticNodeKey = semanticKey(node)
    const process = bpmnProcessFromAncestry(baseline, node.id)
    const definition = process ? governedDefinitionForProcess(snapshot, process) : null
    if (!semanticNodeKey || !process || !definition || current.nodes[node.id]) continue
    const incidentEdges = Object.values(baseline.edges).filter((edge) => (
      edge.style.bpmnFlow === true
      && typeof edge.style.bpmn_semantic_key === 'string'
      && Boolean(edge.style.bpmn_semantic_key)
      && (edge.source_node_id === node.id || edge.target_node_id === node.id)
    ))
    if (incidentEdges.some((edge) => (
      current.edges[edge.id]
      || !operationKeys.has(`edge:delete:${edge.id}`)
      || alreadyConsumed.has(`edge:delete:${edge.id}`)
    ))) continue
    const group = groupFor(process, definition)
    for (const edge of incidentEdges) {
      const edgeOperationKey = `edge:delete:${edge.id}`
      if (!group.consumedOperationKeys.has(edgeOperationKey)) {
        group.operations.push({
          kind: 'remove_bpmn_element',
          semantic_element_key: String(edge.style.bpmn_semantic_key),
          element_kind: 'edge',
        })
      }
      group.consumedOperationKeys.add(edgeOperationKey)
      group.deletedEdgeIds.add(edge.id)
    }
    group.operations.push({
      kind: 'remove_bpmn_element',
      semantic_element_key: semanticNodeKey,
      element_kind: 'node',
    })
    group.consumedOperationKeys.add(key)
    group.deletedNodeIds.add(node.id)
  }

  for (const operation of operations) {
    const key = canvasOperationKey(operation)
    if (
      alreadyConsumed.has(key) || operation.action !== 'delete' || operation.entity !== 'edge'
      || [...grouped.values()].some((group) => group.consumedOperationKeys.has(key))
    ) continue
    const edge = baseline.edges[operation.id]
    const semanticEdgeKey = edge && typeof edge.style.bpmn_semantic_key === 'string'
      ? edge.style.bpmn_semantic_key
      : ''
    if (!edge || edge.style.bpmnFlow !== true || !semanticEdgeKey || current.edges[edge.id]) continue
    const process = bpmnProcessFromAncestry(baseline, edge.source_node_id)
      || bpmnProcessFromAncestry(baseline, edge.target_node_id)
    const definition = process ? governedDefinitionForProcess(snapshot, process) : null
    if (!process || !definition) continue
    const group = groupFor(process, definition)
    group.operations.push({
      kind: 'remove_bpmn_element',
      semantic_element_key: semanticEdgeKey,
      element_kind: 'edge',
    })
    group.consumedOperationKeys.add(key)
    group.deletedEdgeIds.add(edge.id)
  }
  // One subtree removal owns its descendant rows and incident connectors.
  // Keep the complete recovery footprint without sending hundreds of repeat
  // child removals (which would also exceed the public operation limit).
  const children=new Map<ID,ID[]>()
  for(const item of Object.values(baseline.nodes)) if(item.parent_node_id) {
    const ids=children.get(item.parent_node_id)||[];ids.push(item.id);children.set(item.parent_node_id,ids)
  }
  for(const group of grouped.values()) {
    const candidates=new Set([...group.deletedNodeIds].filter(id=>['bpmnSubProcess','bpmnLane'].includes(baseline.nodes[id]?.node_type)))
    if(!candidates.size)continue
    const roots=[...candidates].filter(id=>{
      let parent=baseline.nodes[id]?.parent_node_id
      const seen=new Set<ID>()
      while(parent&&!seen.has(parent)) { if(candidates.has(parent))return false;seen.add(parent);parent=baseline.nodes[parent]?.parent_node_id }
      return true
    })
    const covered=new Set<ID>(), completeRoots=new Set<ID>()
    for(const root of roots) {
      const tree=new Set<ID>([root]),pending=[root]
      while(pending.length) for(const id of children.get(pending.pop()!)||[]) if(!tree.has(id)) { tree.add(id);pending.push(id) }
      if([...tree].some(id=>!group.deletedNodeIds.has(id)||current.nodes[id]))continue
      completeRoots.add(root);tree.forEach(id=>covered.add(id))
    }
    group.operations=group.operations.filter(operation=>{
      if(operation.element_kind==='node') {
        const id=[...group.deletedNodeIds].find(id=>semanticKey(baseline.nodes[id])===operation.semantic_element_key)
        return !id||!covered.has(id)||completeRoots.has(id)
      }
      const edge=[...group.deletedEdgeIds].map(id=>baseline.edges[id]).find(edge=>edge.style.bpmn_semantic_key===operation.semantic_element_key)
      return !edge||!covered.has(edge.source_node_id||'')&&!covered.has(edge.target_node_id||'')
    })
  }
  return [...grouped.values()].filter((group) => group.operations.length > 0)
}


function operationMatchesCurrentNode(operation: CanvasOperation, node: CanvasNode): boolean {
  if (!operation.data) return false
  for (const [field, value] of Object.entries(operation.data)) {
    if (!NODE_OPERATION_FIELDS.has(field)) return false
    if (!sameJson(value, node[field as keyof CanvasNode])) return false
  }
  return true
}

function payloadWithoutKeys(payload: CanvasNode['payload'], keys: readonly string[]) {
  const value = { ...payload }
  keys.forEach((key) => delete value[key])
  return value
}

function semanticKey(node: CanvasNode): string {
  return typeof node.payload.bpmn_semantic_key === 'string'
    ? node.payload.bpmn_semantic_key
    : ''
}

function bpmnLaneFromAncestry(board: BoardDocument, node: CanvasNode): CanvasNode | null {
  let current: CanvasNode | undefined = node
  const seen = new Set<ID>()
  while (current && !seen.has(current.id)) {
    seen.add(current.id)
    if (current.node_type === 'bpmnLane') return current
    current = current.parent_node_id ? board.nodes[current.parent_node_id] : undefined
  }
  return null
}

function shapeIntentForNode(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operation: CanvasOperation,
  newKeys: Map<ID,string> = new Map(),
): { definition: BpmnDefinition; process: CanvasNode; operation: BpmnMoveDiShapeOperation | BpmnDetachBoundaryEventOperation } | null {
  if (operation.entity !== 'node' || operation.action !== 'update') return null
  const before = baseline.nodes[operation.id]
  const after = current.nodes[operation.id]
  if (!before || !after || !before.node_type.startsWith('bpmn') || !after.node_type.startsWith('bpmn')) return null
  if (!operationMatchesCurrentNode(operation, after)) return null
  const key = semanticKey(after) || semanticKey(before)
  if (!key) return null
  const process = bpmnProcessFromAncestry(current, after.id)
    || Object.values(current.nodes).find((candidate) => (
      candidate.node_type === 'bpmnContainer'
      && candidate.id === String(after.payload.bpmn_process_container_id || '')
    ))
  if (!process) return null
  const definition = governedDefinitionForProcess(snapshot, process)
  if (!definition) return null
  const changedFields = [
    'node_type', 'x', 'y', 'width', 'height', 'style', 'label', 'layer_index', 'lift',
    'parent_node_id', 'locked', 'hidden', 'payload', 'sort_order',
  ].filter((field) => !sameJson(before[field as keyof CanvasNode], after[field as keyof CanvasNode]))
  const lane = bpmnLaneFromAncestry(current, after)
  const laneKey = lane && after.node_type !== 'bpmnLane' && after.node_type !== 'bpmnPool' ? semanticKey(lane)||newKeys.get(lane.id)||null : null
  const common = {
    semantic_node_key: key,
    x: after.x,
    y: after.y,
    width: after.width,
    height: after.height,
  }
  const detachedBoundary = before.node_type === 'bpmnBoundaryEvent'
    && after.node_type === 'bpmnIntermediateEvent'
    && typeof before.payload.bpmn_attached_to_key === 'string'
    && !after.payload.bpmn_attached_to_key
    && after.payload.bpmn_kind === 'intermediateCatchEvent'
    && changedFields.every((field) => geometryFields.has(field) || field === 'node_type')
    && sameJson(
      payloadWithoutKeys(before.payload, ['bpmn_attached_to_key', 'bpmn_cancel_activity', 'bpmn_kind', 'bpmn_event_behavior', 'bpmn_lane_id']),
      payloadWithoutKeys(after.payload, ['bpmn_attached_to_key', 'bpmn_cancel_activity', 'bpmn_kind', 'bpmn_event_behavior', 'bpmn_lane_id']),
    )
  if (detachedBoundary) {
    return {
      definition,
      process,
      operation: {
        kind: 'detach_boundary_event',
        ...common,
        target_lane_key: laneKey,
      },
    }
  }
  if (
    before.node_type !== after.node_type
    || changedFields.some((field) => !geometryFields.has(field))
    || !sameJson(payloadWithoutKeys(before.payload, ['bpmn_lane_id']), payloadWithoutKeys(after.payload, ['bpmn_lane_id']))
  ) return null
  return {
    definition,
    process,
    operation: {
      kind: 'move_di_shape',
      ...common,
      target_lane_key: laneKey,
    },
  }
}

/** Partition all canonical BPMN DI mutations away from generic board writes. */
export function partitionGovernedBpmnOperations(
  baseline: BoardDocument,
  current: BoardDocument,
  snapshot: BoardSnapshot,
  operations: readonly CanvasOperation[],
): PartitionedGovernedBpmnOperations {
  const labels: BpmnCanvasMutationGroup[] = []
  const presentationOperations: CanvasOperation[] = []
  const routeBoard = { ...current, edges: { ...current.edges } }
  const routeOperations = operations.flatMap(operation => {
    const before = baseline.edges[operation.id], after = current.edges[operation.id]
    if (operation.entity !== 'edge' || operation.action !== 'update' || !before || !after || after.style.bpmnFlow !== true
        || !operationMatchesCurrentEdge(operation, after)) return [operation]
    const process = bpmnProcessFromAncestry(current, after.source_node_id)
    const definition = process && governedDefinitionForProcess(snapshot, process)
    const key = after.style.bpmn_semantic_key
    if (!process || !definition || typeof key !== 'string') return [operation]
    const data = { ...operation.data }
    let routeEdge = after
    if (before.label !== after.label) {
      labels.push({ key: `label:${after.id}`, mode: 'route', edgeIds: [after.id], nodeIds: [], projectId: snapshot.board.project_id, definitionId: definition.id, processId: process.id, boardId: current.id, expectedBoardRevision: snapshot.board.revision, expectedDefinitionRevision: definition.revision, expectedGraphSha256: definition.normativeAuthority!.graphSha256!, operations: [{ kind: 'edit_flow_label', semantic_edge_key: key, name: after.label }] })
      routeEdge = { ...routeEdge, label: before.label }
      delete data.label
    }
    const styleKeys = [...new Set([...Object.keys(before.style), ...Object.keys(after.style)])]
      .filter(key => key !== 'manualRoute' && !sameJson(before.style[key], after.style[key]))
    if (styleKeys.length && styleKeys.every(key => !key.startsWith('bpmn') && key !== 'locked' && key !== 'hidden')) {
      const style = { ...before.style }
      if (Object.hasOwn(after.style, 'manualRoute')) style.manualRoute = after.style.manualRoute
      else delete style.manualRoute
      routeEdge = { ...routeEdge, style }
      presentationOperations.push({ ...operation, data: { style: after.style } })
      if (!sameJson(before.style.manualRoute, after.style.manualRoute)) data.style = style
      else delete data.style
    }
    routeBoard.edges[after.id] = routeEdge
    return Object.keys(data).length ? [{ ...operation, data }] : []
  })
  const routes = partitionBpmnRouteOperations(baseline, routeBoard, snapshot, routeOperations)
  const laneDeletions = laneDeletionIntents(baseline, current, snapshot, operations).filter(intent =>
    [...intent.deletedNodeIds].some(id => { const node=baseline.nodes[id]; return !node || node.source_model_object_id || !NATIVE_REMOVABLE_NODE_KINDS.has(node.node_type) }))
  const poolDeletions = poolDeletionIntents(baseline, current, snapshot, operations)
  const specializedDeletionKeys = new Set([...laneDeletions, ...poolDeletions].flatMap((intent) => (
    [...intent.consumedOperationKeys]
  )))
  const elementRemovals = elementRemovalIntents(
    baseline, current, snapshot, operations, specializedDeletionKeys,
  )
  const consumedDeletionKeys = new Set([
    ...specializedDeletionKeys,
    ...elementRemovals.flatMap((intent) => [...intent.consumedOperationKeys]),
  ])
  const movingShapeIds = new Set(operations.flatMap((operation) => {
    if (operation.entity !== 'node' || operation.action !== 'update') return []
    const before = baseline.nodes[operation.id]
    const after = current.nodes[operation.id]
    if (!before || !after || !after.node_type.startsWith('bpmn')) return []
    return before.x !== after.x || before.y !== after.y || before.width !== after.width || before.height !== after.height
      ? [operation.id]
      : []
  }))
  const groups = new Map<string, BpmnCanvasMutationGroup>()
  labels.forEach(group => groups.set(group.key, group))
  laneDeletions.forEach((intent) => {
    const key = `shape:${intent.definition.id}:${intent.process.id}`
    groups.set(key, {
      key,
      mode: 'shape',
      edgeIds: [],
      nodeIds: [intent.process.id],
      projectId: snapshot.board.project_id,
      definitionId: intent.definition.id,
      processId: intent.process.id,
      boardId: snapshot.board.id,
      expectedBoardRevision: snapshot.board.revision,
      expectedDefinitionRevision: intent.definition.revision,
      expectedGraphSha256: intent.definition.normativeAuthority!.graphSha256!,
      operations: [intent.operation],
      historyDeletion: {
        nodeIds: [...intent.deletedNodeIds],
        edgeIds: [...intent.deletedEdgeIds],
      },
    })
  })
  poolDeletions.forEach((intent) => {
    const key = `shape:${intent.definition.id}:${intent.process.id}`
    groups.set(key, {
      key,
      mode: 'shape',
      edgeIds: [],
      nodeIds: [intent.process.id],
      projectId: snapshot.board.project_id,
      definitionId: intent.definition.id,
      processId: intent.process.id,
      boardId: snapshot.board.id,
      expectedBoardRevision: snapshot.board.revision,
      expectedDefinitionRevision: intent.definition.revision,
      expectedGraphSha256: intent.definition.normativeAuthority!.graphSha256!,
      operations: [intent.operation],
      historyDeletion: {
        nodeIds: [...intent.deletedNodeIds],
        edgeIds: [...intent.deletedEdgeIds],
      },
    })
  })
  elementRemovals.forEach((intent) => {
    const key = `remove:${intent.definition.id}:${intent.process.id}`
    groups.set(key, {
      key,
      mode: 'remove',
      edgeIds: [...intent.deletedEdgeIds],
      nodeIds: [...intent.deletedNodeIds],
      projectId: snapshot.board.project_id,
      definitionId: intent.definition.id,
      processId: intent.process.id,
      boardId: snapshot.board.id,
      expectedBoardRevision: snapshot.board.revision,
      expectedDefinitionRevision: intent.definition.revision,
      expectedGraphSha256: intent.definition.normativeAuthority!.graphSha256!,
      operations: intent.operations,
    })
  })
  routes.routeMutationGroups.forEach((group) => {
    const retained = group.edgeIds.flatMap((edgeId, index) => {
      const edge = current.edges[edgeId]
      return edge && (
        movingShapeIds.has(edge.source_node_id || '')
        || movingShapeIds.has(edge.target_node_id || '')
      ) ? [] : [{ edgeId, operation: group.operations[index] }]
    })
    if (!retained.length) return
    const key = `route:${group.key}`
    groups.set(key, {
      ...group,
      key,
      mode: 'route',
      edgeIds: retained.map((item) => item.edgeId),
      nodeIds: [],
      operations: retained.map((item) => item.operation),
    })
  })
  const genericOperations: CanvasOperation[] = [...presentationOperations]
  const newKeys=new Map<ID,string>()
  const creationDepth = (id: ID) => {
    let depth=0, cursor=current.nodes[id]
    const seen=new Set<ID>()
    while(cursor?.parent_node_id&&!seen.has(cursor.id)) { seen.add(cursor.id);depth++;cursor=current.nodes[cursor.parent_node_id] }
    return depth
  }
  const nodeCreations=routes.genericOperations
    .filter(operation=>operation.entity==='node'&&operation.action==='create')
    .sort((left,right)=>creationDepth(left.id)-creationDepth(right.id))
    .flatMap(operation=>{
      const value=createIntentForNode(current,snapshot,operation,newKeys)
      if(!value)return []
      newKeys.set(operation.id,value.nodeKey)
      return [{...value,id:operation.id}]
    })
  for(const item of nodeCreations){
    const key=`create:${item.definition.id}:${item.process.id}`
    const group: BpmnCanvasMutationGroup=groups.get(key)||{key,mode:'create' as const,edgeIds:[],nodeIds:[],projectId:snapshot.board.project_id,definitionId:item.definition.id,processId:item.process.id,boardId:snapshot.board.id,expectedBoardRevision:snapshot.board.revision,expectedDefinitionRevision:item.definition.revision,expectedGraphSha256:item.definition.normativeAuthority!.graphSha256!,operations:[]}
    group.nodeIds.push(item.id);group.operations.push(item.operation);groups.set(key,group)
  }
  for (const operation of routes.genericOperations) {
    if(newKeys.has(operation.id)&&operation.entity==='node'&&operation.action==='create')continue
    if (consumedDeletionKeys.has(canvasOperationKey(operation))) continue
    const create = createIntentForEdge(current, snapshot, operation,newKeys)
    if (create) {
      const key = `create:${create.definition.id}:${create.process.id}`
      const group: BpmnCanvasMutationGroup=groups.get(key)||{key,mode:'create' as const,edgeIds:[],nodeIds:[],projectId:snapshot.board.project_id,definitionId:create.definition.id,processId:create.process.id,boardId:snapshot.board.id,expectedBoardRevision:snapshot.board.revision,expectedDefinitionRevision:create.definition.revision,expectedGraphSha256:create.definition.normativeAuthority!.graphSha256!,operations:[]}
      group.edgeIds.push(operation.id);group.operations.push(create.operation);groups.set(key,group)
      continue
    }
    const rewire = rewireIntentForEdge(baseline, routeBoard, snapshot, operation)
    if (rewire) {
      const key = `rewire:${rewire.definition.id}:${rewire.process.id}:${operation.id}`
      groups.set(key, {
        key,
        mode: 'rewire',
        edgeIds: [operation.id],
        nodeIds: [],
        projectId: snapshot.board.project_id,
        definitionId: rewire.definition.id,
        processId: rewire.process.id,
        boardId: snapshot.board.id,
        expectedBoardRevision: snapshot.board.revision,
        expectedDefinitionRevision: rewire.definition.revision,
        expectedGraphSha256: rewire.definition.normativeAuthority!.graphSha256!,
        operations: [rewire.operation],
      })
      continue
    }
    let intent = shapeIntentForNode(baseline, current, snapshot, operation,newKeys)
    if (!intent && operation.entity === 'node' && operation.action === 'update' && operation.data) {
      const before = baseline.nodes[operation.id], after = current.nodes[operation.id]
      const presentation = Object.fromEntries(Object.entries(operation.data).filter(([field]) => field === 'style' || field === 'label'))
      const geometry = Object.fromEntries(Object.entries(operation.data).filter(([field]) => geometryFields.has(field)))
      if (before && after && Object.keys(presentation).length && Object.keys(geometry).length
          && Object.keys(operation.data).every(field => geometryFields.has(field) || field === 'style' || field === 'label')
          && before.label.text === after.label.text) {
        const shapeCurrent = { ...current, nodes: { ...current.nodes, [after.id]: { ...after, style: before.style, label: before.label } } }
        intent = shapeIntentForNode(baseline, shapeCurrent, snapshot, { ...operation, data: geometry },newKeys)
        if (intent) genericOperations.push({ ...operation, data: presentation })
      }
    }
    if (!intent) {
      genericOperations.push(operation)
      continue
    }
    const key = `shape:${intent.definition.id}:${intent.process.id}`
    const existing = groups.get(key)
    if (existing) {
      existing.nodeIds.push(operation.id)
      existing.operations.push(intent.operation)
      continue
    }
    groups.set(key, {
      key,
      mode: 'shape',
      edgeIds: [],
      nodeIds: [operation.id],
      projectId: snapshot.board.project_id,
      definitionId: intent.definition.id,
      processId: intent.process.id,
      boardId: snapshot.board.id,
      expectedBoardRevision: snapshot.board.revision,
      expectedDefinitionRevision: intent.definition.revision,
      expectedGraphSha256: intent.definition.normativeAuthority!.graphSha256!,
      operations: [intent.operation],
    })
  }
  // Collapse each complete, uniformly moved container subtree separately.
  // Sibling lane groups can share a request without expanding 500 child moves.
  const aggregateMembers = new Map<string, Set<ID>>()
  const childrenByParent = new Map<ID, CanvasNode[]>()
  for (const node of Object.values(current.nodes)) {
    if (!node.node_type.startsWith('bpmn') || !node.parent_node_id) continue
    const children = childrenByParent.get(node.parent_node_id) || []
    children.push(node); childrenByParent.set(node.parent_node_id, children)
  }
  const subtree = (root: CanvasNode, processId: ID) => {
    const ids = new Set<ID>([root.id]), pending = [root.id]
    while (pending.length) {
      for (const child of childrenByParent.get(pending.pop()!) || []) {
        if (!ids.has(child.id)) { ids.add(child.id); pending.push(child.id) }
      }
    }
    if (root.id === processId) {
      for (const node of Object.values(current.nodes)) {
        if (node.node_type.startsWith('bpmn') && String(node.payload.bpmn_process_container_id || '') === processId) ids.add(node.id)
      }
    }
    return ids
  }
  for (const group of groups.values()) {
    if (group.mode !== 'shape' || !group.operations.length || group.operations.some(operation => operation.kind !== 'move_di_shape')) continue
    const nodesByKey = new Map(group.nodeIds.flatMap(id => {
      const node = current.nodes[id]
      return node ? [[semanticKey(node), node] as const] : []
    }))
    const moved = new Map(group.operations.flatMap(operation => {
      if (operation.kind !== 'move_di_shape') return []
      const node = nodesByKey.get(operation.semantic_node_key)
      return node ? [[node.id, operation] as const] : []
    }))
    const candidates = [...moved.keys()].map(id => current.nodes[id]).filter(node =>
      node.id === group.processId || node.node_type === 'bpmnLane' || node.node_type === 'bpmnPool' || node.node_type === 'bpmnSubProcess')
    const scopes = new Map(candidates.map(node => [node.id, subtree(node, group.processId)]))
    candidates.sort((a,b) => scopes.get(b.id)!.size - scopes.get(a.id)!.size)
    const consumed = new Set<ID>(), aggregates = new Map<ID, BpmnNormativeMutationRequest['operations'][number]>()
    for (const root of candidates) {
      if (consumed.has(root.id)) continue
      const beforeRoot = baseline.nodes[root.id], ids = scopes.get(root.id)!
      if (!beforeRoot || root.width !== beforeRoot.width || root.height !== beforeRoot.height) continue
      const dx = root.x - beforeRoot.x, dy = root.y - beforeRoot.y
      if ((!dx && !dy) || [...ids].some(id => {
        const node = current.nodes[id], before = baseline.nodes[id]
        return consumed.has(id) || !moved.has(id) || !before || node.width !== before.width || node.height !== before.height
          || Math.abs(node.x - before.x - dx) > 0.001 || Math.abs(node.y - before.y - dy) > 0.001
      })) continue
      aggregates.set(root.id, { kind:'translate_di_aggregate', semantic_root_key:semanticKey(root), dx, dy })
      aggregateMembers.set(`${group.key}:${semanticKey(root)}`, ids)
      for (const id of ids) consumed.add(id)
      group.nodeIds = [...new Set([...group.nodeIds, ...ids])]
      group.edgeIds = [...new Set([...group.edgeIds, ...Object.values(current.edges).filter(edge =>
        edge.style.bpmnFlow === true && (ids.has(edge.source_node_id || '') || ids.has(edge.target_node_id || ''))).map(edge => edge.id)])]
    }
    group.operations = group.operations.flatMap(operation => {
      if (operation.kind !== 'move_di_shape') return [operation]
      const node = nodesByKey.get(operation.semantic_node_key), aggregate = node ? aggregates.get(node.id) : null
      return aggregate ? [aggregate] : node && consumed.has(node.id) ? [] : [operation]
    })
  }
  // Carry authored routes in the shape transaction even when the dividing
  // line leaves their bends fixed. Normal multi-node routing would erase them.
  for (const edge of Object.values(current.edges)) {
    if (edge.style.manualRoute !== true || !(movingShapeIds.has(edge.source_node_id || '') || movingShapeIds.has(edge.target_node_id || ''))) continue
    const route = routeIntentForEdge(baseline, routeBoard, snapshot, {entity:'edge',action:'update',id:edge.id,data:{waypoints:edge.waypoints}}, true)
    if (!route) continue
    const group = groups.get(`shape:${route.definition.id}:${route.process.id}`)
    const aggregate = group?.operations.find(operation => {
      if (operation.kind !== 'translate_di_aggregate') return false
      const ids = aggregateMembers.get(`${group!.key}:${operation.semantic_root_key}`)
      return ids?.has(edge.source_node_id || '') || ids?.has(edge.target_node_id || '')
    })
    if (aggregate?.kind === 'translate_di_aggregate') {
      const before = baseline.edges[edge.id]
      const ids = aggregateMembers.get(`${group!.key}:${aggregate.semantic_root_key}`)
      const translated = before && ids?.has(edge.source_node_id || '') && ids.has(edge.target_node_id || '')
        && before.waypoints.length === edge.waypoints.length
        && edge.waypoints.every((point, index) => Math.abs(point.x - before.waypoints[index].x - aggregate.dx) < 0.001
          && Math.abs(point.y - before.waypoints[index].y - aggregate.dy) < 0.001)
      // A bend edited alongside the drag is a second explicit intent. A
      // uniform translation needs no extra routes or operation-count growth.
      if (!translated) group!.operations.push(route.operation)
      continue
    }
    const shape = group?.operations.find(operation => operation.kind === 'move_di_shape')
    if (shape?.kind === 'move_di_shape') shape.edge_routes = [...(shape.edge_routes || []), route.operation]
  }
  // Match the public authoring contract's 256-operation request limit.
  // Parent-first node intents precede flows, including across batch boundaries.
  const mutationGroups=[...groups.values()].flatMap(group=>{
    if(group.mode!=='create'||group.operations.length<=256)return [group]
    const restored = group.operations.filter(operation => operation.kind === 'restore_node')
    const flows = group.operations.filter(operation => operation.kind === 'create_flow')
    if (restored.length + flows.length === group.operations.length && restored.length <= 1024 && flows.length <= 2048
        && flows.every(operation => typeof current.edges[operation.client_edge_id]?.style.bpmn_semantic_key === 'string')) {
      return [{ ...group, operations: [{ kind: 'restore_elements' as const, node_ids: restored.map(operation => operation.client_node_id), flows }] }]
    }
    const batches: BpmnCanvasMutationGroup[]=[]
    for(let offset=0;offset<group.operations.length;offset+=256) {
      const operations=group.operations.slice(offset,offset+256)
      batches.push({...group,key:`${group.key}:${offset}`,operations,
        nodeIds:operations.flatMap(operation=>operation.kind==='create_node'||operation.kind==='restore_node'?[operation.client_node_id]:[]),
        edgeIds:operations.flatMap(operation=>operation.kind==='create_flow'?[operation.client_edge_id]:[]),
      })
    }
    return batches
  })
  return { genericOperations, mutationGroups }
}

/** Add per-attempt idempotency and an optional chained Board revision. */
export function buildBpmnRouteMutationRequest(
  group: BpmnRouteMutationGroup,
  clientRequestId: string,
  options?: BpmnRouteMutationRequestOptions,
): Omit<BpmnNormativeMutationRequest, 'operations'> & { operations: BpmnSetDiEdgeRouteOperation[] }
export function buildBpmnRouteMutationRequest(
  group: BpmnCanvasMutationGroup,
  clientRequestId: string,
  options?: BpmnRouteMutationRequestOptions,
): BpmnNormativeMutationRequest
export function buildBpmnRouteMutationRequest(
  group: BpmnRouteMutationGroup | BpmnCanvasMutationGroup,
  clientRequestId: string,
  options: BpmnRouteMutationRequestOptions = {},
): BpmnNormativeMutationRequest {
  return {
    format: 'costruct.bpmn.normative-mutation-request.v1',
    board_id: group.boardId,
    process_id: group.processId,
    client_request_id: clientRequestId,
    expected_board_revision: options.expectedBoardRevision ?? group.expectedBoardRevision,
    expected_definition_revision: group.expectedDefinitionRevision,
    expected_graph_sha256: group.expectedGraphSha256,
    ...(options.versionLabel ? { version_label: options.versionLabel } : {}),
    operations: group.operations.map((operation) => operation.kind === 'set_di_edge_route' || operation.kind === 'rewire_flow' || operation.kind === 'create_flow' ? ({
      ...operation,
      waypoints: operation.waypoints.map((point) => ({ ...point })),
    }) : { ...operation }),
  }
}
