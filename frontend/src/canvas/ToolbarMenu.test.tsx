import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ToolbarMenu } from './ToolbarMenu'

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('supports keyboard navigation, skips unavailable actions, and returns focus on Escape', () => {
  render(<div role="toolbar"><ToolbarMenu label="Tools"><button role="menuitem" disabled>Unavailable</button><button role="menuitem">First action</button><button role="menuitem">Last action</button></ToolbarMenu></div>)
  const trigger = screen.getByRole('button', { name: 'Tools' })
  fireEvent.keyDown(trigger, { key: 'ArrowUp' })
  expect(screen.getByRole('menuitem', { name: 'Last action' })).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'Home' })
  expect(screen.getByRole('menuitem', { name: 'First action' })).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'ArrowUp' })
  expect(screen.getByRole('menuitem', { name: 'Last action' })).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(trigger).toHaveFocus()
})

it('runs an action once, closes its menu, and dismisses outside presses without running an action', () => {
  const action = vi.fn()
  render(<ToolbarMenu label="More"><button role="menuitem" onClick={action}>Apply</button></ToolbarMenu>)
  const trigger = screen.getByRole('button', { name: 'More' })
  fireEvent.click(trigger)
  fireEvent.click(screen.getByRole('menuitem', { name: 'Apply' }))
  expect(action).toHaveBeenCalledTimes(1)
  expect(trigger).toHaveFocus()
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  fireEvent.click(trigger)
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(action).toHaveBeenCalledTimes(1)
})

it('continues through the toolbar when Tab leaves a menu', () => {
  render(<div role="toolbar"><ToolbarMenu label="More"><button role="menuitem">Action</button></ToolbarMenu><button>Next control</button></div>)
  fireEvent.click(screen.getByRole('button', { name: 'More' }))
  fireEvent.keyDown(document.activeElement!, { key: 'Tab' })
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Next control' })).toHaveFocus()
})

it('keeps editable settings open while changing values and returns focus on Escape', () => {
  const change = vi.fn()
  render(<ToolbarMenu label="Settings" role="dialog"><label>Caption<input onChange={change} /></label></ToolbarMenu>)
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
  const input = screen.getByLabelText('Caption')
  expect(input).toHaveFocus()
  fireEvent.change(input, { target: { value: 'Updated' } })
  expect(change).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('dialog', { name: 'Settings' })).toBeInTheDocument()
  fireEvent.keyDown(input, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Settings' })).toHaveFocus()
})


it('keeps the menu inside a narrow viewport when its trigger is near the right edge', () => {
  vi.stubGlobal('innerWidth', 320)
  vi.stubGlobal('innerHeight', 600)
  vi.spyOn(HTMLButtonElement.prototype, 'getBoundingClientRect').mockReturnValue({ x: 290, y: 540, left: 290, top: 540, right: 310, bottom: 570, width: 20, height: 30, toJSON: () => ({}) })
  render(<ToolbarMenu label="Tools"><button role="menuitem">Action</button></ToolbarMenu>)
  fireEvent.click(screen.getByRole('button', { name: 'Tools' }))
  const panel = screen.getByRole('menu', { name: 'Tools' })
  const left = Number.parseFloat(panel.style.left)
  const width = Number.parseFloat(panel.style.width)
  expect(left).toBeGreaterThanOrEqual(8)
  expect(left + width).toBeLessThanOrEqual(312)
  expect(Number.parseFloat(panel.style.maxHeight)).toBeLessThan(600)
})
