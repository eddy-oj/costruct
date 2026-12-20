import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type BillingStatus, type CreditPack, type Organization } from './api'
import { BillingDialog } from './BillingDialog'
import { fixtureCatalogue } from './pricingCatalogue.fixture'

const organization: Organization = {
  id: 'organization-1', name: 'Acme', role: 'owner', plan_key: 'free', plan_source: 'system',
  plan_name: 'Free', limits: { projects: 1, members_per_project: 5, ai_credits: null },
  usage: { projects: 1, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 }, created_at: '2026-08-20T10:00:00Z', updated_at: '2026-08-20T10:00:00Z',
}

const plans = fixtureCatalogue()
const packs: CreditPack[] = [{ id: 'pack-5', name: 'Starter Pack', credit_amount_usd: 5, price_usd: 5, sort_order: 0, checkout_available: true }]

function billingStatus(status = 'checkout_pending', planKey: 'free' | 'pro' = 'free', returnTo: string | null = null): BillingStatus {
  return {
    organization_id: organization.id, return_to: returnTo, billing_enabled: true, configured_mode: 'test', plan_key: planKey, plan_source: planKey === 'pro' ? 'stripe' : 'system',
    credits: { balance_usd: planKey === 'pro' ? 5 : 0, reserved_usd: 0, available_usd: planKey === 'pro' ? 5 : 0, lifetime_purchased_usd: planKey === 'pro' ? 5 : 0, lifetime_consumed_usd: 0 },
    subscription: { status, mode: 'test', plan_key: 'pro', billing_cycle: 'monthly', cancel_at_period_end: false, current_period_end: status === 'active' ? '2026-09-20T10:00:00Z' : null, portal_available: status === 'active', checkout_pending_until: status === 'checkout_pending' ? '2026-08-20T11:00:00Z' : null, last_synced_at: '2026-08-20T10:00:00Z' },
  }
}

function renderBilling(props: Partial<Parameters<typeof BillingDialog>[0]> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(<QueryClientProvider client={queryClient}><BillingDialog organization={organization} onClose={vi.fn()} {...props} /></QueryClientProvider>)
  return queryClient
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('builds one order for a subscription and optional prepaid AI credit', async () => {
  vi.spyOn(api, 'billingStatus').mockResolvedValue({ ...billingStatus(), subscription: null })
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const checkout = vi.spyOn(api, 'createBillingCheckout').mockReturnValue(new Promise(() => undefined))
  renderBilling({ initialCreditPackId: 'pack-5', returnTo: '/projects/project-1/boards/board-1' })

  const action = await screen.findByRole('button', { name: 'Continue to secure payment · $11' })
  expect(screen.getByRole('heading', { name: 'Order summary' })).toBeVisible()
  expect(screen.getByText('$5 AI credit · one-time')).toBeVisible()
  fireEvent.click(action)
  fireEvent.click(action)

  await waitFor(() => expect(checkout).toHaveBeenCalledOnce())
  expect(checkout).toHaveBeenCalledWith(organization.id, {
    plan_key: 'team', deployment_type: 'hosted', billing_cycle: 'monthly', editor_seats: 1, credit_pack_id: 'pack-5',
    return_to: '/projects/project-1/boards/board-1',
  })
})

it('suppresses every purchase action while a returned checkout is processing', async () => {
  const reconcile = vi.spyOn(api, 'reconcileBillingCheckout').mockResolvedValue(billingStatus())
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  renderBilling({ notice: 'success', checkoutSessionId: 'cs_paid_pending' })

  expect(await screen.findByRole('heading', { name: 'Activating your purchase…' })).toBeVisible()
  expect(screen.getByText(/Please do not pay again/i)).toBeVisible()
  expect(screen.queryByRole('button', { name: /Continue to secure payment/ })).not.toBeInTheDocument()
  expect(reconcile).toHaveBeenCalledWith(organization.id, 'cs_paid_pending', false)
})

it('shows a final receipt that returns to the originating project', async () => {
  vi.spyOn(api, 'reconcileBillingCheckout').mockResolvedValue(billingStatus('active', 'pro', '/projects/project-1/boards/board-1'))
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  renderBilling({ notice: 'success', checkoutSessionId: 'cs_paid_complete' })

  expect(await screen.findByText('Payment confirmed')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Individual is active' })).toBeVisible()
  expect(screen.getByText('Payment confirmed').closest('section')).toHaveTextContent('$5 of AI credit available')
  expect(screen.getByRole('link', { name: 'Return to project' })).toHaveAttribute('href', '/projects/project-1/boards/board-1')
  expect(screen.queryByRole('button', { name: 'Done' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Continue to secure payment/ })).not.toBeInTheDocument()
})

it('carries the project return path into a standalone AI-credit checkout', async () => {
  vi.spyOn(api, 'billingStatus').mockResolvedValue(billingStatus('active', 'pro'))
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const checkout = vi.spyOn(api, 'createCreditCheckout').mockReturnValue(new Promise(() => undefined))
  renderBilling({ returnTo: '/projects/project-1/boards/board-1' })

  fireEvent.click(await screen.findByText('Starter Pack'))
  fireEvent.click(screen.getByRole('button', { name: 'Continue to secure payment · $5' }))

  await waitFor(() => expect(checkout).toHaveBeenCalledWith(
    organization.id,
    'pack-5',
    '/projects/project-1/boards/board-1',
  ))
})

it('shows active subscription management and a deliberate one-time top-up flow', async () => {
  vi.spyOn(api, 'billingStatus').mockResolvedValue(billingStatus('active', 'pro'))
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const portal = vi.spyOn(api, 'createBillingPortal').mockReturnValue(new Promise(() => undefined))
  renderBilling()

  expect(await screen.findByRole('heading', { name: 'Individual is active' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Select AI credit' })).toBeDisabled()
  fireEvent.click(screen.getByText('Starter Pack'))
  expect(screen.getByRole('button', { name: 'Continue to secure payment · $5' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Payment & invoices' }))
  await waitFor(() => expect(portal).toHaveBeenCalledWith(organization.id))
})

it('schedules cancellation at period end and keeps paid access visible', async () => {
  const current = billingStatus('active', 'pro')
  const scheduled: BillingStatus = {
    ...current,
    subscription: current.subscription && {
      ...current.subscription,
      cancel_at_period_end: true,
    },
  }
  vi.spyOn(api, 'billingStatus').mockResolvedValue(current)
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const cancel = vi.spyOn(api, 'cancelBillingSubscription').mockResolvedValue(scheduled)
  renderBilling()

  fireEvent.click(await screen.findByRole('button', { name: 'Cancel subscription' }))
  expect(screen.getByRole('group', { name: 'Confirm subscription cancellation' })).toHaveTextContent('keep full Individual access until the end of the current billing period')
  fireEvent.click(screen.getByRole('button', { name: 'Confirm cancellation' }))

  await waitFor(() => expect(cancel).toHaveBeenCalledWith(organization.id))
  expect(await screen.findByText(/Cancellation scheduled\. Full Individual access remains available until the end of your current billing period/)).toBeVisible()
  expect(screen.getByText('Cancels at period end')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Cancel subscription' })).not.toBeInTheDocument()
})


it('shows per-editor hosted prices, flat self-hosted prices, and keeps self-hosted checkout closed until it is on sale', async () => {
  vi.spyOn(api, 'billingStatus').mockResolvedValue({ ...billingStatus(), subscription: null })
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const checkout = vi.spyOn(api, 'createBillingCheckout')
  renderBilling({ initialPlan: 'team' })

  const team = await screen.findByRole('radio', { name: /Team/ })
  expect(team).toBeChecked()
  expect(screen.queryByRole('radio', { name: /Business/ })).not.toBeInTheDocument()
  // Individual is retired: Team costs the same and starts at one editor.
  expect(screen.queryByRole('radio', { name: /Individual/ })).not.toBeInTheDocument()
  expect(team.closest('label')).toHaveTextContent('$6per editor / month')
  expect(document.body).not.toHaveTextContent(/\$[\d,]+\s*(\/|per)\s*(user|seat)|per user \/|\/\s*user\b/i)
  expect(await screen.findByRole('button', { name: 'Continue to secure payment · $6' })).toBeEnabled()

  fireEvent.click(screen.getByRole('button', { name: 'Self-hosted' }))
  expect(screen.getByText(/Self-hosted production licences are not on sale online yet/)).toBeVisible()
  // Only Team is sold for self-hosting, at $5 per editor from 4 editors.
  expect(screen.queryByRole('radio', { name: /Individual/ })).not.toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /Team/ }).closest('label')).toHaveTextContent('$5per editor / month')
  expect(screen.queryByRole('heading', { name: /Add AI credit/ })).not.toBeInTheDocument()
  const closed = screen.getByRole('button', { name: /Continue to secure payment/ })
  expect(closed).toBeDisabled()
  fireEvent.click(closed)
  expect(checkout).not.toHaveBeenCalled()
})

it('sends the self-hosted deployment when the licence is on sale and offers the licence file once active', async () => {
  vi.spyOn(api, 'billingStatus').mockResolvedValue({ ...billingStatus(), subscription: null })
  vi.spyOn(api, 'publicPlans').mockResolvedValue(fixtureCatalogue({ selfHostedCheckout: true }))
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const checkout = vi.spyOn(api, 'createBillingCheckout').mockReturnValue(new Promise(() => undefined))
  renderBilling({ initialPlan: 'team', initialDeployment: 'self_hosted', initialCycle: 'yearly' })

  fireEvent.click(await screen.findByRole('button', { name: 'Continue to secure payment · $200' }))
  await waitFor(() => expect(checkout).toHaveBeenCalledWith(organization.id, {
    plan_key: 'team', deployment_type: 'self_hosted', billing_cycle: 'yearly', editor_seats: 4,
  }))
  cleanup()

  const active = billingStatus('active', 'free')
  vi.spyOn(api, 'billingStatus').mockResolvedValue({
    ...active,
    subscription: active.subscription && { ...active.subscription, plan_key: 'team', deployment_type: 'self_hosted' },
    self_hosted_licence: {
      id: 'licence-1', source: 'stripe', plan_key: 'team', status: 'active', editor_allowance: 10, update_channel: 'stable',
      updates_covered_until: '2026-09-20T10:00:00Z', last_covered_release: '2026.12.1', lapsed_at: null,
    },
  })
  const download = vi.spyOn(api, 'selfHostedLicence').mockReturnValue(new Promise(() => undefined))
  renderBilling()
  expect(await screen.findByRole('heading', { name: 'Self-hosted Team licence' })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Team · self-hosted licence is active' })).toBeVisible()
  expect(screen.getByText(/never reports usage to Costruct/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Download licence file' }))
  await waitFor(() => expect(download).toHaveBeenCalledWith(organization.id))
})


it('charges hosted plans per editor seat, starting from the editors already in the workspace', async () => {
  vi.spyOn(api, 'billingStatus').mockResolvedValue({ ...billingStatus(), subscription: null, editors_in_use: 3 })
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const checkout = vi.spyOn(api, 'createBillingCheckout').mockReturnValue(new Promise(() => undefined))
  // A link that still names the retired Individual plan opens Team.
  renderBilling({ initialPlan: 'pro' })

  expect(await screen.findByRole('radio', { name: /Team/ })).toBeChecked()
  const seats = screen.getByLabelText(/Editor seats/)
  expect(seats).toHaveValue(3)
  expect(screen.getByRole('button', { name: 'Continue to secure payment · $18' })).toBeEnabled()
  fireEvent.change(seats, { target: { value: '5' } })
  expect(screen.getByText('5 editors × $6', { exact: false })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Continue to secure payment · $30' }))
  await waitFor(() => expect(checkout).toHaveBeenCalledWith(organization.id, {
    plan_key: 'team', deployment_type: 'hosted', billing_cycle: 'monthly', editor_seats: 5,
  }))
})

it('lets a billing admin add editor seats to an active hosted subscription', async () => {
  const active = billingStatus('active', 'pro')
  vi.spyOn(api, 'billingStatus').mockResolvedValue({
    ...active,
    plan_key: 'team',
    editors_in_use: 2,
    subscription: active.subscription && { ...active.subscription, plan_key: 'team', deployment_type: 'hosted', pricing_unit: 'editor', editor_seats: 3 },
  })
  vi.spyOn(api, 'publicPlans').mockResolvedValue(plans)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(packs)
  const update = vi.spyOn(api, 'updateEditorSeats').mockReturnValue(new Promise(() => undefined))
  renderBilling()

  const group = await screen.findByRole('group', { name: 'Editor seats' })
  expect(group).toHaveTextContent('3 editor seats · 2 in use · $6 per editor per month')
  fireEvent.change(within(group).getByLabelText('Editor seats'), { target: { value: '12' } })
  expect(group).toHaveTextContent('charged pro rata on your next invoice')
  expect(group).not.toHaveTextContent('Business')
  fireEvent.click(within(group).getByRole('button', { name: 'Update seats' }))
  await waitFor(() => expect(update).toHaveBeenCalledWith(organization.id, 12))
})
