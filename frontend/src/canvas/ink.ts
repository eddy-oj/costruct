import type { CanvasNode, ID } from '../types'

export type InkGeometry = 'freehand' | 'line' | 'arrow' | 'rectangle' | 'ellipse'
export type InkPoint = { x: number; y: number; pressure: number }
export type InkTuple = [number, number, number]
export type InkTool = 'pen' | 'highlighter' | 'eraser'
export type InkEraserMode = 'stroke' | 'precision'
export type InkCleanupMode = 'off' | 'offer' | 'hold' | 'automatic'

export interface InkSettings {
  tool: InkTool
  colour: string
  thickness: number
  eraserMode: InkEraserMode
  cleanup: InkCleanupMode
}

export interface InkPayload {
  version: 1
  geometry: InkGeometry
  points: InkTuple[]
  sourceWidth: number
  sourceHeight: number
}

export interface InkRecognition {
  geometry: Exclude<InkGeometry, 'freehand'>
  confidence: number
  points: InkPoint[]
}

export const MAX_INK_POINTS = 1024
export const INK_SETTINGS_KEY = 'canvas-pencil-settings-v1'
export const DEFAULT_INK_SETTINGS: InkSettings = {
  tool: 'pen',
  colour: '#2563eb',
  thickness: 4,
  eraserMode: 'stroke',
  cleanup: 'offer',
}

const finite = (value: unknown, fallback = 0) => Number.isFinite(Number(value)) ? Number(value) : fallback
const clamp = (value: number, minimum: number, maximum: number) => Math.min(maximum, Math.max(minimum, value))
const distance = (a: Pick<InkPoint, 'x' | 'y'>, b: Pick<InkPoint, 'x' | 'y'>) => Math.hypot(a.x - b.x, a.y - b.y)

export function readInkSettings(storage: Pick<Storage, 'getItem'> | undefined = typeof localStorage === 'undefined' ? undefined : localStorage): InkSettings {
  try {
    const saved = JSON.parse(storage?.getItem(INK_SETTINGS_KEY) || '{}') as Partial<InkSettings>
    return {
      tool: ['pen', 'highlighter', 'eraser'].includes(String(saved.tool)) ? saved.tool as InkTool : DEFAULT_INK_SETTINGS.tool,
      colour: /^#[0-9a-f]{6}$/i.test(String(saved.colour || '')) ? String(saved.colour) : DEFAULT_INK_SETTINGS.colour,
      thickness: clamp(finite(saved.thickness, DEFAULT_INK_SETTINGS.thickness), 1, 32),
      eraserMode: ['stroke', 'precision'].includes(String(saved.eraserMode)) ? saved.eraserMode as InkEraserMode : DEFAULT_INK_SETTINGS.eraserMode,
      cleanup: ['off', 'offer', 'hold', 'automatic'].includes(String(saved.cleanup)) ? saved.cleanup as InkCleanupMode : DEFAULT_INK_SETTINGS.cleanup,
    }
  } catch {
    return { ...DEFAULT_INK_SETTINGS }
  }
}

export function writeInkSettings(settings: InkSettings, storage: Pick<Storage, 'setItem'> | undefined = typeof localStorage === 'undefined' ? undefined : localStorage) {
  storage?.setItem(INK_SETTINGS_KEY, JSON.stringify(settings))
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('canvas-ink-settings', { detail: settings }))
}

export function inkPayload(node: Pick<CanvasNode, 'node_type' | 'payload'>): InkPayload | null {
  if (node.node_type !== 'ink') return null
  const value = node.payload.ink
  if (!value || typeof value !== 'object') return null
  const ink = value as Partial<InkPayload>
  if (ink.version !== 1 || !['freehand', 'line', 'arrow', 'rectangle', 'ellipse'].includes(String(ink.geometry)) || !Array.isArray(ink.points)) return null
  return ink as InkPayload
}

export function sampleInkPoint(points: InkPoint[], point: InkPoint, minimumDistance = 0.55): InkPoint[] {
  const clean = { x: finite(point.x), y: finite(point.y), pressure: clamp(finite(point.pressure, .5), 0, 1) }
  const previous = points[points.length - 1]
  if (previous && distance(previous, clean) < minimumDistance) return points
  if (points.length >= MAX_INK_POINTS) {
    const replacement = points.slice()
    replacement[replacement.length - 1] = clean
    return replacement
  }
  return [...points, clean]
}

const perpendicularDistance = (point: InkPoint, start: InkPoint, end: InkPoint) => {
  const dx = end.x - start.x
  const dy = end.y - start.y
  if (!dx && !dy) return distance(point, start)
  const t = clamp(((point.x - start.x) * dx + (point.y - start.y) * dy) / (dx * dx + dy * dy), 0, 1)
  return distance(point, { x: start.x + dx * t, y: start.y + dy * t })
}

export function simplifyInkPoints(points: InkPoint[], tolerance = 0.8): InkPoint[] {
  if (points.length <= 2) return points.slice()
  let furthest = 0
  let index = 0
  for (let candidate = 1; candidate < points.length - 1; candidate += 1) {
    const offset = perpendicularDistance(points[candidate], points[0], points[points.length - 1])
    if (offset > furthest) { furthest = offset; index = candidate }
  }
  if (furthest <= tolerance) return [points[0], points[points.length - 1]]
  const left = simplifyInkPoints(points.slice(0, index + 1), tolerance)
  const right = simplifyInkPoints(points.slice(index), tolerance)
  return [...left.slice(0, -1), ...right].slice(0, MAX_INK_POINTS)
}

export function inkBounds(points: InkPoint[], padding = 0) {
  if (!points.length) return { x: 0, y: 0, width: 1, height: 1 }
  const xs = points.map((point) => point.x)
  const ys = points.map((point) => point.y)
  const left = Math.min(...xs) - padding
  const top = Math.min(...ys) - padding
  const right = Math.max(...xs) + padding
  const bottom = Math.max(...ys) + padding
  return { x: left, y: top, width: Math.max(1, right - left), height: Math.max(1, bottom - top) }
}

const pathLength = (points: InkPoint[]) => points.slice(1).reduce((total, point, index) => total + distance(points[index], point), 0)
const averagePressure = (points: InkPoint[]) => points.reduce((total, point) => total + point.pressure, 0) / Math.max(1, points.length)

function cleanedRectangle(bounds: ReturnType<typeof inkBounds>, pressure: number): InkPoint[] {
  const { x, y, width, height } = bounds
  return [
    { x, y, pressure }, { x: x + width, y, pressure },
    { x: x + width, y: y + height, pressure }, { x, y: y + height, pressure }, { x, y, pressure },
  ]
}

function cleanedEllipse(bounds: ReturnType<typeof inkBounds>, pressure: number): InkPoint[] {
  return Array.from({ length: 33 }, (_, index) => {
    const angle = index / 32 * Math.PI * 2
    return { x: bounds.x + bounds.width / 2 + Math.cos(angle) * bounds.width / 2, y: bounds.y + bounds.height / 2 + Math.sin(angle) * bounds.height / 2, pressure }
  })
}

export function recogniseInk(points: InkPoint[]): InkRecognition | null {
  if (points.length < 2) return null
  const total = pathLength(points)
  if (total < 10) return null
  const bounds = inkBounds(points)
  const diagonal = Math.hypot(bounds.width, bounds.height)
  const direct = distance(points[0], points[points.length - 1]) / Math.max(1, total)
  const pressure = averagePressure(points)
  const furthestIndex = points.reduce((best, point, index) => distance(points[0], point) > distance(points[0], points[best]) ? index : best, 0)
  const arrowTail = points.slice(0, furthestIndex + 1)
  const arrowWings = points.slice(furthestIndex + 1)
  const arrowDirectness = arrowTail.length > 1 ? distance(arrowTail[0], arrowTail[arrowTail.length - 1]) / Math.max(1, pathLength(arrowTail)) : 0
  if (furthestIndex >= Math.floor(points.length * .45) && arrowWings.length >= 3 && arrowDirectness > .84) {
    const start = points[0]
    const tip = points[furthestIndex]
    const wingLength = Math.max(8, Math.min(diagonal * .24, 36))
    const angle = Math.atan2(tip.y - start.y, tip.x - start.x)
    const wing = Math.PI * .78
    return {
      geometry: 'arrow', confidence: clamp(.78 + arrowDirectness * .18, 0, .98),
      points: [start, tip,
        { x: tip.x + Math.cos(angle + wing) * wingLength, y: tip.y + Math.sin(angle + wing) * wingLength, pressure },
        tip,
        { x: tip.x + Math.cos(angle - wing) * wingLength, y: tip.y + Math.sin(angle - wing) * wingLength, pressure }],
    }
  }
  if (direct > .92) return { geometry: 'line', confidence: clamp(.76 + direct * .22, 0, .99), points: [points[0], points[points.length - 1]] }
  const closed = distance(points[0], points[points.length - 1]) / Math.max(1, diagonal)
  if (closed < .22 && bounds.width > 8 && bounds.height > 8) {
    const cx = bounds.x + bounds.width / 2
    const cy = bounds.y + bounds.height / 2
    const radii = points.map((point) => Math.hypot((point.x - cx) / Math.max(1, bounds.width / 2), (point.y - cy) / Math.max(1, bounds.height / 2)))
    const radialError = radii.reduce((total, radius) => total + Math.abs(radius - 1), 0) / radii.length
    const edgeError = points.reduce((total, point) => {
      const nearest = Math.min(Math.abs(point.x - bounds.x), Math.abs(point.x - bounds.x - bounds.width), Math.abs(point.y - bounds.y), Math.abs(point.y - bounds.y - bounds.height))
      return total + nearest / Math.max(1, Math.min(bounds.width, bounds.height))
    }, 0) / points.length
    if (edgeError < radialError * .78) return { geometry: 'rectangle', confidence: clamp(.96 - edgeError * 1.4 - closed * .15, 0, .98), points: cleanedRectangle(bounds, pressure) }
    return { geometry: 'ellipse', confidence: clamp(.96 - radialError * 1.25 - closed * .15, 0, .98), points: cleanedEllipse(bounds, pressure) }
  }
  return null
}

export function createInkNode(options: {
  boardId: ID
  points: InkPoint[]
  geometry?: InkGeometry
  layerIndex: number
  sortOrder: number
  settings: InkSettings
  id?: ID
}): CanvasNode {
  const simplified = simplifyInkPoints(options.points, Math.max(.55, options.settings.thickness * .16)).slice(0, MAX_INK_POINTS)
  const padding = Math.max(2, options.settings.thickness / 2 + 2)
  const bounds = inkBounds(simplified, padding)
  const local = simplified.map((point): InkTuple => [
    Math.round((point.x - bounds.x) * 100) / 100,
    Math.round((point.y - bounds.y) * 100) / 100,
    Math.round(clamp(point.pressure, 0, 1) * 1000) / 1000,
  ])
  const opacity = options.settings.tool === 'highlighter' ? .28 : 1
  const width = options.settings.tool === 'highlighter' ? options.settings.thickness * 3 : options.settings.thickness
  return {
    id: options.id || crypto.randomUUID(), board_id: options.boardId, node_type: 'ink',
    x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height,
    style: { stroke: options.settings.colour, strokeWidth: width, strokeOpacity: opacity, lineCap: 'round', inkTool: options.settings.tool },
    label: {}, layer_index: options.layerIndex, lift: 1, parent_node_id: null,
    locked: false, hidden: false,
    payload: { canvasAnnotation: true, ink: { version: 1, geometry: options.geometry || 'freehand', points: local, sourceWidth: bounds.width, sourceHeight: bounds.height } satisfies InkPayload },
    sort_order: options.sortOrder, revision: 0,
  }
}

export function inkWorldPoints(node: CanvasNode): InkPoint[] {
  const ink = inkPayload(node)
  if (!ink) return []
  const scaleX = node.width / Math.max(1e-6, finite(ink.sourceWidth, node.width))
  const scaleY = node.height / Math.max(1e-6, finite(ink.sourceHeight, node.height))
  return ink.points.map((tuple) => ({ x: node.x + finite(tuple[0]) * scaleX, y: node.y + finite(tuple[1]) * scaleY, pressure: clamp(finite(tuple[2], .5), 0, 1) }))
}

export function cleanedInkNode(node: CanvasNode, minimumConfidence = .78): CanvasNode | null {
  const recognition = recogniseInk(inkWorldPoints(node))
  if (!recognition || recognition.confidence < minimumConfidence) return null
  return createInkNode({
    boardId: node.board_id, points: recognition.points, geometry: recognition.geometry,
    layerIndex: node.layer_index, sortOrder: node.sort_order,
    settings: {
      ...DEFAULT_INK_SETTINGS,
      tool: node.style.inkTool === 'highlighter' ? 'highlighter' : 'pen',
      colour: String(node.style.stroke || DEFAULT_INK_SETTINGS.colour),
      thickness: finite(node.style.strokeWidth, DEFAULT_INK_SETTINGS.thickness) / (node.style.inkTool === 'highlighter' ? 3 : 1),
    }, id: node.id,
  })
}

const distanceToSegment = (point: InkPoint, start: InkPoint, end: InkPoint) => perpendicularDistance(point, start, end)

export function inkPathTouches(node: CanvasNode, eraser: InkPoint[], radius: number) {
  const points = inkWorldPoints(node)
  if (!points.length || !eraser.length) return false
  return points.some((point) => eraser.some((eraserPoint, index) => index === 0
    ? distance(point, eraserPoint) <= radius
    : distanceToSegment(point, eraser[index - 1], eraserPoint) <= radius))
}

export function precisionEraseInk(node: CanvasNode, eraser: InkPoint[], radius: number): InkPoint[][] {
  const points = inkWorldPoints(node)
  const segments: InkPoint[][] = []
  let current: InkPoint[] = []
  for (const point of points) {
    const erased = eraser.some((eraserPoint, index) => index === 0
      ? distance(point, eraserPoint) <= radius
      : distanceToSegment(point, eraser[index - 1], eraserPoint) <= radius)
    if (erased) {
      if (current.length >= 2) segments.push(current)
      current = []
    } else current.push(point)
  }
  if (current.length >= 2) segments.push(current)
  return segments
}

export function inkNodeFromSegment(source: CanvasNode, points: InkPoint[], id?: ID): CanvasNode {
  return createInkNode({
    boardId: source.board_id, points, geometry: 'freehand', layerIndex: source.layer_index,
    sortOrder: source.sort_order,
    settings: {
      ...DEFAULT_INK_SETTINGS,
      tool: source.style.inkTool === 'highlighter' ? 'highlighter' : 'pen',
      colour: String(source.style.stroke || DEFAULT_INK_SETTINGS.colour),
      thickness: finite(source.style.strokeWidth, 4) / (source.style.inkTool === 'highlighter' ? 3 : 1),
    }, id,
  })
}
