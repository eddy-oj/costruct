import { describe, expect, it } from 'vitest'
import { timelineStickyCalendarOffset, timelineStickyHeaderOffset } from './timelineStickyHeaders'

describe('timeline sticky header placement', () => {
  const viewport = { top: 60, bottom: 760 }

  it('keeps a naturally visible header in place', () => {
    expect(timelineStickyHeaderOffset(viewport, { top: 120, bottom: 620 }, 500, 44, 1)).toBe(0)
  })

  it('pins a header to the viewport top while its container remains visible', () => {
    expect(timelineStickyHeaderOffset(viewport, { top: -90, bottom: 510 }, 300, 44, 2)).toBe(75)
  })

  it('releases the header at its container bottom and hides it outside the viewport', () => {
    expect(timelineStickyHeaderOffset(viewport, { top: -900, bottom: 120 }, 300, 44, 2)).toBe(256)
    expect(timelineStickyHeaderOffset(viewport, { top: -900, bottom: 40 }, 300, 44, 2)).toBe(0)
  })

  it('pins the canvas-drawn calendar row with the title bar and stops at the chart bottom', () => {
    expect(timelineStickyCalendarOffset(-40, 900, 84)).toBe(0)
    expect(timelineStickyCalendarOffset(250, 900, 84)).toBe(250)
    expect(timelineStickyCalendarOffset(5000, 900, 84)).toBe(816)
    expect(timelineStickyCalendarOffset(Number.NaN, 900, 84)).toBe(0)
  })
})
