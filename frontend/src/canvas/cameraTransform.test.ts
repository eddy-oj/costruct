import { describe, expect, it } from 'vitest'
import type { Camera } from '../types'
import { cameraMatrix, cameraWithCommittedScreenPan, cameraWithDefaultDollyDistance, cameraWithGroundPan, cameraZoomAtViewportCenter, createCameraProjector, cssCameraPlane, projectCameraRectangle } from './cameraTransform'

const camera: Camera = {
  focusX: 740,
  focusY: 410,
  zoom: .72,
  pitch: Math.PI * .34,
  distance: 1200,
  panX: 35,
  panY: -24,
  yaw: -.08,
}

describe('cameraMatrix', () => {
  it('keeps the camera focus fixed while the board is tilted', () => {
    const viewport = { width: 1600, height: 900 }
    const matrix = cameraMatrix(camera, viewport)
    const screenX = matrix.a * camera.focusX + matrix.c * camera.focusY + matrix.e
    const screenY = matrix.b * camera.focusX + matrix.d * camera.focusY + matrix.f

    expect(screenX).toBeCloseTo(viewport.width / 2 + camera.panX, 8)
    expect(screenY).toBeCloseTo(viewport.height / 2 + camera.panY, 8)
  })

  it('reduces to the ordinary centred 2D camera transform', () => {
    const flatCamera = { ...camera, pitch: Math.PI / 2, yaw: 0 }
    const matrix = cameraMatrix(flatCamera, { width: 1000, height: 700 })

    expect(matrix.a).toBeCloseTo(flatCamera.zoom)
    expect(matrix.b).toBeCloseTo(0)
    expect(matrix.c).toBeCloseTo(0)
    expect(matrix.d).toBeCloseTo(flatCamera.zoom)
    expect(matrix.e).toBeCloseTo(500 + flatCamera.panX - flatCamera.focusX * flatCamera.zoom)
    expect(matrix.f).toBeCloseTo(350 + flatCamera.panY - flatCamera.focusY * flatCamera.zoom)
  })

  it('keeps the current viewport centre fixed when zoom changes', () => {
    const viewport = { width: 1600, height: 900 }
    const centreWorld = createCameraProjector(camera, viewport).unproject(viewport.width / 2, viewport.height / 2)!
    const zoomed = { ...camera, ...cameraZoomAtViewportCenter(camera, camera.zoom * 1.2) }
    const after = createCameraProjector(zoomed, viewport).project(centreWorld.x, centreWorld.y)

    expect(after.x).toBeCloseTo(viewport.width / 2, 8)
    expect(after.y).toBeCloseTo(viewport.height / 2, 8)
    expect(zoomed.distance * zoomed.zoom).toBeCloseTo(camera.distance * camera.zoom, 8)
  })

  it('uses the applied zoom ratio when the requested zoom reaches a limit', () => {
    expect(cameraZoomAtViewportCenter({ ...camera, zoom: 3, distance: 400, panX: 0, panY: 0 }, 6)).toMatchObject({
      zoom: 4,
      distance: 300,
      panX: 0,
      panY: 0,
    })
  })

  it('supports a two-percent overview without allowing zero zoom', () => {
    expect(cameraZoomAtViewportCenter({ ...camera, zoom: 1, distance: 1200 }, 0)).toMatchObject({
      zoom: .02,
      distance: 60_000,
    })
  })

  it('pulls an old fixed-distance fitted camera back without changing its displayed zoom', () => {
    expect(cameraWithDefaultDollyDistance({ ...camera, zoom: .2, distance: 1200 })).toMatchObject({
      zoom: .2,
      distance: 6000,
    })
  })
})

describe('createCameraProjector', () => {
  it('round-trips screen and board coordinates under pitch and yaw', () => {
    const projector = createCameraProjector(camera, { width: 1600, height: 900 })
    for (const point of [{ x: 120, y: -80 }, { x: 740, y: 410 }, { x: 1280, y: 760 }]) {
      const screen = projector.project(point.x, point.y)
      const board = projector.unproject(screen.x, screen.y)
      expect(screen.visible).toBe(true)
      expect(board?.x).toBeCloseTo(point.x, 8)
      expect(board?.y).toBeCloseTo(point.y, 8)
    }
  })

  it('converges parallel board lines toward the far edge', () => {
    const projector = createCameraProjector({ ...camera, focusX: 0, focusY: 0, panX: 0, panY: 0, yaw: 0, zoom: 1 }, { width: 1200, height: 800 })
    const farLeft = projector.project(-100, -400)
    const farRight = projector.project(100, -400)
    const nearLeft = projector.project(-100, 400)
    const nearRight = projector.project(100, 400)

    expect(farRight.x - farLeft.x).toBeLessThan(nearRight.x - nearLeft.x)
  })

  it('keeps top-down projection exactly affine', () => {
    const flat = { ...camera, pitch: Math.PI / 2, yaw: 0 }
    const projector = createCameraProjector(flat, { width: 1000, height: 700 })
    const point = projector.project(flat.focusX + 100, flat.focusY + 50)

    expect(point.x).toBeCloseTo(500 + flat.panX + 100 * flat.zoom, 8)
    expect(point.y).toBeCloseTo(350 + flat.panY + 50 * flat.zoom, 8)
  })

  it('projects every generic-container corner exactly at the default 3D pitch and yaw', () => {
    const perspective = { ...camera, pitch: 75 * Math.PI / 180, yaw: .31 }
    const projector = createCameraProjector(perspective, { width: 1400, height: 900 })
    const rectangle = { left: 120, top: 80, right: 1020, bottom: 668, elevation: -1 }
    const corners = projectCameraRectangle(
      projector,
      rectangle.left,
      rectangle.top,
      rectangle.right,
      rectangle.bottom,
      rectangle.elevation,
    )

    expect(corners).not.toBeNull()
    const worldCorners = [
      [rectangle.left, rectangle.top],
      [rectangle.right, rectangle.top],
      [rectangle.right, rectangle.bottom],
      [rectangle.left, rectangle.bottom],
    ]
    corners!.forEach((corner, index) => {
      const expected = projector.project(worldCorners[index][0], worldCorners[index][1], rectangle.elevation)
      expect(corner.x).toBeCloseTo(expected.x, 8)
      expect(corner.y).toBeCloseTo(expected.y, 8)
    })

    const affineBottomRight = {
      x: corners![1].x + corners![3].x - corners![0].x,
      y: corners![1].y + corners![3].y - corners![0].y,
    }
    expect(Math.hypot(corners![2].x - affineBottomRight.x, corners![2].y - affineBottomRight.y)).toBeGreaterThan(1)
  })
})

describe('cameraWithGroundPan', () => {
  it('moves a grabbed ground point without changing the perspective lens', () => {
    const viewport = { width: 1200, height: 800 }
    const initial = { ...camera, pitch: 75 * Math.PI / 180, panX: 0, panY: 0 }
    const from = { x: 430, y: 310 }
    const to = { x: 570, y: 365 }
    const grabbed = createCameraProjector(initial, viewport).unproject(from.x, from.y)!
    const panned = cameraWithGroundPan(initial, viewport, from, to)
    const projected = createCameraProjector(panned, viewport).project(grabbed.x, grabbed.y)

    expect(projected.x).toBeCloseTo(to.x, 8)
    expect(projected.y).toBeCloseTo(to.y, 8)
    expect(panned).toMatchObject({
      zoom: initial.zoom,
      pitch: initial.pitch,
      distance: initial.distance,
      panX: 0,
      panY: 0,
      yaw: initial.yaw,
    })
    expect(cameraWithCommittedScreenPan(panned, viewport)).toBe(panned)
  })
})

describe('cameraWithCommittedScreenPan', () => {
  it('does not change a displaced optical centre in perspective', () => {
    const panned = { ...camera, pitch: 75 * Math.PI / 180, panX: 180, panY: -90 }
    const viewport = { width: 1200, height: 800 }
    const committed = cameraWithCommittedScreenPan(panned, viewport)

    expect(committed).toBe(panned)
    for (const point of [{ x: -240, y: -120 }, { x: 140, y: 80 }, { x: 620, y: 410 }]) {
      expect(createCameraProjector(committed, viewport).project(point.x, point.y))
        .toEqual(createCameraProjector(panned, viewport).project(point.x, point.y))
    }
  })

  it('does not treat a nearly top-down perspective as affine', () => {
    const panned = { ...camera, pitch: 89.5 * Math.PI / 180, panX: 180, panY: -90 }
    expect(cameraWithCommittedScreenPan(panned, { width: 1200, height: 800 })).toBe(panned)
  })

  it('is exact for the ordinary top-down camera', () => {
    const committed = cameraWithCommittedScreenPan({ ...camera, pitch: Math.PI / 2, yaw: 0, focusX: 0, focusY: 0, zoom: 2, panX: 100, panY: -50 }, { width: 1000, height: 700 })
    expect(committed).toMatchObject({ focusX: -50, focusY: 25, panX: 0, panY: 0 })
  })
})

describe('cssCameraPlane', () => {
  it('maps every DOM surface corner to the exact pinhole-projected corner', () => {
    const viewport = { width: 1600, height: 900 }
    const x = 180; const y = 120; const width = 920; const height = 460
    const transform = cssCameraPlane(camera, viewport, x, y, width, height)
    const values = transform.slice('matrix3d('.length, -1).split(',').map(Number)
    const apply = (localX: number, localY: number) => {
      const denominator = values[3] * localX + values[7] * localY + values[15]
      return {
        x: (values[0] * localX + values[4] * localY + values[12]) / denominator,
        y: (values[1] * localX + values[5] * localY + values[13]) / denominator,
      }
    }
    const projector = createCameraProjector(camera, viewport)
    for (const [localX, localY] of [[0, 0], [width, 0], [width, height], [0, height]]) {
      const actual = apply(localX, localY)
      const expected = projector.project(x + localX, y + localY)
      expect(actual.x).toBeCloseTo(expected.x, 8)
      expect(actual.y).toBeCloseTo(expected.y, 8)
    }
  })
})
