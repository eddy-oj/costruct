import { describe, expect, it } from 'vitest'
import type { CanvasNode, Camera } from '../../types'
import { createCameraProjector } from '../cameraTransform'
import {
  allocateAnimatedEdge,
  allocateAnimatedParticles,
  allocateEdgeLabel,
  allocateNodeRenderMode,
  allocateProxyLabel,
  cameraDeltaExceedsCullWindow,
  CANVAS_SCENE_BUDGET,
  emptySceneBudgetUsage,
  envelopeIntersectsViewport,
  projectedNodeEnvelope,
  projectedPolylineEnvelope,
} from './sceneBudget'

const viewport = { width: 1200, height: 800 }
const camera: Camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }
const projector = createCameraProjector(camera, viewport)
const node = (id: string, x: number, y: number): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x, y, width: 80, height: 48,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
})

describe('large-scene render policy', () => {
  it('culls a 10,000-node grid to the overscanned viewport and bounds detailed nodes', () => {
    const usage = emptySceneBudgetUsage()
    let culled = 0
    let visible = 0
    for (let row = 0; row < 100; row += 1) {
      for (let column = 0; column < 100; column += 1) {
        const item = node(`${row}-${column}`, (column - 50) * 180, (row - 50) * 140)
        const mode = allocateNodeRenderMode(projectedNodeEnvelope(item, item, 0, projector), viewport, usage)
        if (mode === 'culled') culled += 1
        else visible += 1
      }
    }
    expect(culled).toBeGreaterThan(9_700)
    expect(visible).toBeLessThan(300)
    expect(usage.detailedNodes).toBeLessThanOrEqual(CANVAS_SCENE_BUDGET.maximumDetailedNodes)
  })

  it('uses proxies below the detail threshold but keeps a selected node detailed', () => {
    const usage = emptySceneBudgetUsage()
    const tiny = { left: 20, top: 20, right: 28, bottom: 26, width: 8, height: 6 }
    expect(allocateNodeRenderMode(tiny, viewport, usage)).toBe('proxy')
    expect(allocateNodeRenderMode(tiny, viewport, usage, true)).toBe('detail')
  })

  it('supports a stricter detail policy for text-heavy DBML tables', () => {
    const usage = emptySceneBudgetUsage()
    const readableTable = { left: 20, top: 20, right: 140, bottom: 110, width: 120, height: 90 }
    const overviewTable = { left: 20, top: 20, right: 90, bottom: 80, width: 70, height: 60 }
    expect(allocateNodeRenderMode(overviewTable, viewport, usage, false, { minimumDetailPx: 96, maximumDetailedNodes: 1 })).toBe('proxy')
    expect(allocateNodeRenderMode(readableTable, viewport, usage, false, { minimumDetailPx: 96, maximumDetailedNodes: 1 })).toBe('proxy')
    const detailedTable = { ...readableTable, height: 110 }
    expect(allocateNodeRenderMode(detailedTable, viewport, usage, false, { minimumDetailPx: 96, maximumDetailedNodes: 1 })).toBe('detail')
    expect(allocateNodeRenderMode(detailedTable, viewport, usage, false, { minimumDetailPx: 96, maximumDetailedNodes: 1 })).toBe('proxy')
    expect(allocateNodeRenderMode(overviewTable, viewport, usage, true, { minimumDetailPx: 96, maximumDetailedNodes: 1 })).toBe('detail')
  })

  it('supports a narrow first-paint overscan without changing the steady-state budget', () => {
    const justOutside = { left: -500, top: 20, right: -450, bottom: 80, width: 50, height: 60 }
    expect(allocateNodeRenderMode(justOutside, viewport, emptySceneBudgetUsage())).toBe('detail')
    expect(allocateNodeRenderMode(justOutside, viewport, emptySceneBudgetUsage(), false, { overscanPx: 96 })).toBe('culled')
  })

  it('clips node and edge envelopes against the overscanned screen', () => {
    expect(envelopeIntersectsViewport(projectedNodeEnvelope(node('near', 0, 0), { width: 80, height: 48 }, 0, projector), viewport)).toBe(true)
    expect(envelopeIntersectsViewport(projectedNodeEnvelope(node('far', 8_000, 8_000), { width: 80, height: 48 }, 0, projector), viewport)).toBe(false)
    expect(envelopeIntersectsViewport(projectedPolylineEnvelope([{ x: -900, y: 400 }, { x: 300, y: 400 }]), viewport)).toBe(true)
    expect(envelopeIntersectsViewport(projectedPolylineEnvelope([{ x: -1_500, y: -1_500 }, { x: -1_400, y: -1_400 }]), viewport)).toBe(false)
  })

  it('enforces animation and label budgets independently', () => {
    const usage = emptySceneBudgetUsage()
    for (let index = 0; index < CANVAS_SCENE_BUDGET.maximumAnimatedEdges; index += 1) expect(allocateAnimatedEdge(usage)).toBe(true)
    expect(allocateAnimatedEdge(usage)).toBe(false)
    for (let index = 0; index < CANVAS_SCENE_BUDGET.maximumEdgeLabels; index += 1) expect(allocateEdgeLabel(usage)).toBe(true)
    expect(allocateEdgeLabel(usage)).toBe(false)
    for (let index = 0; index < CANVAS_SCENE_BUDGET.maximumProxyLabels; index += 1) expect(allocateProxyLabel(usage)).toBe(true)
    expect(allocateProxyLabel(usage)).toBe(false)
  })

  it('caps animation particles across long paths', () => {
    const usage = emptySceneBudgetUsage()
    expect(allocateAnimatedParticles(usage, CANVAS_SCENE_BUDGET.maximumAnimatedParticles - 2)).toBe(CANVAS_SCENE_BUDGET.maximumAnimatedParticles - 2)
    expect(allocateAnimatedParticles(usage, 20)).toBe(2)
    expect(allocateAnimatedParticles(usage, 1)).toBe(0)
    expect(usage.animatedParticles).toBe(CANVAS_SCENE_BUDGET.maximumAnimatedParticles)
  })

  it('refreshes culling only after camera transforms consume the overscan margin', () => {
    expect(cameraDeltaExceedsCullWindow({ a: 1, b: 0, c: 0, d: 1, e: 200, f: 100 })).toBe(false)
    expect(cameraDeltaExceedsCullWindow({ a: 1, b: 0, c: 0, d: 1, e: 500, f: 0 })).toBe(true)
    expect(cameraDeltaExceedsCullWindow({ a: 1.4, b: 0, c: 0, d: 1.4, e: 0, f: 0 })).toBe(true)
  })
})
