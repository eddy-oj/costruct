import { laneAdoptionReason } from './bpmnLaneSelection'
export { laneAdoptionReason, selectedPoolLanes } from './bpmnLaneSelection'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { bpmnPoolForNode, bpmnProcessForNode, calculateBpmnLanePlacement, calculateBpmnStructuralLayout, makeBpmnNode, nodeDescendants, BPMN_LANE_START_Y } from './bpmn'
import { bpmnFlowKind } from './bpmnNotation'
import { movedConnectorPatches } from './spaceGeometry'
import { protectedNodeReason } from './canvasProtection'

export interface PoolCreationPlan {
  pool: CanvasNode
  nodes: Record<string, Partial<CanvasNode>>
  edges: Record<string, Partial<CanvasEdge>>
  laneIds: string[]
}
export function planPoolCreation(board: BoardDocument, processId: string, name: string, laneIds: string[], readOnly: ReadonlySet<string> = new Set(), poolId: string = crypto.randomUUID(), canonical = false): PoolCreationPlan {
  const process = board.nodes[processId]
  if (!process || process.node_type !== 'bpmnContainer' || protectedNodeReason(board, process, process.layer_index, readOnly)) throw new Error('This process cannot be changed.')
  const selectedIds = new Set(laneIds)
  const lanes = [...selectedIds].map(id => board.nodes[id]).filter(lane => {
    if (!lane) return true
    let parent = lane.parent_node_id ? board.nodes[lane.parent_node_id] : undefined
    const visited = new Set<string>()
    while (parent && !visited.has(parent.id)) {
      if (selectedIds.has(parent.id)) return false
      visited.add(parent.id)
      parent = parent.parent_node_id ? board.nodes[parent.parent_node_id] : undefined
    }
    return true
  }).sort((a,b) => (a?.y || 0)-(b?.y || 0) || (a?.x || 0)-(b?.x || 0))
  for (const lane of lanes) {
    if (!lane || lane.node_type !== 'bpmnLane' || bpmnProcessForNode(board, lane)?.id !== processId) throw new Error('Choose lanes from this process.')
    const reason = laneAdoptionReason(board, lane, readOnly)
    if (reason) throw new Error(`${lane.label.text || 'Lane'}: ${reason}.`)
  }
  const pool = makeBpmnNode({ id:poolId, boardId:board.id, kind:'bpmnPool', label:name, x:process.x+24, y:process.y+BPMN_LANE_START_Y, parentId:processId, processId, layerIndex:process.layer_index, sortOrder: lanes.length ? Math.min(...lanes.map(l => l.sort_order)) : board.order.length })
  pool.width = Math.max(400, process.width-48)
  pool.height = Math.max(pool.height, BPMN_LANE_START_Y + lanes.reduce((height, lane) => height + Math.max(lane.height, ...nodeDescendants(board,lane.id).map(n => n.y+n.height-lane.y+12)) + (canonical ? 0 : 16), 0))
  const working = structuredClone(board)
  // A pool adds another inset around adopted lanes. Grow the process first
  // so neither lane widths nor their existing contents have to be squeezed.
  working.nodes[processId].width = Math.max(process.width, ...lanes.map(l => Math.max(l.width, ...nodeDescendants(board,l.id).map(n => n.x+n.width-l.x+12)) + 80))
  working.nodes[pool.id] = pool
  working.order.push(pool.id)
  // Placement uses sort_order: seed it with the lanes' visible order.
  lanes.forEach((l,i) => { working.nodes[l.id].sort_order = i })
  const patches = lanes.length ? calculateBpmnLanePlacement(working, lanes.map(l=>l.id), pool.id, undefined, true, canonical ? 0 : undefined)?.patches : calculateBpmnStructuralLayout(working, processId, true, canonical ? 0 : undefined)
  if (!patches) throw new Error('These lanes cannot be placed in a pool.')
  for (const [id, patch] of patches) Object.assign(working.nodes[id], patch)
  const nodes: PoolCreationPlan['nodes'] = {}
  for (const [id, n] of Object.entries(working.nodes)) {
    const old = board.nodes[id]
    if (!old || JSON.stringify(old) === JSON.stringify(n)) continue
    if (protectedNodeReason(board, old, process.layer_index, readOnly)) throw new Error(`${old.label.text || 'An element'} is protected and would need to move.`)
    nodes[id] = n
  }
  const geometry = Object.fromEntries(Object.keys(nodes).map(id => [id, working.nodes[id]]))
  const edges = movedConnectorPatches(board, geometry)
  for (const edge of Object.values(board.edges)) {
    if (bpmnFlowKind(edge) !== 'sequence' || !edge.source_node_id || !edge.target_node_id) continue
    const source = working.nodes[edge.source_node_id], target = working.nodes[edge.target_node_id]
    if (!source || !target || bpmnProcessForNode(working, source)?.id !== processId) continue
    if ((bpmnPoolForNode(working, source)?.id || processId) === (bpmnPoolForNode(working, target)?.id || processId)) continue
    const incompatible = Object.entries(edge.style).some(([key,value]) => /condition|default|immediate/i.test(key) && value !== false && value != null && value !== '')
      || Object.entries(source.payload).some(([key,value]) => /default/i.test(key) && (value === edge.id || value === edge.style.bpmnSemanticKey))
    if (incompatible) throw new Error(`Connector “${edge.label || edge.id}” has sequence-only properties. Remove or reassign them before moving these lanes.`)
    if (edge.style.locked) throw new Error(`Connector “${edge.label || edge.id}” is locked.`)
    edges[edge.id] = { ...edges[edge.id], style:{ ...edge.style, bpmnFlowKind:'message' } }
  }
  return { pool:working.nodes[pool.id], nodes, edges, laneIds:lanes.map(l=>l.id) }
}
