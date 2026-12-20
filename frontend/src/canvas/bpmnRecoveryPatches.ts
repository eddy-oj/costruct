import { jsonEqual } from './jsonEqual'
import type { BoardDocument, BpmnNormativeMutationRequest, CanvasNode, CanvasEdge } from '../types'

export interface BpmnRecoveryPath { path: string[]; present: boolean; value?: unknown }
export interface BpmnRecoveryChange {
  entity: 'node' | 'edge'; id: string; modelObjectId?: string | null; paths: BpmnRecoveryPath[]
}
const nodePaths = new Set(['x', 'y', 'width', 'height', 'parent_node_id', 'node_type', 'payload.bpmn_lane_id',
  'payload.bpmn_attached_to_key', 'payload.bpmn_cancel_activity', 'payload.bpmn_kind', 'payload.bpmn_event_behavior'])
const edgePaths = new Set(['waypoints', 'routing', 'source_node_id', 'target_node_id', 'label', 'style.manualRoute',
  'source.port', 'source.offset', 'source.x', 'source.y', 'target.port', 'target.offset', 'target.x', 'target.y'])
export function validBpmnRecoveryChange(value: BpmnRecoveryChange) {
  return Boolean(value && ['node', 'edge'].includes(value.entity) && typeof value.id === 'string'
    && !['__proto__', 'constructor', 'prototype'].includes(value.id)
    && Array.isArray(value.paths) && value.paths.length && value.paths.every(item => item
      && typeof item.present === 'boolean' && Array.isArray(item.path)
      && (value.entity === 'node' ? nodePaths : edgePaths).has(item.path.join('.'))
      && item.path.every(part => typeof part === 'string' && !part.includes('.'))))
}
export function bpmnRecoveryValue(row: unknown, path: string[]): BpmnRecoveryPath {
  let current = row as Record<string, unknown> | undefined
  for (let i = 0; i < path.length - 1; i++) current = current?.[path[i]] as typeof current
  const present = Boolean(current && Object.hasOwn(current, path.at(-1)!))
  return { path, present, ...(present ? { value: structuredClone(current![path.at(-1)!]) } : {}) }
}
export function applyBpmnRecoveryPath(row: unknown, item: BpmnRecoveryPath) {
  let target = row as Record<string, unknown>
  for (let i = 0; i < item.path.length - 1; i++) {
    const part = item.path[i]
    target[part] = { ...(target[part] as Record<string, unknown> || {}) }
    target = target[part] as Record<string, unknown>
  }
  const field = item.path.at(-1)!
  if (item.present) target[field] = structuredClone(item.value)
  else delete target[field]
}

/** Store only request-owned changes. An unsaved colour/font/label edit made
 * alongside a drag is not part of that geometry request and must survive it. */
export function captureBpmnRecoveryChanges(before: BoardDocument, after: BoardDocument, request: BpmnNormativeMutationRequest): BpmnRecoveryChange[] {
  const masks = new Map<string, { entity: 'node' | 'edge'; id: string; paths: Set<string> }>()
  const add = (entity: 'node' | 'edge', id: string | undefined, paths: string[]) => {
    if (!id) return
    const key = `${entity}:${id}`
    const item = masks.get(key) || { entity, id, paths: new Set<string>() }
    paths.forEach(path => item.paths.add(path)); masks.set(key, item)
  }
  const belongs = (item: CanvasNode) => {
    const seen = new Set<string>()
    let cursor: CanvasNode | undefined = item
    while (cursor && !seen.has(cursor.id)) {
      if (cursor.id === request.process_id || cursor.payload.bpmn_process_container_id === request.process_id) return true
      seen.add(cursor.id); cursor = cursor.parent_node_id ? after.nodes[cursor.parent_node_id] : undefined
    }
    return false
  }
  const nodes = Object.values(after.nodes).filter(belongs)
  const nodeIds = new Set(nodes.map(item => item.id))
  const node = (key: string) => nodes.find(item => item.payload.bpmn_semantic_key === key || item.id === key)
  const edge = (key: string) => Object.values(after.edges).find(item => item.style.bpmn_semantic_key === key
    && nodeIds.has(item.source_node_id || '') && nodeIds.has(item.target_node_id || ''))
  const geometry = ['x', 'y', 'width', 'height', 'parent_node_id', 'payload.bpmn_lane_id']
  const route = ['source.port', 'source.offset', 'source.x', 'source.y', 'target.port', 'target.offset', 'target.x', 'target.y', 'waypoints', 'routing', 'style.manualRoute']
  const addRoute = (op: { semantic_edge_key: string }) => add('edge', edge(op.semantic_edge_key)?.id, route)
  for (const op of request.operations) {
    if (op.kind === 'move_di_shape' || op.kind === 'detach_boundary_event') {
      const selected = node(op.semantic_node_key)
      add('node', selected?.id, op.kind === 'detach_boundary_event' ? [...geometry, 'node_type', 'payload.bpmn_attached_to_key', 'payload.bpmn_cancel_activity', 'payload.bpmn_kind', 'payload.bpmn_event_behavior'] : geometry)
      if (op.kind === 'move_di_shape') {
        for (const item of nodes) if (item.payload.bpmn_attached_to_key === op.semantic_node_key) add('node', item.id, geometry)
        const moved = new Set([selected?.id, ...nodes.filter(item => item.payload.bpmn_attached_to_key === op.semantic_node_key).map(item => item.id)])
        for (const item of Object.values(after.edges)) if (moved.has(item.source_node_id || '') || moved.has(item.target_node_id || '')) {
          add('edge', item.id, ['waypoints', 'source.x', 'source.y', 'target.x', 'target.y'])
        }
        op.edge_routes?.forEach(addRoute)
      }
    } else if (op.kind === 'set_di_edge_route' || op.kind === 'rewire_flow') {
      add('edge', edge(op.semantic_edge_key)?.id, op.kind === 'rewire_flow' ? [...route, 'source_node_id', 'target_node_id'] : route)
    } else if (op.kind === 'edit_flow_label') add('edge', edge(op.semantic_edge_key)?.id, ['label'])
    else if (op.kind === 'translate_di_aggregate') {
      const root = node(op.semantic_root_key)
      if (!root) continue
      const ids = new Set([root.id])
      let added = true
      while (added) {
        added = false
        for (const item of nodes) if (item.parent_node_id && ids.has(item.parent_node_id) && !ids.has(item.id)) { ids.add(item.id); added = true }
      }
      ids.forEach(id => add('node', id, ['x', 'y']))
      for (const item of Object.values(after.edges)) if (ids.has(item.source_node_id || '') && ids.has(item.target_node_id || '')) {
        add('edge', item.id, ['waypoints', 'source.x', 'source.y', 'target.x', 'target.y'])
      }
    }
  }
  return [...masks.values()].flatMap(mask => {
    const section = mask.entity === 'node' ? 'nodes' : 'edges'
    const first = before[section][mask.id], last = after[section][mask.id]
    if (!first || !last) return []
    const paths = [...mask.paths].flatMap(value => {
      const path = value.split('.'), old = bpmnRecoveryValue(first, path), next = bpmnRecoveryValue(last, path)
      return jsonEqual(old, next) ? [] : [next]
    })
    return paths.length ? [{ entity: mask.entity, id: mask.id, modelObjectId: first.model_object_id, paths }] : []
  })
}

/** Reopening must preserve a pending request's local Undo even when it has
 * returned all the way to the pre-request value (an ordinary diff is empty). */
export function restorePendingBpmnChanges(restored: BoardDocument, current: BoardDocument, changes: BpmnRecoveryChange[]) {
  for (const change of changes) {
    if (!validBpmnRecoveryChange(change)) continue
    const section = change.entity === 'node' ? 'nodes' : 'edges'
    if (!Object.hasOwn(current[section], change.id)) { delete restored[section][change.id]; continue }
    const target = restored[section][change.id]
    if (!target) continue // A different editor's deletion is never resurrected here.
    for (const item of change.paths) applyBpmnRecoveryPath(target, bpmnRecoveryValue(current[section][change.id], item.path))
  }
  restored.order = restored.order.filter(id => restored.nodes[id] || restored.edges[id])
}

export function applyCapturedBpmnChanges(captured: BoardDocument, changes: BpmnRecoveryChange[], saved: BoardDocument) {
  for (const change of changes) {
    const section = change.entity === 'node' ? 'nodes' : 'edges'
    const target = captured[section][change.id] || saved[section][change.id]
    if (!target) continue
    ;(captured[section] as Record<string, CanvasNode | CanvasEdge>)[change.id] = structuredClone(target)
    for (const item of change.paths) applyBpmnRecoveryPath(captured[section][change.id], item)
  }
}
