import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { canPivotDbmlRelationshipFocus, dbmlFocusPresentation, dbmlNeighborhoodRelationshipLabel, dbmlRelationshipFieldPairs, dbmlRelationshipTooltipDetails, dbmlRelationshipTouchesTable, deriveDbmlNeighborhood } from './neighborhood'

const emptyBoard = (): BoardDocument => ({
  id: 'board', name: 'Schema', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
})

const databaseNode = (id: string): CanvasNode => ({
  id, board_id: 'board', node_type: 'dbmlDatabase', x: 0, y: 0, width: 800, height: 600,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: { dbmlDatabase: true, dbmlDatabaseId: id }, sort_order: 0, revision: 0,
})

const tableNode = (id: string, databaseId: string): CanvasNode => ({
  id, board_id: 'board', node_type: 'dbmlTable', x: 0, y: 0, width: 286, height: 112,
  style: {}, label: { text: `public.${id}` }, layer_index: 0, lift: 1, parent_node_id: databaseId, locked: false, hidden: false,
  payload: { dbmlDatabaseId: databaseId, dbmlQualifiedName: `public.${id}`, dbmlColumns: [] }, sort_order: 1, revision: 0,
})

const relationshipEdge = (id: string, databaseId: string, sourceId: string, targetId: string, sortOrder: number): CanvasEdge => ({
  id, board_id: 'board', source_node_id: sourceId, target_node_id: targetId,
  source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep',
  style: { dbmlRelationship: true, dbmlDatabaseId: databaseId }, label: id, directed: true, rewirable: false,
  sort_order: sortOrder, revision: 0,
})

describe('deriveDbmlNeighborhood', () => {
  it('keeps only one-hop same-database relationships, deduplicates tables, and retains self references', () => {
    const board = emptyBoard()
    const database = databaseNode('database-1')
    const otherDatabase = databaseNode('database-2')
    const orders = tableNode('orders', database.id)
    const customers = tableNode('customers', database.id)
    const shipments = tableNode('shipments', database.id)
    const warehouses = tableNode('warehouses', database.id)
    const foreign = tableNode('foreign', otherDatabase.id)
    board.nodes = Object.fromEntries([database, otherDatabase, orders, customers, shipments, warehouses, foreign].map((node) => [node.id, node]))

    const edges = [
      relationshipEdge('customer-owner', database.id, customers.id, orders.id, 1),
      relationshipEdge('customer-reviewer', database.id, customers.id, orders.id, 2),
      relationshipEdge('order-shipment', database.id, orders.id, shipments.id, 3),
      relationshipEdge('shipment-warehouse', database.id, shipments.id, warehouses.id, 4),
      relationshipEdge('order-parent', database.id, orders.id, orders.id, 5),
      relationshipEdge('cross-database', database.id, orders.id, foreign.id, 6),
    ]
    board.edges = Object.fromEntries(edges.map((edge) => [edge.id, edge]))

    const neighborhood = deriveDbmlNeighborhood(board, orders.id)

    expect(neighborhood?.tables.map((node) => node.id)).toEqual(['orders', 'customers', 'shipments'])
    expect(neighborhood?.incoming).toHaveLength(1)
    expect(neighborhood?.incoming[0]).toMatchObject({
      node: { id: 'customers' },
      side: 'incoming',
      relationships: [
        { edge: { id: 'customer-owner' }, direction: 'incoming' },
        { edge: { id: 'customer-reviewer' }, direction: 'incoming' },
      ],
    })
    expect(neighborhood?.outgoing).toMatchObject([{ node: { id: 'shipments' }, side: 'outgoing' }])
    expect(neighborhood?.edges.map((edge) => edge.id)).toEqual(['customer-owner', 'customer-reviewer', 'order-shipment', 'order-parent'])
    expect(neighborhood?.selfRelationships.map((edge) => edge.id)).toEqual(['order-parent'])
  })

  it('returns null for nodes that are not managed DBML tables', () => {
    const board = emptyBoard()
    const plainNode = { ...tableNode('plain', 'missing'), node_type: 'rect' as const }
    board.nodes[plainNode.id] = plainNode

    expect(deriveDbmlNeighborhood(board, plainNode.id)).toBeNull()
    expect(deriveDbmlNeighborhood(board, 'missing')).toBeNull()
  })

  it('expands legacy first-column composite labels without replacing authored relationship names', () => {
    const composite = {
      ...relationshipEdge('composite', 'database', 'orders', 'users', 1),
      label: 'tenant_id → tenant_id',
      style: {
        dbmlRelationship: true,
        dbmlDatabaseId: 'database',
        dbmlFromColumns: ['tenant_id', 'user_id'],
        dbmlToColumns: ['tenant_id', 'id'],
      },
    }

    expect(dbmlNeighborhoodRelationshipLabel(composite)).toBe('tenant_id, user_id → tenant_id, id')
    expect(dbmlNeighborhoodRelationshipLabel({ ...composite, label: 'order owner' })).toBe('order owner')
    expect(dbmlNeighborhoodRelationshipLabel({ ...composite, label: '' })).toBe('tenant_id, user_id → tenant_id, id')
    expect(dbmlRelationshipFieldPairs(composite)).toEqual([{ from: 'tenant_id', to: 'tenant_id' }, { from: 'user_id', to: 'id' }])
  })

  it('describes table-and-key endpoints and scopes visibility to the selected table', () => {
    const board = emptyBoard()
    const database = databaseNode('database')
    const orders = tableNode('orders', database.id)
    const customers = tableNode('customers', database.id)
    const products = tableNode('products', database.id)
    board.nodes = Object.fromEntries([database, orders, customers, products].map((node) => [node.id, node]))
    const relationship = relationshipEdge('customer-order', database.id, orders.id, customers.id, 1)
    relationship.style.dbmlFromColumns = ['tenant_id', 'customer_id']
    relationship.style.dbmlToColumns = ['tenant_id', 'id']

    expect(dbmlRelationshipTouchesTable(relationship, database.id, orders.id)).toBe(true)
    expect(dbmlRelationshipTouchesTable(relationship, database.id, products.id)).toBe(false)
    expect(dbmlRelationshipTouchesTable(relationship, 'another-database', orders.id)).toBe(false)
    expect(dbmlRelationshipTooltipDetails(board, relationship)).toEqual({
      sourceTable: 'public.orders',
      sourceKey: 'tenant_id, customer_id',
      targetTable: 'public.customers',
      targetKey: 'tenant_id, id',
    })
  })

  it('separates symmetric and mixed-direction links without duplicating a table', () => {
    const board = emptyBoard()
    const database = databaseNode('database')
    const center = tableNode('center', database.id)
    const symmetric = tableNode('symmetric', database.id)
    const mixed = tableNode('mixed', database.id)
    board.nodes = Object.fromEntries([database, center, symmetric, mixed].map((node) => [node.id, node]))
    const oneToOne = relationshipEdge('one-to-one', database.id, symmetric.id, center.id, 1)
    oneToOne.style.dbmlCardinality = 'one_to_one'
    board.edges = Object.fromEntries([
      oneToOne,
      relationshipEdge('mixed-in', database.id, mixed.id, center.id, 2),
      relationshipEdge('mixed-out', database.id, center.id, mixed.id, 3),
    ].map((edge) => [edge.id, edge]))
    const neighborhood = deriveDbmlNeighborhood(board, center.id)!
    expect(neighborhood.incoming).toHaveLength(0)
    expect(neighborhood.outgoing).toHaveLength(0)
    expect(neighborhood.other.map((item) => item.node.id)).toEqual(['mixed', 'symmetric'])
    expect(neighborhood.tables.map((node) => node.id)).toEqual(['center', 'mixed', 'symmetric'])
  })

  it('builds a temporary direction-aware focus layout without changing canonical positions', () => {
    const board = emptyBoard()
    const database = databaseNode('database')
    const center = { ...tableNode('center', database.id), x: 500, y: 400 }
    const incoming = { ...tableNode('incoming', database.id), x: 20, y: 30 }
    const outgoing = { ...tableNode('outgoing', database.id), x: 900, y: 40 }
    const mixed = { ...tableNode('mixed', database.id), x: 100, y: 900 }
    board.nodes = Object.fromEntries([database, center, incoming, outgoing, mixed].map((node) => [node.id, node]))
    board.edges = Object.fromEntries([
      relationshipEdge('incoming-center', database.id, incoming.id, center.id, 1),
      relationshipEdge('center-outgoing', database.id, center.id, outgoing.id, 2),
      relationshipEdge('mixed-in', database.id, mixed.id, center.id, 3),
      relationshipEdge('mixed-out', database.id, center.id, mixed.id, 4),
      relationshipEdge('self', database.id, center.id, center.id, 5),
    ].map((edge) => [edge.id, edge]))
    const canonical = new Map([center, incoming, outgoing, mixed].map((node) => [node.id, { x: node.x, y: node.y }]))

    const focus = dbmlFocusPresentation(board, center.id)!
    expect(focus.selectedTableId).toBe(center.id)
    expect(focus.relatedCount).toBe(3)
    expect(focus.positions.get(incoming.id)!.x).toBeLessThan(center.x)
    expect(focus.positions.get(outgoing.id)!.x).toBeGreaterThan(center.x + center.width)
    expect(focus.positions.get(mixed.id)!.y).toBeLessThan(center.y)
    expect(focus.tableIds).toEqual(new Set([center.id, incoming.id, outgoing.id, mixed.id]))
    expect(canPivotDbmlRelationshipFocus(focus, incoming.id)).toBe(true)
    expect(canPivotDbmlRelationshipFocus(focus, center.id)).toBe(false)
    expect(canPivotDbmlRelationshipFocus(focus, 'not-visible')).toBe(false)
    for (const node of [center, incoming, outgoing, mixed]) expect({ x: node.x, y: node.y }).toEqual(canonical.get(node.id))
  })

  it('can continuously pivot through successive one-hop relationship neighbourhoods', () => {
    const database = databaseNode('database')
    const first = tableNode('first', database.id)
    const second = tableNode('second', database.id)
    const third = tableNode('third', database.id)
    const board = emptyBoard()
    board.nodes = Object.fromEntries([database, first, second, third].map((node) => [node.id, node]))
    board.edges = Object.fromEntries([
      relationshipEdge('first-second', database.id, first.id, second.id, 1),
      relationshipEdge('second-third', database.id, second.id, third.id, 2),
    ].map((edge) => [edge.id, edge]))

    const firstFocus = dbmlFocusPresentation(board, first.id)!
    expect(firstFocus.tableIds).toEqual(new Set([first.id, second.id]))
    expect(canPivotDbmlRelationshipFocus(firstFocus, second.id)).toBe(true)

    const secondFocus = dbmlFocusPresentation(board, second.id)!
    expect(secondFocus.tableIds).toEqual(new Set([second.id, first.id, third.id]))
    expect(canPivotDbmlRelationshipFocus(secondFocus, third.id)).toBe(true)

    const thirdFocus = dbmlFocusPresentation(board, third.id)!
    expect(thirdFocus.tableIds).toEqual(new Set([third.id, second.id]))
  })
})
