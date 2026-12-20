import { describe, expect, it, vi } from 'vitest'

import { CameraInputFrame } from './cameraInputFrame'

describe('CameraInputFrame', () => {
  it('coalesces thousands of input events into one frame update', () => {
    let callback: FrameRequestCallback = () => { throw new Error('Animation frame was not scheduled') }
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((next) => { callback = next; return 1 })
    const apply = vi.fn()
    const frame = new CameraInputFrame(apply)
    for (let index = 0; index < 2_000; index += 1) frame.schedule()
    expect(window.requestAnimationFrame).toHaveBeenCalledTimes(1)
    callback(16)
    expect(apply).toHaveBeenCalledTimes(1)
    frame.destroy()
  })
})
