import { describe, expect, it, vi } from 'vitest'
import { DemandFrameScheduler, type DemandFrame } from './demandFrameScheduler'

function frameHarness(consume: (frame: DemandFrame) => boolean) {
  let nextHandle = 1
  const callbacks = new Map<number, FrameRequestCallback>()
  const request = vi.fn((callback: FrameRequestCallback) => {
    const handle = nextHandle++
    callbacks.set(handle, callback)
    return handle
  })
  const cancel = vi.fn((handle: number) => callbacks.delete(handle))
  const scheduler = new DemandFrameScheduler(consume, request, cancel)
  const flush = (now: number) => {
    const entry = callbacks.entries().next().value as [number, FrameRequestCallback] | undefined
    if (!entry) throw new Error('No frame is scheduled')
    callbacks.delete(entry[0])
    entry[1](now)
  }
  return { scheduler, request, cancel, callbacks, flush }
}

describe('DemandFrameScheduler', () => {
  it('coalesces full renders and presentations into one browser frame', () => {
    const consume = vi.fn(() => false)
    const harness = frameHarness(consume)
    harness.scheduler.requestPresent()
    harness.scheduler.requestFullRender()
    harness.scheduler.requestPresent()
    expect(harness.request).toHaveBeenCalledTimes(1)
    harness.flush(12)
    expect(consume).toHaveBeenCalledWith({ fullRender: true, present: true, now: 12, deltaMs: 0 })
    expect(harness.callbacks.size).toBe(0)
  })

  it('continues only while animation remains active and supplies bounded deltas', () => {
    const frames: DemandFrame[] = []
    const harness = frameHarness((frame) => {
      frames.push(frame)
      return frames.length < 3
    })
    harness.scheduler.requestFullRender()
    harness.flush(100)
    harness.flush(116)
    harness.flush(400)
    expect(frames.map((frame) => frame.deltaMs)).toEqual([0, 16, 100])
    expect(harness.callbacks.size).toBe(0)
  })

  it('retains work requested while consuming a frame', () => {
    let scheduler: DemandFrameScheduler
    const frames: DemandFrame[] = []
    const harness = frameHarness((frame) => {
      frames.push(frame)
      if (frames.length === 1) scheduler.requestPresent()
      return false
    })
    scheduler = harness.scheduler
    scheduler.requestFullRender()
    harness.flush(10)
    harness.flush(20)
    expect(frames).toEqual([
      { fullRender: true, present: false, now: 10, deltaMs: 0 },
      { fullRender: false, present: true, now: 20, deltaMs: 0 },
    ])
  })

  it('cancels pending work and ignores requests after destruction', () => {
    const harness = frameHarness(() => false)
    harness.scheduler.requestPresent()
    const pendingHandle = [...harness.callbacks.keys()][0]
    harness.scheduler.destroy()
    harness.scheduler.requestFullRender()
    expect(harness.cancel).toHaveBeenCalledWith(pendingHandle)
    expect(harness.callbacks.size).toBe(0)
    expect(harness.request).toHaveBeenCalledTimes(1)
  })
})
