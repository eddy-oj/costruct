import { describe, expect, it } from 'vitest'
import type { Camera } from '../types'
import { DEFAULT_3D_PITCH, cameraForCanvasViewMode, canvasViewModeForCamera, normalizeCanvasViewMode } from './viewModePreference'

const camera: Camera = {
  focusX: 120,
  focusY: -40,
  zoom: 1.7,
  pitch: 68 * Math.PI / 180,
  distance: 840,
  panX: 31,
  panY: -22,
  yaw: .4,
}

describe('canvas view mode preference', () => {
  it('defaults missing or invalid preferences to 3D', () => {
    expect(normalizeCanvasViewMode(undefined)).toBe('3d')
    expect(normalizeCanvasViewMode('unexpected')).toBe('3d')
    expect(normalizeCanvasViewMode('2d')).toBe('2d')
  })

  it('forces 2D without changing non-projection camera fields', () => {
    expect(cameraForCanvasViewMode(camera, '2d')).toEqual({ ...camera, pitch: Math.PI / 2, yaw: 0 })
  })

  it('retains an existing perspective angle for a 3D preference', () => {
    expect(cameraForCanvasViewMode(camera, '3d')).toEqual(camera)
  })

  it('uses the standard perspective when a 3D user opens a top-down board', () => {
    const topDown = { ...camera, pitch: Math.PI / 2, yaw: 0 }
    expect(cameraForCanvasViewMode(topDown, '3d')).toEqual({ ...topDown, pitch: DEFAULT_3D_PITCH, yaw: 0 })
  })

  it('classifies camera pitch using the canvas perspective threshold', () => {
    expect(canvasViewModeForCamera(camera)).toBe('3d')
    expect(canvasViewModeForCamera({ pitch: Math.PI / 2 })).toBe('2d')
  })
})
