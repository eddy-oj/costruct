import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type SupportTicket } from './api'
import { SupportDialog } from './SupportDialog'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const ticket: SupportTicket = {
  id: 'ticket-1', organization_id: 'organization-1', created_by_id: 'user-1', assigned_to_id: null,
  requester_email: 'planner@example.com', subject: 'Review is blocked',
  description: 'The review panel remains in a loading state.', status: 'open', priority: 'high',
  resolved_at: null, created_at: '2026-08-20T10:00:00Z', updated_at: '2026-08-20T10:00:00Z',
  events: [{ id: 'event-1', event_type: 'created', actor_id: 'user-1', actor_name: 'Planner', message: 'Support request created', data: {}, created_at: '2026-08-20T10:00:00Z' }],
}

it('uses a compact header, useful prompt pills, and no privacy tab', async () => {
  vi.spyOn(api, 'supportTickets').mockResolvedValue([])
  render(<SupportDialog surface="mission_control" onClose={vi.fn()} />)

  expect(screen.getByRole('dialog', { name: 'Support chat' })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Support chat' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Help me raise a ticket' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'What can I do on this page?' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Privacy' })).not.toBeInTheDocument()
  expect(screen.queryByText(/Help without leaving your work/i)).not.toBeInTheDocument()
})

it('creates a private support request and immediately registers it in My cases', async () => {
  vi.spyOn(api, 'supportTickets').mockResolvedValue([])
  const create = vi.spyOn(api, 'createSupportTicket').mockResolvedValue(ticket)

  render(<SupportDialog organizationId="organization-1" onClose={vi.fn()} />)
  await waitFor(() => expect(api.supportTickets).toHaveBeenCalled())
  fireEvent.click(screen.getByRole('button', { name: /My cases/ }))
  expect(screen.getByRole('button', { name: 'Raise ticket (no AI)' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Raise ticket with AI' })).toBeVisible()
  expect(screen.queryByLabelText('Support subject')).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Raise ticket (no AI)' }))
  const manualTicket = screen.getByRole('form', { name: 'Manual support ticket' })
  fireEvent.change(within(manualTicket).getByLabelText('Support subject'), { target: { value: 'Review is blocked' } })
  fireEvent.change(within(manualTicket).getByLabelText('Support description'), { target: { value: 'The review panel remains in a loading state.' } })
  fireEvent.click(within(manualTicket).getByRole('button', { name: 'Raise ticket (no AI)' }))

  await waitFor(() => expect(create).toHaveBeenCalledWith({
    organization_id: 'organization-1',
    subject: 'Review is blocked',
    description: 'The review panel remains in a loading state.',
  }))
  expect(await screen.findByText('Your case was raised and is now in My cases.')).toBeVisible()
  expect(screen.getByText('Support request created')).toBeVisible()
  expect(screen.getByText('open')).toBeVisible()
  expect(screen.getByText('high priority')).toBeVisible()
  expect(screen.queryByRole('form', { name: 'Manual support ticket' })).not.toBeInTheDocument()
})

it('moves from My cases into the guided AI ticket chat', async () => {
  vi.spyOn(api, 'supportTickets').mockResolvedValue([])
  const refine = vi.spyOn(api, 'refineSupportTicket').mockResolvedValue({
    response: 'What were you trying to do, and what happened instead?',
    mode: 'product_guide', ready: false, ticket_data: null, cancelled: false,
  })

  render(<SupportDialog organizationId="organization-1" surface="project_editor" onClose={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: /My cases/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Raise ticket with AI' }))

  await waitFor(() => expect(refine).toHaveBeenCalledWith(
    'Help me raise a ticket',
    [],
    expect.objectContaining({ surface: 'project_editor', organization_id: 'organization-1' }),
  ))
  expect(screen.getByRole('button', { name: 'Chat' })).toHaveAttribute('aria-current', 'page')
  expect(await screen.findByText(/What were you trying to do/)).toBeVisible()
  expect(screen.getByLabelText('Message support chat')).toBeVisible()
})

it('uses page context for the page-documentation prompt', async () => {
  vi.spyOn(api, 'supportTickets').mockResolvedValue([])
  const ask = vi.spyOn(api, 'askSupportAssistant').mockResolvedValue({
    response: 'This project page lets you model, review versions, and use governed AI workflows.',
    mode: 'product_guide',
    suggest_ticket: false,
  })

  render(<SupportDialog
    organizationId="organization-1"
    projectId="project-1"
    projectName="Delivery plan"
    surface="project_editor"
    onClose={vi.fn()}
  />)
  fireEvent.click(screen.getByRole('button', { name: 'What can I do on this page?' }))

  await waitFor(() => expect(ask).toHaveBeenCalledWith('What can I do on this page?', [], expect.objectContaining({
    surface: 'project_editor',
    organization_id: 'organization-1',
    project_id: 'project-1',
    project_name: 'Delivery plan',
  })))
  expect(await screen.findByText(/lets you model, review versions/)).toBeVisible()
})

it('clarifies a vague ticket request, confirms the draft, and prepends the created case', async () => {
  vi.spyOn(api, 'supportTickets').mockResolvedValue([])
  const refine = vi.spyOn(api, 'refineSupportTicket')
    .mockResolvedValueOnce({
      response: 'What were you trying to do, and which co:struct page or tool were you using?',
      mode: 'product_guide', ready: false, ticket_data: null, cancelled: false,
    })
    .mockResolvedValueOnce({
      response: 'I have enough detail to prepare the case. Review it, then choose Raise ticket.',
      mode: 'product_guide', ready: true, cancelled: false,
      ticket_data: {
        subject: 'Review is blocked',
        description: 'The review panel remains in a loading state when I request review; I expected the request to open.',
        priority: 'high',
      },
    })
  const create = vi.spyOn(api, 'createSupportTicket').mockResolvedValue(ticket)

  render(<SupportDialog organizationId="organization-1" surface="mission_control" onClose={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Help me raise a ticket' }))
  expect(await screen.findByText(/What were you trying to do/)).toBeVisible()

  fireEvent.change(screen.getByLabelText('Message support chat'), {
    target: { value: 'The review panel stays loading when I request review, but I expected the request to open.' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))

  expect(await screen.findByRole('region', { name: 'Support case draft' })).toBeVisible()
  expect(refine).toHaveBeenLastCalledWith(
    'The review panel stays loading when I request review, but I expected the request to open.',
    [
      { role: 'user', content: 'Help me raise a ticket' },
      { role: 'assistant', content: 'What were you trying to do, and which co:struct page or tool were you using?' },
    ],
    expect.objectContaining({ surface: 'mission_control' }),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Raise ticket' }))

  await waitFor(() => expect(create).toHaveBeenCalledWith({
    organization_id: 'organization-1',
    subject: 'Review is blocked',
    description: 'The review panel remains in a loading state when I request review; I expected the request to open.',
    priority: 'high',
  }))
  expect(await screen.findByText('Your case was raised and is now in My cases.')).toBeVisible()
  expect(screen.getByText('Review is blocked')).toBeVisible()
  expect(screen.getByRole('button', { name: /My cases 1/ })).toHaveAttribute('aria-current', 'page')
})

function SupportLifecycleHarness({ floating }: { floating: boolean }) {
  const [open, setOpen] = useState(false)
  return <>
    <button type="button" onClick={() => setOpen(true)}>Open contextual support</button>
    {open && <SupportDialog
      publicMode={floating}
      floating={floating}
      surface={floating ? 'public_home' : 'project_editor'}
      onClose={() => setOpen(false)}
    />}
  </>
}

it('keeps desktop floating support modeless and restores its trigger on Escape', async () => {
  render(<SupportLifecycleHarness floating />)

  const trigger = screen.getByRole('button', { name: 'Open contextual support' })
  trigger.focus()
  fireEvent.click(trigger)
  const question = await screen.findByLabelText('Message support chat')
  await waitFor(() => expect(question).toHaveFocus())
  expect(screen.getByRole('dialog', { name: 'Support chat' })).not.toHaveAttribute('aria-modal')

  fireEvent.keyDown(document, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Support chat' })).not.toBeInTheDocument())
  expect(trigger).toHaveFocus()
})

it.each([
  { label: 'mobile floating support', floating: true, compact: true, closeWith: 'button' },
  { label: 'project-editor modal support', floating: false, compact: false, closeWith: 'escape' },
])('traps focus and restores the $label trigger after close', async ({ floating, compact, closeWith }) => {
  vi.stubGlobal('matchMedia', vi.fn(() => ({
    matches: compact,
    media: '(max-width: 720px)',
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })))
  vi.spyOn(api, 'supportTickets').mockResolvedValue([])
  render(<SupportLifecycleHarness floating={floating} />)

  const trigger = screen.getByRole('button', { name: 'Open contextual support' })
  trigger.focus()
  fireEvent.click(trigger)
  const question = await screen.findByLabelText('Message support chat')
  const close = screen.getByRole('button', { name: 'Close support' })
  if (floating && compact) await waitFor(() => expect(close).toHaveFocus())
  else await waitFor(() => expect(question).toHaveFocus())
  expect(screen.getByRole('dialog', { name: 'Support chat' })).toHaveAttribute('aria-modal', 'true')

  close.focus()
  fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })
  expect(question).toHaveFocus()
  fireEvent.keyDown(document, { key: 'Tab' })
  expect(close).toHaveFocus()

  if (closeWith === 'button') fireEvent.click(close)
  else fireEvent.keyDown(document, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Support chat' })).not.toBeInTheDocument())
  expect(trigger).toHaveFocus()
})

it('keeps public support page-aware without exposing private cases', () => {
  render(<SupportDialog publicMode surface="public_home" onClose={vi.fn()} />)

  expect(screen.getByRole('button', { name: 'What can I do on this page?' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Help me raise a ticket' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /My cases/ })).not.toBeInTheDocument()
  expect(screen.getByPlaceholderText(/co:struct, plans/)).toBeVisible()
})
