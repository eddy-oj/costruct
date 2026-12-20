import { describe, expect, it } from 'vitest'
import { localExtentThroughVisibleEnd, stickyScrollbarGeometry, visibleLocalExtent } from './timelineStickyScrollbars'

const viewport = { left: 100, top: 50, right: 1100, bottom: 750 }

describe('sticky timeline scrollbar geometry', () => {
  it('pins both rails to the visible bottom and right edges', () => {
    expect(stickyScrollbarGeometry(viewport, { left: 200, top: 120, right: 900, bottom: 600 }, true, true)).toEqual({
      horizontal: { left: 100, top: 536, width: 686, height: 14 },
      vertical: { left: 786, top: 70, width: 14, height: 466 },
    })
  })

  it.each([
    ['left', { left: 20, top: 100, right: 700, bottom: 500 }, { left: 0, top: 436, width: 586, height: 14 }],
    ['right', { left: 700, top: 100, right: 1300, bottom: 500 }, { left: 600, top: 436, width: 386, height: 14 }],
    ['top', { left: 200, top: -100, right: 900, bottom: 400 }, { left: 100, top: 336, width: 686, height: 14 }],
    ['bottom', { left: 200, top: 600, right: 900, bottom: 900 }, { left: 100, top: 686, width: 686, height: 14 }],
  ])('clamps a partially clipped %s edge to the viewport', (_edge, region, expectedHorizontal) => {
    expect(stickyScrollbarGeometry(viewport, region, true, true).horizontal).toEqual(expectedHorizontal)
  })

  it('supports projected regions and hides rails only after the region leaves the viewport', () => {
    const projected = stickyScrollbarGeometry(viewport, { left: 350.5, top: 180.25, right: 1275.75, bottom: 820.5 }, true, true)
    expect(projected.horizontal).toEqual({ left: 250.5, top: 686, width: 735.5, height: 14 })
    expect(projected.vertical).toEqual({ left: 986, top: 130.25, width: 14, height: 555.75 })
    expect(stickyScrollbarGeometry(viewport, { left: 1200, top: 800, right: 1500, bottom: 1000 }, true, true)).toEqual({ horizontal: null, vertical: null })
  })

  it('can pin a vertical rail to the viewport edge while its timeline region remains visible', () => {
    expect(stickyScrollbarGeometry(
      viewport,
      { left: 200, top: 120, right: 900, bottom: 900 },
      true,
      true,
      14,
      true,
    ).vertical).toEqual({ left: 986, top: 70, width: 14, height: 616 })
  })

  it('converts a clipped projected region into its visible local extent', () => {
    expect(visibleLocalExtent(viewport, { left: 200, top: 550, right: 900, bottom: 950 }, 1200)).toBe(600)
    expect(visibleLocalExtent(viewport, { left: 200, top: 800, right: 900, bottom: 950 }, 1200)).toBe(0)
  })

  it('keeps an off-screen leading section when sizing a scroll container through the visible end', () => {
    expect(localExtentThroughVisibleEnd(viewport, { left: 200, top: -250, right: 900, bottom: 950 }, 1200)).toBe(1000)
    expect(localExtentThroughVisibleEnd(viewport, { left: 200, top: 550, right: 900, bottom: 950 }, 1200)).toBe(600)
    expect(localExtentThroughVisibleEnd(viewport, { left: 200, top: -300, right: 900, bottom: 0 }, 1200)).toBe(0)
  })
})
