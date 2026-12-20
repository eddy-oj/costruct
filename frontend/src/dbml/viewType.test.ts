import { expect, it } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasNode } from '../types'
import { diffBoards } from '../canvas/engine/diff'
import { nodeVisualSize, nodeVisualSizeForTransientGeometry } from '../timeline/visualGeometry'
import { autoLayoutDbml, createDbmlDatabaseNode, dbmlCentralitySpacing, dbmlLayoutMode, dbmlRelationshipOverviewScale, dbmlRelationshipPorts, dbmlTableVisualHeight, dbmlViewType } from './canvas'

function fixture() {
  const database = createDbmlDatabaseNode({
    boardId: 'board', name: 'Clients', dialect: 'postgres', content: 'Table clients { id int }',
    center: { x: 400, y: 300 }, sortOrder: 0, layerIndex: 0,
  })
  const table = (id: string, note: string): CanvasNode => ({
    ...structuredClone(database), id, node_type: 'dbmlTable', parent_node_id: database.id,
    width: 286, height: 200, label: { text: id },
    payload: { dbmlDatabaseId: database.id, dbmlTableName: id, dbmlQualifiedName: id, dbmlNote: note, dbmlColumns: [{ name: 'id', dataType: 'int' }] },
  })
  const first = table('clients', 'One customer per account')
  const second = table('cells', '')
  second.x = first.x + 320
  const board: BoardDocument = {
    id: 'board', name: 'Data model', revision: 1,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    layers: [], nodes: { [database.id]: database, [first.id]: first, [second.id]: second },
    edges: {}, order: [database.id, first.id, second.id],
  }
  return { board, database, first, second }
}

it('defaults to the logical model and switches table geometry without changing DBML content', () => {
  const { board, database, first, second } = fixture()
  const before = structuredClone(board)
  expect(dbmlViewType(database.style.dbmlViewType)).toBe('logical')
  expect(dbmlTableVisualHeight(board, first)).toBe(200)

  database.style.dbmlViewType = 'conceptual'
  expect(dbmlTableVisualHeight(board, first)).toBe(64)
  expect(dbmlTableVisualHeight(board, second)).toBe(64)
  expect(nodeVisualSizeForTransientGeometry(first, {} as BoardSnapshot, board)).toMatchObject({ height: 64 })
  expect(nodeVisualSizeForTransientGeometry(first, {} as BoardSnapshot, board, { width: first.width })).toMatchObject({ height: 64 })
  expect(nodeVisualSizeForTransientGeometry(first, {} as BoardSnapshot, board, { height: 80 })).toMatchObject({ height: 80 })
  expect(nodeVisualSize(first, {} as BoardSnapshot, board).height).toBe(64)
  expect(diffBoards(before, board)).toMatchObject([
    { entity: 'node', action: 'update', id: database.id, data: { style_patch: { set: { dbmlViewType: 'conceptual' } } } },
  ])
  expect(diffBoards(before, board)[0].data).toEqual({ style_patch: { set: { dbmlViewType: 'conceptual' } } })
  expect(database.payload.dbmlContent).toBe('Table clients { id int }')

  database.style.dbmlViewType = 'logical'
  expect(dbmlTableVisualHeight(board, first)).toBe(200)
})

it('packs conceptual cards using their displayed heights when auto-layout runs', () => {
  const { board, database, first, second } = fixture()
  first.x = database.x + 24
  second.x = first.x + 316
  for (let index = 2; index < 9; index += 1) {
    const table = structuredClone(second)
    table.id = `table-${index}`
    table.payload.dbmlQualifiedName = table.id
    board.nodes[table.id] = table
    board.order.push(table.id)
  }
  const logical = autoLayoutDbml(board, database.id)
  database.style.dbmlViewType = 'conceptual'
  const conceptual = autoLayoutDbml(board, database.id)
  expect(logical).not.toBeNull()
  expect(conceptual).not.toBeNull()
  expect(conceptual!.height).toBeLessThan(logical!.height)
  expect(conceptual!.patches).toHaveLength(logical!.patches.length)
})

it('routes relationships through the facing sides of their current table positions', () => {
  const card = (x: number, y: number) => ({ x, y, width: 286, height: 64 })
  expect(dbmlRelationshipPorts(card(0, 0), card(320, 100))).toEqual({ source: 'bottom', target: 'top' })
  expect(dbmlRelationshipPorts(card(320, 100), card(0, 0))).toEqual({ source: 'top', target: 'bottom' })
  expect(dbmlRelationshipPorts(card(0, 0), card(320, 0))).toEqual({ source: 'right', target: 'left' })
  expect(dbmlRelationshipPorts(card(320, 0), card(0, 0))).toEqual({ source: 'left', target: 'right' })
  expect(dbmlRelationshipPorts(card(0, 0), card(320, 20))).toEqual({ source: 'right', target: 'left' })
  expect(dbmlRelationshipPorts(card(0, 0), card(0, 0))).toEqual({ source: 'right', target: 'right' })
})

it('subdues dense relationship overviews while retaining a readable minimum', () => {
  expect(dbmlRelationshipOverviewScale(1)).toBe(1)
  expect(dbmlRelationshipOverviewScale(0.275)).toBe(0.5)
  expect(dbmlRelationshipOverviewScale(0.01)).toBe(0.16)
})

it('redirects the retired force layout to centrality for saved boards', () => {
  expect(dbmlLayoutMode('force')).toBe('centrality')
})

it('keeps one oversized group from spreading every centrality ring', () => {
  expect(dbmlCentralitySpacing([334, 334, 334, 334, 1_300])).toBe(364)
})

it('sends only a small style update even when the DBML source is large', () => {
  const { board, database } = fixture()
  database.payload.dbmlContent = 'x'.repeat(1_100_000)
  const before = structuredClone(board)
  database.style.dbmlViewType = 'conceptual'
  const operations = diffBoards(before, board)
  expect(operations).toHaveLength(1)
  expect(operations[0].data).toEqual({ style_patch: { set: { dbmlViewType: 'conceptual' } } })
  expect(new TextEncoder().encode(JSON.stringify(operations)).byteLength).toBeLessThan(1024)
})
