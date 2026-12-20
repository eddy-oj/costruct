import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CanvasNode } from '../types'
import { DbmlTableInstancesDialog } from './DbmlTableInstancesDialog'

afterEach(cleanup)

const table: CanvasNode = {
  id: 'orders', board_id: 'board', node_type: 'dbmlTable', x: 0, y: 0, width: 286, height: 140,
  style: {}, label: { text: 'public.orders' }, layer_index: 0, lift: 1, parent_node_id: 'database', locked: false, hidden: false,
  payload: {
    dbmlQualifiedName: 'public.orders',
    dbmlColumns: [
      { name: 'id', dataType: 'uuid', primaryKey: true, notNull: true, unique: false, increment: false, defaultValue: '', note: '' },
      { name: 'description', dataType: 'text', primaryKey: false, notNull: false, unique: false, increment: false, defaultValue: '', note: '' },
    ],
    dbmlExampleRows: [{ id: 'example-1', values: { id: 'abc-123', description: 'Sample order' } }],
  },
  sort_order: 1, revision: 0,
}

describe('DbmlTableInstancesDialog', () => {
  it('shows the selected table’s example rows and opens its editor', () => {
    const onEdit = vi.fn()
    render(<DbmlTableInstancesDialog table={table} onClose={vi.fn()} onEdit={onEdit} />)
    const dialog = screen.getByRole('dialog', { name: 'public.orders' })
    expect(within(dialog).getByText('abc-123')).toBeInTheDocument()
    expect(within(dialog).getByText('Sample order')).toBeInTheDocument()
    expect(within(dialog).getByRole('columnheader', { name: 'description' })).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit example instances' }))
    expect(onEdit).toHaveBeenCalledOnce()
  })

  it('handles missing examples and keyboard dismissal', () => {
    const onClose = vi.fn()
    render(<DbmlTableInstancesDialog table={{ ...table, payload: { ...table.payload, dbmlExampleRows: [] } }} onClose={onClose} />)
    expect(screen.getByText('No example instances have been added for this table.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Close example instances' })).toHaveFocus()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()
  })
})
