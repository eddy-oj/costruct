import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type MyApproval, type MyChangeProposalApproval } from './api'
import { MyApprovalsQueue } from './MyApprovalsQueue'

const items: MyApproval[] = [{
  kind: 'version_review', id: 'review-1', project: { id: 'project-1', name: 'Delivery', organization_id: 'org-1' },
  requested_by: { id: 'owner-1', display_name: 'Project Owner', email: 'owner@example.com' },
  created_at: '2026-08-28T10:00:00Z', updated_at: '2026-08-28T10:00:00Z',
  review: { id: 'review-1', project_id: 'project-1', version_id: 'version-2', goal_id: null, is_lead: true, status: 'pending', comment: 'Check the release evidence.' },
  version: {
    id: 'version-2', project_id: 'project-1', sequence: 2, label: 'Release candidate', artifact_kind: 'diff',
    created_at: '2026-08-28T09:55:00Z', created_by: { id: 'owner-1', display_name: 'Project Owner', email: 'owner@example.com' },
    is_latest: true, storage_bytes: 512, release_status: 'unreleased', release_notes: '', released_at: null,
    released_by_id: null, goal_id: null, provenance: null,
  },
}, {
  kind: 'change_proposal', id: 'proposal-1', project: { id: 'project-1', name: 'Delivery', organization_id: 'org-1' },
  requested_by: { id: 'owner-1', display_name: 'Project Owner', email: 'owner@example.com' },
  created_at: '2026-08-28T11:00:00Z', updated_at: '2026-08-28T11:00:00Z',
  proposal: {
    id: 'proposal-1', project_id: 'project-1', created_by: { id: 'owner-1', display_name: 'Project Owner' },
    operation: 'create_board', summary: 'Add review board', payload: { name: 'Review board' }, status: 'pending', decision_comment: '', result: {}, created_at: '2026-08-28T11:00:00Z', updated_at: '2026-08-28T11:00:00Z',
  },
}]

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('groups actionable approvals, inspects versions, and requires rationale for negative decisions', async () => {
  const proposalApproval = items[1] as MyChangeProposalApproval
  const decideVersion = vi.spyOn(api, 'decideProjectVersionReview').mockResolvedValue({
    id: 'review-1', project_id: 'project-1', version_id: 'version-2', reviewer: { id: 'reviewer-1', display_name: 'Reviewer', email: 'reviewer@example.com' }, requested_by_id: 'owner-1', is_lead: true, status: 'changes_requested', comment: 'Scope is incomplete.', created_at: '', updated_at: '',
  })
  vi.spyOn(api, 'decideChangeProposal').mockResolvedValue({ ...proposalApproval.proposal, status: 'rejected' })
  const inspect = vi.fn()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><MyApprovalsQueue items={items} onInspectVersion={inspect} /></QueryClientProvider>)

  expect(screen.getByRole('heading', { name: 'Version reviews' })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Governed proposals' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Inspect version' }))
  expect(inspect).toHaveBeenCalledWith(items[0])

  fireEvent.click(screen.getByRole('button', { name: 'Request changes' }))
  const requestChanges = screen.getByLabelText('Request changes')
  expect(screen.getAllByRole('button', { name: 'Request changes' }).at(-1)).toBeDisabled()
  fireEvent.change(requestChanges, { target: { value: 'Scope is incomplete.' } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Request changes' }).at(-1)!)
  await waitFor(() => expect(decideVersion).toHaveBeenCalledWith('project-1', 'version-2', 'review-1', 'changes_requested', 'Scope is incomplete.'))

  fireEvent.click(screen.getByRole('button', { name: 'Details' }))
  expect(screen.getByRole('dialog', { name: 'Proposal evidence' })).toHaveTextContent('Review board')
  fireEvent.click(screen.getByRole('button', { name: 'Close change details' }))
  fireEvent.click(screen.getByRole('button', { name: 'Reject proposal' }))
  const rejection = screen.getByLabelText('Reject proposal')
  expect(screen.getAllByRole('button', { name: 'Reject proposal' }).at(-1)).toBeDisabled()
  fireEvent.change(rejection, { target: { value: 'Conflicts with the delivery plan.' } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Reject proposal' }).at(-1)!)
  await waitFor(() => expect(api.decideChangeProposal).toHaveBeenCalledWith('project-1', 'proposal-1', 'reject', 'Conflicts with the delivery plan.'))
})

it('keeps a failed decision visible and reports the API error inline', async () => {
  vi.spyOn(api, 'decideChangeProposal').mockRejectedValue(new Error('Approval service is unavailable.'))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><MyApprovalsQueue items={[items[1]]} onInspectVersion={vi.fn()} /></QueryClientProvider>)

  fireEvent.click(screen.getByRole('button', { name: 'Approve and apply' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Approval service is unavailable.')
  expect(screen.getByRole('button', { name: 'Approve and apply' })).toBeVisible()
})
