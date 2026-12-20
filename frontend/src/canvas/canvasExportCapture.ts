import type { CanvasStore } from './engine/store'
import type { BoardDocument, BoardSnapshot } from '../types'
import type { CanvasExportSettings } from './exportSettings'
import { isCanvasEdgeHidden, isCanvasLayerHidden } from './layers'
import { catalogueLabelLocalPosition, catalogueLabelPlacement, usesStandaloneNodeNameplate } from './catalogueLabelPlacement'
import { resolveNodeFontFamily, resolveNodeFontSize } from './nodeAppearance'
import { nodeVisualSize } from '../timeline/visualGeometry'

export interface CanvasExportFrame { x: number; y: number; width: number; height: number }
export interface CanvasCaptureOptions {
  settings: CanvasExportSettings
  area?: CanvasExportFrame | null
  renderOverlay?: (store: CanvasStore, viewport: {width:number;height:number}, host:HTMLElement, resolution:number) => Promise<Blob | null>
}

/** The export inventory comes from the live document, never a second saved snapshot. */
export function canvasExportBoard(board: BoardDocument, selection: { nodes: ReadonlySet<string>; edges: ReadonlySet<string> }, scope: string): BoardDocument {
  const available = Object.values(board.nodes).filter(node => !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
  const ids = new Set(available.map(node => node.id))
  if (scope === 'selection') {
    const selected = new Set([...selection.nodes].filter(id => ids.has(id)))
    // Selecting a container exports its visible contents, including nested children.
    let changed = true
    while (changed) {
      changed = false
      for (const node of available) if (node.parent_node_id && selected.has(node.parent_node_id) && !selected.has(node.id)) { selected.add(node.id); changed = true }
    }
    for (const id of ids) if (!selected.has(id)) ids.delete(id)
  }
  const nodes = Object.fromEntries(available.filter(node => ids.has(node.id)).map(node => [node.id, structuredClone(node)]))
  const edges = Object.fromEntries(Object.values(board.edges).filter(edge => {
    if (isCanvasEdgeHidden(board, edge)) return false
    if (edge.source_node_id && !ids.has(edge.source_node_id)) return false
    if (edge.target_node_id && !ids.has(edge.target_node_id)) return false
    return scope !== 'selection' || selection.edges.has(edge.id) || Boolean(edge.source_node_id && edge.target_node_id && ids.has(edge.source_node_id) && ids.has(edge.target_node_id))
  }).map(edge => [edge.id, structuredClone(edge)]))
  if (scope === 'selection' && !Object.keys(nodes).length && !Object.keys(edges).length) throw new Error('Select at least one canvas object before exporting.')
  const order = [...new Set([...board.order, ...Object.keys(nodes), ...Object.keys(edges)])].filter(id => nodes[id] || edges[id])
  return { ...structuredClone(board), nodes, edges, order }
}

export function canvasExportFrame(board: BoardDocument, snapshot: BoardSnapshot, scope: string, area?: CanvasExportFrame | null): CanvasExportFrame {
  if (scope === 'area') {
    if (!area || ![area.x, area.y, area.width, area.height].every(Number.isFinite) || area.width <= 0 || area.height <= 0) throw new Error('Draw an export area before exporting.')
    return { ...area }
  }
  const points: Array<{x: number; y: number}> = []
  for (const node of Object.values(board.nodes)) {
    const size = nodeVisualSize(node, snapshot, board)
    // Leave room for movable nameplates and the process title above its container.
    const gap = Math.max(64, (Number(node.label.fontSize) || 16) * 2.5)
    points.push({x:node.x-gap,y:node.y-gap},{x:node.x+size.width+gap,y:node.y+size.height+gap})
    points.push(...exportNameplateBounds(node, size))
    if (node.label.anchor === 'free') points.push({x:node.x+size.width/2+(Number(node.label.offsetX)||0)-gap,y:node.y+size.height/2+(Number(node.label.offsetY)||0)-gap},{x:node.x+size.width/2+(Number(node.label.offsetX)||0)+gap,y:node.y+size.height/2+(Number(node.label.offsetY)||0)+gap})
  }
  for (const edge of Object.values(board.edges)) {
    const route = [...edge.waypoints]
    for (const end of [edge.source,edge.target]) if (typeof end.x === 'number' && typeof end.y === 'number') route.push({x:end.x,y:end.y})
    for (const point of route) points.push({x:point.x-32,y:point.y-32},{x:point.x+32,y:point.y+32})
  }
  if (!points.length) return {x:-400,y:-300,width:800,height:600}
  const x=Math.floor(Math.min(...points.map(point=>point.x))), y=Math.floor(Math.min(...points.map(point=>point.y)))
  return {x,y,width:Math.max(64,Math.ceil(Math.max(...points.map(point=>point.x)))-x),height:Math.max(64,Math.ceil(Math.max(...points.map(point=>point.y)))-y)}
}

/** Include the complete movable label, including rotated or long nameplates. */
function exportNameplateBounds(node: BoardDocument['nodes'][string], size: {width:number;height:number}) {
  if (!usesStandaloneNodeNameplate(node.label.anchor, node.node_type === 'icon', node.node_type)) return []
  const text=String(node.label.text || '').trim()
  if (!text) return []
  const fontSize=resolveNodeFontSize(node.label.fontSize,16)
  const lines=text.split('\n')
  let textWidth=Math.max(...lines.map(line=>line.length*fontSize*.8))
  // Browser font metrics match the font used for the live canvas. The fallback
  // also keeps this calculation usable in non-browser document tests.
  if (typeof CanvasRenderingContext2D !== 'undefined') {
    const context=document.createElement('canvas').getContext('2d')
    if(context) { context.font=`700 ${fontSize}px ${resolveNodeFontFamily(node.label.fontFamily)}`;textWidth=Math.max(...lines.map(line=>context.measureText(line).width)) }
  }
  const width=textWidth+24, height=fontSize*1.5*lines.length+12
  const anchor=String(node.label.anchor || 'bottom')
  let x=node.x+size.width/2, y=node.y+size.height+10+height/2, rotation=Number(node.label.rotation)||0
  if(node.node_type==='rect') {
    const placement=catalogueLabelLocalPosition({...node,...size},catalogueLabelPlacement(node),{width,height})
    x=node.x+placement.x;y=node.y+placement.y;rotation=placement.rotation
  } else if(anchor==='top') y=node.y-14-height/2
  else if(anchor==='top-left') {x=node.x+width/2;y=node.y-14-height/2}
  else if(anchor==='top-right') {x=node.x+size.width-width/2;y=node.y-14-height/2}
  else if(anchor==='center') y=node.y+size.height/2
  else if(anchor==='free') {x+=Number(node.label.offsetX)||0;y=node.y+size.height/2+(Number(node.label.offsetY)||0)}
  else if(anchor==='left' || anchor==='right') {
    x=anchor==='left'?node.x-14-height/2:node.x+size.width+14+height/2;y=node.y+size.height/2
    rotation=Number.isFinite(Number(node.label.rotation))?Number(node.label.rotation):anchor==='left'?-Math.PI/2:Math.PI/2
  }
  const halfWidth=(Math.abs(Math.cos(rotation))*width+Math.abs(Math.sin(rotation))*height)/2+8
  const halfHeight=(Math.abs(Math.sin(rotation))*width+Math.abs(Math.cos(rotation))*height)/2+8
  return [{x:x-halfWidth,y:y-halfHeight},{x:x+halfWidth,y:y+halfHeight}]
}
