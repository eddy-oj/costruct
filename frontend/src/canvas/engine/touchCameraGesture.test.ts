import { describe, expect, it } from 'vitest'
import type { Camera } from '../../types'
import { cameraForTouchPinch } from './touchCameraGesture'

const camera: Camera = {
  focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2,
  distance: 1200, panX: 0, panY: 0, yaw: 0,
}
const viewport = { width: 400, height: 800 }

describe('touch camera gesture', () => {
  it('zooms around the gesture centre instead of jumping to the viewport centre', () => {
    const next = cameraForTouchPinch(camera, viewport, {
      first: { x: 40, y: 180 }, second: { x: 140, y: 180 },
    }, {
      first: { x: -10, y: 180 }, second: { x: 190, y: 180 },
    })
    expect(next.zoom).toBe(2)
    expect(next.distance).toBe(600)
    expect(next).toMatchObject({ focusX: -55, focusY: -110, panX: 0, panY: 0 })
  })

  it('combines two-finger translation with scale and clamps the zoom', () => {
    const translated = cameraForTouchPinch(camera, viewport, {
      first: { x: 100, y: 300 }, second: { x: 300, y: 300 },
    }, {
      first: { x: 130, y: 340 }, second: { x: 330, y: 340 },
    })
    expect(translated).toEqual({ zoom: 1, distance: 1200, focusX: -30, focusY: -40, panX: 0, panY: 0 })

    expect(cameraForTouchPinch({ ...camera, zoom: 3 }, viewport, {
      first: { x: 100, y: 300 }, second: { x: 300, y: 300 },
    }, {
      first: { x: -300, y: 300 }, second: { x: 700, y: 300 },
    }).zoom).toBe(4)
  })
})
