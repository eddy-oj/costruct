import type { BoardDocument, CanvasEdge, CanvasNode, ID } from '../types'
import {
  autoLayoutDbml, dbmlDatabaseForNode, dbmlDatabaseLayoutMode, dbmlDatabaseLayoutOrder, dbmlLayoutOrder, dbmlTableVisualHeight, dbmlViewType,
  DBML_DATABASE_PADDING, DBML_DATABASE_HEADER_HEIGHT, DBML_TABLE_GROUP_HEADER_HEIGHT,
  DBML_TABLE_GROUP_PADDING, DBML_TABLE_GAP, type DbmlLayoutMode, type DbmlLayoutOrder, type DbmlViewType,
} from './canvas'

interface SavedNodeRect {
  x: number
  y: number
  width: number
  /** Only containers restore height. Table heights belong to the current schema. */
  height?: number
  /** Used to invalidate affected routes after schema edits; never restored. */
  displayedHeight?: number
  parentId: ID | null
}

interface SavedRoute {
  source: CanvasEdge['source']
  target: CanvasEdge['target']
  waypoints: CanvasEdge['waypoints']
  routing: CanvasEdge['routing']
  manualRoute?: unknown
}

export interface DbmlSavedLayout {
  width: number
  height: number
  mode: DbmlLayoutMode
  order?: DbmlLayoutOrder
  /** Nodes deliberately positioned by the user in this view. */
  manualNodeIds?: ID[]
  nodes: Record<ID, SavedNodeRect>
  routes: Record<ID, SavedRoute>
}

export interface DbmlViewLayouts {
  version: 1
  views: Partial<Record<DbmlViewType, DbmlSavedLayout>>
}

export function readDbmlViewLayouts(database: CanvasNode): DbmlViewLayouts | null {
  const value = database.style.dbmlViewLayouts as DbmlViewLayouts | undefined
  return value?.version === 1 && value.views && typeof value.views === 'object' ? value : null
}

function members(board: BoardDocument, database: CanvasNode) {
  return Object.values(board.nodes).filter((node) => node.id !== database.id
    && ['dbmlTable', 'dbmlTableGroup'].includes(node.node_type)
    && dbmlDatabaseForNode(board, node)?.id === database.id)
}

function edges(board: BoardDocument, database: CanvasNode) {
  return Object.values(board.edges).filter((edge) => edge.style.dbmlDatabaseId === database.id)
}

function translatePoint<T extends { x?: number; y?: number }>(point: T, x: number, y: number): T {
  return { ...point, ...(point.x == null ? {} : { x: point.x + x }), ...(point.y == null ? {} : { y: point.y + y }) }
}

function savedManualNodeIds(board: BoardDocument, database: CanvasNode, view = dbmlViewType(database.style.dbmlViewType)) {
  const saved = readDbmlViewLayouts(database)?.views[view]
  if (saved && Array.isArray(saved.manualNodeIds)) return new Set(saved.manualNodeIds.filter((id) => Boolean(board.nodes[id])))
  // Existing boards predate manual-placement metadata. Treat their established
  // positions as deliberate so the first schema edit cannot unexpectedly move them.
  if (saved) return new Set(Object.keys(saved.nodes).filter((id) => Boolean(board.nodes[id])))
  const existing = members(board, database)
  return new Set(existing.map((node) => node.id))
}

export function captureDbmlLayout(board: BoardDocument, database: CanvasNode, manualNodeIds: Iterable<ID> = savedManualNodeIds(board, database)): DbmlSavedLayout {
  return {
    width: database.width, height: database.height, mode: dbmlDatabaseLayoutMode(database), order: dbmlDatabaseLayoutOrder(database),
    manualNodeIds: [...new Set(manualNodeIds)].filter((id) => Boolean(board.nodes[id])).sort(),
    nodes: Object.fromEntries(members(board, database).map((node) => [node.id, {
      x: node.x - database.x, y: node.y - database.y, width: node.width,
      ...(node.node_type === 'dbmlTableGroup' ? { height: node.height } : {}),
      displayedHeight: node.node_type === 'dbmlTable' ? dbmlTableVisualHeight(board, node) : node.height,
      parentId: node.parent_node_id,
    }])),
    routes: Object.fromEntries(edges(board, database).map((edge) => [edge.id, {
      source: translatePoint(edge.source, -database.x, -database.y),
      target: translatePoint(edge.target, -database.x, -database.y),
      waypoints: edge.waypoints.map((point) => translatePoint(point, -database.x, -database.y)),
      routing: edge.routing, ...(edge.style.manualRoute == null ? {} : { manualRoute: edge.style.manualRoute }),
    }])),
  }
}

/** Called at edit boundaries, never from rendering, hit testing, or pointer moves. */
export function captureDbmlViewLayouts(board: BoardDocument, database: CanvasNode): DbmlViewLayouts {
  return { version: 1, views: { ...readDbmlViewLayouts(database)?.views,
    [dbmlViewType(database.style.dbmlViewType)]: captureDbmlLayout(board, database) } }
}

export function saveDbmlViewLayout(board: BoardDocument, database: CanvasNode, manualNodeIds?: Iterable<ID>) {
  const view = dbmlViewType(database.style.dbmlViewType)
  const layouts = captureDbmlViewLayouts(board, database)
  if (manualNodeIds) layouts.views[view] = captureDbmlLayout(board, database, manualNodeIds)
  database.style = { ...database.style, dbmlViewLayouts: layouts }
}

export function markDbmlNodesManuallyPositioned(board: BoardDocument, nodeIds: Iterable<ID>) {
  const byDatabase = new Map<ID, Set<ID>>()
  const addDescendants = (rootId: ID, target: Set<ID>) => {
    target.add(rootId)
    for (const child of Object.values(board.nodes).filter((node) => node.parent_node_id === rootId)) addDescendants(child.id, target)
  }
  for (const id of nodeIds) {
    const node = board.nodes[id]
    if (!node || !['dbmlTable', 'dbmlTableGroup'].includes(node.node_type)) continue
    const database = dbmlDatabaseForNode(board, node)
    if (!database) continue
    const ids = byDatabase.get(database.id) || new Set<ID>()
    addDescendants(node.id, ids)
    byDatabase.set(database.id, ids)
  }
  for (const [databaseId, ids] of byDatabase) {
    const database = board.nodes[databaseId]
    const view = dbmlViewType(database.style.dbmlViewType)
    const layouts = captureDbmlViewLayouts(board, database)
    const saved = layouts.views[view]!
    saved.manualNodeIds = [...new Set([...(saved.manualNodeIds || []), ...ids])].sort()
    database.style = { ...database.style, dbmlViewLayouts: layouts }
  }
}

function restoreLayout(board: BoardDocument, database: CanvasNode, layout: DbmlSavedLayout) {
  database.width = layout.width
  database.height = layout.height
  database.style = { ...database.style, dbmlLayoutMode: layout.mode, dbmlLayoutOrder: dbmlLayoutOrder(layout.order) }
  for (const node of members(board, database)) {
    const rect = layout.nodes[node.id]
    // Group membership is semantic and shared by both views.
    if (!rect || rect.parentId !== node.parent_node_id) continue
    node.x = database.x + rect.x
    node.y = database.y + rect.y
    node.width = rect.width
    if (node.node_type === 'dbmlTableGroup' && rect.height != null) node.height = rect.height
    node.revision += 1
  }
  for (const edge of edges(board, database)) {
    const route = layout.routes[edge.id]
    if (!route) continue
    edge.source = translatePoint(route.source, database.x, database.y)
    edge.target = translatePoint(route.target, database.x, database.y)
    edge.waypoints = route.waypoints.map((point) => translatePoint(point, database.x, database.y))
    edge.routing = route.routing
    const { manualRoute: _previous, ...style } = edge.style
    edge.style = route.manualRoute == null ? style : { ...style, manualRoute: route.manualRoute }
    edge.revision += 1
  }
}

type Rect = { x: number; y: number; width: number; height: number }
const overlaps = (a: Rect, b: Rect, gap = 0) => a.x < b.x + b.width + gap && a.x + a.width + gap > b.x
  && a.y < b.y + b.height + gap && a.y + a.height + gap > b.y
const visualRect = (board: BoardDocument, node: CanvasNode): Rect => ({
  x: node.x, y: node.y, width: node.width,
  height: node.node_type === 'dbmlTable' ? dbmlTableVisualHeight(board, node) : node.height,
})

/** One-time detection for old logical boards whose compact positions were overwritten. */
function needsLogicalRecovery(board: BoardDocument, database: CanvasNode) {
  const nodes = members(board, database)
  return nodes.some((node, index) => {
    const rect = visualRect(board, node)
    const parent = board.nodes[node.parent_node_id || '']
    return (parent && (rect.x < parent.x || rect.y < parent.y || rect.x + rect.width > parent.x + parent.width
      || rect.y + rect.height > parent.y + parent.height))
      || nodes.slice(index + 1).some((other) => other.parent_node_id === node.parent_node_id && overlaps(rect, visualRect(board, other)))
  })
}

/** Refit only at layout/schema edit boundaries. Locked positions are fixed obstacles. */
function fitContents(board: BoardDocument, database: CanvasNode, fixedIds: ReadonlySet<ID> = new Set()) {
  const nodes = members(board, database)
  const groups = nodes.filter((node) => node.node_type === 'dbmlTableGroup')
  const children = new Map<ID, CanvasNode[]>()
  for (const node of nodes) {
    const id = node.parent_node_id || database.id
    children.set(id, [...(children.get(id) || []), node])
  }
  const held = (node: CanvasNode) => node.locked || (children.get(node.id) || []).some((child) => child.locked)
  const move = (node: CanvasNode, x: number, y: number) => {
    const dx = x - node.x, dy = y - node.y
    if (!dx && !dy) return
    node.x = x; node.y = y; node.revision += 1
    for (const child of children.get(node.id) || []) { child.x += dx; child.y += dy; child.revision += 1 }
  }
  const fit = (parent: CanvasNode) => {
    const padding = parent === database ? DBML_DATABASE_PADDING : DBML_TABLE_GROUP_PADDING
    const header = parent === database ? DBML_DATABASE_HEADER_HEIGHT : DBML_TABLE_GROUP_HEADER_HEIGHT
    const siblings = children.get(parent.id) || []
    const fixed = (node: CanvasNode) => parent.locked || fixedIds.has(parent.id) || fixedIds.has(node.id) || held(node)
    const occupied: Rect[] = siblings.filter(fixed).map((node) => visualRect(board, node))
    for (const node of siblings.filter((node) => !fixed(node)).sort((a, b) => a.y - b.y || a.x - b.x)) {
      const rect = visualRect(board, node)
      const left = parent.x + padding, top = parent.y + header + padding
      rect.x = Math.max(rect.x, left)
      rect.y = Math.max(rect.y, top)
      while (occupied.some((other) => overlaps(rect, other, DBML_TABLE_GAP / 2))) {
        rect.y = Math.max(...occupied.filter((other) => overlaps(rect, other, DBML_TABLE_GAP / 2)).map((other) => other.y + other.height + DBML_TABLE_GAP))
      }
      move(node, rect.x, rect.y)
      occupied.push(rect)
    }
    if (fixedIds.has(parent.id)) return
    // Expand around fixed positions too; selecting a table never calls this code.
    if (occupied.length) {
      const x = Math.min(parent.x, ...occupied.map((rect) => rect.x - padding))
      const y = Math.min(parent.y, ...occupied.map((rect) => rect.y - header - padding))
      parent.width = Math.max(parent.x + parent.width, ...occupied.map((rect) => rect.x + rect.width + padding)) - x
      parent.height = Math.max(parent.y + parent.height, ...occupied.map((rect) => rect.y + rect.height + padding)) - y
      parent.x = x; parent.y = y
    }
  }
  groups.forEach(fit)
  fit(database)
}

function applyManagedDbmlLayout(board: BoardDocument, databaseId: ID, mode: DbmlLayoutMode, manualIds: ReadonlySet<ID>) {
  const database = board.nodes[databaseId]
  const layout = autoLayoutDbml(board, databaseId, mode)
  if (!database || !layout) return false
  const nodes = members(board, database)
  const heldGroups = new Set(nodes.filter((node) => node.node_type === 'dbmlTableGroup'
    && (node.locked || manualIds.has(node.id) || nodes.some((child) => child.parent_node_id === node.id && (child.locked || manualIds.has(child.id))))).map((node) => node.id))
  for (const patch of layout.patches) {
    const node = board.nodes[patch.id]
    if (!node || node.locked || manualIds.has(node.id) || heldGroups.has(node.id) || heldGroups.has(node.parent_node_id || '')) continue
    Object.assign(node, patch)
  }
  if (!manualIds.has(databaseId)) Object.assign(database, { width: layout.width, height: layout.height })
  database.style = { ...database.style, dbmlLayoutMode: mode }
  fitContents(board, database, manualIds)
  return true
}

function resetRoutes(board: BoardDocument, database: CanvasNode, changedNodes?: Set<ID>) {
  for (const edge of edges(board, database)) {
    if (changedNodes && !changedNodes.has(edge.source_node_id || '') && !changedNodes.has(edge.target_node_id || '')) continue
    edge.source = edge.source_node_id ? { port: String(edge.source.port || 'right'), offset: .5 } : edge.source
    edge.target = edge.target_node_id ? { port: String(edge.target.port || 'left'), offset: .5 } : edge.target
    edge.waypoints = []
    const { manualRoute: _previous, ...style } = edge.style
    edge.style = style
    edge.revision += 1
  }
}

export function applyDbmlAutoLayout(board: BoardDocument, databaseId: ID, mode?: DbmlLayoutMode): boolean {
  const database = board.nodes[databaseId]
  const layout = autoLayoutDbml(board, databaseId, mode)
  if (!database || database.locked || !layout) return false
  const nodes = members(board, database)
  const heldGroups = new Set(nodes.filter((node) => node.node_type === 'dbmlTableGroup'
    && (node.locked || nodes.some((child) => child.parent_node_id === node.id && child.locked))).map((node) => node.id))
  for (const patch of layout.patches) {
    const node = board.nodes[patch.id]
    if (!node || node.locked || heldGroups.has(node.id) || heldGroups.has(node.parent_node_id || '')) continue
    Object.assign(node, patch)
    node.revision += 1
  }
  database.width = layout.width
  database.height = layout.height
  if (mode) database.style = { ...database.style, dbmlLayoutMode: mode }
  fitContents(board, database)
  resetRoutes(board, database)
  database.revision += 1
  return true
}

export function switchDbmlView(board: BoardDocument, databaseId: ID, view: DbmlViewType): boolean {
  const database = board.nodes[databaseId]
  if (!database || database.node_type !== 'dbmlDatabase' || dbmlViewType(database.style.dbmlViewType) === view) return false
  // Missing metadata is checked only on an explicit switch. New databases have it from creation.
  if (!readDbmlViewLayouts(database) && dbmlViewType(database.style.dbmlViewType) === 'logical'
    && needsLogicalRecovery(board, database)) applyDbmlAutoLayout(board, databaseId)
  const layouts = captureDbmlViewLayouts(board, database)
  database.style = { ...database.style, dbmlViewType: view, dbmlViewLayouts: layouts }
  const saved = layouts.views[view]
  if (saved) restoreLayout(board, database, saved)
  else applyDbmlAutoLayout(board, databaseId)
  saveDbmlViewLayout(board, database, saved ? undefined : [])
  database.revision += 1
  return true
}

/** Schema reconciliation works on this database only, not on every board render. */
export function reconcileDbmlViewLayouts(board: BoardDocument, databaseId: ID, previous: DbmlViewLayouts, _previousOrder?: Record<DbmlLayoutOrder, string>) {
  const database = board.nodes[databaseId]
  const current = dbmlViewType(database.style.dbmlViewType)
  const scopedNodes = [database, ...members(board, database)]
  const scopedEdges = edges(board, database)
  const views: DbmlViewLayouts['views'] = {}
  for (const view of ['logical', 'conceptual'] as const) {
    const saved = previous.views[view]
    if (!saved && view !== current) continue
    // Payloads contain large schema strings: share them, cloning only mutable presentation fields.
    const draft: BoardDocument = { ...board,
      nodes: Object.fromEntries(scopedNodes.map((node) => [node.id, { ...node, style: { ...node.style } }])),
      edges: Object.fromEntries(scopedEdges.map((edge) => [edge.id, { ...edge, style: { ...edge.style } }])),
    }
    const root = draft.nodes[databaseId]
    root.style.dbmlViewType = view
    if (saved && Object.keys(saved.nodes).length) restoreLayout(draft, root, saved)
    const manualIds = new Set(saved ? (Array.isArray(saved.manualNodeIds) ? saved.manualNodeIds : Object.keys(saved.nodes)) : [])
    // A schema amendment is not an instruction to lay the database out again.
    // Keep every unchanged item exactly where the user last saw it, regardless
    // of whether that position came from a drag or an explicit auto-layout.
    // Only new and re-parented items may be fitted around those stable positions.
    // Saved container rectangles remain exact until Auto layout is requested.
    const stableIds = new Set(manualIds)
    const savedNodes = saved?.nodes || {}, draftMembers = members(draft, root)
    if (saved && draftMembers.length === Object.keys(savedNodes).length) stableIds.add(databaseId)
    for (const [id, rect] of Object.entries(savedNodes)) {
      const node = draft.nodes[id]
      if (!node || node.parent_node_id !== rect.parentId || node.width !== rect.width) continue
      if (node.node_type === 'dbmlTableGroup'
        && Object.values(savedNodes).filter((savedRect) => savedRect.parentId === id).length
          !== draftMembers.filter((member) => member.parent_node_id === id).length) continue
      stableIds.add(id)
    }
    applyManagedDbmlLayout(draft, databaseId, dbmlDatabaseLayoutMode(root), stableIds)
    const fitted = captureDbmlLayout(draft, root, manualIds)
    const changedNodes = new Set(Object.entries(fitted.nodes).filter(([id, rect]) => {
      const previous = saved?.nodes[id]
      return !previous || previous.x !== rect.x || previous.y !== rect.y || previous.width !== rect.width
        || previous.parentId !== rect.parentId
        || (previous.displayedHeight != null && previous.displayedHeight !== rect.displayedHeight)
    }).map(([id]) => id))
    resetRoutes(draft, root, changedNodes)
    views[view] = captureDbmlLayout(draft, root, manualIds)
  }
  database.style = { ...database.style, dbmlViewLayouts: { version: 1, views } satisfies DbmlViewLayouts }
  if (views[current]) restoreLayout(board, database, views[current]!)
}
