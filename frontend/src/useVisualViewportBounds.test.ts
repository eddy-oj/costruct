import { describe, expect, it } from 'vitest'
import { resolveVisualViewportBounds } from './useVisualViewportBounds'

describe('resolveVisualViewportBounds', () => {
  it('uses the visible viewport dimensions and offsets when available', () => {
    expect(resolveVisualViewportBounds({ width: 940, height: 680, offsetLeft: 18, offsetTop: 42 }, { width: 1280, height: 720 })).toEqual({
      width: 940,
      height: 680,
      offsetLeft: 18,
      offsetTop: 42,
    })
  })

  it('falls back to the document viewport', () => {
    expect(resolveVisualViewportBounds(null, { width: 1280, height: 720 })).toEqual({
      width: 1280,
      height: 720,
      offsetLeft: 0,
      offsetTop: 0,
    })
  })
})
