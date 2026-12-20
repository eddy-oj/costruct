import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import {
  catalogueLabelLocalPosition,
  catalogueLabelPlacementAtScreenPoint,
  clampFreeCatalogueLabel,
  MAX_FREE_CATALOGUE_LABEL_GAP,
  standaloneNodeNameplateIsOutside,
  usesStandaloneNodeNameplate,
} from './catalogueLabelPlacement'

const node = (label: CanvasNode['label'] = { text: 'Service', anchor: 'inside' }): CanvasNode => ({
  id: 'node', board_id: 'board', node_type: 'icon', x: 100, y: 200, width: 150, height: 100,
  style: {}, label, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: { icon: '◆', canvasStockItem: true }, sort_order: 0, revision: 0,
})

describe('catalogue label placement', () => {
  const project = (x: number, y: number) => ({ x, y, visible: true })
  const unproject = (point: { x: number; y: number }) => point

  it.each([
    ['center', 175, 250, 0],
    ['top-left', 100, 200, 0],
    ['top', 175, 200, 0],
    ['top-right', 250, 200, 0],
    ['bottom', 175, 300, 0],
    ['left', 100, 250, -Math.PI / 2],
    ['right', 250, 250, Math.PI / 2],
  ] as const)('snaps to the %s anchor and supplies its rotation', (anchor, x, y, rotation) => {
    expect(catalogueLabelPlacementAtScreenPoint(node(), { x, y }, project, unproject)).toEqual({ anchor, rotation })
  })

  it('stores a free offset when the pointer is away from sticky anchors', () => {
    expect(catalogueLabelPlacementAtScreenPoint(node(), { x: 205, y: 225 }, project, unproject, 10)).toEqual({
      anchor: 'free', offsetX: 30, offsetY: -25, rotation: 0,
    })
  })

  it('limits free labels to the Costruct-style maximum gap around the node', () => {
    const placement = clampFreeCatalogueLabel(node(), { anchor: 'free', offsetX: 1000, offsetY: 0, rotation: .2 })
    expect(placement.offsetX).toBe(75 + MAX_FREE_CATALOGUE_LABEL_GAP)
    expect(placement.rotation).toBe(.2)
  })

  it('keeps top and side sticky groups inside the node and rotates side groups', () => {
    expect(catalogueLabelLocalPosition(node(), { anchor: 'top' }, { width: 80, height: 24 })).toEqual({ x: 75, y: 21, rotation: 0 })
    expect(catalogueLabelLocalPosition(node(), { anchor: 'top-left' }, { width: 80, height: 24 })).toEqual({ x: 49, y: 21, rotation: 0 })
    expect(catalogueLabelLocalPosition(node(), { anchor: 'top-right' }, { width: 80, height: 24 })).toEqual({ x: 101, y: 21, rotation: 0 })
    expect(catalogueLabelLocalPosition(node(), { anchor: 'bottom' }, { width: 80, height: 24 })).toEqual({ x: 75, y: 79, rotation: 0 })
    expect(catalogueLabelLocalPosition(node(), { anchor: 'left' }, { width: 80, height: 24 })).toEqual({ x: 21, y: 50, rotation: -Math.PI / 2 })
    expect(catalogueLabelLocalPosition(node(), { anchor: 'right' }, { width: 80, height: 24 })).toEqual({ x: 129, y: 50, rotation: Math.PI / 2 })
  })
})

describe('standalone node nameplate policy', () => {
  it.each(['top', 'bottom', 'left', 'right', 'free'])('keeps the %s nameplate for ordinary nodes', (anchor) => {
    expect(usesStandaloneNodeNameplate(anchor, false)).toBe(true)
  })

  it.each(['top', 'bottom', 'left', 'right', 'free'])('does not duplicate a catalogue caption at %s', (anchor) => {
    expect(usesStandaloneNodeNameplate(anchor, true)).toBe(false)
  })

  it.each(['center', 'top-left', 'top-right'])('keeps a rectangle nameplate draggable after snapping to %s', (anchor) => {
    expect(usesStandaloneNodeNameplate(anchor, false, 'rect')).toBe(true)
  })

  it.each(['center', 'top-left', 'top-right'])('keeps a container nameplate draggable after snapping to %s', (anchor) => {
    expect(usesStandaloneNodeNameplate(anchor, false, 'container')).toBe(true)
  })

  it('leaves explicitly in-shape rectangle text in place', () => {
    expect(usesStandaloneNodeNameplate('inside', false, 'rect')).toBe(false)
  })

  it('classifies a rectangle sticky label by its actual extents', () => {
    const rectangle = { ...node({ text: 'Activity', anchor: 'center' }), node_type: 'rect' as const, payload: {} }
    expect(standaloneNodeNameplateIsOutside(rectangle, { width: 90, height: 30 })).toBe(false)
    rectangle.label = { ...rectangle.label, anchor: 'free', offsetX: 120, offsetY: 0 }
    expect(standaloneNodeNameplateIsOutside(rectangle, { width: 90, height: 30 })).toBe(true)
  })

  it('treats ordinary top and bottom nameplates as outside the node', () => {
    const ordinary = { ...node({ text: 'Activity', anchor: 'bottom' }), node_type: 'circle' as const, payload: {} }
    expect(standaloneNodeNameplateIsOutside(ordinary, { width: 90, height: 30 })).toBe(true)
  })
})
