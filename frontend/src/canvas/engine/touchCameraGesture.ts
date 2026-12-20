import type { Camera } from '../../types'
import { cameraZoomAtViewportCenter, createCameraProjector, type CameraViewport } from '../cameraTransform'

export interface TouchPoint {
  x: number
  y: number
}

export interface TouchPair {
  first: TouchPoint
  second: TouchPoint
}

export function touchPairMetrics(pair: TouchPair) {
  return {
    centre: {
      x: (pair.first.x + pair.second.x) / 2,
      y: (pair.first.y + pair.second.y) / 2,
    },
    distance: Math.hypot(pair.second.x - pair.first.x, pair.second.y - pair.first.y),
  }
}

export function cameraForTouchPinch(
  camera: Camera,
  viewport: CameraViewport,
  start: TouchPair,
  current: TouchPair,
): Pick<Camera, 'focusX' | 'focusY' | 'zoom' | 'distance' | 'panX' | 'panY'> {
  const initial = touchPairMetrics(start)
  const next = touchPairMetrics(current)
  const requestedFactor = initial.distance > 1 ? next.distance / initial.distance : 1
  const before = createCameraProjector(camera, viewport).unproject(initial.centre.x, initial.centre.y)
  const dolly = cameraZoomAtViewportCenter(camera, camera.zoom * requestedFactor)
  const candidate = { ...camera, ...dolly }
  const after = createCameraProjector(candidate, viewport).unproject(next.centre.x, next.centre.y)
  return {
    ...dolly,
    focusX: before && after ? camera.focusX + before.x - after.x : camera.focusX,
    focusY: before && after ? camera.focusY + before.y - after.y : camera.focusY,
  }
}
