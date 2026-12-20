import { describe, expect, it } from 'vitest'
import type { BoardSnapshot, Camera, CanvasNode } from '../types'
import { cameraForBoardContents, cameraForBoardOpening, cameraShowsBoardContent } from './fitCamera'
import { cameraLinearMatrix } from './cameraTransform'

const snapshot = {
  timelines: [], timelineTasks: [], lanes: [], tasks: [],
} as unknown as BoardSnapshot

const node = (patch: Partial<CanvasNode>): CanvasNode => ({
  id: 'node', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 100, height: 100,
  style: {}, label: {}, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: {}, sort_order: 0, revision: 0, ...patch,
})

describe('cameraForBoardContents', () => {
  it('uses projected bounds when fitting a tilted canvas', () => {
    const nodes = [node({ width: 1800, height: 900 })]
    const viewport = { width: 1400, height: 900 }
    const projection = { pitch: Math.PI * .34, yaw: -.18 }
    const fitted = cameraForBoardContents(nodes, snapshot, viewport, projection)
    const matrix = cameraLinearMatrix({ ...projection, zoom: fitted.zoom })
    const projectedWidth = Math.abs(matrix.a) * 1800 + Math.abs(matrix.c) * 900
    const projectedHeight = Math.abs(matrix.b) * 1800 + Math.abs(matrix.d) * 900

    expect(projectedWidth).toBeLessThanOrEqual(viewport.width - 180 + .001)
    expect(projectedHeight).toBeLessThanOrEqual(viewport.height - 210 + .001)
  })

  it('keeps flat-mode bounds independent of 3D layer spacing', () => {
    const nodes = [node({ id: 'lower', y: 200 }), node({ id: 'upper', y: 200, layer_index: 2 })]
    const fitted = cameraForBoardContents(nodes, snapshot, { width: 1000, height: 700 }, undefined, 80)

    expect(fitted.focusY).toBe(250)
  })

  it('frames interactive content about two zoom steps closer while retaining the wider export frame', () => {
    const fitted = cameraForBoardContents(
      [node({ width: 1000, height: 500 })],
      snapshot,
      { width: 1000, height: 700 },
    )
    const exported = cameraForBoardContents(
      [node({ width: 1000, height: 500 })],
      snapshot,
      { width: 1000, height: 700 },
      undefined, 0, undefined, 'export',
    )

    expect(fitted.zoom).toBeCloseTo(.5904)
    expect(exported.zoom).toBeCloseTo(.41)
    expect(fitted.zoom / exported.zoom).toBeCloseTo(1.44)
    expect(fitted.distance * fitted.zoom).toBeCloseTo(1200)
  })

  it('raises only the interactive small-board zoom cap', () => {
    const content = [node({ width: 100, height: 100 })]
    expect(cameraForBoardContents(content, snapshot, { width: 1000, height: 700 }).zoom).toBe(1.65)
    expect(cameraForBoardContents(content, snapshot, { width: 1000, height: 700 }, undefined, 0, undefined, 'export').zoom).toBe(1.15)
  })

  it('fits very large boards down to the two-percent overview limit', () => {
    const fitted = cameraForBoardContents([node({ width: 100_000, height: 50_000 })], snapshot, { width: 1000, height: 700 })
    expect(fitted.zoom).toBe(.02)
    expect(fitted.distance).toBe(60_000)
  })

  it('preserves a recent visible view but refits an off-content one', () => {
    const content = [node({ x: 100, y: 120, width: 300, height: 180 })]
    const viewport = { width: 1000, height: 700 }
    const boardCamera: Camera = { focusX: -10000, focusY: 0, zoom: .3, pitch: Math.PI / 2, distance: 4000, panX: 0, panY: 0, yaw: 0 }
    const recent = { ...boardCamera, focusX: 250, focusY: 210, zoom: .8, distance: 1500, panX: 35 }
    expect(cameraForBoardOpening(content, snapshot, viewport, boardCamera, recent)).toEqual(recent)
    const recovered = cameraForBoardOpening(content, snapshot, viewport, boardCamera, { ...recent, focusX: 100_000 })
    expect(recovered.focusX).toBe(250)
    expect(recovered.zoom).toBeGreaterThan(boardCamera.zoom)
    expect(cameraForBoardOpening([], snapshot, viewport, boardCamera, null)).toEqual(boardCamera)
  })

  it('honours a saved board opening view when it shows content', () => {
    const content = [node({ x: 0, y: 100, width: 1000, height: 900 })]
    const viewport = { width: 1400, height: 900 }
    const boardCamera: Camera = { focusX: 500, focusY: 220, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }
    expect(cameraForBoardOpening(content, snapshot, viewport, boardCamera, null)).toEqual(boardCamera)
    expect(cameraForBoardOpening(content, snapshot, viewport, boardCamera, { ...boardCamera, focusY: 100_000 })).toEqual(boardCamera)
  })

  it('detects visible content and rejects extreme persisted pan or focus', () => {
    const nodes = [node({ x: 100, y: 120, width: 300, height: 180 })]
    const viewport = { width: 1000, height: 700 }
    const camera = { focusX: 250, focusY: 210, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

    expect(cameraShowsBoardContent(nodes, snapshot, viewport, camera)).toBe(true)
    expect(cameraShowsBoardContent(nodes, snapshot, viewport, { ...camera, panY: -4000 })).toBe(false)
    expect(cameraShowsBoardContent(nodes, snapshot, viewport, { ...camera, focusY: 5000 })).toBe(false)
  })

  it('uses stable persisted bounds through an optional visual-size resolver', () => {
    const timeline = node({ node_type: 'timeline', width: 720, height: 320 })
    const expanded = cameraForBoardContents([timeline], snapshot, { width: 1000, height: 700 }, undefined, 0, () => ({ width: 720, height: 44_000 }))
    const stable = cameraForBoardContents([timeline], snapshot, { width: 1000, height: 700 }, undefined, 0, (value) => ({ width: value.width, height: value.height }))

    expect(stable.zoom).toBeGreaterThan(expanded.zoom)
    expect(stable.focusY).toBe(160)
  })
})
