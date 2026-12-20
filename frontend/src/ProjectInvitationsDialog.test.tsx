import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type ProjectInvitation } from './api'
import { ProjectInvitationsDialog } from './ProjectInvitationsDialog'

const pending: ProjectInvitation = {
  id: 'invite-1', project_id: 'project-1', project_name: 'Launch', email: 'ada@example.com',
  role: 'editor', status: 'pending', created_at: '2026-08-19T12:00:00Z', expires_at: '2026-08-26T12:00:00Z',
}

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('lists and revokes a pending project invitation', async () => {
  vi.spyOn(api, 'projectInvitations').mockResolvedValueOnce([pending]).mockResolvedValueOnce([{ ...pending, status: 'revoked' }])
  const revoke = vi.spyOn(api, 'revokeProjectInvitation').mockResolvedValue()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  render(<ProjectInvitationsDialog projectId="project-1" onClose={vi.fn()} />)
  expect(await screen.findByText('ada@example.com')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Revoke' }))
  await waitFor(() => expect(revoke).toHaveBeenCalledWith('project-1', 'invite-1'))
  expect(await screen.findByText('editor · revoked')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument()
})
