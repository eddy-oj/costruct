import { describe, expect, it } from 'vitest'
import { canvasTextSizing } from './canvasTextSizing'

describe('canvasTextSizing', () => {
  it('uses the requested raster size for WebGL and WebGPU renderers', () => {
    expect(canvasTextSizing('webgl', 24, { wordWrapWidth: 180, padding: 12, lineHeight: 30 })).toEqual({
      fontSize: 24,
      displayScale: 1,
      wordWrapWidth: 180,
      padding: 12,
      lineHeight: 30,
    })
    expect(canvasTextSizing('webgpu', 16)).toEqual({ fontSize: 16, displayScale: 1, wordWrapWidth: undefined, padding: undefined, lineHeight: undefined })
  })

  it('uses a stable raster size and scales Canvas-rendered text to the requested size', () => {
    expect(canvasTextSizing('canvas', 16, { wordWrapWidth: 160, padding: 8, lineHeight: 20 })).toEqual({
      fontSize: 32,
      displayScale: 0.5,
      wordWrapWidth: 320,
      padding: 16,
      lineHeight: 40,
    })
    expect(canvasTextSizing('canvas', 32)).toEqual({
      fontSize: 32,
      displayScale: 1,
      wordWrapWidth: undefined,
      padding: undefined,
      lineHeight: undefined,
    })
  })
})
