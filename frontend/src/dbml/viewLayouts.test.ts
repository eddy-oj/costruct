import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../types'
import { createCanvasStore } from '../canvas/engine/store'
import { applyCanvasObjectPatch, diffBoards, type CanvasObjectPatch } from '../canvas/engine/diff'
import { planNodeMoves } from '../canvas/engine/nodeMovePlan'
import { parseDbml } from './domain'
import { buildDbmlCanvasGraph, createDbmlDatabaseNode, dbmlDatabaseLayoutMode, dbmlTableVisualHeight, DBML_LAYOUT_MODES } from './canvas'
import { captureDbmlLayout, readDbmlViewLayouts } from './viewLayouts'

const content = `${Array.from({ length: 6 }, (_, i) => `Table t${i} {\n id int [pk]\n ${Array.from({ length: i + 4 }, (_, j) => `f${j} varchar`).join('\n')}\n}`).join('\n')}
TableGroup definitions { t0\n t1\n t2\n t3\n t4\n t5 }
Ref: t1.f0 > t0.id`

async function fixture() {
  const database = createDbmlDatabaseNode({ boardId: 'board', name: 'Platform', dialect: 'postgres', content, center: { x: 600, y: 400 }, sortOrder: 0, layerIndex: 0 })
  const board: BoardDocument = { id: 'board', name: 'DBML', revision: 0,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    nodes: { [database.id]: database }, edges: {}, order: [database.id], layers: [] }
  const store = createCanvasStore(board)
  const apply = async (source: string) => {
    const graph = buildDbmlCanvasGraph({ board: store.doc.board, database: store.doc.board.nodes[database.id], schema: await parseDbml(source), content: source })
    store.actions.replaceDbmlGraph(database.id, graph.databasePatch, graph.nodes, graph.edges)
  }
  await apply(content)
  const root = () => store.doc.board.nodes[database.id]
  const table = (name = 't0') => Object.values(store.doc.board.nodes).find((node) => node.payload.dbmlTableName === name)!
  const layout = () => captureDbmlLayout(store.doc.board, root())
  return { store, root, table, layout, apply }
}

function expectReadable(board: BoardDocument) {
  const nodes = Object.values(board.nodes)
  const height = (node: CanvasNode) => node.node_type === 'dbmlTable' ? dbmlTableVisualHeight(board, node) : node.height
  for (const node of nodes) {
    const parent = board.nodes[node.parent_node_id || '']
    if (!parent) continue
    expect(node.x).toBeGreaterThanOrEqual(parent.x)
    expect(node.y).toBeGreaterThanOrEqual(parent.y + (parent.node_type === 'dbmlTableGroup' ? 44 : 72))
    expect(node.x + node.width).toBeLessThanOrEqual(parent.x + parent.width + .001)
    expect(node.y + height(node)).toBeLessThanOrEqual(parent.y + parent.height + .001)
    for (const other of nodes.filter((other) => other.id !== node.id && other.parent_node_id === node.parent_node_id)) {
      expect(node.x < other.x + other.width && node.x + node.width > other.x
        && node.y < other.y + height(other) && node.y + height(node) > other.y).toBe(false)
    }
  }
}

describe('independent database view layouts', () => {
  it.each(DBML_LAYOUT_MODES)('restores both views after conceptual %s auto-layout and manual moves', async (mode) => {
    const { store, root, table, layout } = await fixture()
    store.actions.autoLayoutDbml(root().id, 'wide')
    const logical = layout()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.autoLayoutDbml(root().id, mode)
    store.actions.moveNodes([{ id: table().id, x: table().x + 5, y: table().y + 5 }])
    const conceptual = layout()
    for (let i = 0; i < 3; i++) {
      store.actions.setDbmlViewType(root().id, 'logical')
      expect(layout()).toEqual(logical)
      expectReadable(store.doc.board)
      store.actions.setDbmlViewType(root().id, 'conceptual')
      expect(layout()).toEqual(conceptual)
    }
  })

  it('keeps routes, locks and relative positions through a database move and reload', async () => {
    const { store, root, table, layout } = await fixture()
    const edge = Object.values(store.doc.board.edges)[0]
    edge.source = { port: 'bottom', offset: .25 }
    edge.waypoints = [{ x: root().x + 90, y: root().y + 500 }]
    edge.routing = 'curved'; edge.style.manualRoute = true
    table().locked = true
    const logical = layout()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.moveNodes([{ id: root().id, x: root().x + 600, y: root().y + 800 }])
    const reloaded = createCanvasStore(JSON.parse(JSON.stringify(store.doc.board)))
    reloaded.actions.setDbmlViewType(root().id, 'logical')
    expect(captureDbmlLayout(reloaded.doc.board, reloaded.doc.board.nodes[root().id])).toEqual(logical)
    expect(reloaded.doc.board.nodes[table().id].locked).toBe(true)
  })

  it('switches atomically for undo/redo and persists only presentation fields', async () => {
    const { store, root, layout } = await fixture()
    root().payload.dbmlContent = 'x'.repeat(1_100_000)
    const before = structuredClone(store.doc.board)
    const logical = layout()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    const conceptual = layout()
    const ops = diffBoards(before, store.doc.board)
    expect(ops.every((op) => !op.data || !('payload' in op.data))).toBe(true)
    expect(JSON.stringify(ops).length).toBeLessThan(20_000)
    const remote = structuredClone(before)
    for (const op of ops) {
      const target = (op.entity === 'node' ? remote.nodes[op.id] : remote.edges[op.id]) as unknown as Record<string, unknown>
      const data = { ...(op.data || {}) }
      if (data.payload_patch) {
        target.payload = applyCanvasObjectPatch(target.payload, data.payload_patch as CanvasObjectPatch)
        delete data.payload_patch
      }
      if (data.style_patch) {
        target.style = applyCanvasObjectPatch(target.style, data.style_patch as CanvasObjectPatch)
        delete data.style_patch
      }
      Object.assign(target, data)
    }
    expect(captureDbmlLayout(remote, remote.nodes[root().id])).toEqual(conceptual)
    const remoteStore = createCanvasStore(remote)
    remoteStore.actions.setDbmlViewType(root().id, 'logical')
    expect(captureDbmlLayout(remoteStore.doc.board, remoteStore.doc.board.nodes[root().id])).toEqual(logical)
    store.actions.undo()
    expect(layout()).toEqual(logical)
    store.actions.redo()
    expect(layout()).toEqual(conceptual)
  })

  it('recovers an old compact layout once, keeping the conceptual arrangement intact', async () => {
    const { store, root, table, layout } = await fixture()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.autoLayoutDbml(root().id, 'wide')
    delete root().style.dbmlViewLayouts
    const conceptual = layout()
    store.actions.setDbmlViewType(root().id, 'logical')
    expectReadable(store.doc.board)
    expect(readDbmlViewLayouts(root())?.version).toBe(1)
    store.actions.moveNodes([{ id: table().id, x: table().x + 2, y: table().y + 2 }])
    const logical = layout()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    expect(layout()).toEqual(conceptual)
    store.actions.setDbmlViewType(root().id, 'logical')
    expect(layout()).toEqual(logical)
  })

  it('repairs an old logical view whose table sizes have already expanded over compact positions', async () => {
    const { store, root } = await fixture()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    root().style.dbmlViewType = 'logical'
    delete root().style.dbmlViewLayouts
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.setDbmlViewType(root().id, 'logical')
    expectReadable(store.doc.board)
  })

  it('new models are initialized and do not repair an intentional logical arrangement on switching', async () => {
    const { store, root, table, layout } = await fixture()
    expect(readDbmlViewLayouts(root())?.version).toBe(1)
    // Deliberate overlap proves new models do not run the old-board repair path.
    table('t1').x = table().x; table('t1').y = table().y
    const logical = layout()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.setDbmlViewType(root().id, 'logical')
    expect(layout()).toEqual(logical)
  })

  it('reconciles additions, deletions, column growth and group changes in both views', async () => {
    const { store, root, table, apply } = await fixture()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    const survivingId = table().id
    const deletedId = table('t5').id
    const source = `Table t0 { id int [pk]\n ${Array.from({ length: 30 }, (_, i) => `new${i} varchar`).join('\n')}\n}
Table t1 { id int [pk] }
Table new_table { id int [pk] }
TableGroup definitions { t0\n new_table }
TableGroup moved { t1 }`
    await apply(source)
    expect(table().id).toBe(survivingId)
    const height = table().height
    for (const view of ['logical', 'conceptual'] as const) {
      store.actions.setDbmlViewType(root().id, view)
      expectReadable(store.doc.board)
      expect(table().height).toBe(height)
      expect(readDbmlViewLayouts(root())?.views[view]?.nodes[deletedId]).toBeUndefined()
      expect(table('t1').parent_node_id).not.toBe(table().parent_node_id)
    }
  })

  it.each(['wide', 'dependency', 'centrality'] as const)('keeps a manually placed table fixed while reconciling new tables in %s mode', async (mode) => {
    const { store, root, table, apply } = await fixture()
    store.actions.autoLayoutDbml(root().id, mode)
    const fixed = table('t0')
    store.actions.moveNodes([{ id: fixed.id, x: fixed.x + 5, y: fixed.y + 5 }])
    const position = { x: fixed.x, y: fixed.y }
    expect(readDbmlViewLayouts(root())?.views.logical?.manualNodeIds).toContain(fixed.id)

    await apply(`${content}\nTable added_after_layout { id int [pk] }`)

    expect({ x: table('t0').x, y: table('t0').y }).toEqual(position)
    expect(table('added_after_layout')).toBeTruthy()
    expect(dbmlDatabaseLayoutMode(root())).toBe(mode)
    expect(readDbmlViewLayouts(root())?.views.logical?.manualNodeIds).toContain(fixed.id)
    expectReadable(store.doc.board)
  })

  it.each(DBML_LAYOUT_MODES)('does not re-layout established tables after a schema amendment in %s mode', async (mode) => {
    const { store, root, table, apply } = await fixture()
    store.actions.autoLayoutDbml(root().id, mode)
    const group = store.doc.board.nodes[table().parent_node_id!]
    const groupRect = { x: group.x, y: group.y, width: group.width, height: group.height }
    const positions = new Map(['t0', 't1', 't2', 't3', 't4', 't5'].map((name) => {
      const node = table(name)
      return [node.id, { x: node.x, y: node.y }] as const
    }))

    await apply(`${content.replace('Table t0 {', 'Table t0 {\n added_field varchar')}\nTable added_after_layout { id int [pk] }`)

    for (const [id, position] of positions) {
      expect({ x: store.doc.board.nodes[id].x, y: store.doc.board.nodes[id].y }).toEqual(position)
    }
    expect({ x: group.x, y: group.y, width: group.width, height: group.height }).toEqual(groupRect)
    expect(table('added_after_layout')).toBeTruthy()
    expect(dbmlDatabaseLayoutMode(root())).toBe(mode === 'force' ? 'centrality' : mode)
    expectReadable(store.doc.board)
  })

  it('keeps conceptual Centrality container rectangles fixed after a table definition edit', async () => {
    const { store, root, table, apply } = await fixture()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    store.actions.autoLayoutDbml(root().id, 'centrality')
    const group = store.doc.board.nodes[table().parent_node_id!]
    const rootRect = { x: root().x, y: root().y, width: root().width, height: root().height }
    const groupRect = { x: group.x, y: group.y, width: group.width, height: group.height }
    const positions = new Map(['t0', 't1', 't2', 't3', 't4', 't5'].map((name) => {
      const node = table(name)
      return [node.id, { x: node.x, y: node.y, width: node.width }] as const
    }))

    await apply(content.replace('Table t0 {', `Table t0 {\n ${Array.from({ length: 30 }, (_, index) => `added_${index} varchar`).join('\n')}`))

    expect({ x: root().x, y: root().y, width: root().width, height: root().height }).toEqual(rootRect)
    expect({ x: group.x, y: group.y, width: group.width, height: group.height }).toEqual(groupRect)
    for (const [id, rect] of positions) {
      const node = store.doc.board.nodes[id]
      expect({ x: node.x, y: node.y, width: node.width }).toEqual(rect)
    }
    expect(table('t0').parent_node_id).toBe(group.id)
  })

  it('clears manual anchors only when auto layout is explicitly applied', async () => {
    const { store, root, table } = await fixture()
    const fixed = table('t0')
    store.actions.moveNodes([{ id: fixed.id, x: fixed.x + 5, y: fixed.y + 5 }])
    expect(readDbmlViewLayouts(root())?.views.logical?.manualNodeIds).toContain(fixed.id)
    store.actions.autoLayoutDbml(root().id, 'wide')
    expect(readDbmlViewLayouts(root())?.views.logical?.manualNodeIds).toEqual([])
  })

  it('keeps unaffected manual routes on a source edit and resets routes affected by table growth', async () => {
    const { store, root, apply } = await fixture()
    const edge = () => Object.values(store.doc.board.edges)[0]
    edge().waypoints = [{ x: root().x + 40, y: root().y + 50 }]
    edge().style.manualRoute = true
    const route = structuredClone(edge().waypoints)
    await apply(content + '\n// schema documentation')
    expect(edge().waypoints).toEqual(route)
    expect(edge().style.manualRoute).toBe(true)
    await apply(content.replace('Table t0 {', 'Table t0 {\n additional_field varchar'))
    expect(edge().waypoints).toEqual([])
    expect(edge().style.manualRoute).toBeUndefined()
  })

  it.each(DBML_LAYOUT_MODES)('keeps locked group members fixed during %s layout', async (mode) => {
    const { store, root, table } = await fixture()
    const group = store.doc.board.nodes[table().parent_node_id!]
    group.locked = true
    const positions = () => Object.values(store.doc.board.nodes).filter((node) => node.parent_node_id === group.id)
      .map((node) => [node.id, node.x, node.y])
    const before = positions()
    store.actions.autoLayoutDbml(root().id, mode)
    expect(positions()).toEqual(before)
    expectReadable(store.doc.board)
  })

  it('makes an unchanged table move a no-op and constrains conceptual cards below the group header', async () => {
    const { store, root, table } = await fixture()
    store.actions.setDbmlViewType(root().id, 'conceptual')
    const node = table('t5'), group = store.doc.board.nodes[node.parent_node_id!]
    const before = structuredClone(store.doc.board)
    store.actions.moveNodes([{ id: node.id, x: node.x, y: node.y }])
    expect(store.doc.board).toEqual(before)
    const above = planNodeMoves(store.doc.board, [{ id: node.id, x: group.x - 50, y: group.y - 50 }])
    expect(above.roots[0]).toEqual({ id: node.id, x: group.x + 14, y: group.y + 44 })
    const below = planNodeMoves(store.doc.board, [{ id: node.id, x: node.x, y: group.y + group.height + 100 }])
    expect(below.roots[0]?.y ?? node.y).toBe(group.y + group.height - dbmlTableVisualHeight(store.doc.board, node) - 14)
    group.height = 20
    const undersized = planNodeMoves(store.doc.board, [{ id: node.id, x: node.x, y: group.y + 1 }])
    expect(undersized.roots[0].y).toBe(group.y + 44)
  })
})
