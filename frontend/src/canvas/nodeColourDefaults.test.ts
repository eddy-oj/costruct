import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import {
  bpmnColourIsAutomatic, canvasShapeStyle, DEFAULT_BPMN_GROUP_FILL, DEFAULT_BPMN_GROUP_FILL_OPACITY, explicitColourFlag,
  NODE_COLOUR_KINDS, nodeColourKind, normalizeNodeColourDefaults, projectBpmnColour, projectFillOpacity, serializeNodeColourDefaults,
} from './nodeColourDefaults'

const node = (node_type: string, style: Record<string, unknown> = {}) => ({ node_type, style }) as Pick<CanvasNode, 'node_type' | 'style'>

describe('project node colour defaults', () => {
  it('keeps only known kinds, allowed attributes and valid values', () => {
    expect(normalizeNodeColourDefaults({ version: 1, kinds: {
      bpmnGroup: { fill: '#ABCDEF', fillOpacity: 1.734, stroke: 'blue', textColor: '#123456', extra: '#ffffff' },
      bpmnEvent: { fill: '#00ff00', fillOpacity: 0.5, textColor: '#ff0000' },
      bpmnLane: { fillOpacity: Number.NaN },
      mystery: { fill: '#ffffff' },
    } })).toEqual({
      bpmnGroup: { fill: '#abcdef', fillOpacity: 1, textColor: '#123456' },
      bpmnEvent: { fill: '#00ff00' },
    })
    expect(normalizeNodeColourDefaults({ canvasText: { textColor: '#222222' } })).toEqual({ canvasText: { textColor: '#222222' } })
    expect(normalizeNodeColourDefaults({ bpmnGroup: { fillOpacity: -2.345 } })).toEqual({ bpmnGroup: { fillOpacity: 0 } })
    expect(normalizeNodeColourDefaults(null)).toEqual({})
    expect(normalizeNodeColourDefaults([])).toEqual({})
    expect(serializeNodeColourDefaults({ bpmnTask: { stroke: '#AAAAAA' } })).toEqual({ version: 1, kinds: { bpmnTask: { stroke: '#aaaaaa' } } })
  })

  it('maps node types to colour kinds', () => {
    expect(nodeColourKind(node('bpmnContainer'))).toBe('bpmnProcess')
    expect(nodeColourKind(node('bpmnPool'))).toBe('bpmnProcess')
    expect(nodeColourKind(node('bpmnCallActivity'))).toBe('bpmnTask')
    for (const type of ['bpmnStartEvent', 'bpmnEndEvent', 'bpmnIntermediateEvent', 'bpmnBoundaryEvent']) expect(nodeColourKind(node(type))).toBe('bpmnEvent')
    expect(nodeColourKind(node('bpmnDataStore'))).toBe('bpmnData')
    expect(nodeColourKind(node('circle'))).toBe('canvasShape')
    expect(nodeColourKind(node('text'))).toBe('canvasText')
    expect(nodeColourKind(node('image'))).toBeNull()
    expect(NODE_COLOUR_KINDS.filter((info) => !info.live).map((info) => info.kind)).toEqual(['canvasShape', 'canvasText'])
  })

  it('applies a project default only to automatic BPMN colours', () => {
    const defaults = { bpmnTask: { fill: '#fef3c7', stroke: '#b45309', textColor: '#111111' }, bpmnEvent: { stroke: '#00aa00' } }
    expect(bpmnColourIsAutomatic(node('bpmnTask', { fill: '#ffffff' }), 'fill')).toBe(true)
    expect(projectBpmnColour(node('bpmnTask', { fill: '#ffffff', stroke: '#27abaa', textColor: '#15130e' }), 'fill', defaults)).toBe('#fef3c7')
    expect(projectBpmnColour(node('bpmnTask', { stroke: '#27abaa' }), 'stroke', defaults)).toBe('#b45309')
    expect(projectBpmnColour(node('bpmnTask', { textColor: '#15130e' }), 'textColor', defaults)).toBe('#111111')
    // A chosen colour wins, including a chosen built-in colour.
    expect(projectBpmnColour(node('bpmnTask', { fill: '#ff0000' }), 'fill', defaults)).toBeNull()
    expect(projectBpmnColour(node('bpmnTask', { fill: '#ffffff', fillExplicit: true }), 'fill', defaults)).toBeNull()
    expect(projectBpmnColour(node('bpmnStartEvent', { stroke: '#28c76f' }), 'stroke', defaults)).toBe('#00aa00')
    // Attributes a kind does not offer, and non-BPMN kinds, are never live.
    expect(projectBpmnColour(node('bpmnStartEvent', {}), 'textColor', { bpmnEvent: { textColor: '#000000' } })).toBeNull()
    expect(projectBpmnColour(node('rect', {}), 'fill', { canvasShape: { fill: '#000000' } })).toBeNull()
    expect(explicitColourFlag('stroke')).toBe('strokeExplicit')
  })

  it('uses the node fill opacity, then the project default, then the fallback', () => {
    const defaults = { bpmnLane: { fillOpacity: 0.4 } }
    expect(projectFillOpacity(node('bpmnLane', { fillOpacity: 0.2 }), defaults, 0.12)).toBe(0.2)
    expect(projectFillOpacity(node('bpmnLane', { fillOpacity: 0 }), defaults, 0.12)).toBe(0)
    expect(projectFillOpacity(node('bpmnLane'), defaults, 0.12)).toBe(0.4)
    expect(projectFillOpacity(node('bpmnLane'), {}, 0.12)).toBe(0.12)
  })

  it('seeds new shapes and text with the project defaults', () => {
    const base = { fill: '#0f2740', fillOpacity: 1, stroke: '#64748b', textColor: '#e2e8f0' }
    expect(canvasShapeStyle('rect', base, {})).toEqual(base)
    expect(canvasShapeStyle('circle', base, { canvasShape: { fill: '#111111', fillOpacity: 0.5, stroke: '#222222' } }))
      .toEqual({ ...base, fill: '#111111', fillOpacity: 0.5, stroke: '#222222' })
    expect(canvasShapeStyle('text', base, { canvasText: { textColor: '#333333' }, canvasShape: { fill: '#111111' } }))
      .toEqual({ ...base, textColor: '#333333', textColorExplicit: true })
  })

  it('defaults groups to a translucent neutral grey', () => {
    expect(DEFAULT_BPMN_GROUP_FILL).toBe('#c2c2c2')
    expect(DEFAULT_BPMN_GROUP_FILL_OPACITY).toBe(0.35)
  })
})
