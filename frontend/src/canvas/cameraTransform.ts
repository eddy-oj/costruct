import type { Camera } from '../types'

export interface CameraMatrix {
  a: number
  b: number
  c: number
  d: number
  e: number
  f: number
}

export interface CameraViewport {
  width: number
  height: number
}

export interface CameraScreenPoint {
  x: number
  y: number
}

export interface ProjectedCameraPoint {
  x: number
  y: number
  scale: number
  depth: number
  visible: boolean
}

export interface CameraProjector {
  near: number
  depthAt(x: number, y: number, height?: number): number
  project(x: number, y: number, height?: number): ProjectedCameraPoint
  unproject(x: number, y: number, height?: number): { x: number; y: number } | null
  localMatrix(x: number, y: number, height?: number): CameraMatrix
  projectSegment(ax: number, ay: number, bx: number, by: number, height?: number): [{ x: number; y: number }, { x: number; y: number }] | null
}

export type ProjectedRectangleCorners = [
  ProjectedCameraPoint,
  ProjectedCameraPoint,
  ProjectedCameraPoint,
  ProjectedCameraPoint,
]

/** Project a world-space rectangle in stable clockwise order, rejecting near-plane crossings. */
export function projectCameraRectangle(
  projector: Pick<CameraProjector, 'project'>,
  left: number,
  top: number,
  right: number,
  bottom: number,
  height = 0,
): ProjectedRectangleCorners | null {
  const corners: ProjectedRectangleCorners = [
    projector.project(left, top, height),
    projector.project(right, top, height),
    projector.project(right, bottom, height),
    projector.project(left, bottom, height),
  ]
  return corners.every((corner) => corner.visible) ? corners : null
}

const HALF_PI = Math.PI / 2
const MIN_PITCH = 1e-3
const HORIZON_EPS = 1e-9
export const DEFAULT_CAMERA_DISTANCE = 1200
export const MIN_CAMERA_DISTANCE = 300
export const MIN_CAMERA_ZOOM = .02
export const MAX_CAMERA_ZOOM = 4
export const MAX_CAMERA_DISTANCE = DEFAULT_CAMERA_DISTANCE / MIN_CAMERA_ZOOM

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value))

export function cameraProjectionIsAffine(camera: Pick<Camera, 'pitch'>): boolean {
  return Math.abs(camera.pitch - HALF_PI) < 1e-9
}

/**
 * True pinhole ground-plane projector, ported from Costruct's native canvas.
 * Board coordinates stay y-down; the y flip into the 3D camera is kept inside
 * this seam so renderers and interaction code use ordinary board coordinates.
 */
export function createCameraProjector(camera: Camera, viewport: CameraViewport): CameraProjector {
  const distance = Math.max(1, camera.distance || 1200)
  const pitch = clamp(camera.pitch, MIN_PITCH, HALF_PI)
  const zoom = Math.max(camera.zoom, 1e-6)
  const yaw = camera.yaw || 0
  const sinPitch = Math.sin(pitch)
  const cosPitch = Math.cos(pitch)
  const cosYaw = Math.cos(yaw)
  const sinYaw = Math.sin(yaw)
  const focal = distance * zoom
  const near = Math.max(1e-4, distance * 1e-3)
  const cx = viewport.width / 2 + camera.panX
  const cy = viewport.height / 2 + camera.panY

  const eyeDepth = (x: number, y: number, height: number) => {
    const u = x - camera.focusX
    const v = -(y - camera.focusY)
    return distance + (u * sinYaw + v * cosYaw) * cosPitch - height * sinPitch
  }

  const project = (x: number, y: number, height = 0): ProjectedCameraPoint => {
    const u = x - camera.focusX
    const v = -(y - camera.focusY)
    const rotatedX = u * cosYaw - v * sinYaw
    const rotatedDepth = u * sinYaw + v * cosYaw
    const eyeY = rotatedDepth * sinPitch + height * cosPitch
    const depth = distance + rotatedDepth * cosPitch - height * sinPitch
    if (depth <= near) return { x: Number.NaN, y: Number.NaN, scale: 0, depth, visible: false }
    const scale = focal / depth
    return { x: cx + rotatedX * scale, y: cy - eyeY * scale, scale, depth, visible: true }
  }

  const unproject = (screenX: number, screenY: number, height = 0): { x: number; y: number } | null => {
    const px = screenX - cx
    const py = cy - screenY
    const denominator = focal * sinPitch - py * cosPitch
    if (denominator <= HORIZON_EPS) return null
    const rotatedDepth = (py * distance - height * (focal * cosPitch + py * sinPitch)) / denominator
    const depth = distance + rotatedDepth * cosPitch - height * sinPitch
    if (depth <= near) return null
    const rotatedX = px * depth / focal
    const u = rotatedX * cosYaw + rotatedDepth * sinYaw
    const v = -rotatedX * sinYaw + rotatedDepth * cosYaw
    return { x: camera.focusX + u, y: camera.focusY - v }
  }

  const localMatrix = (x: number, y: number, height = 0): CameraMatrix => {
    const origin = project(x, y, height)
    const axisX = project(x + 1, y, height)
    const axisY = project(x, y + 1, height)
    if (!origin.visible || !axisX.visible || !axisY.visible) return { a: 0, b: 0, c: 0, d: 0, e: -100000, f: -100000 }
    return {
      a: axisX.x - origin.x,
      b: axisX.y - origin.y,
      c: axisY.x - origin.x,
      d: axisY.y - origin.y,
      e: origin.x,
      f: origin.y,
    }
  }

  const projectSegment = (ax: number, ay: number, bx: number, by: number, height = 0): [{ x: number; y: number }, { x: number; y: number }] | null => {
    let aDepth = eyeDepth(ax, ay, height)
    let bDepth = eyeDepth(bx, by, height)
    const clipDepth = near + Math.max(1e-5, near * 1e-5)
    if (aDepth <= clipDepth && bDepth <= clipDepth) return null
    let x1 = ax; let y1 = ay; let x2 = bx; let y2 = by
    if (aDepth <= clipDepth || bDepth <= clipDepth) {
      const ratio = (clipDepth - aDepth) / (bDepth - aDepth)
      const clipX = ax + (bx - ax) * ratio
      const clipY = ay + (by - ay) * ratio
      if (aDepth <= clipDepth) { x1 = clipX; y1 = clipY; aDepth = clipDepth }
      else { x2 = clipX; y2 = clipY; bDepth = clipDepth }
    }
    const a = project(x1, y1, height)
    const b = project(x2, y2, height)
    return a.visible && b.visible ? [{ x: a.x, y: a.y }, { x: b.x, y: b.y }] : null
  }

  return { near, depthAt: eyeDepth, project, unproject, localMatrix, projectSegment }
}

export function cameraMatrixAt(camera: Camera, viewport: CameraViewport, x: number, y: number, height = 0): CameraMatrix {
  return createCameraProjector(camera, viewport).localMatrix(x, y, height)
}

export function cameraMatrix(camera: Camera, viewport: CameraViewport): CameraMatrix {
  const local = cameraMatrixAt(camera, viewport, camera.focusX, camera.focusY)
  return {
    ...local,
    e: local.e - local.a * camera.focusX - local.c * camera.focusY,
    f: local.f - local.b * camera.focusX - local.d * camera.focusY,
  }
}

export function cameraLinearMatrix(camera: Pick<Camera, 'zoom' | 'pitch' | 'yaw'>): Omit<CameraMatrix, 'e' | 'f'> {
  const full = createCameraProjector({ focusX: 0, focusY: 0, panX: 0, panY: 0, distance: 1200, ...camera }, { width: 0, height: 0 }).localMatrix(0, 0)
  return { a: full.a, b: full.b, c: full.c, d: full.d }
}

export function cameraPerspectiveScale(camera: Pick<Camera, 'pitch'>): number {
  return Math.sin(clamp(camera.pitch, MIN_PITCH, HALF_PI))
}

export function cameraZoomAtViewportCenter(
  camera: Camera,
  requestedZoom: number,
): Pick<Camera, 'focusX' | 'focusY' | 'zoom' | 'distance' | 'panX' | 'panY'> {
  const zeroViewport = { width: 0, height: 0 }
  const before = createCameraProjector(camera, zeroViewport).unproject(0, 0)
  const focal = Math.max(1, camera.distance) * Math.max(camera.zoom, 1e-6)
  const targetZoom = Math.min(MAX_CAMERA_ZOOM, Math.max(MIN_CAMERA_ZOOM, requestedZoom))
  const distance = Math.min(MAX_CAMERA_DISTANCE, Math.max(MIN_CAMERA_DISTANCE, focal / targetZoom))
  const zoom = Math.min(MAX_CAMERA_ZOOM, Math.max(MIN_CAMERA_ZOOM, focal / distance))
  const candidate = { ...camera, zoom, distance }
  const after = createCameraProjector(candidate, zeroViewport).unproject(0, 0)
  return {
    focusX: before && after ? camera.focusX + before.x - after.x : camera.focusX,
    focusY: before && after ? camera.focusY + before.y - after.y : camera.focusY,
    zoom,
    distance,
    panX: camera.panX,
    panY: camera.panY,
  }
}

/**
 * Migrate the old fixed-distance camera into the dolly model. In that old
 * state, fitted/zoomed-out boards retained distance=1200 and therefore showed
 * much stronger radial convergence than the reference camera.
 */
export function cameraWithDefaultDollyDistance(camera: Camera): Camera {
  if (Math.abs(camera.distance - DEFAULT_CAMERA_DISTANCE) > 1e-6 || Math.abs(camera.zoom - 1) < 1e-6) return camera
  return {
    ...camera,
    distance: Math.min(MAX_CAMERA_DISTANCE, Math.max(MIN_CAMERA_DISTANCE, DEFAULT_CAMERA_DISTANCE / Math.max(camera.zoom, MIN_CAMERA_ZOOM))),
  }
}

/**
 * Move the camera focus while keeping the ground point grabbed at `from`
 * beneath `to`. Tilt, yaw, focal length, and principal point are unchanged, so
 * a perspective pan is fully resolved on every input sample instead of
 * changing projection again when the gesture ends.
 */
export function cameraWithGroundPan(
  camera: Camera,
  viewport: CameraViewport,
  from: CameraScreenPoint,
  to: CameraScreenPoint,
): Camera {
  if (from.x === to.x && from.y === to.y) return camera
  const projector = createCameraProjector(camera, viewport)
  const worldFrom = projector.unproject(from.x, from.y)
  const worldTo = projector.unproject(to.x, to.y)
  if (!worldFrom || !worldTo) return camera
  return {
    ...camera,
    focusX: camera.focusX + worldFrom.x - worldTo.x,
    focusY: camera.focusY + worldFrom.y - worldTo.y,
  }
}

/**
 * Normalise a screen-space offset into board focus only when the projection is
 * exactly affine. In perspective this conversion preserves the viewport centre
 * but moves every other point by a depth-dependent amount, so gesture end must
 * leave an existing principal-point offset untouched.
 */
export function cameraWithCommittedScreenPan(camera: Camera, viewport: CameraViewport): Camera {
  if (Math.abs(camera.panX) < 1e-6 && Math.abs(camera.panY) < 1e-6) return camera
  if (!cameraProjectionIsAffine(camera)) return camera
  const worldAtOpticalCentre = createCameraProjector(camera, viewport).unproject(viewport.width / 2, viewport.height / 2)
  return {
    ...camera,
    focusX: worldAtOpticalCentre?.x ?? camera.focusX,
    focusY: worldAtOpticalCentre?.y ?? camera.focusY,
    panX: 0,
    panY: 0,
  }
}

export function cssCameraMatrix(matrix: CameraMatrix): string {
  return `matrix(${matrix.a},${matrix.b},${matrix.c},${matrix.d},${matrix.e},${matrix.f})`
}

export interface ProjectiveQuad {
  topLeft: { x: number; y: number }
  topRight: { x: number; y: number }
  bottomRight: { x: number; y: number }
  bottomLeft: { x: number; y: number }
}

/** Map a local rectangle onto an arbitrary screen quadrilateral with a CSS homography. */
export function cssProjectiveQuad(width: number, height: number, quad: ProjectiveQuad): string {
  const x0 = quad.topLeft.x; const y0 = quad.topLeft.y
  const x1 = quad.topRight.x; const y1 = quad.topRight.y
  const x2 = quad.bottomRight.x; const y2 = quad.bottomRight.y
  const x3 = quad.bottomLeft.x; const y3 = quad.bottomLeft.y
  const dx1 = x1 - x2; const dx2 = x3 - x2
  const dy1 = y1 - y2; const dy2 = y3 - y2
  const sx = x0 - x1 + x2 - x3; const sy = y0 - y1 + y2 - y3
  const denominator = dx1 * dy2 - dx2 * dy1
  const g = Math.abs(denominator) > 1e-9 ? (sx * dy2 - dx2 * sy) / denominator : 0
  const h = Math.abs(denominator) > 1e-9 ? (dx1 * sy - sx * dy1) / denominator : 0
  const safeWidth = Math.max(1e-9, width)
  const safeHeight = Math.max(1e-9, height)
  const xU = (x1 - x0 + g * x1) / safeWidth
  const yU = (y1 - y0 + g * y1) / safeWidth
  const xV = (x3 - x0 + h * x3) / safeHeight
  const yV = (y3 - y0 + h * y3) / safeHeight
  const wU = g / safeWidth
  const wV = h / safeHeight
  return `matrix3d(${[
    xU, yU, 0, wU,
    xV, yV, 0, wV,
    0, 0, 1, 0,
    x0, y0, 0, 1,
  ].join(',')})`
}

/** Use exact projected corners for a DOM surface, matching the Pixi perspective mesh. */
export function cssCameraPlane(camera: Camera, viewport: CameraViewport, x: number, y: number, width: number, height: number, elevation = 0): string {
  if (camera.pitch >= HALF_PI - .02) return cssCameraMatrix(cameraMatrixAt(camera, viewport, x, y, elevation))
  const projector = createCameraProjector(camera, viewport)
  const topLeft = projector.project(x, y, elevation)
  const topRight = projector.project(x + width, y, elevation)
  const bottomRight = projector.project(x + width, y + height, elevation)
  const bottomLeft = projector.project(x, y + height, elevation)
  if (![topLeft, topRight, bottomRight, bottomLeft].every((point) => point.visible)) {
    return cssCameraMatrix(projector.localMatrix(x, y, elevation))
  }
  return cssProjectiveQuad(width, height, { topLeft, topRight, bottomRight, bottomLeft })
}
