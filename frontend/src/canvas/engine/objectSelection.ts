import type { BoardDocument, CanvasEdge, CanvasNode, ID } from '../../types'
import { canvasEdgeLayer, isCanvasEdgeHidden, isCanvasLayerHidden } from '../layers'

export interface CanvasObjectSelection {
  nodes: Set<ID>
  edges: Set<ID>
}

export type DoubleClickObject = { kind: 'node'; value: CanvasNode } | { kind: 'edge'; value: CanvasEdge }

const DELETE_NODE_LABELS: Partial<Record<CanvasNode['node_type'], string>> = {
  rect: 'rectangle',
  circle: 'circle',
  icon: 'item',
  image: 'image',
  text: 'text',
  code: 'code block',
  container: 'group',
  timeline: 'timeline',
  combinedTimelineView: 'timeline view',
  bpmnContainer: 'process',
  bpmnPool: 'pool',
  bpmnLane: 'lane',
  bpmnTask: 'task',
  bpmnSubProcess: 'sub-process',
  bpmnCallActivity: 'call activity',
  bpmnStartEvent: 'start event',
  bpmnBoundaryEvent: 'boundary event',
  bpmnIntermediateEvent: 'intermediate event',
  bpmnEndEvent: 'end event',
  bpmnGateway: 'gateway',
  bpmnDataObject: 'data object',
  bpmnDataStore: 'data store',
  bpmnDataInput: 'data input',
  bpmnDataOutput: 'data output',
  bpmnAnnotation: 'annotation',
  bpmnGroup: 'BPMN group',
  bpmnConversation: 'conversation',
  bpmnSubConversation: 'sub-conversation',
  bpmnCallConversation: 'call conversation',
  dbmlDatabase: 'database diagram',
  dbmlTableGroup: 'table group',
  dbmlTable: 'table',
}

/** Describe the action's real scope so a context-click cannot hide a larger selection. */
export function deleteSelectionLabel(
  node: CanvasNode | undefined,
  edge: CanvasEdge | undefined,
  selection: CanvasObjectSelection,
): string {
  const selectedCount = selection.nodes.size + selection.edges.size
  if (selectedCount > 1) return `Delete ${selectedCount} selected objects`
  if (edge) return 'Delete connector'
  if (!node) return 'Delete selected object'
  const label = DELETE_NODE_LABELS[node.node_type] || 'object'
  return node.node_type === 'bpmnPool' ? `Delete ${label}…` : `Delete ${label}`
}

/** Keep a selected connector addressable when it runs through an enclosing node or container. */
export function objectForContextMenu(
  node: CanvasNode | undefined,
  edge: CanvasEdge | undefined,
  selection: CanvasObjectSelection,
): DoubleClickObject | undefined {
  if (edge && selection.edges.has(edge.id)) return { kind: 'edge', value: edge }
  if (node) return { kind: 'node', value: node }
  if (edge) return { kind: 'edge', value: edge }
  return undefined
}

/** Resolve overlapping double-click candidates using the same back-to-front order as the renderer. */
export function objectForDoubleClick(
  board: BoardDocument,
  nodes: CanvasNode[],
  edges: CanvasEdge[],
  paintOrder: readonly ID[] = board.order,
): DoubleClickObject | undefined {
  const candidates = new Map<ID, DoubleClickObject>()
  for (const node of nodes) candidates.set(node.id, { kind: 'node', value: node })
  for (const edge of edges) candidates.set(edge.id, { kind: 'edge', value: edge })
  for (let index = paintOrder.length - 1; index >= 0; index -= 1) {
    const candidate = candidates.get(paintOrder[index])
    if (candidate) return candidate
  }
  return nodes[0] ? { kind: 'node', value: nodes[0] } : edges[0] ? { kind: 'edge', value: edges[0] } : undefined
}

export function selectionForObjectClick(
  current: CanvasObjectSelection,
  kind: 'node' | 'edge',
  id: ID,
  modifiers: { toggle: boolean; additive: boolean },
): CanvasObjectSelection {
  const nodes = new Set(current.nodes)
  const edges = new Set(current.edges)
  const target = kind === 'node' ? nodes : edges

  if (modifiers.toggle) {
    if (target.has(id)) target.delete(id)
    else target.add(id)
    return { nodes, edges }
  }

  if (modifiers.additive) {
    target.add(id)
    return { nodes, edges }
  }

  // Keep an existing multi-selection intact when pressing one of its members,
  // so the ensuing pointer movement can drag the complete selection.
  if (target.has(id)) return { nodes, edges }
  return kind === 'node'
    ? { nodes: new Set([id]), edges: new Set() }
    : { nodes: new Set(), edges: new Set([id]) }
}

export function selectableObjectsOnLayer(board: BoardDocument, layerIndex: number): CanvasObjectSelection {
  const nodes = Object.values(board.nodes)
    .filter((node) => !node.hidden && node.layer_index === layerIndex && !isCanvasLayerHidden(board, node.layer_index))
    .map((node) => node.id)
  const edges = Object.values(board.edges)
    .filter((edge) => canvasEdgeLayer(board, edge) === layerIndex && !isCanvasEdgeHidden(board, edge))
    .map((edge) => edge.id)
  return { nodes: new Set(nodes), edges: new Set(edges) }
}
