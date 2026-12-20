import type { Camera } from '../types'

export type CanvasViewMode = '2d' | '3d'

export const DEFAULT_CANVAS_VIEW_MODE: CanvasViewMode = '3d'
export const DEFAULT_3D_PITCH = 75 * Math.PI / 180
const PERSPECTIVE_THRESHOLD = Math.PI / 2 - .02

export function normalizeCanvasViewMode(value: unknown): CanvasViewMode {
  return value === '2d' ? '2d' : DEFAULT_CANVAS_VIEW_MODE
}

export function canvasViewModeForCamera(camera: Pick<Camera, 'pitch'>): CanvasViewMode {
  return camera.pitch < PERSPECTIVE_THRESHOLD ? '3d' : '2d'
}

export function cameraForCanvasViewMode(camera: Camera, mode: CanvasViewMode): Camera {
  if (mode === '2d') return { ...camera, pitch: Math.PI / 2, yaw: 0 }
  if (canvasViewModeForCamera(camera) === '3d') return { ...camera }
  return { ...camera, pitch: DEFAULT_3D_PITCH, yaw: 0 }
}
