import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { InvitationLanding } from './InvitationLanding'
import { api, type ProjectInvitation } from './api'

const invitation: ProjectInvitation = {
  id: 'invite-1', project_id: 'project-1', project_name: 'Payments redesign',
  email: 'ada@example.com', role: 'editor', status: 'pending',
  expires_at: '2026-08-26T12:00:00Z', created_at: '2026-08-19T12:00:00Z',
}

afterEach(() => { cleanup(); sessionStorage.clear(); window.history.replaceState({}, '', '/'); vi.restoreAllMocks() })

describe('InvitationLanding', () => {
  it('previews an invitation and preserves it through sign in', async () => {
    vi.spyOn(api, 'previewInvitation').mockResolvedValue(invitation)
    const authenticate = vi.fn()
    window.history.replaceState({}, '', '/invitation#token=invite_secret')
    render(<InvitationLanding token="invite_secret" onAuthenticate={authenticate} onAccepted={vi.fn()} onBack={vi.fn()} />)
    expect(await screen.findByRole('heading', { name: 'Payments redesign' })).toBeInTheDocument()
    expect(window.location.href).not.toContain('invite_secret')
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to accept' }))
    expect(sessionStorage.getItem('costruct-pending-invitation')).toBe('invite_secret')
    expect(authenticate).toHaveBeenCalledWith('login')
  })

  it('accepts while signed in and opens the project list', async () => {
    vi.spyOn(api, 'previewInvitation').mockResolvedValue(invitation)
    const accept = vi.spyOn(api, 'acceptInvitation').mockResolvedValue({
      project_id: 'project-1', project_name: 'Payments redesign', membership_id: 'member-1', role: 'editor',
    })
    const onAccepted = vi.fn()
    render(<InvitationLanding token="invite_secret" currentEmail="ada@example.com" onAuthenticate={vi.fn()} onAccepted={onAccepted} onBack={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Accept invitation' }))
    await waitFor(() => expect(accept).toHaveBeenCalledWith('invite_secret'))
    expect(await screen.findByRole('status')).toHaveTextContent('You now have access')
    fireEvent.click(screen.getByRole('button', { name: 'Open your projects' }))
    expect(onAccepted).toHaveBeenCalled()
  })
})
