import type { CanvasNode } from '../../types'
import type { CameraMatrix, CameraProjector, CameraViewport } from '../cameraTransform'

export const CANVAS_SCENE_BUDGET = {
  overscanPx: 640,
  minimumDetailPx: 22,
  maximumDetailedNodes: 900,
  maximumProxyLabels: 240,
  maximumAnimatedEdges: 180,
  maximumAnimatedParticles: 600,
  maximumEdgeLabels: 320,
  maximumDrawCallsPerFrame: 300,
  maximumFramePresentMs: 33.3,
  cameraRefreshTranslationPx: 480,
  cameraRefreshScaleRatio: 1.32,
} as const

export type NodeRenderMode = 'culled' | 'proxy' | 'detail'

export interface NodeDetailPolicy {
  minimumDetailPx?: number
  maximumDetailedNodes?: number
  overscanPx?: number
}

export interface ProjectedEnvelope {
  left: number
  top: number
  right: number
  bottom: number
  width: number
  height: number
}

export interface SceneBudgetUsage {
  detailedNodes: number
  proxyNodes: number
  proxyLabels: number
  animatedEdges: number
  animatedParticles: number
  edgeLabels: number
}

export const emptySceneBudgetUsage = (): SceneBudgetUsage => ({
  detailedNodes: 0,
  proxyNodes: 0,
  proxyLabels: 0,
  animatedEdges: 0,
  animatedParticles: 0,
  edgeLabels: 0,
})

const envelopeForPoints = (points: Array<{ x: number; y: number }>): ProjectedEnvelope | null => {
  const finite = points.filter((point) => Number.isFinite(point.x) && Number.isFinite(point.y))
  if (!finite.length) return null
  const left = Math.min(...finite.map((point) => point.x))
  const top = Math.min(...finite.map((point) => point.y))
  const right = Math.max(...finite.map((point) => point.x))
  const bottom = Math.max(...finite.map((point) => point.y))
  return { left, top, right, bottom, width: right - left, height: bottom - top }
}

export function projectedNodeEnvelope(
  node: Pick<CanvasNode, 'x' | 'y'>,
  size: { width: number; height: number },
  height: number,
  projector: CameraProjector,
): ProjectedEnvelope | null {
  const left = node.x
  const top = node.y
  const right = node.x + Math.max(0, size.width)
  const bottom = node.y + Math.max(0, size.height)
  const edges = [
    projector.projectSegment(left, top, right, top, height),
    projector.projectSegment(right, top, right, bottom, height),
    projector.projectSegment(right, bottom, left, bottom, height),
    projector.projectSegment(left, bottom, left, top, height),
  ]
  const points = edges.flatMap((edge) => edge || [])
  const centre = projector.project((left + right) / 2, (top + bottom) / 2, height)
  if (centre.visible) points.push(centre)
  return envelopeForPoints(points)
}

export function projectedPolylineEnvelope(points: Array<{ x: number; y: number }>): ProjectedEnvelope | null {
  return envelopeForPoints(points)
}

export function envelopeIntersectsViewport(
  envelope: ProjectedEnvelope | null,
  viewport: CameraViewport,
  overscan: number = CANVAS_SCENE_BUDGET.overscanPx,
): boolean {
  if (!envelope) return false
  return envelope.right >= -overscan
    && envelope.bottom >= -overscan
    && envelope.left <= viewport.width + overscan
    && envelope.top <= viewport.height + overscan
}

export function allocateNodeRenderMode(
  envelope: ProjectedEnvelope | null,
  viewport: CameraViewport,
  usage: SceneBudgetUsage,
  selected = false,
  policy: NodeDetailPolicy = {},
): NodeRenderMode {
  if (!envelopeIntersectsViewport(envelope, viewport, policy.overscanPx)) return 'culled'
  const minimumDetailPx = policy.minimumDetailPx ?? CANVAS_SCENE_BUDGET.minimumDetailPx
  const maximumDetailedNodes = policy.maximumDetailedNodes ?? CANVAS_SCENE_BUDGET.maximumDetailedNodes
  const detailEligible = selected || Math.min(envelope?.width || 0, envelope?.height || 0) >= minimumDetailPx
  if (selected || (detailEligible && usage.detailedNodes < maximumDetailedNodes)) {
    usage.detailedNodes += 1
    return 'detail'
  }
  usage.proxyNodes += 1
  return 'proxy'
}

export function allocateAnimatedEdge(usage: SceneBudgetUsage): boolean {
  if (usage.animatedEdges >= CANVAS_SCENE_BUDGET.maximumAnimatedEdges) return false
  usage.animatedEdges += 1
  return true
}

export function allocateAnimatedParticles(usage: SceneBudgetUsage, requested: number): number {
  const available = Math.max(0, CANVAS_SCENE_BUDGET.maximumAnimatedParticles - usage.animatedParticles)
  const allocated = Math.min(available, Math.max(0, Math.floor(requested)))
  usage.animatedParticles += allocated
  return allocated
}

export function allocateProxyLabel(usage: SceneBudgetUsage): boolean {
  if (usage.proxyLabels >= CANVAS_SCENE_BUDGET.maximumProxyLabels) return false
  usage.proxyLabels += 1
  return true
}

export function allocateEdgeLabel(usage: SceneBudgetUsage): boolean {
  if (usage.edgeLabels >= CANVAS_SCENE_BUDGET.maximumEdgeLabels) return false
  usage.edgeLabels += 1
  return true
}

export function cameraDeltaExceedsCullWindow(delta: CameraMatrix): boolean {
  if (Math.hypot(delta.e, delta.f) >= CANVAS_SCENE_BUDGET.cameraRefreshTranslationPx) return true
  const scale = Math.sqrt(Math.abs(delta.a * delta.d - delta.b * delta.c))
  return scale >= CANVAS_SCENE_BUDGET.cameraRefreshScaleRatio
    || scale <= 1 / CANVAS_SCENE_BUDGET.cameraRefreshScaleRatio
}
