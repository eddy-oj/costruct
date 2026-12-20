import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MiniModelPlate } from './MiniModelPlate'

describe('MiniModelPlate', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }))
  })

  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('builds, applies readiness fixes and advances through the original scenarios', () => {
    render(<MiniModelPlate compact emphasis />)
    expect(screen.getByText('BPMN process')).toBeVisible()

    act(() => vi.advanceTimersByTime(5_300))
    expect(screen.getByTestId('home-plate-readiness-score')).toHaveTextContent('42%')
    fireEvent.click(screen.getByTestId('home-readiness-fix-button'))
    expect(screen.getByTestId('home-plate-readiness-score')).toHaveTextContent('74%')
    expect(screen.getByText('Ready for bounded assist')).toBeVisible()

    act(() => vi.advanceTimersByTime(9_000))
    expect(screen.getByText('Health care intake')).toBeVisible()
  })
})
