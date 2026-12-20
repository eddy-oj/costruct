import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PanePinButton, PaneResizeHandle } from './PaneResizeHandle'

const pointer = (target: EventTarget, type: string, clientX: number, button = 0) => {
  const event = new Event(type, { bubbles: true, cancelable: true })
  Object.defineProperties(event, { clientX: { value: clientX }, button: { value: button } })
  target.dispatchEvent(event)
}

describe('PaneResizeHandle', () => {
  it('uses the correct resize direction for a right-side pane and commits the result', () => {
    const resize = vi.fn()
    const end = vi.fn()
    render(<PaneResizeHandle edge="left" label="Versions pane" width={430} defaultWidth={430} minWidth={320} maxWidth={800} onResize={resize} onResizeEnd={end} />)
    const handle = screen.getByRole('separator', { name: 'Versions pane' })
    pointer(handle, 'pointerdown', 500)
    pointer(document, 'pointermove', 450)
    pointer(document, 'pointerup', 450)
    expect(resize).toHaveBeenLastCalledWith(480)
    expect(end).toHaveBeenCalledWith(480)
  })

  it('supports keyboard resizing, reset, and pinning', () => {
    const resize = vi.fn()
    const end = vi.fn()
    const pin = vi.fn()
    render(<><PaneResizeHandle edge="right" label="Explorer pane" width={320} defaultWidth={320} minWidth={248} maxWidth={520} onResize={resize} onResizeEnd={end} /><PanePinButton pinned={false} label="Explorer pane" onChange={pin} /></>)
    const handle = screen.getByRole('separator', { name: 'Explorer pane' })
    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(end).toHaveBeenLastCalledWith(336)
    fireEvent.doubleClick(handle)
    expect(end).toHaveBeenLastCalledWith(320)
    const pinButton = screen.getByRole('button', { name: 'Pin Explorer pane' })
    expect(pinButton).toHaveAttribute('data-tooltip', 'Pin pane open')
    expect(pinButton).not.toHaveAttribute('title')
    fireEvent.click(pinButton)
    expect(pin).toHaveBeenCalledWith(true)
  })
})
