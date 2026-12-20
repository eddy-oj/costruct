import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  folders: vi.fn(),
  summaries: vi.fn(),
}))
vi.mock('../api', () => ({ api: { modelObjectFolders: mocks.folders, modelObjectSummaries: mocks.summaries } }))

import { ItemPickerDialog } from './ItemPickerDialog'

const folder = (id: string, name: string, parent: string | null = null) => ({ id, name, parent_folder_id: parent, sort_order: 0, project_id: 'p' })
const item = (id: string, name: string) => ({ id, name, object_type: 'service' })

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('ItemPickerDialog', () => {
  it('browses folders, groups subfolder items, skips items already under the card, and adds the chosen ones', async () => {
    mocks.folders.mockResolvedValue([folder('fin', 'Finance'), folder('ap', 'Accounts payable', 'fin')])
    mocks.summaries.mockImplementation(async (_project: string, options: { folderId?: string }) => ({
      items: options.folderId === 'ap' ? [item('i1', 'Invoice capture'), item('i2', 'Supplier payments')] : [],
      next_cursor: null,
    }))
    const onAdd = vi.fn()
    render(<ItemPickerDialog projectId="p" title="Accounts payable" existingIds={new Set(['i2'])} onClose={() => undefined} onAdd={onAdd} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Finance' }))
    fireEvent.click(await screen.findByLabelText('Include items in subfolders'))
    expect(await screen.findByLabelText('Invoice capture')).toBeTruthy()
    expect((screen.getByLabelText(/Supplier payments/) as HTMLInputElement).disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('Invoice capture'))
    fireEvent.click(screen.getByRole('button', { name: 'Add 1 item' }))
    await waitFor(() => expect(onAdd).toHaveBeenCalledWith([{ id: 'i1', name: 'Invoice capture', objectType: 'service' }]))
  })
})
