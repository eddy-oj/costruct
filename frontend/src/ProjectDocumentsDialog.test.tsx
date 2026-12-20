import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { ProjectDocumentsDialog } from './ProjectDocumentsDialog'
import type { ModelObject, ProjectDocument, ProjectDocumentSummary } from './types'

const item: ModelObject = {
  id: 'item-1', project_id: 'project-1', folder_id: null, object_type: 'system', name: 'Payments service',
  metadata_values: {}, created_at: '2026-08-19T20:00:00Z', updated_at: '2026-08-19T20:00:00Z',
}
const summary: ProjectDocumentSummary = {
  id: 'document-1', project_id: 'project-1', model_object_id: 'item-1', linked_object_name: 'Payments service',
  title: 'Payments runbook', content_preview: '# Payments\nEscalation guidance', created_by_id: 'user-1', updated_by_id: 'user-1',
  created_at: '2026-08-19T20:00:00Z', updated_at: '2026-08-19T20:00:00Z',
}
const document: ProjectDocument = { ...summary, content: '# Payments\n\n- Notify Treasury\n- Open an incident' }

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('searches and previews documentation linked to a project item', async () => {
  vi.spyOn(api, 'documents').mockResolvedValue([summary])
  vi.spyOn(api, 'document').mockResolvedValue(document)

  render(<ProjectDocumentsDialog projectId="project-1" modelObjects={[item]} canWrite onClose={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: /Payments runbook/ }))

  expect(await screen.findByLabelText('Document preview')).toHaveTextContent('Notify Treasury')
  expect(screen.getByLabelText('Attached item')).toHaveValue('item-1')
  fireEvent.change(screen.getByLabelText('Search documentation'), { target: { value: 'treasury' } })
  await waitFor(() => expect(api.documents).toHaveBeenLastCalledWith('project-1', 'treasury'))
})

it('creates an element document with the context item preselected', async () => {
  vi.spyOn(api, 'documents').mockResolvedValueOnce([]).mockResolvedValue([summary])
  const create = vi.spyOn(api, 'createDocument').mockResolvedValue(document)

  render(<ProjectDocumentsDialog
    projectId="project-1" modelObjects={[item]} canWrite initialModelObjectId="item-1" onClose={vi.fn()}
  />)
  fireEvent.click(await screen.findByRole('button', { name: /New/ }))
  expect(screen.getByLabelText('Attached item')).toHaveValue('item-1')
  fireEvent.change(screen.getByLabelText('Document title'), { target: { value: 'Payments runbook' } })
  fireEvent.change(screen.getByLabelText('Document content'), { target: { value: '# Payments\n\nEscalation guidance' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create document' }))

  await waitFor(() => expect(create).toHaveBeenCalledWith('project-1', {
    title: 'Payments runbook', content: '# Payments\n\nEscalation guidance', model_object_id: 'item-1',
  }))
})

it('refreshes a clean open document after a realtime revision', async () => {
  const updated = { ...document, title: 'Payments runbook v2', content: '# Payments\n\nRemote MCP update' }
  vi.spyOn(api, 'documents').mockResolvedValue([summary])
  vi.spyOn(api, 'document').mockResolvedValueOnce(document).mockResolvedValue(updated)

  const view = render(<ProjectDocumentsDialog projectId="project-1" modelObjects={[item]} canWrite realtimeRevision={0} onClose={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: /Payments runbook/ }))
  fireEvent.click(await screen.findByRole('tab', { name: 'Edit' }))
  expect(await screen.findByLabelText('Document content')).toHaveValue(document.content)

  view.rerender(<ProjectDocumentsDialog projectId="project-1" modelObjects={[item]} canWrite realtimeRevision={1} onClose={vi.fn()} />)
  await waitFor(() => expect(screen.getByLabelText('Document content')).toHaveValue(updated.content))
})
