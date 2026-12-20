import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { OverflowNameTooltip } from './OverflowNameTooltip'

function labelWidth(label: HTMLElement, width: number, fullWidth = 240) {
  Object.defineProperties(label, {
    clientWidth: { configurable: true, value: width },
    scrollWidth: { configurable: true, value: fullWidth },
  })
  vi.spyOn(label, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList)
}
const content = (name = 'A very long process name') => <OverflowNameTooltip><button><strong data-overflow-name={name}>{name}</strong></button></OverflowNameTooltip>

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('OverflowNameTooltip', () => {
  it('shows the complete clipped name immediately outside the tree and dismisses on exit', () => {
    const { container } = render(content())
    const label = screen.getByText('A very long process name')
    labelWidth(label, 60)
    fireEvent.pointerOver(label)
    expect(screen.getByRole('tooltip')).toHaveTextContent('A very long process name')
    expect(container.contains(screen.getByRole('tooltip'))).toBe(false)
    fireEvent.pointerOut(label)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('does not show a tooltip when the complete name fits', () => {
    render(content('Short'))
    const label = screen.getByText('Short')
    labelWidth(label, 240)
    fireEvent.pointerOver(label)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('supports keyboard focus and removes its accessible description on Escape or blur', () => {
    render(content())
    labelWidth(screen.getByText('A very long process name'), 60)
    const button = screen.getByRole('button')
    fireEvent.focus(button)
    expect(button).toHaveAttribute('aria-describedby', screen.getByRole('tooltip').id)
    const parentEscape = vi.fn()
    window.addEventListener('keydown', parentEscape)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(parentEscape).not.toHaveBeenCalled()
    window.removeEventListener('keydown', parentEscape)
    expect(screen.queryByRole('tooltip')).toBeNull()
    expect(button).not.toHaveAttribute('aria-describedby')
    fireEvent.focus(button)
    fireEvent.blur(button)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it.each(['scroll', 'dragStart', 'click'] as const)('dismisses on %s', (event) => {
    render(content())
    const label = screen.getByText('A very long process name')
    labelWidth(label, 60)
    fireEvent.pointerOver(label)
    expect(screen.getByRole('tooltip')).toBeVisible()
    fireEvent[event](label)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('rechecks clipping after a resize, updates renamed text, and closes when its row disappears', async () => {
    let resize = () => {}
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback: () => void) { resize = callback }
      observe() {} disconnect() {}
    })
    const { rerender } = render(content())
    const label = screen.getByText('A very long process name')
    labelWidth(label, 60)
    fireEvent.pointerOver(label)
    labelWidth(label, 300)
    act(() => resize())
    expect(screen.queryByRole('tooltip')).toBeNull()
    labelWidth(label, 60)
    act(() => resize())
    expect(screen.getByRole('tooltip')).toBeVisible()
    rerender(content('Renamed process with an even longer name'))
    await act(async () => {})
    expect(screen.getByRole('tooltip')).toHaveTextContent('Renamed process with an even longer name')
    rerender(<OverflowNameTooltip><p>No rows</p></OverflowNameTooltip>)
    await act(async () => {})
    expect(screen.queryByRole('tooltip')).toBeNull()
  })
})
