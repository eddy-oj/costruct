import type { Camera } from '../types'
import { cameraMatrix, type CameraMatrix, type CameraViewport } from './cameraTransform'

export type CameraProjection = Pick<Camera, 'focusX' | 'focusY' | 'zoom' | 'pitch' | 'distance' | 'yaw'>

export function cameraProjection(camera: Camera): CameraProjection {
  return {
    focusX: camera.focusX,
    focusY: camera.focusY,
    zoom: camera.zoom,
    pitch: camera.pitch,
    distance: camera.distance,
    yaw: camera.yaw,
  }
}

export function sameCameraProjection(left: Camera, right: Camera): boolean {
  return left.focusX === right.focusX
    && left.focusY === right.focusY
    && left.zoom === right.zoom
    && left.pitch === right.pitch
    && left.distance === right.distance
    && left.yaw === right.yaw
}

/**
 * The affine camera fast path scales the existing scene textures while zooming.
 * Rebuild once the gesture settles so text and other raster content are
 * generated at the final display scale. Pure panning does not need that work.
 */
export function cameraZoomRequiresQualityRefresh(rendered: Camera, current: Camera): boolean {
  return rendered.zoom !== current.zoom
}

function multiply(left: CameraMatrix, right: CameraMatrix): CameraMatrix {
  return {
    a: left.a * right.a + left.c * right.b,
    b: left.b * right.a + left.d * right.b,
    c: left.a * right.c + left.c * right.d,
    d: left.b * right.c + left.d * right.d,
    e: left.a * right.e + left.c * right.f + left.e,
    f: left.b * right.e + left.d * right.f + left.f,
  }
}

function inverse(matrix: CameraMatrix): CameraMatrix | null {
  const determinant = matrix.a * matrix.d - matrix.b * matrix.c
  if (Math.abs(determinant) < 1e-12) return null
  return {
    a: matrix.d / determinant,
    b: -matrix.b / determinant,
    c: -matrix.c / determinant,
    d: matrix.a / determinant,
    e: (matrix.c * matrix.f - matrix.d * matrix.e) / determinant,
    f: (matrix.b * matrix.e - matrix.a * matrix.f) / determinant,
  }
}

const isExactlyTopDown = (camera: Camera) => Math.abs(camera.pitch - Math.PI / 2) < 1e-9

/**
 * Returns a screen-space transform that moves a scene already projected with
 * `rendered` into the current camera without rebuilding its display objects.
 * Panning is always a translation. A top-down camera is globally affine, so
 * zoom, focus and yaw changes can use the same fast path.
 */
export function cameraDisplayDelta(rendered: Camera, current: Camera, viewport: CameraViewport): CameraMatrix | null {
  if (sameCameraProjection(rendered, current)) {
    return { a: 1, b: 0, c: 0, d: 1, e: current.panX - rendered.panX, f: current.panY - rendered.panY }
  }
  if (!isExactlyTopDown(rendered) || !isExactlyTopDown(current)) return null
  const previousInverse = inverse(cameraMatrix(rendered, viewport))
  return previousInverse ? multiply(cameraMatrix(current, viewport), previousInverse) : null
}
