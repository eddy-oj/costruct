import type { BpmnFlowKind, CanvasEdge } from '../types'

export type BpmnLinePattern = 'solid' | 'dashed' | 'dotted'
export type BpmnEdgeMarker = 'none' | 'filled-arrow' | 'open-arrow' | 'open-circle'
export type BpmnAssociationDirection = 'none' | 'one' | 'both'

export interface BpmnEdgeNotation {
  flowKind: BpmnFlowKind | null
  linePattern: BpmnLinePattern
  sourceMarker: BpmnEdgeMarker
  targetMarker: BpmnEdgeMarker
}

export interface BpmnPdfEdgeStyle extends BpmnEdgeNotation {
  dashPattern: number[]
  lineCap: 'butt' | 'round'
}

const FLOW_KINDS = new Set<BpmnFlowKind>([
  'sequence',
  'message',
  'association',
  'data_input',
  'data_output',
  'conversation_link',
])

export function isBpmnFlowKind(value: unknown): value is BpmnFlowKind {
  return FLOW_KINDS.has(value as BpmnFlowKind)
}

export function bpmnFlowKind(edge: Pick<CanvasEdge, 'style'>): BpmnFlowKind | null {
  if (edge.style.bpmnFlow !== true) return null
  return isBpmnFlowKind(edge.style.bpmnFlowKind) ? edge.style.bpmnFlowKind : 'sequence'
}

export function bpmnAssociationDirection(value: unknown): BpmnAssociationDirection {
  return value === 'one' || value === 'both' ? value : 'none'
}

export function resolveBpmnFlowNotation(
  flowKind: BpmnFlowKind,
  associationDirection: BpmnAssociationDirection = 'none',
): BpmnEdgeNotation {
  if (flowKind === 'message') return {
    flowKind,
    linePattern: 'dashed',
    sourceMarker: 'open-circle',
    targetMarker: 'open-arrow',
  }
  if (flowKind === 'data_input' || flowKind === 'data_output') return {
    flowKind,
    linePattern: 'dotted',
    sourceMarker: 'none',
    targetMarker: 'open-arrow',
  }
  if (flowKind === 'association') return {
    flowKind,
    linePattern: 'dotted',
    sourceMarker: associationDirection === 'both' ? 'open-arrow' : 'none',
    targetMarker: associationDirection === 'one' || associationDirection === 'both' ? 'open-arrow' : 'none',
  }
  if (flowKind === 'conversation_link') return {
    flowKind,
    linePattern: 'dashed',
    sourceMarker: 'none',
    targetMarker: 'none',
  }
  return {
    flowKind,
    linePattern: 'solid',
    sourceMarker: 'none',
    targetMarker: 'filled-arrow',
  }
}

/** Resolve the actual canvas notation. BPMN semantic kind wins over generic style toggles. */
export function canvasEdgeNotation(edge: Pick<CanvasEdge, 'directed' | 'style'>): BpmnEdgeNotation {
  const flowKind = bpmnFlowKind(edge)
  if (flowKind) return resolveBpmnFlowNotation(
    flowKind,
    bpmnAssociationDirection(edge.style.bpmnAssociationDirection),
  )
  const linePattern = edge.style.lineStyle === 'dotted'
    ? 'dotted'
    : edge.style.lineStyle === 'dashed' ? 'dashed' : 'solid'
  const bidirectional = edge.style.bidirectional === true
  return {
    flowKind: null,
    linePattern,
    sourceMarker: bidirectional ? 'filled-arrow' : 'none',
    targetMarker: edge.directed || bidirectional ? 'filled-arrow' : 'none',
  }
}

export function bpmnLineDashPattern(pattern: BpmnLinePattern, scale = 1): number[] {
  if (pattern === 'dashed') return [8 / scale, 6 / scale]
  if (pattern === 'dotted') return [1 / scale, 5 / scale]
  return []
}

export function bpmnCanvasLineStyle(flowKind: BpmnFlowKind): Record<string, string> {
  const { linePattern } = resolveBpmnFlowNotation(flowKind)
  return linePattern === 'solid' ? {} : { lineStyle: linePattern }
}

export function bpmnPdfEdgeStyle(
  edge: Pick<CanvasEdge, 'directed' | 'style'>,
  scale = 1,
): BpmnPdfEdgeStyle {
  const notation = canvasEdgeNotation(edge)
  return {
    ...notation,
    dashPattern: bpmnLineDashPattern(notation.linePattern, scale),
    lineCap: notation.linePattern === 'dotted' ? 'round' : 'butt',
  }
}

/** Draw.io visual-adapter style; canonical BPMN XML export never uses this mapping. */
export function bpmnDrawioEdgeStyle(edge: Pick<CanvasEdge, 'directed' | 'style'>) {
  const notation = canvasEdgeNotation(edge)
  const line = notation.linePattern === 'dashed'
    ? 'dashed=1;dashPattern=8 6;'
    : notation.linePattern === 'dotted' ? 'dashed=1;dashPattern=1 5;' : ''
  const start = notation.sourceMarker === 'open-circle'
    ? 'startArrow=oval;startFill=0;'
    : notation.sourceMarker === 'open-arrow' ? 'startArrow=open;startFill=0;' : 'startArrow=none;'
  const end = notation.targetMarker === 'filled-arrow'
    ? 'endArrow=block;endFill=1;'
    : notation.targetMarker === 'open-arrow' ? 'endArrow=open;endFill=0;' : 'endArrow=none;'
  return `edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;${line}${start}${end}`
}
