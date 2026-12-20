import { CanvasEngine } from '../../../src/canvas/engine/CanvasEngine'
import { createCanvasStore } from '../../../src/canvas/engine/store'
import { DEFAULT_APP_THEME } from '../../../src/theme/costructTheme'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../../../src/types'

const host = document.getElementById('canvas-host')!
const positions = [
  [-360, -190], [-80, -190], [200, -190],
  [-360, 120], [-80, 120], [200, 120],
] as const
const nodes = Object.fromEntries(positions.map(([x, y], index) => {
  const node: CanvasNode = {
    id: `node-${index}`, board_id: 'board', node_type: 'rect', x, y, width: 150, height: 90,
    style: { fill: '#172033', stroke: '#67e8f9', textColor: '#e2e8f0' }, label: { text: `Object ${index + 1}` },
    layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: index, revision: 0,
  }
  return [node.id, node]
}))
const edgePairs = [[0, 1], [1, 2], [0, 3], [1, 4], [2, 5], [3, 4], [4, 5]] as const
const edges = Object.fromEntries(edgePairs.map(([sourceIndex, targetIndex], index) => {
  const source = nodes[`node-${sourceIndex}`]
  const target = nodes[`node-${targetIndex}`]
  const sourceCentre = { x: source.x + source.width / 2, y: source.y + source.height / 2 }
  const targetCentre = { x: target.x + target.width / 2, y: target.y + target.height / 2 }
  const edge: CanvasEdge = {
    id: `edge-${index}`, board_id: 'board', source_node_id: source.id, target_node_id: target.id,
    source: {}, target: {},
    waypoints: [
      { x: sourceCentre.x + (targetCentre.x - sourceCentre.x) * .35 + 24, y: sourceCentre.y + (targetCentre.y - sourceCentre.y) * .35 - 22 },
      { x: sourceCentre.x + (targetCentre.x - sourceCentre.x) * .7 - 18, y: sourceCentre.y + (targetCentre.y - sourceCentre.y) * .7 + 26 },
    ],
    routing: 'smoothstep', style: { manualRoute: true, stroke: '#a78bfa' }, label: `Route ${index + 1}`,
    directed: true, rewirable: true, sort_order: nodes.length + index, revision: 0,
  }
  return [edge.id, edge]
}))
const board: BoardDocument = {
  id: 'board', name: 'Routed edge group drag fixture', revision: 0, nodes, edges,
  order: [...Object.keys(nodes), ...Object.keys(edges)], layers: [],
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
}
const store = createCanvasStore(board)
const engine = new CanvasEngine({ host, store, snapshot: store.data.snapshot, theme: DEFAULT_APP_THEME.canvas })
await engine.mount()

Object.assign(window, {
  edgeGroupDragFixture: {
    store,
    snapshot: () => structuredClone(store.doc.board),
    selection: () => ({ nodes: [...store.$selection.get().nodes], edges: [...store.$selection.get().edges] }),
  },
})
document.body.dataset.ready = 'true'
