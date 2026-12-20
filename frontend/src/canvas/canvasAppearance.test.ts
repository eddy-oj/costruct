import { describe, expect, it } from 'vitest'
import { createAppTheme } from '../theme/costructTheme'
import type { CanvasNode } from '../types'
import { canvasContrastRatio, canvasDbmlRelationshipColors, canvasEdgeLabelPaint, canvasEdgeSelectionPaint, canvasEdgeStrokeColor, canvasNodeLabelBackgroundPaint, canvasNodeLabelColor, canvasReadableTextColor } from './canvasAppearance'

const nodeWithStyle = (style: Record<string, unknown>) => ({ style }) as Pick<CanvasNode, 'style'>

describe('theme-aware canvas labels', () => {
  it('chooses readable action text for every product palette in both modes', () => {
    for (const mode of ['dark', 'light'] as const) {
      for (const key of ['blue', 'cyan', 'magenta', 'violet', 'green', 'amber', 'red'] as const) {
        const theme = createAppTheme(key, mode).canvas
        expect(canvasContrastRatio(canvasReadableTextColor(theme.primary), theme.primary)).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  it.each(['#0f172a', '#15130e', '#d1fae5', '#dce8f5', '#e2e8f0', '#e9e3d6', '#eef4fb', '#f8fafc'])(
    'preserves saved text colour %s across theme switches and label backgrounds',
    (textColor) => {
      const node = nodeWithStyle({ textColor })
      const originalStyle = { ...node.style }
      for (const mode of ['dark', 'light', 'dark'] as const) {
        const theme = createAppTheme('blue', mode).canvas
        for (const surface of [0x10283e, 0x000000, 0xffffff, theme.labelSurface]) {
          expect(canvasNodeLabelColor(node, theme, surface)).toBe(Number.parseInt(textColor.slice(1), 16))
        }
      }
      expect(node.style).toEqual(originalStyle)
    },
  )

  it('keeps labels without a saved colour readable on a dark node in light mode', () => {
    const light = createAppTheme('blue', 'light').canvas
    expect(canvasNodeLabelColor(nodeWithStyle({}), light, 0x0b1220)).toBe(0xeef4fb)
    expect(canvasNodeLabelColor(nodeWithStyle({ textColor: 'invalid' }), light, 0x0b1220)).toBe(0xeef4fb)
  })

  it('preserves custom colours, including a legacy colour explicitly chosen by the user', () => {
    const light = createAppTheme('blue', 'light').canvas
    expect(canvasNodeLabelColor(nodeWithStyle({ textColor: '#abcdef' }), light)).toBe(0xabcdef)
    expect(canvasNodeLabelColor(nodeWithStyle({ textColor: '#e2e8f0', textColorExplicit: true }), light)).toBe(0xe2e8f0)
  })

  it('keeps automatic label backgrounds transparent inside and black outside', () => {
    expect(canvasNodeLabelBackgroundPaint(nodeWithStyle({}), false)).toEqual({
      color: 0x000000, alpha: 0, explicit: false,
    })
    expect(canvasNodeLabelBackgroundPaint(nodeWithStyle({}), true)).toEqual({
      color: 0x000000, alpha: 0.95, explicit: false,
    })
  })

  it('preserves an explicit label background regardless of placement', () => {
    const node = nodeWithStyle({
      labelBackgroundColor: '#123456',
      labelBackgroundColorExplicit: true,
      labelBackgroundOpacity: 0.4,
    })
    expect(canvasNodeLabelBackgroundPaint(node, false)).toEqual({
      color: 0x123456, alpha: 0.4, explicit: true,
    })
    expect(canvasNodeLabelBackgroundPaint(node, true)).toEqual({
      color: 0x123456, alpha: 0.4, explicit: true,
    })
  })

  it('uses the theme for edge labels until a label colour is set', () => {
    const light = createAppTheme('blue', 'light').canvas
    expect(canvasEdgeLabelPaint(light).text).toBe(light.foreground)
    expect(canvasEdgeLabelPaint(light, { labelTextColor: '#123456', labelTextColorExplicit: true }).text).toBe(0x123456)
  })
})

describe('connected edge emphasis', () => {
  const theme = createAppTheme('blue').canvas
  const edge = { id: 'edge', source_node_id: 'source', target_node_id: 'target' }
  const paint = (nodes: string[] = [], edges: string[] = [], candidate = edge) =>
    canvasEdgeSelectionPaint(candidate, { nodes: new Set(nodes), edges: new Set(edges) }, theme, 0x123456, 0xabcdef)

  it.each(['source', 'target'])('highlights either endpoint (%s) without selecting the edge', (id) => {
    expect(paint([id])).toEqual({ connected: true, selected: false, emphasized: true, color: theme.edgeHighlight, width: 4 })
  })

  it('highlights the union of direct connections, including self-connections', () => {
    expect(paint(['other', 'target']).connected).toBe(true)
    expect(paint(['source'], [], { ...edge, target_node_id: 'source' }).connected).toBe(true)
  })

  it('does not infer connectivity from parent containers or disconnected nodes', () => {
    expect(paint(['container', 'disconnected'])).toMatchObject({ connected: false, selected: false, color: 0x123456, width: 2 })
    expect(canvasEdgeSelectionPaint({ ...edge, source_node_id: null, target_node_id: null }, { nodes: new Set(['source']), edges: new Set() }, theme, 0x123456, 0xabcdef).connected).toBe(false)
  })

  it('preserves explicit edge selection and restores original paint when cleared', () => {
    expect(paint([], ['edge'])).toMatchObject({ selected: true, connected: false, color: 0xabcdef, width: 4 })
    expect(paint(['source'], ['edge'])).toMatchObject({ selected: true, connected: true, color: theme.edgeHighlight })
    expect(paint()).toMatchObject({ selected: false, connected: false, color: 0x123456, width: 2 })
  })

  it('never mutates selection or saved edge styling', () => {
    const selection = { nodes: new Set(['source']), edges: new Set<string>() }
    const candidate = { ...edge, style: { stroke: '#123456' } }
    const before = JSON.stringify(candidate)
    canvasEdgeSelectionPaint(candidate, selection, theme, 0x123456, 0xabcdef)
    expect([...selection.nodes]).toEqual(['source'])
    expect([...selection.edges]).toEqual([])
    expect(JSON.stringify(candidate)).toBe(before)
  })
})

describe('theme-aware edge strokes', () => {
  it('uses the matching theme stroke without changing the stored fallback', () => {
    const style = { stroke: '#334155', strokeLightTheme: '#1f5670', strokeDarkTheme: '#9ad5eb' }
    expect(canvasEdgeStrokeColor(style, createAppTheme('blue', 'light').canvas)).toBe(0x1f5670)
    expect(canvasEdgeStrokeColor(style, createAppTheme('blue', 'dark').canvas)).toBe(0x9ad5eb)
    expect(style.stroke).toBe('#334155')
  })
})

describe('DBML relationship contrast', () => {
  it('uses the DBML stroke on dark surfaces and a legible substitute on light surfaces', () => {
    const dark = createAppTheme('blue', 'dark').canvas
    const light = createAppTheme('blue', 'light').canvas
    expect(canvasDbmlRelationshipColors('#27abaa', dark).normal).toBe(0x27abaa)
    expect(canvasDbmlRelationshipColors('#27abaa', light).normal).not.toBe(light.primary)
    expect(canvasDbmlRelationshipColors('#27abaa', light).normal).not.toBe(0x27abaa)
    expect(canvasDbmlRelationshipColors('#000010', dark).normal).not.toBe(0x000010)
    expect(canvasDbmlRelationshipColors('#ffffff', light).normal).not.toBe(0xffffff)
  })

  it('gives connected relationships a contrasting highlight in both themes', () => {
    for (const mode of ['dark', 'light'] as const) {
      const theme = createAppTheme('blue', mode).canvas
      const colors = canvasDbmlRelationshipColors('#27abaa', theme)
      const edge = { id: 'edge', source_node_id: 'table', target_node_id: 'other' }
      const paint = canvasEdgeSelectionPaint(edge, { nodes: new Set(['table']), edges: new Set<string>() }, theme, colors.normal, colors.highlighted, colors.highlighted)
      expect(paint).toMatchObject({ connected: true, selected: false, color: colors.highlighted, width: 4 })
      expect(colors.highlighted).not.toBe(colors.normal)
    }
  })
})
