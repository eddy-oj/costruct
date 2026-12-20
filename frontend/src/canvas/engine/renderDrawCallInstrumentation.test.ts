import { describe, expect, it, vi } from 'vitest'
import { instrumentRendererDrawCalls } from './renderDrawCallInstrumentation'

describe('renderer draw-call instrumentation', () => {
  it('counts WebGL geometry submissions and restores the renderer method', () => {
    const draw = vi.fn((..._args: unknown[]) => 'drawn')
    const renderer = { name: 'webgl', geometry: { draw } }
    const onDraw = vi.fn()
    const instrumentation = instrumentRendererDrawCalls(renderer, onDraw)

    expect(renderer.geometry.draw('triangle-list', 6)).toBe('drawn')
    expect(onDraw).toHaveBeenCalledOnce()
    instrumentation.restore()
    renderer.geometry.draw('triangle-list', 6)
    expect(onDraw).toHaveBeenCalledOnce()
    expect(instrumentation).toMatchObject({ backend: 'webgl', supported: true })
  })

  it('uses the WebGPU encoder and reports unsupported renderers honestly', () => {
    const encoder = { draw: vi.fn((..._args: unknown[]) => undefined) }
    const counted = vi.fn()
    const webgpu = instrumentRendererDrawCalls({ name: 'webgpu', encoder }, counted)
    encoder.draw({ size: 6 })
    expect(counted).toHaveBeenCalledOnce()
    webgpu.restore()

    expect(instrumentRendererDrawCalls({ name: 'canvas' }, vi.fn())).toMatchObject({
      backend: 'canvas', supported: false,
    })
  })
})
