import { describe, expect, it } from 'vitest'
import { createInkNode, DEFAULT_INK_SETTINGS, inkBounds, inkPathTouches, inkWorldPoints, MAX_INK_POINTS, precisionEraseInk, recogniseInk, sampleInkPoint, simplifyInkPoints, type InkPoint } from './ink'

const point = (x: number, y: number, pressure = .5): InkPoint => ({ x, y, pressure })
const rectangle = [point(10, 10), point(90, 11), point(92, 60), point(11, 61), point(10, 10)]
const ellipse = Array.from({ length: 33 }, (_, index) => point(50 + Math.cos(index / 32 * Math.PI * 2) * 40, 40 + Math.sin(index / 32 * Math.PI * 2) * 28))

describe('ink geometry', () => {
  it('samples safely, clamps pressure and caps long strokes', () => {
    let points: InkPoint[] = []
    for (let index = 0; index < MAX_INK_POINTS + 80; index += 1) points = sampleInkPoint(points, point(index, index % 3, index % 2 ? 2 : -1), 0)
    expect(points).toHaveLength(MAX_INK_POINTS)
    expect(points.every((value) => value.pressure >= 0 && value.pressure <= 1)).toBe(true)
    expect(points.at(-1)?.x).toBe(MAX_INK_POINTS + 79)
  })

  it('simplifies straight paths and computes padded bounds', () => {
    const source = Array.from({ length: 100 }, (_, index) => point(index, index * .01))
    expect(simplifyInkPoints(source, 1)).toHaveLength(2)
    expect(inkBounds(source, 2)).toMatchObject({ x: -2, y: -2, width: 103 })
  })

  it('recognises line, rectangle, ellipse and arrow fixtures locally', () => {
    expect(recogniseInk([point(0, 0), point(25, .2), point(50, 0)])).toMatchObject({ geometry: 'line' })
    expect(recogniseInk(rectangle)).toMatchObject({ geometry: 'rectangle' })
    expect(recogniseInk(ellipse)).toMatchObject({ geometry: 'ellipse' })
    const arrow = [point(0, 50), point(30, 40), point(70, 25), point(100, 10), point(84, 11), point(100, 10), point(91, 26)]
    expect(recogniseInk(arrow)).toMatchObject({ geometry: 'arrow' })
  })

  it('stores compact local points and preserves pressure in world coordinates', () => {
    const node = createInkNode({ boardId: 'board', points: [point(100, 200, .1), point(160, 220, .9)], layerIndex: 2, sortOrder: 4, settings: DEFAULT_INK_SETTINGS })
    expect(node).toMatchObject({ node_type: 'ink', layer_index: 2, model_object_id: undefined, payload: { canvasAnnotation: true, ink: { version: 1, geometry: 'freehand' } } })
    expect(inkWorldPoints(node).map((value) => value.pressure)).toEqual([.1, .9])
  })

  it('detects whole-stroke erasing and splits precision-erased paths', () => {
    const node = createInkNode({ boardId: 'board', points: [point(0, 0), point(20, 0), point(40, 0), point(60, 0), point(80, 0)], layerIndex: 0, sortOrder: 0, settings: DEFAULT_INK_SETTINGS })
    const eraser = [point(40, -10), point(40, 10)]
    expect(inkPathTouches(node, eraser, 7)).toBe(true)
    const pieces = precisionEraseInk(node, eraser, 7)
    expect(pieces).toHaveLength(2)
    expect(pieces.every((piece) => piece.length >= 2)).toBe(true)
  })
})
