import type { BoardDocument, CanvasEdge, CanvasNode, ID, ModelObject } from '../types'
import { createModelObjectReferenceNode } from '../modelObjectReference'

export const ORG_CHART_ROLE_WIDTH = 168
export const ORG_CHART_ROLE_HEIGHT = 92
const COLUMN_GAP = 56
const ROW_GAP = 72
const HEADER_HEIGHT = 72
const PADDING = 48

type OrgChartContainerNode = CanvasNode & { payload: Record<string, unknown> & { orgChart: true } }
type OrgChartRoleNode = CanvasNode & { payload: Record<string, unknown> & { orgChartRole: true } }

export const isOrgChartContainer = (node: CanvasNode | undefined | null): node is OrgChartContainerNode => Boolean(node?.payload.orgChart === true)
export const isOrgChartRole = (node: CanvasNode | undefined | null): node is OrgChartRoleNode => Boolean(node?.payload.orgChartRole === true)
export const isOrgChartReportingEdge = (edge: CanvasEdge) => edge.style.orgChartReporting === true

export interface OrgChartReportingPolicyResult {
  allowed: boolean
  reason?: string
}

export function orgChartContainerForNode(board: BoardDocument, node: CanvasNode | undefined | null) {
  if (!node) return null
  if (isOrgChartContainer(node)) return node
  const configured = String(node.payload.orgChartId || '')
  if (configured && isOrgChartContainer(board.nodes[configured])) return board.nodes[configured]
  let parentId = node.parent_node_id
  const seen = new Set<ID>()
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId)
    const parent = board.nodes[parentId]
    if (!parent) return null
    if (isOrgChartContainer(parent)) return parent
    parentId = parent.parent_node_id
  }
  return null
}

/** Keep reporting lines above their chart background but below role cards. */
export function orgChartReportingPaintOrder(board: BoardDocument, leftId: ID, rightId: ID): number {
  const leftEdge = board.edges[leftId]
  const rightEdge = board.edges[rightId]
  const edge = leftEdge || rightEdge
  const node = board.nodes[leftId] || board.nodes[rightId]
  if (!edge || !node || !isOrgChartReportingEdge(edge)) return 0
  const sourceChart = edge.source_node_id ? orgChartContainerForNode(board, board.nodes[edge.source_node_id]) : null
  const targetChart = edge.target_node_id ? orgChartContainerForNode(board, board.nodes[edge.target_node_id]) : null
  if (!sourceChart || sourceChart.id !== targetChart?.id || node.id !== sourceChart.id) return 0
  return leftEdge ? 1 : -1
}

export function orgChartReportingPolicy(
  board: BoardDocument,
  sourceId: ID | null | undefined,
  targetId: ID | null | undefined,
  ignoredEdgeId?: ID,
): OrgChartReportingPolicyResult {
  if (!sourceId || !targetId) return { allowed: false, reason: 'Reporting lines must connect two roles.' }
  const source = board.nodes[sourceId]
  const target = board.nodes[targetId]
  if (!isOrgChartRole(source) || !isOrgChartRole(target)) {
    return { allowed: false, reason: 'Reporting lines can only connect organisation-chart roles.' }
  }
  const sourceChart = orgChartContainerForNode(board, source)
  const targetChart = orgChartContainerForNode(board, target)
  if (!sourceChart || !targetChart || sourceChart.id !== targetChart.id) {
    return { allowed: false, reason: 'Both roles must belong to the same organisation chart.' }
  }
  if (sourceId === targetId) return { allowed: false, reason: 'A role cannot report to itself.' }

  const chartEdges = Object.values(board.edges).filter((edge) => {
    if (edge.id === ignoredEdgeId || !isOrgChartReportingEdge(edge) || !edge.source_node_id || !edge.target_node_id) return false
    const edgeSource = board.nodes[edge.source_node_id]
    const edgeTarget = board.nodes[edge.target_node_id]
    return orgChartContainerForNode(board, edgeSource)?.id === sourceChart.id
      && orgChartContainerForNode(board, edgeTarget)?.id === sourceChart.id
  })
  if (chartEdges.some((edge) => edge.source_node_id === sourceId && edge.target_node_id === targetId)) {
    return { allowed: false, reason: 'That reporting line already exists.' }
  }
  if (chartEdges.some((edge) => edge.target_node_id === targetId)) {
    return { allowed: false, reason: 'A role may have only one direct manager.' }
  }

  const outgoing = new Map<ID, ID[]>()
  for (const edge of chartEdges) {
    outgoing.set(edge.source_node_id!, [...(outgoing.get(edge.source_node_id!) || []), edge.target_node_id!])
  }
  outgoing.set(sourceId, [...(outgoing.get(sourceId) || []), targetId])
  const pending = [targetId]
  const seen = new Set<ID>()
  while (pending.length) {
    const current = pending.pop()!
    if (current === sourceId) return { allowed: false, reason: 'That reporting line would create a cycle.' }
    if (seen.has(current)) continue
    seen.add(current)
    pending.push(...(outgoing.get(current) || []))
  }
  return { allowed: true }
}

function chartRoles(board: BoardDocument, containerId: ID) {
  return Object.values(board.nodes).filter((node) => isOrgChartRole(node) && String(node.payload.orgChartId || '') === containerId)
}

/** Carry lightweight visual annotations with chart nodes moved by managed layout. */
export function orgChartLayoutPatchesWithAttachments(
  board: BoardDocument,
  patches: ReadonlyMap<ID, Partial<CanvasNode>>,
): Map<ID, Partial<CanvasNode>> {
  const result = new Map<ID, Partial<CanvasNode>>(patches)
  const attachmentChildren = new Map<ID, CanvasNode[]>()
  for (const node of Object.values(board.nodes)) {
    if (!node.parent_node_id || node.payload.parentRelation !== 'visual_attachment') continue
    const children = attachmentChildren.get(node.parent_node_id)
    if (children) children.push(node)
    else attachmentChildren.set(node.parent_node_id, [node])
  }
  for (const [nodeId, patch] of patches) {
    const node = board.nodes[nodeId]
    if (!node) continue
    const nextX = typeof patch.x === 'number' ? patch.x : node.x
    const nextY = typeof patch.y === 'number' ? patch.y : node.y
    const dx = nextX - node.x
    const dy = nextY - node.y
    if (!dx && !dy) continue
    const pending = [...(attachmentChildren.get(nodeId) || [])]
    const seen = new Set<ID>()
    while (pending.length) {
      const child = pending.pop()!
      if (seen.has(child.id)) continue
      seen.add(child.id)
      if (!patches.has(child.id)) result.set(child.id, { x: child.x + dx, y: child.y + dy })
      pending.push(...(attachmentChildren.get(child.id) || []))
    }
  }
  return result
}

export function calculateOrgChartLayout(board: BoardDocument, containerId: ID) {
  const container = board.nodes[containerId]
  if (!isOrgChartContainer(container)) return null
  const roles = chartRoles(board, container.id).sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
  if (!roles.length) return null
  const roleIds = new Set(roles.map((role) => role.id))
  const outgoing = new Map<ID, ID[]>()
  const indegree = new Map(roles.map((role) => [role.id, 0]))
  for (const edge of Object.values(board.edges)) {
    if (!isOrgChartReportingEdge(edge) || !edge.source_node_id || !edge.target_node_id || !roleIds.has(edge.source_node_id) || !roleIds.has(edge.target_node_id)) continue
    outgoing.set(edge.source_node_id, [...(outgoing.get(edge.source_node_id) || []), edge.target_node_id])
    indegree.set(edge.target_node_id, (indegree.get(edge.target_node_id) || 0) + 1)
  }
  const rank = new Map<ID, number>()
  const queue = roles.filter((role) => indegree.get(role.id) === 0).map((role) => role.id)
  for (const id of queue) rank.set(id, 0)
  for (let cursor = 0; cursor < queue.length; cursor += 1) {
    const sourceId = queue[cursor]
    for (const targetId of (outgoing.get(sourceId) || []).sort()) {
      rank.set(targetId, Math.max(rank.get(targetId) || 0, (rank.get(sourceId) || 0) + 1))
      indegree.set(targetId, (indegree.get(targetId) || 0) - 1)
      if (indegree.get(targetId) === 0) queue.push(targetId)
    }
  }
  const unresolved = roles.filter((role) => !rank.has(role.id))
  const fallbackRank = rank.size ? Math.max(...rank.values()) + 1 : 0
  unresolved.forEach((role) => rank.set(role.id, fallbackRank))
  const rows = new Map<number, CanvasNode[]>()
  for (const role of roles) rows.set(rank.get(role.id) || 0, [...(rows.get(rank.get(role.id) || 0) || []), role])
  const widestCount = Math.max(...[...rows.values()].map((row) => row.length))
  const width = Math.max(760, PADDING * 2 + widestCount * ORG_CHART_ROLE_WIDTH + Math.max(0, widestCount - 1) * COLUMN_GAP)
  const height = Math.max(360, HEADER_HEIGHT + PADDING * 2 + rows.size * ORG_CHART_ROLE_HEIGHT + Math.max(0, rows.size - 1) * ROW_GAP)
  const patches = new Map<ID, Partial<CanvasNode>>([[container.id, { width, height }]])
  for (const [rowRank, row] of [...rows.entries()].sort(([left], [right]) => left - right)) {
    const rowWidth = row.length * ORG_CHART_ROLE_WIDTH + Math.max(0, row.length - 1) * COLUMN_GAP
    const startX = container.x + (width - rowWidth) / 2
    row.forEach((role, index) => patches.set(role.id, {
      x: startX + index * (ORG_CHART_ROLE_WIDTH + COLUMN_GAP),
      y: container.y + HEADER_HEIGHT + PADDING + rowRank * (ORG_CHART_ROLE_HEIGHT + ROW_GAP),
      width: ORG_CHART_ROLE_WIDTH,
      height: ORG_CHART_ROLE_HEIGHT,
      parent_node_id: container.id,
    }))
  }
  return { patches, roleCount: roles.length, rankCount: rows.size }
}

export function makeOrgChartRoleNode(item: ModelObject, options: {
  boardId: ID
  containerId: ID
  point: { x: number; y: number }
  layerIndex: number
  sortOrder: number
}) {
  const node = createModelObjectReferenceNode(item, {
    boardId: options.boardId,
    point: options.point,
    layerIndex: options.layerIndex,
    sortOrder: options.sortOrder,
  })
  node.width = ORG_CHART_ROLE_WIDTH
  node.height = ORG_CHART_ROLE_HEIGHT
  node.parent_node_id = options.containerId
  node.payload = { ...node.payload, orgChartRole: true, orgChartId: options.containerId, icon: String(item.metadata_values.glyph || '◆') }
  return node
}

export function makeOrgChartReportingEdge(boardId: ID, sourceId: ID, targetId: ID, sortOrder: number): CanvasEdge {
  return {
    id: crypto.randomUUID(), board_id: boardId, source_node_id: sourceId, target_node_id: targetId,
    source: { port: 'bottom' }, target: { port: 'top' }, waypoints: [], routing: 'smoothstep',
    style: { orgChartReporting: true, stroke: '#64748b' }, label: '', directed: true, rewirable: true,
    sort_order: sortOrder, revision: 0,
  }
}

export function buildStarterOrgChart(options: {
  board: BoardDocument
  name: string
  center: { x: number; y: number }
  roles: ModelObject[]
  layerIndex: number
}) {
  if (!options.roles.length || options.roles.some((role) => role.object_type !== 'role')) {
    throw new Error('An organisation chart requires at least one reusable role.')
  }
  const id = crypto.randomUUID()
  const container: CanvasNode = {
    id, board_id: options.board.id, node_type: 'container', x: options.center.x - 450, y: options.center.y - 260,
    width: 900, height: 520, style: { fill: '#101c2d', fillOpacity: 0.18, stroke: '#67e8f9', textColor: '#e2e8f0' },
    label: { text: options.name || 'Organisation chart', anchor: 'header', fontSize: 18, textAlign: 'left' },
    layer_index: options.layerIndex, lift: 0, parent_node_id: null, locked: false, hidden: false,
    payload: { orgChart: true, orgChartId: id }, sort_order: options.board.order.length, revision: 0,
  }
  const nodes = options.roles.map((item, index) => makeOrgChartRoleNode(item, {
    boardId: options.board.id, containerId: container.id, point: options.center,
    layerIndex: options.layerIndex, sortOrder: options.board.order.length + index + 1,
  }))
  const edges = nodes.slice(1).map((node, index) => makeOrgChartReportingEdge(options.board.id, nodes[0].id, node.id, options.board.order.length + nodes.length + index + 1))
  const temporary: BoardDocument = {
    ...options.board,
    nodes: { ...options.board.nodes, [container.id]: container, ...Object.fromEntries(nodes.map((node) => [node.id, node])) },
    edges: { ...options.board.edges, ...Object.fromEntries(edges.map((edge) => [edge.id, edge])) },
  }
  const layout = calculateOrgChartLayout(temporary, container.id)
  if (layout) for (const [nodeId, patch] of layout.patches) {
    const target = nodeId === container.id ? container : nodes.find((node) => node.id === nodeId)
    if (target) Object.assign(target, patch)
  }
  return { container, nodes, edges }
}
