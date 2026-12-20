import type { BoardDocument, CanvasEdge, CanvasNode, ID } from '../../types'
import { isModelObjectPlacement } from '../relationships'
import { isVisualGroup } from '../visualGroups'
import type { SelectionState } from './store'

const CLIPBOARD_MAGIC = '__costruct_canvas_clipboard'
const CLIPBOARD_VERSION = 1

const MANAGED_NODE_TYPES = new Set([
  'timeline',
  'bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnTask', 'bpmnStartEvent',
  'bpmnIntermediateEvent', 'bpmnEndEvent', 'bpmnGateway', 'bpmnDataObject',
  'bpmnDataInput', 'bpmnDataOutput', 'bpmnAnnotation',
  'dbmlDatabase', 'dbmlTable',
])

export interface CanvasClipboardNode {
  sourceId: ID
  relX: number
  relY: number
  node: CanvasNode
}

export interface CanvasClipboardEnvelope {
  [CLIPBOARD_MAGIC]: true
  version: number
  projectId: ID
  copiedAt: string
  nodes: CanvasClipboardNode[]
  edges: CanvasEdge[]
}

export interface DuplicatedModelObject {
  id: ID
  name: string
}

let fallbackClipboard: CanvasClipboardEnvelope | null = null

export function isClipboardNodeCopyable(node: CanvasNode): boolean {
  return !MANAGED_NODE_TYPES.has(node.node_type) && !isVisualGroup(node)
}

function descendantIds(board: BoardDocument, roots: Set<ID>): Set<ID> {
  const result = new Set(roots)
  const queue = [...roots]
  while (queue.length) {
    const parentId = queue.shift()!
    for (const node of Object.values(board.nodes)) {
      if (node.parent_node_id !== parentId || result.has(node.id) || !isClipboardNodeCopyable(node)) continue
      result.add(node.id)
      queue.push(node.id)
    }
  }
  return result
}

export function buildCanvasClipboardEnvelope(
  board: BoardDocument,
  selection: SelectionState,
  projectId: ID,
): CanvasClipboardEnvelope | null {
  const selectedIds = new Set([...selection.nodes].filter((id) => {
    const node = board.nodes[id]
    return Boolean(node && isClipboardNodeCopyable(node))
  }))
  if (!selectedIds.size) return null

  const copiedIds = descendantIds(board, selectedIds)
  const copiedNodes = Object.values(board.nodes).filter((node) => copiedIds.has(node.id))
  const minX = Math.min(...copiedNodes.map((node) => node.x))
  const minY = Math.min(...copiedNodes.map((node) => node.y))
  const edges = Object.values(board.edges)
    .filter((edge) => Boolean(edge.source_node_id && edge.target_node_id && copiedIds.has(edge.source_node_id) && copiedIds.has(edge.target_node_id)))
    .map((edge) => structuredClone(edge))

  return {
    [CLIPBOARD_MAGIC]: true,
    version: CLIPBOARD_VERSION,
    projectId,
    copiedAt: new Date().toISOString(),
    nodes: copiedNodes.map((node) => ({
      sourceId: node.id,
      relX: node.x - minX,
      relY: node.y - minY,
      node: structuredClone(node),
    })),
    edges,
  }
}

export function validateCanvasClipboardEnvelope(value: unknown): CanvasClipboardEnvelope | null {
  if (!value || typeof value !== 'object') return null
  const candidate = value as Partial<CanvasClipboardEnvelope> & Record<string, unknown>
  if (candidate[CLIPBOARD_MAGIC] !== true || candidate.version !== CLIPBOARD_VERSION) return null
  if (typeof candidate.projectId !== 'string' || !Array.isArray(candidate.nodes) || !candidate.nodes.length || !Array.isArray(candidate.edges)) return null
  if (candidate.nodes.some((entry) => !entry || typeof entry !== 'object' || typeof entry.sourceId !== 'string' || !entry.node || isVisualGroup(entry.node))) return null
  return candidate as CanvasClipboardEnvelope
}

export function peekCanvasClipboard(): CanvasClipboardEnvelope | null {
  return validateCanvasClipboardEnvelope(fallbackClipboard)
}

export async function writeCanvasClipboard(envelope: CanvasClipboardEnvelope): Promise<void> {
  fallbackClipboard = envelope
  try {
    await navigator.clipboard?.writeText?.(JSON.stringify(envelope))
  } catch {
    // Same-tab copy/paste still works through the in-memory fallback.
  }
}

export async function readCanvasClipboard(): Promise<CanvasClipboardEnvelope | null> {
  try {
    const text = await navigator.clipboard?.readText?.()
    if (text) {
      const parsed = validateCanvasClipboardEnvelope(JSON.parse(text))
      if (parsed) {
        fallbackClipboard = parsed
        return parsed
      }
    }
  } catch {
    // Clipboard permission can be unavailable in iframes or non-secure contexts.
  }
  return peekCanvasClipboard()
}

function isReusableItemReference(node: CanvasNode): boolean {
  return isModelObjectPlacement(node) && node.payload.modelObjectReference === true
}

function isOrdinaryItemReference(node: CanvasNode): boolean {
  if (!isReusableItemReference(node)) return false
  return node.payload.modelObjectType === 'item'
}

export function modelObjectIdsForNewItemPaste(envelope: CanvasClipboardEnvelope): ID[] {
  const referenced = envelope.nodes.map((entry) => entry.node).filter(isReusableItemReference)
  if (!referenced.length || referenced.some((node) => !isOrdinaryItemReference(node))) return []
  return [...new Set(referenced.map((node) => node.model_object_id!))]
}

function remapNodeIds<T>(value: T, ids: Map<ID, ID>): T {
  if (typeof value === 'string') return (ids.get(value) || value) as T
  if (Array.isArray(value)) return value.map((item) => remapNodeIds(item, ids)) as T
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, remapNodeIds(item, ids)])) as T
}

export function rehydrateCanvasClipboard(
  envelope: CanvasClipboardEnvelope,
  options: {
    board: BoardDocument
    point: { x: number; y: number }
    activeLayer: number
    duplicatedModelObjects?: Record<ID, DuplicatedModelObject>
  },
): { nodes: CanvasNode[]; edges: CanvasEdge[] } {
  const idMap = new Map(envelope.nodes.map((entry) => [entry.sourceId, crypto.randomUUID()]))
  const copiedLayers = envelope.nodes.map((entry) => entry.node.layer_index)
  const baseLayer = copiedLayers.length ? Math.min(...copiedLayers) : options.activeLayer
  const maxLayer = Math.max(0, options.board.layers.length - 1)
  const firstSortOrder = options.board.order.length
  const duplicated = options.duplicatedModelObjects || {}

  const nodes = envelope.nodes.map((entry, index) => {
    const source = entry.node
    const node = remapNodeIds(structuredClone(source), idMap)
    const duplicatedObject = source.model_object_id ? duplicated[source.model_object_id] : undefined
    node.id = idMap.get(entry.sourceId)!
    node.board_id = options.board.id
    node.x = Math.round(options.point.x + entry.relX)
    node.y = Math.round(options.point.y + entry.relY)
    node.layer_index = Math.max(0, Math.min(maxLayer, options.activeLayer + source.layer_index - baseLayer))
    node.parent_node_id = source.parent_node_id && idMap.has(source.parent_node_id) ? idMap.get(source.parent_node_id)! : null
    if (!node.parent_node_id && node.payload.parentRelation === 'visual_attachment') delete node.payload.parentRelation
    node.sort_order = firstSortOrder + index
    node.revision = 0
    if (duplicatedObject) {
      node.model_object_id = duplicatedObject.id
      node.label = { ...node.label, text: duplicatedObject.name }
    } else if (!isReusableItemReference(source)) {
      delete node.model_object_id
    }
    return node
  })

  const edges = envelope.edges.map((source, index) => {
    const edge = remapNodeIds(structuredClone(source), idMap)
    edge.id = crypto.randomUUID()
    edge.board_id = options.board.id
    edge.source_node_id = source.source_node_id ? idMap.get(source.source_node_id) || null : null
    edge.target_node_id = source.target_node_id ? idMap.get(source.target_node_id) || null : null
    edge.sort_order = firstSortOrder + nodes.length + index
    edge.revision = 0
    delete edge.model_object_id
    return edge
  })
  return { nodes, edges }
}
