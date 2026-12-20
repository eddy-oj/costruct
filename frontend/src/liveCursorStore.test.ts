import { describe, expect, it, vi } from 'vitest'

import { createLiveCursorStore, pruneExpiredLiveCursors } from './liveCursorStore'
import type { LiveProjectCursor } from './types'

const cursor = (userId: string, observedAt: number): LiveProjectCursor => ({
  userId,
  displayName: userId,
  boardId: 'board',
  x: 0,
  y: 0,
  layerIndex: 0,
  observedAt: new Date(observedAt).toISOString(),
})

describe('live cursor expiry', () => {
  it('removes only expired cursors', () => {
    expect(pruneExpiredLiveCursors([cursor('old', 0), cursor('fresh', 9_000)], 10_000))
      .toEqual([cursor('fresh', 9_000)])
  })

  it('does not publish empty timer updates', () => {
    vi.useFakeTimers()
    vi.setSystemTime(0)
    const store = createLiveCursorStore(1_000)
    let notifications = 0
    const unsubscribe = store.cursors.subscribe(() => { notifications += 1 })
    const initialNotifications = notifications

    vi.advanceTimersByTime(5_000)

    expect(notifications).toBe(initialNotifications)
    unsubscribe()
    store.destroy()
    vi.useRealTimers()
  })

  it('publishes once when the next cursor actually expires', () => {
    vi.useFakeTimers()
    vi.setSystemTime(0)
    const store = createLiveCursorStore(1_000)
    store.update(() => [cursor('one', 0)])
    let notifications = 0
    const unsubscribe = store.cursors.subscribe(() => { notifications += 1 })
    const beforeExpiry = notifications

    vi.advanceTimersByTime(1_001)

    expect(store.cursors.get()).toEqual([])
    expect(notifications).toBe(beforeExpiry + 1)
    unsubscribe()
    store.destroy()
    vi.useRealTimers()
  })
})
