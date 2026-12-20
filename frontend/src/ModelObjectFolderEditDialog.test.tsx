import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ModelObjectFolder } from './types'
import { availableModelObjectFolderParents, ModelObjectFolderEditDialog } from './ModelObjectFolderEditDialog'

const folder = (id: string, name: string, parentFolderId: string | null = null): ModelObjectFolder => ({
  id, project_id: 'project', parent_folder_id: parentFolderId, name, sort_order: 0, created_at: '', updated_at: '',
})

afterEach(cleanup)

describe('ModelObjectFolderEditDialog', () => {
  it('excludes the edited folder and its descendants from parent choices', () => {
    const root = folder('root', 'Root')
    const child = folder('child', 'Child', root.id)
    const grandchild = folder('grandchild', 'Grandchild', child.id)
    const sibling = folder('sibling', 'Sibling')

    expect(availableModelObjectFolderParents(root, [root, child, grandchild, sibling]).map(({ folder: candidate }) => candidate.id)).toEqual(['sibling'])
  })

  it('renames and moves a folder in one save', async () => {
    const root = folder('root', 'Root')
    const child = folder('child', 'Child', root.id)
    const destination = folder('destination', 'Destination')
    const onSave = vi.fn().mockResolvedValue(undefined)

    render(<ModelObjectFolderEditDialog folder={child} folders={[root, child, destination]} onClose={vi.fn()} onSave={onSave} />)
    fireEvent.change(screen.getByLabelText('Folder name'), { target: { value: 'Renamed child' } })
    fireEvent.change(screen.getByLabelText('Parent folder'), { target: { value: destination.id } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ name: 'Renamed child', parentFolderId: destination.id }))
  })

  it('can reset a nested folder to the model explorer root', async () => {
    const root = folder('root', 'Root')
    const child = folder('child', 'Child', root.id)
    const onSave = vi.fn().mockResolvedValue(undefined)

    render(<ModelObjectFolderEditDialog folder={child} folders={[root, child]} onClose={vi.fn()} onSave={onSave} />)
    fireEvent.change(screen.getByLabelText('Parent folder'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ name: 'Child', parentFolderId: null }))
  })

  it('keeps the modal open and explains a duplicate-name failure', async () => {
    const onClose = vi.fn()
    const onSave = vi.fn().mockRejectedValue(new Error('folder_name_exists'))
    const current = folder('current', 'Current')

    render(<ModelObjectFolderEditDialog folder={current} folders={[current]} onClose={onClose} onSave={onSave} />)
    fireEvent.change(screen.getByLabelText('Folder name'), { target: { value: 'Duplicate' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('A folder with that name already exists.')
    expect(onClose).not.toHaveBeenCalled()
  })
})


it('preserves the BPMN root when renaming and offers full nested parent paths', async () => {
  const root = { ...folder('root', 'Approvals'), root_group: 'bpmn' as const }
  const child = folder('child', 'Nested', root.id)
  const onSave = vi.fn().mockResolvedValue(undefined)
  render(<ModelObjectFolderEditDialog folder={root} folders={[root, child]} onClose={() => undefined} onSave={onSave} />)
  expect(screen.getByLabelText('Parent folder')).toHaveValue('bpmn-processes')
  fireEvent.change(screen.getByLabelText('Folder name'), { target: { value: 'Renamed approvals' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(onSave).toHaveBeenCalledWith({ name: 'Renamed approvals', parentFolderId: 'bpmn-processes' }))
  expect(availableModelObjectFolderParents(folder('other', 'Other'), [root, child]).map((entry) => entry.label)).toContain('BPMN Processes / Approvals / Nested')
})

it('does not offer the BPMN root for board folders', () => {
  render(<ModelObjectFolderEditDialog includeBpmnRoot={false} folder={folder('board-folder', 'Boards')} folders={[]} onClose={() => undefined} onSave={async () => {}} />)
  expect(screen.queryByRole('option', { name: 'BPMN Processes' })).toBeNull()
})
