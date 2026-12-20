import type { BoardDocument, CanvasEdge, ID } from '../../types'
import { isBpmnNode, isBpmnStructuralNode, projectBoundaryEventToActivityPerimeter } from '../bpmn'
import { isCanvasLayerHidden } from '../layers'
import type { LiveDragEligibilityFailure } from './liveDragBudget'
import { dbmlTableVisualHeight, DBML_DATABASE_PADDING, DBML_DATABASE_HEADER_HEIGHT, DBML_TABLE_GROUP_PADDING, DBML_TABLE_GROUP_HEADER_HEIGHT } from '../../dbml/canvas'

export interface RequestedNodeMove {
  id: ID
  x: number
  y: number
}

export interface PlannedNodeMove extends RequestedNodeMove {
  rootId: ID
}

export interface NodeMovePlan {
  roots: RequestedNodeMove[]
  moves: PlannedNodeMove[]
  positions: Map<ID, { x: number; y: number }>
}

export interface NodeMoveSession {
  readonly selectedNodeIds: readonly ID[]
  readonly rootIds: readonly ID[]
  readonly movingNodeIds: ReadonlySet<ID>
  readonly incidentEdgeIds: readonly ID[]
  readonly liveNodeIds: readonly ID[]
  readonly liveEligibilityFailure: LiveDragEligibilityFailure | null
  plan(requestedMoves: Iterable<RequestedNodeMove>): NodeMovePlan
}

interface NodeMoveIndexes {
  childrenByNodeId: Map<ID, readonly ID[]>
  ancestorIdsByNodeId: Map<ID, ReadonlySet<ID>>
  incidentEdgeIdsByNodeId: Map<ID, readonly ID[]>
}

export function edgeWaypointsForNodePositions(
  board: BoardDocument,
  edge: CanvasEdge,
  positions: ReadonlyMap<ID, { x: number; y: number }>,
) {
  if (!edge.waypoints.length || !edge.source_node_id || !edge.target_node_id) return edge.waypoints
  const source = board.nodes[edge.source_node_id]
  const target = board.nodes[edge.target_node_id]
  const nextSource = positions.get(edge.source_node_id)
  const nextTarget = positions.get(edge.target_node_id)
  if (!source || !target || !nextSource || !nextTarget) return edge.waypoints
  const sourceDelta = { x: nextSource.x - source.x, y: nextSource.y - source.y }
  const targetDelta = { x: nextTarget.x - target.x, y: nextTarget.y - target.y }
  if (
    Math.abs(sourceDelta.x - targetDelta.x) > 1e-6
    || Math.abs(sourceDelta.y - targetDelta.y) > 1e-6
    || (!sourceDelta.x && !sourceDelta.y)
  ) return edge.waypoints
  return edge.waypoints.map((point) => ({ x: point.x + sourceDelta.x, y: point.y + sourceDelta.y }))
}

const LIVE_GENERIC_NODE_TYPES = new Set([
  'rect', 'circle', 'text', 'code', 'icon', 'image', 'container',
])
const LIVE_BPMN_STRUCTURAL_ROOT_TYPES = new Set(['bpmnContainer', 'bpmnPool'])

function uniqueIds(ids: Iterable<ID>) {
  return [...new Set(ids)]
}

function createNodeMoveIndexes(board: BoardDocument): NodeMoveIndexes {
  const childLists = new Map<ID, ID[]>()
  for (const node of Object.values(board.nodes)) {
    if (!node.parent_node_id) continue
    const children = childLists.get(node.parent_node_id)
    if (children) children.push(node.id)
    else childLists.set(node.parent_node_id, [node.id])
  }

  const ancestorIdsByNodeId = new Map<ID, ReadonlySet<ID>>()
  for (const node of Object.values(board.nodes)) {
    const ancestors = new Set<ID>()
    let parentId = node.parent_node_id
    while (parentId && !ancestors.has(parentId)) {
      ancestors.add(parentId)
      parentId = board.nodes[parentId]?.parent_node_id || null
    }
    ancestorIdsByNodeId.set(node.id, ancestors)
  }

  const incidentEdgeLists = new Map<ID, ID[]>()
  for (const edge of Object.values(board.edges)) {
    for (const nodeId of new Set([edge.source_node_id, edge.target_node_id])) {
      if (!nodeId) continue
      const incidentEdges = incidentEdgeLists.get(nodeId)
      if (incidentEdges) incidentEdges.push(edge.id)
      else incidentEdgeLists.set(nodeId, [edge.id])
    }
  }

  return {
    childrenByNodeId: new Map([...childLists].map(([id, children]) => [id, children])),
    ancestorIdsByNodeId,
    incidentEdgeIdsByNodeId: new Map([...incidentEdgeLists].map(([id, edgeIds]) => [id, edgeIds])),
  }
}

function movableSelectedRoots(board: BoardDocument, selectedNodeIds: readonly ID[], indexes: NodeMoveIndexes) {
  const movableIds = new Set(selectedNodeIds.filter((id) => {
    const node = board.nodes[id]
    if (!node || node.locked || node.node_type === 'bpmnLane') return false
    if (node.node_type === 'bpmnBoundaryEvent') {
      const parent = node.parent_node_id ? board.nodes[node.parent_node_id] : null
      return Boolean(parent && isBpmnNode(parent) && !isBpmnStructuralNode(parent))
    }
    return true
  }))
  return [...movableIds].filter((id) => ![...(indexes.ancestorIdsByNodeId.get(id) || [])].some((ancestorId) => movableIds.has(ancestorId)))
}

function movingNodeIdsForRoots(rootIds: Iterable<ID>, indexes: NodeMoveIndexes) {
  const movingNodeIds = new Set<ID>()
  const visit = (id: ID) => {
    if (movingNodeIds.has(id)) return
    movingNodeIds.add(id)
    for (const childId of indexes.childrenByNodeId.get(id) || []) visit(childId)
  }
  for (const rootId of rootIds) visit(rootId)
  return movingNodeIds
}

function liveDragEligibility(
  board: BoardDocument,
  movingNodeIds: ReadonlySet<ID>,
  selectedRootIds: readonly ID[],
  selectedEdgeIds: readonly ID[],
  indexes: NodeMoveIndexes,
): { nodeIds: ID[]; failure: LiveDragEligibilityFailure | null } {
  if (selectedEdgeIds.length) return { nodeIds: [], failure: 'selected-edge' }
  if (!movingNodeIds.size) return { nodeIds: [], failure: 'unsupported-node' }
  const nodeIds = [...movingNodeIds].filter((id) => {
    const node = board.nodes[id]
    return Boolean(node && !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
  })
  if (!nodeIds.length) return { nodeIds: [], failure: 'unsupported-node' }
  const supported = nodeIds.every((id) => {
    const node = board.nodes[id]
    if (!node) return false
    if (LIVE_GENERIC_NODE_TYPES.has(node.node_type) || node.node_type === 'dbmlTable') return true
    if (!isBpmnNode(node)) return false
    if (!isBpmnStructuralNode(node)) return true
    return selectedRootIds.some((rootId) => {
      const root = board.nodes[rootId]
      return Boolean(
        root
        && LIVE_BPMN_STRUCTURAL_ROOT_TYPES.has(root.node_type)
        && (node.id === rootId || indexes.ancestorIdsByNodeId.get(node.id)?.has(rootId)),
      )
    })
  })
  return supported
    ? { nodeIds, failure: null }
    : { nodeIds: [], failure: 'unsupported-node' }
}

export function eligibleLiveDragNodeIds(
  board: BoardDocument,
  selectedNodeIds: Iterable<ID>,
  selectedEdgeIds: Iterable<ID> = [],
): readonly ID[] {
  const nodeIds = uniqueIds(selectedNodeIds)
  const edgeIds = uniqueIds(selectedEdgeIds)
  const indexes = createNodeMoveIndexes(board)
  const roots = movableSelectedRoots(board, nodeIds, indexes)
  return liveDragEligibility(board, movingNodeIdsForRoots(roots, indexes), roots, edgeIds, indexes).nodeIds
}

/**
 * Cache topology used throughout one drag gesture. Callers rebuild the session
 * if board nodes, parenting, or edge endpoints change while the gesture is held.
 */
export function createNodeMoveSession(
  board: BoardDocument,
  selectedNodeIds: Iterable<ID>,
  selectedEdgeIds: Iterable<ID> = [],
): NodeMoveSession {
  const nodeIds = uniqueIds(selectedNodeIds)
  const edgeIds = uniqueIds(selectedEdgeIds)
  const indexes = createNodeMoveIndexes(board)
  const selectedRootIds = movableSelectedRoots(board, nodeIds, indexes)
  const movingNodeIds = movingNodeIdsForRoots(selectedRootIds, indexes)
  const incidentEdgeIds = uniqueIds([...movingNodeIds].flatMap((id) => indexes.incidentEdgeIdsByNodeId.get(id) || []))
  const liveEligibility = liveDragEligibility(board, movingNodeIds, selectedRootIds, edgeIds, indexes)

  return {
    selectedNodeIds: nodeIds,
    rootIds: selectedRootIds,
    movingNodeIds,
    incidentEdgeIds,
    liveNodeIds: liveEligibility.nodeIds,
    liveEligibilityFailure: liveEligibility.failure,
    plan(requestedMoves) {
      const requested = [...requestedMoves].filter((move) => {
        const node = board.nodes[move.id]
        if (!node || node.locked || node.node_type === 'bpmnLane') return false
        if (node.node_type === 'bpmnBoundaryEvent') {
          const parent = node.parent_node_id ? board.nodes[node.parent_node_id] : null
          return Boolean(parent && isBpmnNode(parent) && !isBpmnStructuralNode(parent))
        }
        return true
      })
      const requestedIds = new Set(requested.map((move) => move.id))
      const roots = requested.filter((move) => ![...(indexes.ancestorIdsByNodeId.get(move.id) || [])].some((ancestorId) => requestedIds.has(ancestorId)))
      const resolvedRoots: RequestedNodeMove[] = []
      const moves: PlannedNodeMove[] = []
      const positions = new Map<ID, { x: number; y: number }>()
      const plannedIds = new Set<ID>()
      for (const requestedRoot of roots) {
        const root = board.nodes[requestedRoot.id]
        if (!root || (requestedRoot.x === root.x && requestedRoot.y === root.y)) continue
        const parent = root.parent_node_id ? board.nodes[root.parent_node_id] : null
        const boundaryPosition = root.node_type === 'bpmnBoundaryEvent' && parent
          ? projectBoundaryEventToActivityPerimeter(parent, root, requestedRoot)
          : null
        const canLeaveParent = isBpmnNode(root) && !isBpmnStructuralNode(root)
        const horizontalInset = parent?.node_type === 'dbmlDatabase' ? DBML_DATABASE_PADDING
          : parent?.node_type === 'dbmlTableGroup' ? DBML_TABLE_GROUP_PADDING
          : parent?.payload.hierarchyContainer === true ? 24 : 0
        const topInset = parent?.node_type === 'dbmlDatabase' ? DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING
          : parent?.node_type === 'dbmlTableGroup' ? DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING
          : parent?.payload.hierarchyContainer === true ? 58 : 0
        const height = root.node_type === 'dbmlTable' ? dbmlTableVisualHeight(board, root) : root.height
        const nextX = boundaryPosition?.x ?? (parent && !canLeaveParent
          ? Math.max(parent.x + horizontalInset, Math.min(parent.x + parent.width - root.width - horizontalInset, requestedRoot.x))
          : requestedRoot.x)
        const nextY = boundaryPosition?.y ?? (parent && !canLeaveParent
          ? Math.max(parent.y + topInset, Math.min(parent.y + parent.height - height - horizontalInset, requestedRoot.y))
          : requestedRoot.y)
        const dx = nextX - root.x
        const dy = nextY - root.y
        if (!dx && !dy) continue
        resolvedRoots.push({ id: root.id, x: nextX, y: nextY })

        const visit = (id: ID) => {
          if (plannedIds.has(id)) return
          const node = board.nodes[id]
          if (!node) return
          plannedIds.add(id)
          const position = id === root.id ? { x: nextX, y: nextY } : { x: node.x + dx, y: node.y + dy }
          moves.push({ id, ...position, rootId: root.id })
          positions.set(id, position)
          for (const childId of indexes.childrenByNodeId.get(id) || []) visit(childId)
        }
        visit(root.id)
      }

      return { roots: resolvedRoots, moves, positions }
    },
  }
}

/**
 * Resolve a node move without mutating the board. Selected descendants collapse
 * beneath their selected ancestor, container constraints are applied once, and
 * every descendant receives the root's final delta.
 */
export function planNodeMoves(board: BoardDocument, requestedMoves: Iterable<RequestedNodeMove>): NodeMovePlan {
  const requested = [...requestedMoves]
  return createNodeMoveSession(board, requested.map((move) => move.id)).plan(requested)
}
