import type { BoardDocument, CanvasEdge, CanvasNode, ID } from '../types'
import { dbmlDatabaseForNode, dbmlTableVisualHeight } from './canvas'

export type DbmlNeighborhoodDirection = 'incoming' | 'outgoing'
export type DbmlNeighborhoodSide = DbmlNeighborhoodDirection | 'other'

export interface DbmlNeighborhoodRelationship {
  edge: CanvasEdge
  direction: DbmlNeighborhoodDirection
}

export interface DbmlNeighborhoodTable {
  node: CanvasNode
  /** The side used by the read-only neighborhood layout. */
  side: DbmlNeighborhoodSide
  relationships: DbmlNeighborhoodRelationship[]
}

export interface DbmlNeighborhood {
  database: CanvasNode
  selectedTable: CanvasNode
  /** Selected table followed by each directly-related table exactly once. */
  tables: CanvasNode[]
  /** Every qualifying one-hop relationship, including self references. */
  edges: CanvasEdge[]
  incoming: DbmlNeighborhoodTable[]
  outgoing: DbmlNeighborhoodTable[]
  other: DbmlNeighborhoodTable[]
  selfRelationships: CanvasEdge[]
}

export interface DbmlFocusPresentation {
  databaseId: ID
  selectedTableId: ID
  tableIds: Set<ID>
  positions: Map<ID, { x: number; y: number }>
  bounds: { left: number; top: number; right: number; bottom: number }
  relatedCount: number
}

export function canPivotDbmlRelationshipFocus(focus: DbmlFocusPresentation | null, tableId: ID) {
  return Boolean(focus && focus.selectedTableId !== tableId && focus.tableIds.has(tableId))
}

const edgeOrder = (left: CanvasEdge, right: CanvasEdge) => left.sort_order - right.sort_order || left.id.localeCompare(right.id)

const tableName = (node: CanvasNode) => String(node.payload.dbmlQualifiedName || node.label.text || node.id)

/**
 * Return the selected DBML table and its one-hop relationship neighborhood.
 *
 * The returned nodes and edges are references to the board's canonical objects,
 * but this function never changes them. Consumers must treat the result as
 * read-only. A table related in both directions is returned once under Other;
 * symmetric cardinalities are also shown there rather than implying FK ownership.
 */
export function deriveDbmlNeighborhood(board: BoardDocument, selectedTableId: ID): DbmlNeighborhood | null {
  const selectedTable = board.nodes[selectedTableId]
  if (!selectedTable || selectedTable.node_type !== 'dbmlTable') return null

  const database = dbmlDatabaseForNode(board, selectedTable)
  if (!database) return null

  const relationshipsByTable = new Map<ID, DbmlNeighborhoodRelationship[]>()
  const selfRelationships: CanvasEdge[] = []
  const edges: CanvasEdge[] = []

  for (const edge of Object.values(board.edges).sort(edgeOrder)) {
    if (edge.style.dbmlRelationship !== true || String(edge.style.dbmlDatabaseId || '') !== database.id) continue
    const selectedIsSource = edge.source_node_id === selectedTable.id
    const selectedIsTarget = edge.target_node_id === selectedTable.id
    if (!selectedIsSource && !selectedIsTarget) continue

    if (selectedIsSource && selectedIsTarget) {
      edges.push(edge)
      selfRelationships.push(edge)
      continue
    }

    const relatedTableId = selectedIsSource ? edge.target_node_id : edge.source_node_id
    if (!relatedTableId) continue
    const relatedTable = board.nodes[relatedTableId]
    if (
      !relatedTable
      || relatedTable.node_type !== 'dbmlTable'
      || dbmlDatabaseForNode(board, relatedTable)?.id !== database.id
    ) continue

    const relationship: DbmlNeighborhoodRelationship = {
      edge,
      direction: selectedIsSource ? 'outgoing' : 'incoming',
    }
    relationshipsByTable.set(relatedTable.id, [...(relationshipsByTable.get(relatedTable.id) || []), relationship])
    edges.push(edge)
  }

  const relatedTables = [...relationshipsByTable.entries()].map(([nodeId, relationships]): DbmlNeighborhoodTable => {
    const incomingCount = relationships.filter((relationship) => relationship.direction === 'incoming').length
    const outgoingCount = relationships.length - incomingCount
    const symmetric = relationships.some(({ edge }) => edge.style.dbmlCardinality === 'one_to_one' || edge.style.dbmlCardinality === 'many_to_many')
    return {
      node: board.nodes[nodeId],
      side: symmetric || (incomingCount > 0 && outgoingCount > 0) ? 'other' : incomingCount ? 'incoming' : 'outgoing',
      relationships,
    }
  }).sort((left, right) => tableName(left.node).localeCompare(tableName(right.node)))

  const incoming = relatedTables.filter((table) => table.side === 'incoming')
  const outgoing = relatedTables.filter((table) => table.side === 'outgoing')
  const other = relatedTables.filter((table) => table.side === 'other')

  return {
    database,
    selectedTable,
    tables: [selectedTable, ...relatedTables.map((table) => table.node)],
    edges,
    incoming,
    outgoing,
    other,
    selfRelationships,
  }
}

/** A deterministic, one-hop, direction-aware layout used only while inspecting relationships. */
export function dbmlFocusPresentation(board: BoardDocument, selectedTableId: ID): DbmlFocusPresentation | null {
  const neighborhood = deriveDbmlNeighborhood(board, selectedTableId)
  if (!neighborhood) return null
  const selected = neighborhood.selectedTable
  const gapX = 150
  const gapY = 64
  const positions = new Map<ID, { x: number; y: number }>()
  positions.set(selected.id, { x: selected.x, y: selected.y })
  const selectedHeight = dbmlTableVisualHeight(board, selected)
  const placeColumn = (tables: DbmlNeighborhoodTable[], side: -1 | 1) => {
    const heights = tables.map(({ node }) => dbmlTableVisualHeight(board, node))
    const total = heights.reduce((sum, height) => sum + height, 0) + Math.max(0, tables.length - 1) * gapY
    let y = selected.y + selectedHeight / 2 - total / 2
    tables.forEach(({ node }, index) => {
      positions.set(node.id, {
        x: side < 0 ? selected.x - gapX - node.width : selected.x + selected.width + gapX,
        y,
      })
      y += heights[index] + gapY
    })
  }
  placeColumn(neighborhood.incoming, -1)
  placeColumn(neighborhood.outgoing, 1)
  const otherWidths = neighborhood.other.map(({ node }) => node.width)
  const otherTotal = otherWidths.reduce((sum, width) => sum + width, 0) + Math.max(0, otherWidths.length - 1) * gapX
  let otherX = selected.x + selected.width / 2 - otherTotal / 2
  neighborhood.other.forEach(({ node }) => {
    positions.set(node.id, { x: otherX, y: selected.y - dbmlTableVisualHeight(board, node) - gapY - 48 })
    otherX += node.width + gapX
  })
  const nodes = neighborhood.tables
  const left = Math.min(...nodes.map((node) => positions.get(node.id)!.x))
  const top = Math.min(...nodes.map((node) => positions.get(node.id)!.y))
  const right = Math.max(...nodes.map((node) => positions.get(node.id)!.x + node.width))
  const bottom = Math.max(...nodes.map((node) => positions.get(node.id)!.y + dbmlTableVisualHeight(board, node)))
  return { databaseId: neighborhood.database.id, selectedTableId: selected.id, tableIds: new Set(nodes.map((node) => node.id)), positions, bounds: { left, top, right, bottom }, relatedCount: nodes.length - 1 }
}

export function dbmlRelationshipFieldPairs(edge: CanvasEdge): Array<{ from: string; to: string }> {
  const from = Array.isArray(edge.style.dbmlFromColumns) ? edge.style.dbmlFromColumns.map(String) : []
  const to = Array.isArray(edge.style.dbmlToColumns) ? edge.style.dbmlToColumns.map(String) : []
  if (!from.length && !to.length) {
    const match = edge.label.match(/^\s*([^→]+?)\s*→\s*([^→]+?)\s*$/)
    if (match) return [{ from: match[1].trim(), to: match[2].trim() }]
  }
  return Array.from({ length: Math.max(from.length, to.length) }, (_, index) => ({ from: from[index] || '?', to: to[index] || '?' }))
}

export function dbmlRelationshipTouchesTable(edge: CanvasEdge, databaseId: string, tableId: string) {
  return edge.style.dbmlRelationship === true
    && String(edge.style.dbmlDatabaseId || '') === databaseId
    && (edge.source_node_id === tableId || edge.target_node_id === tableId)
}

export function dbmlRelationshipTooltipDetails(board: BoardDocument, edge: CanvasEdge) {
  if (edge.style.dbmlRelationship !== true) return null
  const source = edge.source_node_id ? board.nodes[edge.source_node_id] : undefined
  const target = edge.target_node_id ? board.nodes[edge.target_node_id] : undefined
  if (!source || !target || source.node_type !== 'dbmlTable' || target.node_type !== 'dbmlTable') return null
  const pairs = dbmlRelationshipFieldPairs(edge)
  return {
    sourceTable: tableName(source),
    sourceKey: pairs.map(({ from }) => from).join(', ') || '?',
    targetTable: tableName(target),
    targetKey: pairs.map(({ to }) => to).join(', ') || '?',
  }
}

export function dbmlNeighborhoodRelationshipLabel(edge: CanvasEdge) {
  const fromColumns = Array.isArray(edge.style.dbmlFromColumns)
    ? edge.style.dbmlFromColumns.map(String).filter(Boolean)
    : []
  const toColumns = Array.isArray(edge.style.dbmlToColumns)
    ? edge.style.dbmlToColumns.map(String).filter(Boolean)
    : []
  const columnLabel = fromColumns.length || toColumns.length
    ? `${fromColumns.join(', ') || '?'} → ${toColumns.join(', ') || '?'}`
    : ''
  const label = edge.label.trim()
  const legacyFirstColumnLabel = fromColumns.length || toColumns.length
    ? `${fromColumns[0] || '?'} → ${toColumns[0] || '?'}`
    : ''
  // Older generated composite relationships only included the first column in
  // their label. Prefer the complete canonical metadata for that legacy shape,
  // while retaining explicit relationship names and other authored labels.
  if (label && label !== legacyFirstColumnLabel) return label
  if (columnLabel) return columnLabel
  if (label) return label
  return 'Relationship'
}
