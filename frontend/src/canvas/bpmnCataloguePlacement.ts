import type { BpmnProcessGraph, CanvasEdge, CanvasNode } from '../types'

const offsetEndpoint = (value: { x?: number; y?: number; port?: string }, dx: number, dy: number) => ({
  ...value,
  ...(Number.isFinite(value.x) ? { x: value.x! + dx } : {}),
  ...(Number.isFinite(value.y) ? { y: value.y! + dy } : {}),
})

export function instantiateBpmnProcessGraph(
  graph: BpmnProcessGraph,
  options: { boardId: string; point: { x: number; y: number }; layerIndex: number; sortOrder: number },
): { process: CanvasNode; nodes: CanvasNode[]; edges: CanvasEdge[] } {
  const sourceNodes = graph.nodes.some((node) => node.id === graph.process.id)
    ? graph.nodes
    : [graph.process, ...graph.nodes]
  const ids = new Map(sourceNodes.map((node) => [node.id, crypto.randomUUID()]))
  const processId = ids.get(graph.process.id)
  if (!processId) throw new Error('The BPMN process graph does not contain its process container.')

  const dx = options.point.x - (graph.process.x + graph.process.width / 2)
  const dy = options.point.y - (graph.process.y + graph.process.height / 2)
  const nodes = sourceNodes.map((node, index): CanvasNode => {
    const payload = structuredClone(node.payload)
    if (typeof payload.bpmn_process_container_id === 'string' && ids.has(payload.bpmn_process_container_id)) {
      payload.bpmn_process_container_id = ids.get(payload.bpmn_process_container_id)!
    }
    if (typeof payload.bpmn_lane_id === 'string' && ids.has(payload.bpmn_lane_id)) {
      payload.bpmn_lane_id = ids.get(payload.bpmn_lane_id)!
    }
    return {
      ...structuredClone(node),
      id: ids.get(node.id)!,
      board_id: options.boardId,
      x: node.x + dx,
      y: node.y + dy,
      layer_index: options.layerIndex,
      parent_node_id: node.parent_node_id ? ids.get(node.parent_node_id) || null : null,
      payload,
      sort_order: options.sortOrder + index,
      revision: 0,
    }
  })
  const edges = graph.edges.map((edge, index): CanvasEdge => ({
    ...structuredClone(edge),
    id: crypto.randomUUID(),
    model_object_id: null,
    board_id: options.boardId,
    source_node_id: edge.source_node_id ? ids.get(edge.source_node_id) || null : null,
    target_node_id: edge.target_node_id ? ids.get(edge.target_node_id) || null : null,
    source: offsetEndpoint(edge.source, dx, dy),
    target: offsetEndpoint(edge.target, dx, dy),
    waypoints: edge.waypoints.map((waypoint) => ({ x: waypoint.x + dx, y: waypoint.y + dy })),
    sort_order: options.sortOrder + nodes.length + index,
    revision: 0,
  }))
  const process = nodes.find((node) => node.id === processId)!
  return { process, nodes, edges }
}
