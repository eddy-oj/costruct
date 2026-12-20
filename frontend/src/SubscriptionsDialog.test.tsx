import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type BillingOverviewItem, type Organization } from './api'
import { SubscriptionsDialog } from './SubscriptionsDialog'

const organizations: Organization[] = [
  { id: 'org-owner', name: 'Owner Studio', role: 'owner', plan_key: 'pro', plan_source: 'stripe', plan_name: 'Pro', limits: { projects: 50, members_per_project: null, ai_credits: null }, usage: { projects: 2, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 5, credit_reserved_usd: 0 }, created_at: '', updated_at: '' },
  { id: 'org-member', name: 'Shared Team', role: 'member', plan_key: 'team', plan_source: 'stripe', plan_name: 'Team', limits: { projects: null, members_per_project: null, ai_credits: null }, usage: { projects: 1, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 }, created_at: '', updated_at: '' },
  { id: 'org-enterprise', name: 'Enterprise Studio', role: 'owner', plan_key: 'enterprise', plan_source: 'manual', plan_name: 'Enterprise', limits: { projects: null, members_per_project: null, ai_credits: null }, usage: { projects: 5, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 }, created_at: '', updated_at: '' },
]

const overview: BillingOverviewItem[] = [
  { organization_id: 'org-owner', organization_name: 'Owner Studio', role: 'owner', plan_key: 'pro', plan_source: 'stripe', status: 'active', billing_cycle: 'monthly', cancel_at_period_end: false, current_period_end: '2026-09-22T12:00:00Z', credits: { balance_usd: 5, reserved_usd: 0, available_usd: 5 }, can_manage: true, portal_available: true },
  { organization_id: 'org-member', organization_name: 'Shared Team', role: 'member', plan_key: 'team', plan_source: 'stripe', status: 'active', billing_cycle: 'yearly', cancel_at_period_end: false, current_period_end: null, credits: { balance_usd: 0, reserved_usd: 0, available_usd: 0 }, can_manage: false, portal_available: false },
  { organization_id: 'org-enterprise', organization_name: 'Enterprise Studio', role: 'owner', plan_key: 'enterprise', plan_source: 'manual', status: 'managed', billing_cycle: null, cancel_at_period_end: false, current_period_end: null, credits: { balance_usd: 0, reserved_usd: 0, available_usd: 0 }, can_manage: true, portal_available: false },
]

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('shows every organisation but only allows permitted subscriptions to be managed', async () => {
  vi.spyOn(api, 'billingOverview').mockResolvedValue(overview)
  const onManage = vi.fn()
  const onClose = vi.fn()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><SubscriptionsDialog organizations={organizations} onManage={onManage} onClose={onClose} /></QueryClientProvider>)

  expect(await screen.findByRole('heading', { name: 'Owner Studio' })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Shared Team' })).toBeVisible()
  expect(screen.getByText('Managed by an organisation owner or administrator.')).toBeVisible()
  expect(screen.getByText('This enterprise plan is managed by the platform team.')).toBeVisible()
  expect(screen.getAllByRole('button', { name: 'Manage subscription →' })).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'Manage subscription →' }))
  expect(onManage).toHaveBeenCalledWith(organizations[0])

  const close = screen.getByRole('button', { name: 'Close subscriptions' })
  const done = screen.getByRole('button', { name: 'Done' })
  close.focus()
  fireEvent.keyDown(window, { key: 'Tab', shiftKey: true })
  expect(done).toHaveFocus()
  fireEvent.keyDown(window, { key: 'Tab' })
  expect(close).toHaveFocus()
  fireEvent.keyDown(window, { key: 'Escape' })
  await waitFor(() => expect(onClose).toHaveBeenCalled())
})
