import { jsonEqual } from '../jsonEqual'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../../types'

export interface CanvasOperation {
  entity: 'node' | 'edge'
  action: 'create' | 'update' | 'delete'
  id: string
  data?: Record<string, unknown>
}

export interface CanvasObjectPatch {
  set?: Record<string, unknown>
  unset?: string[]
}

const NODE_FIELDS: Array<keyof CanvasNode> = [
  'node_type', 'x', 'y', 'width', 'height', 'style', 'label', 'layer_index', 'lift',
  'parent_node_id', 'source_model_object_id', 'locked', 'hidden', 'payload', 'sort_order',
]
const NODE_CREATE_FIELDS: Array<keyof CanvasNode> = ['model_object_id', ...NODE_FIELDS]
const EDGE_FIELDS: Array<keyof CanvasEdge> = [
  'source_node_id', 'target_node_id', 'source', 'target', 'waypoints', 'routing', 'style',
  'label', 'directed', 'rewirable', 'sort_order',
]

const values = <T extends object>(item: T, fields: Array<keyof T>): Record<string, unknown> =>
  Object.fromEntries(fields.map((field) => [String(field), structuredClone(item[field])]))

function objectPatch(before: unknown, after: unknown): CanvasObjectPatch | null {
  if (!before || !after || typeof before !== 'object' || typeof after !== 'object' || Array.isArray(before) || Array.isArray(after)) return null
  const previous = before as Record<string, unknown>
  const current = after as Record<string, unknown>
  const set = Object.fromEntries(Object.entries(current)
    .filter(([key, value]) => !jsonEqual(previous[key], value))
    .map(([key, value]) => [key, structuredClone(value)]))
  const unset = Object.keys(previous).filter((key) => !(key in current))
  return {
    ...(Object.keys(set).length ? { set } : {}),
    ...(unset.length ? { unset } : {}),
  }
}

export function applyCanvasObjectPatch(current: unknown, patch: CanvasObjectPatch): Record<string, unknown> {
  const value = current && typeof current === 'object' && !Array.isArray(current)
    ? structuredClone(current as Record<string, unknown>)
    : {}
  Object.assign(value, structuredClone(patch.set || {}))
  for (const key of patch.unset || []) delete value[key]
  return value
}

const changedValues = <T extends object>(before: T, after: T, fields: Array<keyof T>, nestedObjectPatches = false): Record<string, unknown> => {
  const changed: Record<string, unknown> = {}
  for (const field of fields) {
    if (jsonEqual(before[field], after[field])) continue
    if (nestedObjectPatches && (field === 'payload' || field === 'style')) {
      const patch = objectPatch(before[field], after[field])
      if (patch) {
        changed[`${String(field)}_patch`] = patch
        continue
      }
    }
    changed[String(field)] = structuredClone(after[field])
  }
  return changed
}

export function diffBoards(before: BoardDocument, after: BoardDocument): CanvasOperation[] {
  const nodeCreates: CanvasOperation[] = []
  const nodeUpdates: CanvasOperation[] = []
  const nodeDeletes: CanvasOperation[] = []
  const edgeCreatesAndUpdates: CanvasOperation[] = []
  const edgeDeletes: CanvasOperation[] = []
  for (const [id, node] of Object.entries(after.nodes)) {
    if (!before.nodes[id]) nodeCreates.push({ entity: 'node', action: 'create', id, data: values(node, NODE_CREATE_FIELDS) })
    else {
      const data = changedValues(before.nodes[id], node, NODE_FIELDS, node.node_type === 'dbmlDatabase')
      if ((before.nodes[id].model_object_id || null) !== (node.model_object_id || null)) {
        data.model_object_id = node.model_object_id || null
      }
      if (!Object.keys(data).length) continue
      nodeUpdates.push({
        entity: 'node', action: 'update', id,
        data,
      })
    }
  }
  for (const id of Object.keys(before.nodes)) {
    if (!after.nodes[id]) nodeDeletes.push({ entity: 'node', action: 'delete', id })
  }
  for (const [id, edge] of Object.entries(after.edges)) {
    if (!before.edges[id]) edgeCreatesAndUpdates.push({ entity: 'edge', action: 'create', id, data: values(edge, EDGE_FIELDS) })
    else {
      const data = changedValues(before.edges[id], edge, EDGE_FIELDS)
      if (Object.keys(data).length) edgeCreatesAndUpdates.push({ entity: 'edge', action: 'update', id, data })
    }
  }
  for (const id of Object.keys(before.edges)) {
    if (!after.edges[id]) edgeDeletes.push({ entity: 'edge', action: 'delete', id })
  }

  // The API applies operations in order and may autoflush between them. Create
  // containers before any new descendants or existing nodes are reparented,
  // then remove edges and descendants before their parent containers.
  const orderedNodeCreates: CanvasOperation[] = []
  const pendingCreates = new Map(nodeCreates.map((operation) => [operation.id, operation]))
  while (pendingCreates.size) {
    const ready = [...pendingCreates.values()].filter((operation) => {
      const parentId = after.nodes[operation.id]?.parent_node_id
      return !parentId || !pendingCreates.has(parentId)
    })
    const batch = ready.length ? ready : [...pendingCreates.values()]
    batch.forEach((operation) => {
      orderedNodeCreates.push(operation)
      pendingCreates.delete(operation.id)
    })
  }
  const nodeDepth = (id: string) => {
    let depth = 0
    let parentId = before.nodes[id]?.parent_node_id
    const seen = new Set<string>([id])
    while (parentId && !seen.has(parentId)) {
      seen.add(parentId)
      depth += 1
      parentId = before.nodes[parentId]?.parent_node_id || null
    }
    return depth
  }
  nodeDeletes.sort((left, right) => nodeDepth(right.id) - nodeDepth(left.id))
  return [...orderedNodeCreates, ...nodeUpdates, ...edgeCreatesAndUpdates, ...edgeDeletes, ...nodeDeletes]
}
