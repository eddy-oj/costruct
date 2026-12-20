import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AdminAccounts } from './AdminAccounts'
import { api, type AdminOrganization, type PlatformUser } from './api'

const organization: AdminOrganization = {
  id: 'organization-1',
  name: 'Acme Studio',
  role: 'platform_admin',
  owner: { display_name: 'Acme Owner', email: 'owner@acme.example' },
  organization_members: 3,
  associated_users: 4,
  plan_key: 'team',
  plan_source: 'manual',
  plan_name: 'Team',
  underlying_plan_key: 'pro',
  underlying_plan_source: 'stripe',
  entitlement_override: {
    plan_key: 'team',
    reason: 'Service recovery grant',
    expires_at: '2030-10-01T12:00:00Z',
    actor_id: 'admin-1',
    created_at: '2030-09-01T12:00:00Z',
    is_active: true,
    actor: { display_name: 'Platform Admin', email: 'admin@costruct.example' },
  },
  billing: {
    status: 'active',
    mode: 'test',
    plan_key: 'pro',
    billing_cycle: 'monthly',
    cancel_at_period_end: false,
  },
  limits: { projects: null, members_per_project: null, ai_credits: null },
  usage: {
    projects: 4,
    ai_credits_consumed: 12,
    ai_credits_reserved: 2,
    credit_balance_usd: 10,
    credit_reserved_usd: 2,
  },
  created_at: '2030-01-01T12:00:00Z',
  updated_at: '2030-09-01T12:00:00Z',
}

function renderAccounts(users: PlatformUser[] = []) {
  vi.spyOn(api, 'adminAccountOrganizations').mockResolvedValue({
    items: [organization], total: 1, offset: 0, limit: 50,
  })
  vi.spyOn(api, 'adminAccountUsers').mockResolvedValue({
    items: users, total: users.length, offset: 0, limit: 50,
    active_platform_admins: users.filter((user) => user.is_active && user.is_platform_admin).length,
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(
    <QueryClientProvider client={queryClient}>
      <AdminAccounts currentUserId="admin-1" />
    </QueryClientProvider>,
  )
}

it('grants additional admins and sets per-admin session hours in the accounts console', async () => {
  const users: PlatformUser[] = [
    { id: 'admin-1', email: 'admin@example.com', display_name: 'Alex Admin', is_active: true, is_platform_admin: true, refresh_session_hours_override: 12, created_at: '', updated_at: '' },
    { id: 'user-2', email: 'second@example.com', display_name: 'Second Admin', is_active: true, is_platform_admin: false, refresh_session_hours_override: null, created_at: '', updated_at: '' },
  ]
  const patch = vi.spyOn(api, 'patchAdminUser').mockResolvedValue(users[0])
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  renderAccounts(users)
  fireEvent.click(await screen.findByRole('button', { name: 'View all platform users' }))
  const drawer = await screen.findByRole('dialog', { name: 'All platform users' })
  expect(await within(drawer).findByText('Platform admin · 12h')).toBeVisible()
  expect(within(drawer).getByRole('status')).toHaveTextContent('Only one active platform admin')
  fireEvent.click(within(drawer).getByLabelText('Actions for Second Admin'))
  fireEvent.click(within(drawer).getByRole('button', { name: 'Grant platform admin' }))
  await waitFor(() => expect(patch).toHaveBeenCalledWith('user-2', { is_platform_admin: true }))
  fireEvent.click(within(drawer).getByLabelText('Actions for Alex Admin'))
  fireEvent.click(within(drawer).getByRole('button', { name: 'Session length…' }))
  const dialog = screen.getByRole('dialog', { name: 'Session length for admin@example.com' })
  fireEvent.change(within(dialog).getByLabelText('Inactivity window (hours)'), { target: { value: '24' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(patch).toHaveBeenCalledWith('admin-1', { refresh_session_hours_override: 24 }))
})

async function openPlanAndCredits() {
  fireEvent.click(await screen.findByRole('button', { name: 'Open Acme Studio' }))
  const drawer = screen.getByRole('dialog', { name: 'Acme Studio' })
  fireEvent.click(within(drawer).getByRole('button', { name: 'Plan & credits' }))
  return drawer
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('locates plan and credit controls while separating Stripe state from effective access', async () => {
  renderAccounts()

  expect(await screen.findByRole('heading', { name: 'Organisations' })).toBeVisible()
  expect(screen.getByText('Accounts')).toBeVisible()
  await screen.findByRole('button', { name: 'Open Acme Studio' })
  expect(screen.getByText('Team').closest('td')).toHaveTextContent('Override')
  expect(screen.getByText('$8.00')).toBeVisible()

  const drawer = await openPlanAndCredits()
  expect(within(drawer).getByRole('heading', { name: 'Subscription' })).toBeVisible()
  expect(within(drawer).getByText('Underlying plan').closest('div')).toHaveTextContent('Individual')
  expect(within(drawer).getByText('Source').closest('div')).toHaveTextContent('stripe')
  expect(within(drawer).getByText(/Entitlement overrides never charge or alter the customer subscription/i)).toBeVisible()
  expect(within(drawer).getByRole('heading', { name: 'Entitlement override' })).toBeVisible()
  expect(within(drawer).getByText('Service recovery grant')).toBeVisible()
  expect(within(drawer).getByText('Set by Platform Admin')).toBeVisible()
  expect(within(drawer).getByRole('heading', { name: 'AI credit' })).toBeVisible()
  expect(within(drawer).getByText('$8.00 available')).toBeVisible()
})

it('applies an access-only entitlement override with an auditable reason', async () => {
  const updated: AdminOrganization = {
    ...organization,
    plan_key: 'enterprise',
    plan_name: 'Enterprise',
    entitlement_override: {
      ...organization.entitlement_override!,
      plan_key: 'enterprise',
      reason: 'Extended support grant',
      expires_at: null,
    },
  }
  const save = vi.spyOn(api, 'putAdminEntitlementOverride').mockResolvedValue(updated)
  const clear = vi.spyOn(api, 'clearAdminEntitlementOverride').mockResolvedValue({
    ...organization,
    plan_key: 'pro',
    plan_source: 'stripe',
    plan_name: 'Pro',
    entitlement_override: null,
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  renderAccounts()
  const drawer = await openPlanAndCredits()

  fireEvent.change(within(drawer).getByLabelText('Plan'), { target: { value: 'enterprise' } })
  fireEvent.change(within(drawer).getByLabelText('Action reason'), { target: { value: 'Extended support grant' } })
  fireEvent.click(within(drawer).getByRole('button', { name: 'Save override' }))

  await waitFor(() => expect(save).toHaveBeenCalledWith('organization-1', {
    plan_key: 'enterprise',
    deployment_type: 'hosted',
    reason: 'Extended support grant',
    expires_at: null,
  }))
  expect(window.confirm).toHaveBeenCalledWith(expect.stringMatching(/Stripe billing will not change/))
  expect(await within(drawer).findByText('Extended support grant')).toBeVisible()

  fireEvent.change(within(drawer).getByLabelText('Action reason'), { target: { value: 'Grant concluded' } })
  fireEvent.click(within(drawer).getByRole('button', { name: 'Clear override' }))
  await waitFor(() => expect(clear).toHaveBeenCalledWith('organization-1', 'Grant concluded'))
})

it('adds a fixed top-up to the shared organisation AI balance', async () => {
  const adjust = vi.spyOn(api, 'adjustAdminOrganizationCredit').mockResolvedValue({
    organization_id: 'organization-1',
    balance_usd: 15,
    reserved_usd: 2,
    available_usd: 13,
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  renderAccounts()
  const drawer = await openPlanAndCredits()

  fireEvent.click(within(drawer).getByRole('button', { name: 'Adjust AI credit' }))
  const dialog = screen.getByRole('dialog', { name: 'Adjust balance' })
  expect(within(dialog).getByText(/currently has/i)).toHaveTextContent('$8.00 available')
  fireEvent.change(within(dialog).getByLabelText('Amount (USD)'), { target: { value: '5.00' } })
  fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'Customer care top-up' } })
  expect(within(dialog).getByText('Resulting total:')).toHaveTextContent('$15.00')
  fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm adjustment' }))

  await waitFor(() => expect(adjust).toHaveBeenCalledWith('organization-1', {
    direction: 'add', amount_usd: '5.00', reason: 'Customer care top-up',
  }))
  expect(window.confirm).toHaveBeenCalledWith('Add $5.00 to Acme Studio?')
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Adjust balance' })).not.toBeInTheDocument())
  expect(within(drawer).getByText('$13.00 available')).toBeVisible()
})


it('grants a self-hosted production licence without offering Evaluation or the retired Business plan', async () => {
  const save = vi.spyOn(api, 'putAdminEntitlementOverride').mockResolvedValue({
    ...organization,
    entitlement_override: { ...organization.entitlement_override!, plan_key: 'team', deployment_type: 'self_hosted' },
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  renderAccounts()
  const drawer = await openPlanAndCredits()

  const plan = within(drawer).getByLabelText('Plan')
  expect(within(plan).queryByRole('option', { name: 'Business' })).not.toBeInTheDocument()
  expect(within(plan).getByRole('option', { name: 'Evaluation' })).toBeInTheDocument()
  fireEvent.change(within(drawer).getByLabelText('Deployment'), { target: { value: 'self_hosted' } })
  expect(within(plan).queryByRole('option', { name: 'Evaluation' })).not.toBeInTheDocument()
  expect(within(drawer).getByText(/does not change this workspace’s Costruct-hosted capacity/)).toBeInTheDocument()
  fireEvent.change(plan, { target: { value: 'team' } })
  fireEvent.change(within(drawer).getByLabelText('Action reason'), { target: { value: 'Signed self-hosted contract' } })
  fireEvent.click(within(drawer).getByRole('button', { name: 'Save override' }))

  await waitFor(() => expect(save).toHaveBeenCalledWith('organization-1', {
    plan_key: 'team',
    deployment_type: 'self_hosted',
    reason: 'Signed self-hosted contract',
    expires_at: null,
  }))
  expect(window.confirm).toHaveBeenCalledWith(expect.stringMatching(/self-hosted production licence/))
})
