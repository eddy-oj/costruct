import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SupportChatLauncher } from './SupportChatLauncher'

vi.mock('./SupportDialog', () => ({
  SupportDialog: ({ organizationId, publicMode, surface, floating, open = true, onClose }: { organizationId?: string; publicMode?: boolean; surface?: string; floating?: boolean; open?: boolean; onClose: () => void }) => (
    <section hidden={!open} role="dialog" aria-label="Support window" data-testid="mock-support-window" data-organization={organizationId} data-public={publicMode} data-surface={surface} data-floating={floating}>
      <label>Draft question<input aria-label="Draft question" /></label>
      <button type="button" onClick={onClose}>Close support chat</button>
    </section>
  ),
}))

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('opens an icon-only floating support window and restores launcher focus on close', async () => {
  render(<SupportChatLauncher organizationId="organization-1" surface="mission_control" />)

  const launcher = screen.getByRole('button', { name: 'Open support chat' })
  expect(launcher).toHaveClass('support-chat-launcher')
  expect(launcher).not.toHaveTextContent('Ask co:struct')
  fireEvent.click(launcher)

  const panel = await screen.findByRole('dialog', { name: 'Support window' })
  expect(panel).toHaveAttribute('data-organization', 'organization-1')
  expect(panel).toHaveAttribute('data-surface', 'mission_control')
  expect(panel).toHaveAttribute('data-floating', 'true')
  fireEvent.change(screen.getByLabelText('Draft question'), { target: { value: 'How do versions work?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Close support chat' }))

  await waitFor(() => expect(screen.getByRole('button', { name: 'Open support chat' })).toHaveFocus())
  expect(screen.queryByRole('dialog', { name: 'Support window' })).not.toBeInTheDocument()
  expect(screen.getByTestId('mock-support-window')).not.toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Open support chat' }))
  expect(await screen.findByLabelText('Draft question')).toHaveValue('How do versions work?')
})
