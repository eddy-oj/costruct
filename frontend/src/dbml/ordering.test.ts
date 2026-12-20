import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../types'
import { createCanvasStore } from '../canvas/engine/store'
import { parseDbml } from './domain'
import { autoLayoutDbml, buildDbmlCanvasGraph, createDbmlDatabaseNode, orderedDbmlSections } from './canvas'
import { captureDbmlLayout } from './viewLayouts'

const source = `Table z { id int [pk] }
Table a { id int [pk] }
Table m { id int [pk] }
Table u_z { id int }
Table u_a { id int }
TableGroup Zebra { a\n z }
TableGroup Alpha { m }
Ref: a.id > m.id`
const reordered = source.replace('TableGroup Zebra { a\n z }\nTableGroup Alpha { m }', 'TableGroup Alpha { m }\nTableGroup Zebra { z\n a }')
async function fixture() {
  const database = createDbmlDatabaseNode({ boardId: 'b', name: 'DB', dialect: 'postgres', content: source, center: { x: 0, y: 0 }, sortOrder: 0, layerIndex: 0 })
  const board: BoardDocument = { id: 'b', name: 'DB', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { [database.id]: database }, edges: {}, order: [database.id] }
  const store = createCanvasStore(board)
  const root = () => store.doc.board.nodes[database.id]
  const apply = async (content: string) => {
    const graph = buildDbmlCanvasGraph({ board: store.doc.board, database: root(), schema: await parseDbml(content), content })
    store.actions.replaceDbmlGraph(database.id, graph.databasePatch, graph.nodes, graph.edges)
  }
  await apply(source)
  const spatial = (nodes: CanvasNode[]) => [...nodes].sort((a, b) => a.y - b.y || a.x - b.x).map((node) => String(node.payload.dbmlGroupName || node.payload.dbmlTableName))
  const sections = () => orderedDbmlSections(store.doc.board, database.id)
  return { store, root, apply, sections, spatial }
}

describe('DBML source ordering', () => {
  it.each(['balanced', 'wide'] as const)('keeps declarations and member lists in %s layout', async (mode) => {
    const { store, root, sections, spatial } = await fixture()
    store.actions.autoLayoutDbml(root().id, mode)
    const { groups, ungrouped } = sections()
    expect(spatial(groups.map((group) => group.node))).toEqual(['Zebra', 'Alpha'])
    expect(spatial(groups[0].members)).toEqual(['a', 'z'])
    expect(spatial(ungrouped)).toEqual(['u_z', 'u_a'])
    expect(Math.min(...ungrouped.map((node) => node.y))).toBeGreaterThan(Math.max(...groups.map(({ node }) => node.y + node.height)))
  })

  it('uses alphabetical groups and members in initial and subsequent layouts', async () => {
    const { store, root, sections, spatial } = await fixture()
    store.actions.setDbmlLayoutOrder(root().id, 'alphabetical')
    expect(spatial(sections().groups.map(({ node }) => node))).toEqual(['Alpha', 'Zebra'])
    expect(spatial(sections().ungrouped)).toEqual(['u_a', 'u_z'])
    const graph = buildDbmlCanvasGraph({ board: { ...store.doc.board, nodes: { [root().id]: root() } }, database: root(), schema: await parseDbml(reordered), content: reordered, preservePositions: false })
    expect(spatial(graph.nodes.filter((node) => node.node_type === 'dbmlTableGroup'))).toEqual(['Alpha', 'Zebra'])
    expect(spatial(graph.nodes.filter((node) => ['public.z', 'public.a'].includes(String(node.payload.dbmlQualifiedName))))).toEqual(['a', 'z'])
  })

  it('preserves both saved views on source reorder and restores them with undo/redo and reload', async () => {
    const { store, root, apply, sections, spatial } = await fixture()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    const before = captureDbmlLayout(store.doc.board, root())
    await apply(reordered)
    const after = captureDbmlLayout(store.doc.board, root())
    expect(spatial(sections().groups.map(({ node }) => node))).toEqual(['Zebra', 'Alpha'])
    expect(spatial(sections().groups[1].members)).toEqual(['a', 'z'])
    store.actions.undo()
    expect(captureDbmlLayout(store.doc.board, root())).toEqual(before)
    store.actions.redo()
    expect(captureDbmlLayout(store.doc.board, root())).toEqual(after)
    const reloaded = createCanvasStore(structuredClone(store.doc.board))
    reloaded.actions.setDbmlViewType(root().id, 'logical')
    const groups = orderedDbmlSections(reloaded.doc.board, root().id).groups
    expect(spatial(groups.map(({ node }) => node))).toEqual(['Zebra', 'Alpha'])
    expect(spatial(groups[1].members)).toEqual(['a', 'z'])
  })

  it('keeps alphabetical layouts and manual positions when effective order is unchanged', async () => {
    const { store, root, apply, sections } = await fixture()
    store.actions.setDbmlLayoutOrder(root().id, 'alphabetical')
    const table = sections().ungrouped[0]
    store.actions.moveNodes([{ id: table.id, x: table.x + 7, y: table.y + 9 }])
    const before = captureDbmlLayout(store.doc.board, root())
    await apply(reordered)
    expect(captureDbmlLayout(store.doc.board, root())).toEqual(before)
    await apply(reordered + '\n// documentation only')
    expect(captureDbmlLayout(store.doc.board, root())).toEqual(before)
  })

  it('remembers independent preferences and ignores them for relationship layouts', async () => {
    const { store, root } = await fixture()
    const dbml = captureDbmlLayout(store.doc.board, root())
    store.actions.setDbmlLayoutOrder(root().id, 'alphabetical')
    const alphabetical = captureDbmlLayout(store.doc.board, root())
    store.actions.undo()
    expect(captureDbmlLayout(store.doc.board, root())).toEqual(dbml)
    store.actions.redo()
    expect(captureDbmlLayout(store.doc.board, root())).toEqual(alphabetical)
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.setDbmlLayoutOrder(root().id, 'dbml')
    store.actions.setDbmlViewType(root().id, 'logical')
    expect(root().style.dbmlLayoutOrder).toBe('alphabetical')
    const before = autoLayoutDbml(store.doc.board, root().id, 'dependency')
    root().style.dbmlLayoutOrder = 'dbml'
    expect(autoLayoutDbml(store.doc.board, root().id, 'dependency')).toEqual(before)
  })

  it('recovers legacy order from saved group metadata and graph sequence', async () => {
    const { store, root, sections, spatial } = await fixture()
    Object.values(store.doc.board.nodes).forEach((node) => { delete node.payload.dbmlSourceOrder })
    store.doc.board.nodes = Object.fromEntries(Object.values(store.doc.board.nodes).reverse().map((node) => [node.id, node]))
    store.actions.autoLayoutDbml(root().id)
    expect(spatial(sections().groups.map(({ node }) => node))).toEqual(['Zebra', 'Alpha'])
    expect(spatial(sections().ungrouped)).toEqual(['u_z', 'u_a'])
  })

  it('keeps locked groups and children in place on order changes', async () => {
    const { store, root, apply, sections } = await fixture()
    const member = sections().groups[0].members[0]
    const position = { x: member.x, y: member.y }
    store.actions.updateNode(member.id, { locked: true })
    await apply(reordered)
    expect(store.doc.board.nodes[member.id]).toMatchObject(position)
    store.actions.setDbmlLayoutOrder(root().id, 'alphabetical')
    expect(store.doc.board.nodes[member.id]).toMatchObject(position)
  })
})

it('preserves ungrouped declaration positions on apply without a semantic schema change', async () => {
  const { apply, sections, spatial } = await fixture()
  await apply(source.replace('Table u_z { id int }\nTable u_a { id int }', 'Table u_a { id int }\nTable u_z { id int }'))
  expect(spatial(sections().ungrouped)).toEqual(['u_z', 'u_a'])
})
