import type { BoardDocument, CanvasEdge, CanvasNode, Layer } from '../types'

export const DEFAULT_LAYER_COLOR = '#38bdf8'
export const LAYER_ACCENTS = ['#38bdf8', '#22d3ee', '#34d399', '#a3e635', '#fbbf24', '#fb7185', '#c084fc', '#818cf8']

export function canvasLayerCount(board: BoardDocument): number {
  const highestNodeLayer = Object.values(board.nodes).reduce(
    (highest, node) => Math.max(highest, Math.max(0, Math.floor(Number(node.layer_index) || 0))),
    0,
  )
  const highestEdgeLayer = Object.values(board.edges).reduce(
    (highest, edge) => Math.max(highest, canvasEdgeLayer(board, edge)),
    0,
  )
  return Math.max(1, board.layers.length, highestNodeLayer + 1, highestEdgeLayer + 1)
}

export function canvasLayer(board: BoardDocument, index: number): Layer {
  return board.layers[index] || { id: `implicit-layer-${index}`, name: index === 0 ? 'Ground' : `Layer ${index}` }
}

export function canvasDefaultLayerIndex(board: BoardDocument): number {
  const count = canvasLayerCount(board)
  const marked = board.layers.findIndex((layer, index) => index < count && layer.isDefault === true && layer.hidden !== true)
  if (marked >= 0) return marked
  return Array.from({ length: count }, (_, index) => index)
    .find((index) => !isCanvasLayerHidden(board, index)) ?? 0
}

export function isCanvasLayerHidden(board: BoardDocument, index: number): boolean {
  return board.layers[index]?.hidden === true
}

export function isCanvasNodeActive(board: BoardDocument, node: Pick<CanvasNode, 'hidden' | 'layer_index'>, activeLayer: number): boolean {
  return !node.hidden && node.layer_index === activeLayer && !isCanvasLayerHidden(board, node.layer_index)
}

export function isCanvasEdgeActive(board: BoardDocument, edge: CanvasEdge, activeLayer: number): boolean {
  return canvasEdgeLayer(board, edge) === activeLayer && !isCanvasEdgeHidden(board, edge)
}

export function isCanvasEdgeHidden(board: BoardDocument, edge: CanvasEdge): boolean {
  if (isCanvasLayerHidden(board, canvasEdgeLayer(board, edge))) return true
  if (edge.style.hierarchyRelationship === true
    && edge.source_node_id
    && edge.target_node_id
    && board.nodes[edge.target_node_id]?.parent_node_id === edge.source_node_id) return true
  const endpointIds = [edge.source_node_id, edge.target_node_id].filter((id): id is string => Boolean(id))
  if (!endpointIds.length) return false
  return endpointIds.some((id) => {
    const node = board.nodes[id]
    return !node || node.hidden || isCanvasLayerHidden(board, node.layer_index)
  })
}

export function canvasEdgeLayer(board: BoardDocument, edge: CanvasEdge): number {
  const override = Number(edge.style.layerOverride)
  if (Number.isFinite(override)) return Math.max(0, Math.floor(override))
  const endpointLayers = [edge.source_node_id, edge.target_node_id]
    .map((id) => id ? board.nodes[id]?.layer_index : undefined)
    .filter((value): value is number => Number.isFinite(value))
  return endpointLayers.length
    ? Math.max(0, ...endpointLayers)
    : Math.max(0, Math.floor(Number(edge.style.layerIndex) || 0))
}

export function isCanvasLayerSoloed(board: BoardDocument, index: number): boolean {
  const count = canvasLayerCount(board)
  return count > 1 && Array.from({ length: count }, (_, candidate) => candidate)
    .every((candidate) => isCanvasLayerHidden(board, candidate) === (candidate !== index))
}
