import type { CanvasEdge } from '../types'

/** New canvas connectors use the user-facing Elbow route unless explicitly overridden. */
export const DEFAULT_CANVAS_EDGE_ROUTING: CanvasEdge['routing'] = 'smoothstep'
