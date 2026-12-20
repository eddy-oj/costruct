import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type Organization, type OrganizationAIPolicy, type OrganizationMember } from './api'
import { OrganizationSettingsDialog } from './OrganizationSettingsDialog'

const organization: Organization = {
  id: 'organization-1',
  name: 'Demo workspace',
  role: 'administrator',
  plan_key: 'free',
  plan_source: 'system',
  plan_name: 'Free',
  limits: { projects: 1, members_per_project: 5, ai_credits: null },
  usage: { projects: 1, ai_credits_consumed: 75, ai_credits_reserved: 10, credit_balance_usd: 5, credit_reserved_usd: 1 },
  created_at: '2026-08-20T10:00:00Z',
  updated_at: '2026-08-20T10:00:00Z',
}

const members: OrganizationMember[] = [
  {
    id: 'membership-1',
    organization_id: organization.id,
    user_id: 'user-1',
    email: 'owner@example.com',
    display_name: 'Demo Planner',
    role: 'owner',
    joined_at: '2026-08-20T10:00:00Z',
  },
  {
    id: 'membership-2',
    organization_id: organization.id,
    user_id: 'user-2',
    email: 'ed@example.com',
    display_name: 'Ed B',
    role: 'administrator',
    joined_at: '2026-08-20T11:00:00Z',
  },
]

const aiPolicy: OrganizationAIPolicy = {
  is_enabled: true,
  allowed_modes: ['advisor', 'plan'],
  max_credit_budget: 175,
  allow_file_uploads: true,
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function mockInitialLoad() {
  const memberRequest = vi.spyOn(api, 'organizationMembers').mockResolvedValue(members)
  const policyRequest = vi.spyOn(api, 'organizationAIPolicy').mockResolvedValue(aiPolicy)
  return { memberRequest, policyRequest }
}

it('loads and presents the organisation members, usage and AI policy', async () => {
  const { memberRequest, policyRequest } = mockInitialLoad()

  render(
    <OrganizationSettingsDialog
      organization={organization}
      onUpdated={vi.fn()}
      onBilling={vi.fn()}
      onClose={vi.fn()}
    />,
  )

  expect(await screen.findByText('Demo Planner')).toBeVisible()
  expect(memberRequest).toHaveBeenCalledWith(organization.id)
  expect(policyRequest).toHaveBeenCalledWith(organization.id)
  expect(screen.getByText('2 members')).toBeVisible()
  expect(screen.getByText(/Organisation roles govern workspace and access administration/)).toBeVisible()
  expect(screen.getByText(/Viewer, Editor and Administrator roles are assigned per project/)).toBeVisible()
  expect(screen.getByText('Free')).toBeVisible()
  expect(screen.getByText('1 / 1')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: /Allow organisation AI/ })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'plan' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'goal' })).not.toBeChecked()
  expect(screen.getByRole('spinbutton', { name: /Maximum AI credits/ })).toHaveValue(175)
  const aiAccess = screen.getByLabelText('Ed B organisation AI access')
  const aiGoal = screen.getByLabelText('Ed B organisation AI Goal')
  expect(aiAccess).toHaveAccessibleDescription(/Blocking it disables AI in every organisation project and also blocks AI Goal/)
  expect(aiGoal).toHaveAccessibleDescription(/permission to create and run AI Goals/)
  expect(screen.getByRole('button', { name: 'About AI access for Ed B' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'About AI Goal for Ed B' })).toBeVisible()
})

it('saves a renamed organisation and returns the updated record', async () => {
  mockInitialLoad()
  const onUpdated = vi.fn()
  const updatedOrganization = { ...organization, name: 'Northstar workspace', updated_at: '2026-08-21T10:00:00Z' }
  const renameRequest = vi.spyOn(api, 'patchOrganization').mockResolvedValue(updatedOrganization)

  render(
    <OrganizationSettingsDialog
      organization={organization}
      onUpdated={onUpdated}
      onBilling={vi.fn()}
      onClose={vi.fn()}
    />,
  )

  await screen.findByText('Demo Planner')
  fireEvent.change(screen.getByRole('textbox', { name: 'Organisation name' }), { target: { value: 'Northstar workspace' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save name' }))

  await waitFor(() => expect(renameRequest).toHaveBeenCalledWith(organization.id, 'Northstar workspace'))
  expect(onUpdated).toHaveBeenCalledWith(updatedOrganization)
})

it('stores organisation AI and AI Goal restrictions independently for each member', async () => {
  mockInitialLoad()
  const updateAccess = vi.spyOn(api, 'patchOrganizationMemberAIAccess').mockResolvedValue({
    ...members[1],
    ai_access: 'allowed',
    goal_access: 'blocked',
    effective_ai_access: 'allowed',
    effective_goal_access: 'blocked',
    restriction_source: 'organization',
  })

  render(
    <OrganizationSettingsDialog
      organization={organization}
      onUpdated={vi.fn()}
      onBilling={vi.fn()}
      onClose={vi.fn()}
    />,
  )

  fireEvent.change(await screen.findByLabelText('Ed B organisation AI Goal'), { target: { value: 'blocked' } })
  await waitFor(() => expect(updateAccess).toHaveBeenCalledWith(organization.id, 'membership-2', {
    ai_access: 'allowed',
    goal_access: 'blocked',
  }))
})
