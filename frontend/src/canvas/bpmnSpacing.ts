import type { BoardDocument, CanvasNode, ID } from '../types'
import { BPMN_EVENT_LABEL_WIDTH, BPMN_LANE_CONTENT_LEFT_INSET, bpmnNodeUsesExternalLabel, isBpmnStructuralNode, nodeDescendants } from './bpmn'

export const BPMN_CONTENT_CLEARANCE = 12
export const BPMN_HEADING_HEIGHT = 48

/** Diagram-space bounds, including the external nameplate (never the camera). */
export function bpmnContentBounds(node: CanvasNode) {
  const font = node.label.fontSize || 16
  const external = bpmnNodeUsesExternalLabel(node) && Boolean(node.label.text)
  const wrapWidth = BPMN_EVENT_LABEL_WIDTH
  const textWidth = external ? Math.min(wrapWidth, Math.max(...(node.label.text || '').split('\n').map((line) => line.length * font * .62))) : 0
  const width = Math.max(node.width, textWidth)
  const lines = external ? (node.label.text || '').split('\n').reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length * font * .62 / wrapWidth)), 0) : 0
  return { x: node.x + (node.width - width) / 2, y: node.y, width, height: node.height + (external ? 8 + lines * font * 1.2 : 0) }
}

export interface BpmnSpacingFinding {
  code: 'lane_header_collision' | 'container_heading_collision'
  severity: 'warning'
  nodeId: ID
  containerId: ID
  message: string
  dx: number
  dy: number
}

export function bpmnSpacingFindings(board: BoardDocument, processId: ID): BpmnSpacingFinding[] {
  const members = new Set([processId, ...nodeDescendants(board, processId).map((node) => node.id)])
  return Object.values(board.nodes).flatMap((node): BpmnSpacingFinding[] => {
    const parent = node.parent_node_id ? board.nodes[node.parent_node_id] : undefined
    // A Group frames work across lanes and may span container headers.
    if (!members.has(node.id) || !parent || node.node_type === 'bpmnGroup' || !isBpmnStructuralNode(parent) || (parent.node_type === 'bpmnLane' && isBpmnStructuralNode(node))) return []
    const bounds = bpmnContentBounds(node)
    const lane = parent.node_type === 'bpmnLane'
    const headerRight = parent.x + BPMN_LANE_CONTENT_LEFT_INSET
    const dx = lane && bounds.x < headerRight - .01 ? headerRight + BPMN_CONTENT_CLEARANCE - bounds.x : 0
    const dy = lane ? 0 : Math.max(0, parent.y + BPMN_HEADING_HEIGHT - bounds.y)
    if (dx < .01 && dy < .01) return []
    return [{ code: lane ? 'lane_header_collision' : 'container_heading_collision', severity: 'warning', nodeId: node.id, containerId: parent.id, dx, dy,
      message: `${node.label.text || 'BPMN content'} overlaps the reserved header space in ${parent.label.text || 'its container'}.` }]
  })
}

/** Stable across camera changes, translations and unrelated board revisions. */
export function bpmnSpacingFingerprint(findings: BpmnSpacingFinding[]) {
  return JSON.stringify(findings.map(({ code, nodeId, containerId, dx, dy }) => [code, containerId, nodeId, Math.round(dx * 100), Math.round(dy * 100)]).sort())
}

export function calculateBpmnSpacingRepair(board: BoardDocument, processId: ID, includeLocked = false) {
  if (!bpmnSpacingFindings(board, processId).length) return { patches: new Map<ID, Partial<CanvasNode>>(), blockedIds: [] as ID[], findings: [] as BpmnSpacingFinding[] }
  const working: BoardDocument = { ...board, nodes: Object.fromEntries(Object.entries(board.nodes).map(([id, node]) => [id, { ...node }])) }
  const members = [working.nodes[processId], ...nodeDescendants(working, processId)].filter(Boolean)
  const containers = members.filter(isBpmnStructuralNode)
  const blockedIds = new Set<ID>()
  // Parents first: all descendants move once with their owning content band.
  for (const container of containers) {
    const findings = bpmnSpacingFindings(working, processId).filter((finding) => finding.containerId === container.id)
    const dx = Math.max(0, ...findings.map((finding) => finding.dx))
    const dy = Math.max(0, ...findings.map((finding) => finding.dy))
    if (!dx && !dy) continue
    const descendants = nodeDescendants(working, container.id)
    const locked = [container, ...descendants].filter((node) => node.locked)
    if (!includeLocked && locked.length) { locked.forEach((node) => blockedIds.add(node.id)); continue }
    // A lane header is structural chrome, so create its clearance by extending
    // the lane to the left. Moving every flow node to the right invalidates
    // carefully authored cross-lane routes in otherwise valid BPMN diagrams.
    const contentDx = container.node_type === 'bpmnLane' ? 0 : dx
    if (container.node_type === 'bpmnLane' && dx) {
      container.x -= dx
      container.width += dx
    }
    for (const node of descendants) { node.x += contentDx; node.y += dy }
    container.width += contentDx
    container.height += dy
  }
  // Grow ancestors bottom-up, retaining lane heights and sibling positions.
  for (const container of [...containers].reverse()) {
    if (container.locked && !includeLocked) continue
    const children = Object.values(working.nodes).filter((node) => node.parent_node_id === container.id)
    const lanes = children.filter((node) => node.node_type === 'bpmnLane')
    const left = Math.min(...lanes.map((node) => node.x))
    const right = Math.max(...lanes.map((node) => node.x + node.width))
    for (const lane of lanes) {
      if (lane.locked && !includeLocked && (lane.x !== left || lane.x + lane.width < right)) blockedIds.add(lane.id)
      else { lane.x = left; lane.width = right - left }
    }
    const childLeft = Math.min(...children.map((node) => node.x))
    if (children.length && childLeft < container.x) {
      container.width += container.x - childLeft
      container.x = childLeft
    }
    container.width = Math.max(container.width, ...children.map((node) => { const b = bpmnContentBounds(node); return b.x + b.width + 16 - container.x }))
    // Only vertical insertions require growth here; external label heights are
    // accounted for by auto layout without expanding a lane over its sibling.
    container.height = Math.max(container.height, ...children.filter(isBpmnStructuralNode).map((node) => node.y + node.height + 16 - container.y))
  }
  const patches = new Map<ID, Partial<CanvasNode>>()
  for (const node of members) {
    const before = board.nodes[node.id]
    if (['x', 'y', 'width', 'height'].some((key) => before[key as keyof CanvasNode] !== node[key as keyof CanvasNode]))
      patches.set(node.id, { x: node.x, y: node.y, width: node.width, height: node.height })
  }
  return { patches: blockedIds.size ? new Map<ID, Partial<CanvasNode>>() : patches, blockedIds: [...blockedIds], findings: bpmnSpacingFindings(working, processId) }
}
