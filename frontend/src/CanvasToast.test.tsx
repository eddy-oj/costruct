import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CanvasToast } from './CanvasToast'

describe('CanvasToast', () => {
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
  })

  it('can be closed and waits for its slide-out animation', () => {
    const onDismiss = vi.fn()
    render(<CanvasToast message="Your BPMN edits were saved." onDismiss={onDismiss} />)

    fireEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }))

    const toast = screen.getByRole('status')
    expect(toast).toHaveClass('is-closing')
    expect(onDismiss).not.toHaveBeenCalled()
    fireEvent.animationEnd(toast)
    expect(onDismiss).toHaveBeenCalledOnce()
  })

  it('automatically slides out after four seconds', () => {
    vi.useFakeTimers()
    const onDismiss = vi.fn()
    render(<CanvasToast message="Your BPMN edits were saved." onDismiss={onDismiss} />)

    act(() => vi.advanceTimersByTime(4_000))

    const toast = screen.getByRole('status')
    expect(toast).toHaveClass('is-closing')
    fireEvent.animationEnd(toast)
    expect(onDismiss).toHaveBeenCalledOnce()
  })
})
