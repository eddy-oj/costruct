import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'

export const HIERARCHY_EDGE_STYLE_KEY = 'hierarchyRelationship'

export type CanvasNodeSemantics = 'model_object_placement' | 'canvas_annotation' | 'invalid_hybrid'

export function canvasNodeSemantics(node: CanvasNode | null | undefined): CanvasNodeSemantics {
  if (!node) return 'canvas_annotation'
  if (node.node_semantics) return node.node_semantics
  const canvasMarker = node.payload.canvasStockItem === true || node.payload.canvasAnnotation === true
  const referenceMarker = node.payload.modelObjectReference === true
  const nonModelReference = node.payload.projectUserReference === true || node.payload.boardReference === true
  if (!node.model_object_id) return referenceMarker ? 'invalid_hybrid' : 'canvas_annotation'
  if (canvasMarker || nonModelReference) return 'invalid_hybrid'
  return 'model_object_placement'
}

export const isModelObjectPlacement = (node: CanvasNode | null | undefined): node is CanvasNode & { model_object_id: string } =>
  Boolean(node?.model_object_id && canvasNodeSemantics(node) === 'model_object_placement')

/** Items carry reusable/project identity; plain drawing shapes do not. */
export function isSemanticCanvasItem(node: CanvasNode | null | undefined): node is CanvasNode {
  return isModelObjectPlacement(node)
}

export function isHierarchyEdge(
  edge: CanvasEdge | null | undefined,
): edge is CanvasEdge & { style: CanvasEdge['style'] & Record<typeof HIERARCHY_EDGE_STYLE_KEY, true> } {
  return Boolean(edge?.style[HIERARCHY_EDGE_STYLE_KEY] === true)
}

export function hierarchyEdgeForChild(board: BoardDocument, childId: string): CanvasEdge | undefined {
  return Object.values(board.edges).find((edge) => isHierarchyEdge(edge) && edge.target_node_id === childId)
}

export function relationshipDirection(edge: Pick<CanvasEdge, 'directed' | 'style'>): 'undirected' | 'source-to-target' | 'bidirectional' {
  if (edge.style.bidirectional === true) return 'bidirectional'
  return edge.directed ? 'source-to-target' : 'undirected'
}

export function relationshipKind(edge: CanvasEdge): 'hierarchy' | 'bpmn' | 'ordinary' {
  if (isHierarchyEdge(edge)) return 'hierarchy'
  if (edge.style.bpmnFlow === true) return 'bpmn'
  return 'ordinary'
}
