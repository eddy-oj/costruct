import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CreateItemDialog } from './CreateItemDialog'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('CreateItemDialog', () => {
  it('does not focus its text input on mobile', () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))
    render(<CreateItemDialog onClose={vi.fn()} onCreate={vi.fn()} />)

    expect(screen.getByLabelText('Item name')).not.toHaveFocus()
  })

  it('creates a reusable item with its configured appearance', async () => {
    const onCreate = vi.fn()
    render(<CreateItemDialog onClose={vi.fn()} onCreate={onCreate} />)

    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Customer platform' } })
    fireEvent.click(screen.getByRole('button', { name: 'Use ★ icon' }))
    fireEvent.change(screen.getByLabelText('Node shape'), { target: { value: 'circle' } })
    fireEvent.change(screen.getByLabelText('Node fill color'), { target: { value: '#112233' } })
    fireEvent.change(screen.getByLabelText('Node border color'), { target: { value: '#445566' } })
    fireEvent.change(screen.getByLabelText('Icon and label color'), { target: { value: '#ddeeff' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create item' }))

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith({
      name: 'Customer platform',
      icon: '★',
      node_shape: 'circle',
      fill_color: '#112233',
      border_color: '#445566',
      text_color: '#ddeeff',
    }))
  })

  it('keeps the dialog open and reports creation failures', async () => {
    render(<CreateItemDialog onClose={vi.fn()} onCreate={() => Promise.reject(new Error('Item creation failed'))} />)

    fireEvent.click(screen.getByRole('button', { name: 'Create item' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Item creation failed')
    expect(screen.getByRole('button', { name: 'Create item' })).not.toBeDisabled()
  })

  it('edits an existing item with its appearance prepopulated', async () => {
    const onCreate = vi.fn()
    render(<CreateItemDialog onClose={vi.fn()} onCreate={onCreate} initialValue={{
      name: 'Existing item', icon: '▲', node_shape: 'rectangle',
      fill_color: '#112233', border_color: '#445566', text_color: '#ddeeff',
    }} />)

    expect(screen.getByRole('heading', { name: 'Edit item' })).toBeInTheDocument()
    expect(screen.getByLabelText('Item name')).toHaveValue('Existing item')
    expect(screen.getByLabelText('Node shape')).toHaveValue('rectangle')
    expect(screen.queryByRole('img', { name: /updates linked labels/i })).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Renamed item' } })
    expect(screen.getByRole('img', { name: /updates linked labels/i })).toHaveAttribute(
      'title',
      'Changing this item name updates linked labels that still match the current item name. Custom canvas labels are preserved.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Use ★ icon' }))
    fireEvent.change(screen.getByLabelText('Node shape'), { target: { value: 'circle' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Renamed item', icon: '★', node_shape: 'circle',
      fill_color: '#112233', border_color: '#445566', text_color: '#ddeeff',
    })))
  })

  it('shows and saves the complete canvas label when editing a placed item', async () => {
    const onCreate = vi.fn()
    render(<CreateItemDialog onClose={vi.fn()} onCreate={onCreate} initialValue={{
      name: 'Employee information', icon: '▤', node_shape: 'rounded_rectangle',
      fill_color: '#37372f', border_color: '#eab308', text_color: '#f8fafc',
    }} initialCanvasLabel={'DATA\nEmployee information'} />)

    expect(screen.getByLabelText('Canvas label (this placement)')).toHaveValue('DATA\nEmployee information')
    fireEvent.change(screen.getByLabelText('Canvas label (this placement)'), { target: { value: 'OUT\nEmployee information' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Employee information',
    }), 'OUT\nEmployee information'))
  })
})
