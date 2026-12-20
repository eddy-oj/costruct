import { afterEach, describe, expect, it, vi } from 'vitest'
import { MOBILE_MODAL_INPUT_QUERY, shouldAutoFocusModalInput } from './modalInputFocus'

describe('modal input autofocus', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('allows autofocus on a desktop pointer', () => {
    const matchMedia = vi.fn(() => ({ matches: false }))
    vi.stubGlobal('matchMedia', matchMedia)

    expect(shouldAutoFocusModalInput()).toBe(true)
    expect(matchMedia).toHaveBeenCalledWith(MOBILE_MODAL_INPUT_QUERY)
  })

  it('prevents autofocus on narrow or coarse-pointer devices', () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))

    expect(shouldAutoFocusModalInput()).toBe(false)
  })
})
