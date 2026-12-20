import type { BoardSnapshot, Camera, CanvasNode } from '../types'
import { nodeVisualSize } from '../timeline/visualGeometry'
import { DEFAULT_CAMERA_DISTANCE, MAX_CAMERA_DISTANCE, MIN_CAMERA_DISTANCE, MIN_CAMERA_ZOOM, createCameraProjector } from './cameraTransform'

const FLAT_PROJECTION: Pick<Camera, 'pitch' | 'yaw'> = { pitch: Math.PI / 2, yaw: 0 }
const INTERACTIVE_BOARD_FRAME_SCALE = .72
const EXPORT_BOARD_FRAME_SCALE = .5

export type BoardFitFraming = 'interactive' | 'export'

export type VisualSizeResolver = (node: CanvasNode, snapshot: BoardSnapshot) => { width: number; height: number }

export function cameraForBoardContents(
  nodes: CanvasNode[],
  snapshot: BoardSnapshot,
  viewport: { width: number; height: number },
  projection: Pick<Camera, 'pitch' | 'yaw'> = FLAT_PROJECTION,
  floorSpacing = 0,
  visualSize: VisualSizeResolver = nodeVisualSize,
  framing: BoardFitFraming = 'interactive',
): Pick<Camera, 'focusX' | 'focusY' | 'panX' | 'panY' | 'zoom' | 'distance'> {
  if (!nodes.length) return { focusX: 0, focusY: 0, panX: 0, panY: 0, zoom: 1, distance: DEFAULT_CAMERA_DISTANCE }
  const visualNodes = nodes.map((node) => ({ node, size: visualSize(node, snapshot) }))
  const perspectiveMode = projection.pitch < Math.PI / 2 - .02
  const left = Math.min(...visualNodes.map(({ node }) => node.x))
  const top = Math.min(...visualNodes.map(({ node }) => node.y))
  const right = Math.max(...visualNodes.map(({ node, size }) => node.x + size.width))
  const bottom = Math.max(...visualNodes.map(({ node, size }) => node.y + size.height))
  const availableWidth = Math.max(320, viewport.width - 180)
  const availableHeight = Math.max(260, viewport.height - 210)
  const focusX = (left + right) / 2
  const focusY = (top + bottom) / 2
  const projector = createCameraProjector({
    focusX, focusY, panX: 0, panY: 0, distance: 1200, zoom: 1,
    pitch: projection.pitch, yaw: projection.yaw,
  }, viewport)
  const projected = visualNodes.flatMap(({ node, size }) => {
    const height = perspectiveMode ? node.layer_index * floorSpacing + (Number(node.lift) || 0) : 0
    return [
      projector.project(node.x, node.y, height),
      projector.project(node.x + size.width, node.y, height),
      projector.project(node.x + size.width, node.y + size.height, height),
      projector.project(node.x, node.y + size.height, height),
    ].filter((point) => point.visible)
  })
  const projectedWidth = projected.length ? Math.max(...projected.map((point) => point.x)) - Math.min(...projected.map((point) => point.x)) : 1
  const projectedHeight = projected.length ? Math.max(...projected.map((point) => point.y)) - Math.min(...projected.map((point) => point.y)) : 1
  const frameScale = framing === 'export' ? EXPORT_BOARD_FRAME_SCALE : INTERACTIVE_BOARD_FRAME_SCALE
  const maximumZoom = framing === 'export' ? 1.15 : 1.65
  const zoom = Math.min(maximumZoom, Math.max(MIN_CAMERA_ZOOM, Math.min(availableWidth / projectedWidth, availableHeight / projectedHeight) * frameScale))
  return {
    focusX,
    focusY,
    panX: 0,
    panY: 0,
    // Keep interactive content readable while retaining room around the board;
    // whole-board exports use the wider legacy frame.
    zoom,
    distance: Math.min(MAX_CAMERA_DISTANCE, Math.max(MIN_CAMERA_DISTANCE, DEFAULT_CAMERA_DISTANCE / zoom)),
  }
}

/** Use a visible personal or saved board view; fit only when neither is usable. */
export function cameraForBoardOpening(
  nodes: CanvasNode[],
  snapshot: BoardSnapshot,
  viewport: { width: number; height: number },
  boardCamera: Camera,
  recentCamera: Camera | null,
  floorSpacing = 0,
  visualSize: VisualSizeResolver = nodeVisualSize,
): Camera {
  if (!nodes.length) return boardCamera
  if (recentCamera && cameraShowsBoardContent(nodes, snapshot, viewport, recentCamera, floorSpacing, visualSize)) return recentCamera
  if (cameraShowsBoardContent(nodes, snapshot, viewport, boardCamera, floorSpacing, visualSize)) return boardCamera
  return { ...boardCamera, ...cameraForBoardContents(nodes, snapshot, viewport, boardCamera, floorSpacing, visualSize) }
}

/** True when at least one renderable node has a meaningful projected overlap. */
export function cameraShowsBoardContent(
  nodes: CanvasNode[],
  snapshot: BoardSnapshot,
  viewport: { width: number; height: number },
  camera: Camera,
  floorSpacing = 0,
  visualSize: VisualSizeResolver = nodeVisualSize,
): boolean {
  if (!nodes.length || viewport.width <= 0 || viewport.height <= 0) return false
  const projector = createCameraProjector(camera, viewport)
  const perspectiveMode = camera.pitch < Math.PI / 2 - .02
  return nodes.some((node) => {
    const size = visualSize(node, snapshot)
    const height = perspectiveMode ? node.layer_index * floorSpacing + (Number(node.lift) || 0) : 0
    const corners = [
      projector.project(node.x, node.y, height),
      projector.project(node.x + size.width, node.y, height),
      projector.project(node.x + size.width, node.y + size.height, height),
      projector.project(node.x, node.y + size.height, height),
    ]
    if (corners.some((corner) => !corner.visible || !Number.isFinite(corner.x) || !Number.isFinite(corner.y))) return false
    const left = Math.min(...corners.map((corner) => corner.x))
    const right = Math.max(...corners.map((corner) => corner.x))
    const top = Math.min(...corners.map((corner) => corner.y))
    const bottom = Math.max(...corners.map((corner) => corner.y))
    const overlapWidth = Math.min(right, viewport.width) - Math.max(left, 0)
    const overlapHeight = Math.min(bottom, viewport.height) - Math.max(top, 0)
    return overlapWidth >= 8 && overlapHeight >= 8
  })
}
