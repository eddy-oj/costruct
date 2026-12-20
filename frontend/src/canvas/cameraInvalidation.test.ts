import { describe, expect, it } from 'vitest'
import type { Camera } from '../types'
import { createCameraProjector } from './cameraTransform'
import { cameraDisplayDelta, cameraProjection, cameraZoomRequiresQualityRefresh, sameCameraProjection } from './cameraInvalidation'

const camera: Camera = {
  focusX: 120,
  focusY: -40,
  zoom: .8,
  pitch: Math.PI / 2,
  distance: 1200,
  panX: 10,
  panY: -5,
  yaw: 0,
}

const apply = (matrix: NonNullable<ReturnType<typeof cameraDisplayDelta>>, point: { x: number; y: number }) => ({
  x: matrix.a * point.x + matrix.c * point.y + matrix.e,
  y: matrix.b * point.x + matrix.d * point.y + matrix.f,
})

describe('camera display invalidation', () => {
  it('keeps pan outside the projection atom', () => {
    const panned = { ...camera, panX: 90, panY: 44 }
    expect(cameraProjection(panned)).toEqual(cameraProjection(camera))
    expect(sameCameraProjection(camera, panned)).toBe(true)
  })

  it('represents perspective panning as a screen translation', () => {
    const tilted = { ...camera, pitch: Math.PI * .38, yaw: .2 }
    expect(cameraDisplayDelta(tilted, { ...tilted, panX: 55, panY: 25 }, { width: 1200, height: 800 })).toEqual({
      a: 1, b: 0, c: 0, d: 1, e: 45, f: 30,
    })
  })

  it('maps an existing top-down projection into a zoomed camera', () => {
    const viewport = { width: 1200, height: 800 }
    const current = { ...camera, zoom: 1.4, panX: -35, panY: 22, yaw: .12 }
    const delta = cameraDisplayDelta(camera, current, viewport)
    expect(delta).not.toBeNull()
    for (const world of [{ x: -200, y: 30 }, { x: 120, y: -40 }, { x: 700, y: 540 }]) {
      const before = createCameraProjector(camera, viewport).project(world.x, world.y)
      const after = createCameraProjector(current, viewport).project(world.x, world.y)
      expect(apply(delta!, before).x).toBeCloseTo(after.x, 7)
      expect(apply(delta!, before).y).toBeCloseTo(after.y, 7)
    }
  })

  it('requests a quality refresh for zoom, but not pure panning', () => {
    expect(cameraZoomRequiresQualityRefresh(camera, { ...camera, zoom: 1.4 })).toBe(true)
    expect(cameraZoomRequiresQualityRefresh(camera, { ...camera, panX: 90, panY: 44 })).toBe(false)
    expect(cameraZoomRequiresQualityRefresh(camera, { ...camera, focusX: 240 })).toBe(false)
  })

  it('requires reprojection for a tilted zoom or orbit', () => {
    const tilted = { ...camera, pitch: Math.PI * .38 }
    expect(cameraDisplayDelta(tilted, { ...tilted, zoom: 1.2 }, { width: 1200, height: 800 })).toBeNull()
  })
})
