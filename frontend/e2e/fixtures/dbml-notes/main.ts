import { Text, type Container } from 'pixi.js'
import { CanvasEngine } from '../../../src/canvas/engine/CanvasEngine'
import { createCanvasStore } from '../../../src/canvas/engine/store'
import { createAppTheme, DEFAULT_APP_THEME } from '../../../src/theme/costructTheme'
import type { BoardDocument, CanvasNode } from '../../../src/types'

const notes = '  First line of complete table notes.\n  Indented second line.\n' + 'More table details with preserved text and wrapping. '.repeat(12)
const shell = document.getElementById('canvas-host')!
const shadow = shell.attachShadow({ mode: 'open' })
const host = document.createElement('div')
host.style.cssText = 'position:relative;width:100%;height:100%;overflow:hidden'
shadow.appendChild(host)
const base = { board_id: 'board', x: 0, y: 0, width: 286, height: 140, layer_index: 0, lift: 0, locked: false, hidden: false, parent_node_id: null, style: {}, label: {}, payload: {}, sort_order: 0, revision: 0 }
const database = { ...base, id: 'database', node_type: 'dbmlDatabase', x: -460, y: -260, width: 920, height: 560, label: { text: 'DBML notes' }, payload: { dbmlContent: 'Unchanged original DBML source', dbmlTableCount: 1 }, style: { dbmlViewType: 'conceptual' } } as CanvasNode
const group = { ...base, id: 'group', node_type: 'dbmlTableGroup', x: 90, y: -190, width: 160, height: 120, parent_node_id: database.id, label: { text: 'A very long group title with no icon overlap' }, payload: { dbmlDatabaseId: database.id, dbmlGroupNote: '  Full group notes.\nSecond group line.\n', dbmlTableNames: ['one', 'two', 'three'] }, sort_order: 1 } as CanvasNode
const table = { ...base, id: 'table', node_type: 'dbmlTable', x: -230, y: -180, parent_node_id: database.id, label: { text: 'public.very_long_table_title_to_truncate' }, payload: { dbmlDatabaseId: database.id, dbmlTableName: 'very_long_table_title_to_truncate', dbmlNote: notes, dbmlColumns: [{ name: 'id', dataType: 'int', primaryKey: true, note: 'Full column note' }] }, sort_order: 2 } as CanvasNode
const board: BoardDocument = { id: 'board', name: 'DBML notes fixture', revision: 0, nodes: { database, group, table }, edges: {}, order: ['database', 'group', 'table'], layers: [], camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 } }
const store = createCanvasStore(board)
const engine = new CanvasEngine({ host, store, snapshot: store.data.snapshot, theme: DEFAULT_APP_THEME.canvas })
// Test-only access to actual display objects and transient renderer state.
const internals = engine as any
const originalDraw = internals.drawDbmlNode.bind(engine)
internals.drawDbmlNode = (node: CanvasNode) => {
  const before = internals.content.children.length
  originalDraw(node)
  for (const child of internals.content.children.slice(before)) child.label = `test-node:${node.id}`
}
function texts(container: Container): Text[] { return container.children.flatMap(child => child instanceof Text ? [child] : 'children' in child ? texts(child as Container) : []) }
function display(id: string): Container {
  const result = internals.content.children.find((child: Container) => child.label === `test-node:${id}`) || internals.liveNodeDisplays.get(id)?.parts[0]
  if (!result) throw new Error(`No display for ${id}`)
  return result
}
const settle = () => new Promise<void>(resolve => {
  let idleFrames = 0
  const check = () => {
    idleFrames = internals.frameScheduler.fullRenderPending || internals.frameScheduler.presentPending ? 0 : idleFrames + 1
    if (idleFrames >= 3) resolve()
    else requestAnimationFrame(check)
  }
  requestAnimationFrame(check)
})
Object.assign(window, { dbmlFixture: {
  engine, store, notes, settle,
  board: () => JSON.stringify(store.doc.board),
  control: (id: string, label: string) => {
    const text = texts(display(id)).find(text => text.text === label)
    if (!text) throw new Error(`Missing ${label} on ${id}`)
    const bounds = text.getBounds()
    return { x: (bounds.minX + bounds.maxX) / 2, y: (bounds.minY + bounds.maxY) / 2 }
  },
  text: (id: string) => texts(display(id)).map(text => text.text),
  expanded: () => [...internals.expandedDbmlTableIds],
  manipulation: () => internals.drag?.kind || null,
  rect: (id: string) => { const b=display(id).getBounds(); return { x:b.minX,y:b.minY,width:b.maxX-b.minX,height:b.maxY-b.minY } },
  async interactionSetup() {
    const board = store.doc.board
    Object.assign(board.nodes.group, { x: -280, y: -210, width: 320, height: 134 })
    Object.assign(board.nodes.table, { x: -266, y: -166, parent_node_id: 'group' })
    board.nodes.other = {
      ...table, id: 'other', x: 125, y: -166, parent_node_id: database.id,
      label: { text: 'public.other_table' }, payload: { ...table.payload, dbmlTableName: 'other_table', dbmlNote: '' }, sort_order: 3,
    }
    board.edges.relationship = {
      id: 'relationship', board_id: board.id, source_node_id: 'table', target_node_id: 'other',
      source: {}, target: {}, waypoints: [], routing: 'smoothstep',
      style: { dbmlRelationship: true, dbmlDatabaseId: database.id, stroke: '#27abaa' },
      label: '', directed: true, rewirable: false, sort_order: 4, revision: 0,
    }
    board.order = ['database', 'group', 'table', 'other', 'relationship']
    store.actions.updateCamera({ ...store.$camera.get(), zoom: 0.73 })
    store.$revision.set(store.$revision.get() + 1)
    internals.requestRender()
    await settle()
  },
  relationshipPaint: () => internals.edgeSelectionPaint(store.doc.board.edges.relationship),
  relationshipVisible: () => Boolean(internals.liveEdgeDisplays.get('relationship')?.graphic?.visible),
  dragCommits: () => Number(internals.app.canvas.dataset.dragCommitCount || 0),
  async theme(mode: 'light' | 'dark') { engine.setTheme(createAppTheme('blue', mode).canvas); await settle() },
  async view(type: string, pitch = Math.PI / 2) {
    store.doc.board.nodes.database.style.dbmlViewType = type
    store.actions.updateCamera({ ...store.$camera.get(), pitch })
    internals.requestRender(); await settle()
  },
  async camera(patch: object) { store.actions.updateCamera({ ...store.$camera.get(), ...patch }); await settle() },
  async collapse() { engine.setCollapsedDbmlGroups(new Set(['group'])); await settle() },
  async note(note: string, width = 286) { Object.assign(store.doc.board.nodes.table.payload,{dbmlNote:note});store.doc.board.nodes.table.width=width;internals.requestRender();await settle() },
  async remove() { delete store.doc.board.nodes.table; store.$revision.set(store.$revision.get()+1); await settle() },
} })
await engine.mount()
await settle()
document.body.dataset.ready = 'true'
