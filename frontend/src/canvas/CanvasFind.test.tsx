import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CanvasFindResult } from './canvasFind'
import { CanvasFind } from './CanvasFind'

afterEach(cleanup)

const results: CanvasFindResult[] = [
  { id: 'first', category: 'Database', typeLabel: 'Column', label: 'customer_id', context: 'Commerce › public.orders', searchText: 'customer_id bigint Commerce public.orders', target: { kind: 'node', nodeId: 'orders' }, order: 0 },
  { id: 'second', category: 'Database', typeLabel: 'Column', label: 'customer_name', context: 'Commerce › public.customers', searchText: 'customer_name varchar Commerce public.customers', target: { kind: 'node', nodeId: 'customers' }, order: 1 },
]

function Harness({ onReveal = () => undefined, initialOpen = false }: { onReveal?: (result: CanvasFindResult) => void; initialOpen?: boolean }) {
  const [open, setOpen] = useState(initialOpen)
  const [query, setQuery] = useState('')
  return <>
    <button type="button" onClick={() => setOpen(true)}>Open find</button>
    <CanvasFind open={open} query={query} index={results} onOpenChange={setOpen} onQueryChange={setQuery} onReveal={onReveal} />
  </>
}

describe('CanvasFind', () => {
  it('opens from Ctrl/Command+F, focuses the query, cycles matches, and restores focus', () => {
    const onReveal = vi.fn()
    render(<Harness onReveal={onReveal} />)
    const opener = screen.getByRole('button', { name: 'Open find' })
    opener.focus()

    const shortcut = new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, bubbles: true, cancelable: true })
    act(() => {
      window.dispatchEvent(shortcut)
    })

    const input = screen.getByRole('combobox', { name: 'Find on current board' })
    expect(shortcut.defaultPrevented).toBe(true)
    expect(input).toHaveFocus()
    fireEvent.change(input, { target: { value: 'customer' } })
    expect(screen.getByText('2 matches')).toBeVisible()

    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onReveal).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'first' }))
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onReveal).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'second' }))
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
    expect(onReveal).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'first' }))

    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('search', { name: 'Find on current board' })).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  })

  it('supports arrow navigation, click reveal, empty states, and the visible result window', () => {
    const onReveal = vi.fn()
    const longIndex = Array.from({ length: 140 }, (_, index): CanvasFindResult => ({
      id: `result-${index}`, category: 'Canvas', typeLabel: 'Rectangle', label: `Match ${index + 1}`, context: 'Layer 1',
      searchText: `match ${index + 1}`, target: { kind: 'node', nodeId: `node-${index}` }, order: index,
    }))
    function LongHarness() {
      const [query, setQuery] = useState('match')
      return <CanvasFind open query={query} index={longIndex} onOpenChange={() => undefined} onQueryChange={setQuery} onReveal={onReveal} />
    }
    render(<LongHarness />)
    const input = screen.getByRole('combobox', { name: 'Find on current board' })

    expect(screen.getByText('140 matches')).toBeVisible()
    expect(screen.getByRole('listbox').querySelectorAll('[role="option"]')).toHaveLength(100)
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onReveal).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'result-1' }))
    fireEvent.click(screen.getByText('Match 3', { exact: true }).closest('[role="option"]')!)
    expect(onReveal).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'result-2' }))

    fireEvent.change(input, { target: { value: 'missing' } })
    expect(screen.getByText('No matches on this board')).toBeVisible()
    expect(screen.getByText('Hidden layers and objects are not included.')).toBeVisible()
  })

  it('does not steal Ctrl/Command+F from an active modal dialog', () => {
    render(<><div role="dialog" aria-modal="true">Modal</div><Harness /></>)
    const shortcut = new KeyboardEvent('keydown', { key: 'f', metaKey: true, bubbles: true, cancelable: true })
    window.dispatchEvent(shortcut)

    expect(shortcut.defaultPrevented).toBe(false)
    expect(screen.queryByRole('search', { name: 'Find on current board' })).not.toBeInTheDocument()
  })
})
