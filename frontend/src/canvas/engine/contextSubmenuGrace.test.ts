import { afterEach, describe, expect, it, vi } from 'vitest'
import { CONTEXT_SUBMENU_CLOSE_GRACE_MS, createContextSubmenuCloseGrace } from './contextSubmenuGrace'

afterEach(() => vi.useRealTimers())

describe('context submenu close grace', () => {
  it('keeps a submenu open long enough for diagonal pointer travel', () => {
    vi.useFakeTimers()
    const close = vi.fn()
    const grace = createContextSubmenuCloseGrace(close)

    grace.schedule()
    vi.advanceTimersByTime(CONTEXT_SUBMENU_CLOSE_GRACE_MS - 1)
    expect(close).not.toHaveBeenCalled()
    grace.cancel()
    vi.advanceTimersByTime(1)
    expect(close).not.toHaveBeenCalled()
  })

  it('closes after the grace period when the pointer does not enter the submenu', () => {
    vi.useFakeTimers()
    const close = vi.fn()
    const grace = createContextSubmenuCloseGrace(close)

    grace.schedule()
    vi.advanceTimersByTime(CONTEXT_SUBMENU_CLOSE_GRACE_MS)
    expect(close).toHaveBeenCalledOnce()
  })
})
