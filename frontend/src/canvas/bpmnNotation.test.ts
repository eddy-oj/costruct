import { describe, expect, it } from 'vitest'
import type { CanvasEdge } from '../types'
import {
  bpmnDrawioEdgeStyle,
  bpmnLineDashPattern,
  bpmnPdfEdgeStyle,
  canvasEdgeNotation,
  resolveBpmnFlowNotation,
} from './bpmnNotation'

const edge = (style: Record<string, unknown>, directed = true): Pick<CanvasEdge, 'directed' | 'style'> => ({ style, directed })

describe('BPMN 2.0.2 edge notation', () => {
  it('keeps sequence flow solid with a filled target arrow', () => {
    expect(canvasEdgeNotation(edge({ bpmnFlow: true, bpmnFlowKind: 'sequence', lineStyle: 'dotted' }, false))).toEqual({
      flowKind: 'sequence', linePattern: 'solid', sourceMarker: 'none', targetMarker: 'filled-arrow',
    })
    expect(canvasEdgeNotation(edge({ bpmnFlow: true }))).toEqual({
      flowKind: 'sequence', linePattern: 'solid', sourceMarker: 'none', targetMarker: 'filled-arrow',
    })
  })

  it('uses a dashed line, open source circle, and open target arrow for message flow', () => {
    expect(resolveBpmnFlowNotation('message')).toEqual({
      flowKind: 'message', linePattern: 'dashed', sourceMarker: 'open-circle', targetMarker: 'open-arrow',
    })
    expect(bpmnDrawioEdgeStyle(edge({ bpmnFlow: true, bpmnFlowKind: 'message' }))).toContain(
      'dashed=1;dashPattern=8 6;startArrow=oval;startFill=0;endArrow=open;endFill=0;',
    )
  })

  it.each(['data_input', 'data_output'] as const)('gives Canvas, PDF, and Draw.io the same dotted open-arrow notation for %s association', (flowKind) => {
    const canvasNotation = canvasEdgeNotation(edge({ bpmnFlow: true, bpmnFlowKind: flowKind }))
    expect(canvasNotation).toEqual({
      flowKind, linePattern: 'dotted', sourceMarker: 'none', targetMarker: 'open-arrow',
    })
    expect(bpmnPdfEdgeStyle(edge({ bpmnFlow: true, bpmnFlowKind: flowKind }), 2)).toEqual({
      ...canvasNotation,
      dashPattern: [.5, 2.5],
      lineCap: 'round',
    })
    expect(bpmnDrawioEdgeStyle(edge({ bpmnFlow: true, bpmnFlowKind: flowKind }))).toContain(
      'dashed=1;dashPattern=1 5;startArrow=none;endArrow=open;endFill=0;',
    )
  })

  it('honours none, one, and both association directions without inventing filled arrows', () => {
    expect(resolveBpmnFlowNotation('association', 'none')).toMatchObject({ sourceMarker: 'none', targetMarker: 'none' })
    expect(resolveBpmnFlowNotation('association', 'one')).toMatchObject({ sourceMarker: 'none', targetMarker: 'open-arrow' })
    expect(resolveBpmnFlowNotation('association', 'both')).toMatchObject({ sourceMarker: 'open-arrow', targetMarker: 'open-arrow' })
  })

  it('keeps ordinary connectors on their existing generic marker path', () => {
    expect(canvasEdgeNotation(edge({}))).toMatchObject({ flowKind: null, linePattern: 'solid', targetMarker: 'filled-arrow' })
    expect(canvasEdgeNotation(edge({ lineStyle: 'dashed' }, false))).toMatchObject({ flowKind: null, linePattern: 'dashed', targetMarker: 'none' })
    expect(bpmnLineDashPattern('solid')).toEqual([])
    expect(bpmnLineDashPattern('dashed', 2)).toEqual([4, 3])
    expect(bpmnLineDashPattern('dotted', 2)).toEqual([.5, 2.5])
  })
})
