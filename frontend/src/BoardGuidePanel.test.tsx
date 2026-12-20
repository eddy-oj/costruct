import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { BoardGuidePanel } from './BoardGuidePanel'
import type { BoardGuide } from './types'

const guide: BoardGuide = {
  id: 'guide-1', project_id: 'project-1', board_id: 'board-1', document_kind: 'board_guide',
  title: 'Define an assistant', summary: 'Compare the manual and assisted paths.',
  content: '## Manual path\n\nA person writes the definition.\n\n## Assisted path\n\nAI proposes a cited draft.',
  revision: 3, content_digest: 'b'.repeat(64), source_board_revision: 12, source_board_digest: 'a'.repeat(64),
  current_board_revision: 12, current_board_digest: 'a'.repeat(64), freshness: 'fresh',
  references: [{ type: 'board', board_id: 'board-2', available: true, label: 'Service Map', status: 'current' }],
  created_by_id: 'user-1', updated_by_id: 'user-1',
  created_at: '2026-10-08T20:00:00Z', updated_at: '2026-10-08T21:00:00Z',
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

beforeEach(() => {
  vi.spyOn(api, 'boards').mockResolvedValue([{ id: 'board-3', project_id: 'project-1', folder_id: null, name: 'Evidence board', revision: 2 }])
  vi.spyOn(api, 'bpmnDefinitions').mockResolvedValue([])
  vi.spyOn(api, 'projectVersions').mockResolvedValue([])
  vi.spyOn(api, 'modelObjects').mockResolvedValue([])
})

it('renders semantic guide content and resolved references', async () => {
  vi.spyOn(api, 'boardGuide').mockResolvedValue(guide)
  render(<BoardGuidePanel projectId="project-1" boardId="board-1" boardName="Define an assistant" boardRevision={12} canWrite onClose={vi.fn()} />)

  expect(await screen.findByRole('heading', { name: 'Manual path' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Assisted path' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Service Map' })).toHaveAttribute('href', '/projects/project-1/boards/board-2')
  expect(screen.getByText('Saved against board revision 12')).toBeInTheDocument()
  expect(screen.getByText('3')).toBeInTheDocument()
})

it('preserves the local draft when a revision conflict occurs', async () => {
  vi.spyOn(api, 'boardGuide').mockResolvedValue(guide)
  const conflict = Object.assign(new Error('The guide changed while this draft was open.'), { status: 409 })
  const save = vi.spyOn(api, 'putBoardGuide').mockRejectedValue(conflict)
  render(<BoardGuidePanel projectId="project-1" boardId="board-1" boardName="Define an assistant" boardRevision={12} canWrite onClose={vi.fn()} />)

  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
  await waitFor(() => expect(screen.getByRole('option', { name: 'Board: Evidence board' })).toBeInTheDocument())
  fireEvent.change(screen.getByLabelText('Add project reference'), { target: { value: 'board:board-3' } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Add' })[0])
  const summary = screen.getByLabelText(/Summary/)
  fireEvent.change(summary, { target: { value: 'My unsaved local summary.' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save guide' }))

  await waitFor(() => expect(save).toHaveBeenCalledWith('project-1', 'board-1', expect.objectContaining({
    expected_guide_revision: 3,
    expected_board_revision: 12,
    summary: 'My unsaved local summary.',
    references: expect.arrayContaining([expect.objectContaining({ type: 'board', board_id: 'board-3' })]),
  })))
  expect(await screen.findByRole('alert')).toHaveTextContent('local draft is still here')
  expect(summary).toHaveValue('My unsaved local summary.')
})

it('offers the deterministic template when the guide is missing', async () => {
  vi.spyOn(api, 'boardGuide').mockRejectedValue(Object.assign(new Error('Not found'), { status: 404 }))
  render(<BoardGuidePanel projectId="project-1" boardId="board-1" boardName="New board" boardRevision={0} canWrite onClose={vi.fn()} />)

  fireEvent.click(await screen.findByRole('button', { name: 'Create from template' }))
  expect((screen.getByLabelText(/Guide content/) as HTMLTextAreaElement).value).toContain('## Purpose')
  expect(screen.getByText(/Saving applies this project change immediately/)).toBeInTheDocument()
})
