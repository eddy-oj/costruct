import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CreditPack, type PublicPlan } from './api'
import { PricingPage } from './PricingPage'
import { fixtureCatalogue, fixturePlan } from './pricingCatalogue.fixture'
import { SOURCE_REPOSITORY_URL } from './SourceCodeLink'

const catalogue: PublicPlan[] = fixtureCatalogue()
const creditPacks: CreditPack[] = [{ id: 'pack-5', name: 'Starter Pack', credit_amount_usd: 5, price_usd: 5, sort_order: 0, checkout_available: true }]

const callbacks = () => ({
  onNavigate: vi.fn(),
  onSignIn: vi.fn(),
  onRegister: vi.fn(),
  onDashboard: vi.fn(),
})

function renderPricing(props = callbacks()) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(<QueryClientProvider client={queryClient}><PricingPage user={null} {...props} /></QueryClientProvider>)
  return props
}

function renderSignedInPricing(props = callbacks()) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(<QueryClientProvider client={queryClient}><PricingPage user={{
    id: 'user-1', email: 'owner@example.com', display_name: 'Workspace Owner', is_platform_admin: false, email_verified: true,
  }} {...props} /></QueryClientProvider>)
  return props
}

afterEach(() => {
  cleanup()
  window.history.replaceState({}, '', '/pricing')
  vi.restoreAllMocks()
})

it('lands an AI-credit deep link on the credit catalogue after pricing loads', async () => {
  window.history.replaceState({}, '', '/pricing?intent=ai-credits#credits')
  vi.spyOn(api, 'publicPlans').mockResolvedValue(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  const scrollIntoView = vi.fn()
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView })

  renderPricing()

  await screen.findByRole('heading', { name: 'Buy only the AI credit you need.' })
  await waitFor(() => expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'auto', block: 'start' }))
  delete (HTMLElement.prototype as { scrollIntoView?: typeof HTMLElement.prototype.scrollIntoView }).scrollIntoView
})

it('renders every approved plan with per-editor hosted prices, editor allowances and free viewers', async () => {
  vi.spyOn(api, 'publicPlans').mockResolvedValue(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  const props = renderPricing()

  for (const name of ['Evaluation', 'Team', 'Enterprise']) {
    expect(await screen.findByRole('heading', { name })).toBeVisible()
  }
  // Business and Individual were removed: Team starts at one editor and scales to any size.
  expect(screen.queryByRole('heading', { name: 'Business' })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Individual' })).not.toBeInTheDocument()
  // The whole headline is plain text, with no emphasised line.
  const headline = screen.getByRole('heading', { level: 1 })
  expect(headline).toHaveTextContent('Inspect everything.Trial everything.Pay only when you depend on it.')
  expect(headline.querySelector('em')).toBeNull()
  const card = (name: string) => screen.getByRole('heading', { name }).closest('article') as HTMLElement
  // Costruct-hosted is the default deployment.
  expect(screen.getByRole('button', { name: 'Costruct-hosted' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(card('Team')).getByText('$6')).toBeVisible()
  expect(within(card('Team')).getByText('per editor / month')).toBeVisible()
  expect(within(card('Team')).getByText('From one editor')).toBeVisible()
  expect(within(card('Enterprise')).getByText('Let’s talk')).toBeVisible()
  expect(within(card('Enterprise')).getByText('Same per-editor pricing, plus extras agreed with you')).toBeVisible()
  expect(document.body).not.toHaveTextContent(/From \$\d/)
  expect(within(card('Evaluation')).getByText('Free trial')).toBeVisible()
  expect(within(card('Evaluation')).getByText('Evaluation only · not for production')).toBeVisible()
  expect(within(card('Team')).getByText('Editors').closest('div')).toHaveTextContent('Unlimited')
  expect(within(card('Enterprise')).getByText('Editors').closest('div')).toHaveTextContent('By agreement')
  for (const name of ['Team', 'Enterprise']) {
    expect(within(card(name)).getByText('Viewers').closest('div')).toHaveTextContent('Unlimited')
  }
  expect(document.body).not.toHaveTextContent(/\$[\d,]+\s*(\/|per)\s*(user|seat)|per user \/|\/\s*user\b/i)
  expect(screen.getByText('Hosted: $6 per editor')).toBeVisible()
  expect(screen.getByText('Self-hosted: free up to 3 editors')).toBeVisible()
  expect(screen.getByText('Viewers always free')).toBeVisible()
  expect(screen.getByText('Pay for editors, never viewers')).toBeVisible()
  expect(screen.getByText('No charges for projects, diagrams, models, processes, or MCP requests.')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Source-available, with a guaranteed open-source future.' })).toBeVisible()
  expect(screen.getByText(/four years after it is first published/)).toBeVisible()
  expect(document.body).not.toHaveTextContent(/five years/i)
  expect(screen.queryByText('Additional editor seats available')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Starter Pack' })).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Yearly 2 months free' }))
  expect(within(card('Team')).getByText('$60')).toBeVisible()

  fireEvent.click(within(card('Team')).getByRole('button', { name: /Choose Team/ }))
  expect(props.onRegister).toHaveBeenCalledOnce()
})

it('shows free self-hosting up to 3 editors, $5 per editor beyond, and routes Enterprise to a conversation', async () => {
  vi.spyOn(api, 'publicPlans').mockResolvedValue(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  vi.spyOn(api, 'organizations').mockResolvedValue([{
    id: 'org-1', name: 'Demo workspace', role: 'owner', plan_key: 'free', plan_source: 'system', plan_name: 'Evaluation',
    limits: catalogue[0].limits,
    usage: { projects: 1, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 },
    created_at: '2026-08-22T09:00:00Z', updated_at: '2026-08-22T09:00:00Z',
  }])
  renderSignedInPricing()

  fireEvent.click(await screen.findByRole('button', { name: 'Self-hosted' }))
  const card = (name: string) => screen.getByRole('heading', { name }).closest('article') as HTMLElement
  expect(within(card('Team')).getByText('$5')).toBeVisible()
  expect(within(card('Team')).getByText('per editor / month · from 4 editors')).toBeVisible()
  expect(within(card('Team')).getByText(/Free for up to 3 editors; from 4, every editor is licensed/)).toBeVisible()
  expect(within(card('Enterprise')).getByText('Let’s talk')).toBeVisible()
  expect(within(card('Evaluation')).getByText('Development, testing and evaluation')).toBeVisible()
  expect(within(card('Evaluation')).getByRole('link', { name: /Get the source/ })).toHaveAttribute('href', SOURCE_REPOSITORY_URL)
  expect(within(card('Team')).getByText(/Online checkout for self-hosted licences is not open yet/)).toBeVisible()
  expect(within(card('Team')).queryByRole('button', { name: /Choose Team/ })).not.toBeInTheDocument()
  expect(within(card('Team')).getByText(/keep running every release your licence covered/)).toBeVisible()

  fireEvent.click(within(card('Enterprise')).getByRole('button', { name: /Talk to us/ }))
  expect(await screen.findByRole('dialog')).toBeVisible()
})

it('links the source code to the public repository', async () => {
  vi.spyOn(api, 'publicPlans').mockResolvedValue(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  renderPricing()
  const navigation = await screen.findByRole('navigation', { name: 'Pricing navigation' })
  expect(within(navigation).getAllByRole('link', { name: /Source code on GitHub/ })[0]).toHaveAttribute('href', SOURCE_REPOSITORY_URL)
  expect(within(navigation).queryByRole('note', { name: 'Source code on GitHub, coming soon' })).not.toBeInTheDocument()
  expect(SOURCE_REPOSITORY_URL).toBe('https://github.com/eddy-oj/costruct')
})

it('never presents an older catalogue without deployment prices as current', async () => {
  const legacy = catalogue.map(({ deployments: _deployments, ...plan }) => plan) as unknown as PublicPlan[]
  vi.spyOn(api, 'publicPlans').mockResolvedValue(legacy)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  renderPricing()
  expect(await screen.findByRole('alert')).toHaveTextContent('Pricing could not be loaded.')
  expect(screen.queryByRole('heading', { name: 'Individual' })).not.toBeInTheDocument()
})

it('shows extra-seat price and copy only when the API confirms checkout is available', async () => {
  const extraSeatCatalogue = catalogue.map((plan) => plan.key === 'team' ? fixturePlan('team', {
    extra_seat_checkout_available: true,
    per_seat_price_monthly_usd: 8,
    features: ['Up to 10 editors', 'Additional editor seats available'],
  }) : plan)
  vi.spyOn(api, 'publicPlans').mockResolvedValue(extraSeatCatalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  renderPricing()

  expect(await screen.findByText('$8/month')).toBeVisible()
  expect(screen.getByText('Additional editor seats available')).toBeVisible()
})

it('recognises a signed-in workspace owner for prepaid AI credit', async () => {
  vi.spyOn(api, 'publicPlans').mockResolvedValue(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  vi.spyOn(api, 'organizations').mockResolvedValue([{
    id: 'org-1', name: 'Demo workspace', role: 'owner', plan_key: 'pro', plan_source: 'stripe', plan_name: 'Individual',
    limits: catalogue[1].limits,
    usage: { projects: 1, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 },
    created_at: '2026-08-22T09:00:00Z', updated_at: '2026-08-22T09:00:00Z',
  }])

  renderSignedInPricing()

  expect(await screen.findByRole('button', { name: /Buy \$5 credit/ })).toBeVisible()
  expect(screen.queryByRole('button', { name: /Create account/i })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Dashboard' })).toBeVisible()
})

it('keeps the originating project organisation selected for checkout', async () => {
  window.history.replaceState({}, '', '/pricing?intent=ai-credits&organization_id=org-2&return_to=%2Fprojects%2Fproject-2%2Fboards%2Fboard-2#credits')
  vi.spyOn(api, 'publicPlans').mockResolvedValue(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  vi.spyOn(api, 'organizations').mockResolvedValue(['org-1', 'org-2'].map((id) => ({
    id, name: id === 'org-2' ? 'Project workspace' : 'Other workspace', role: 'owner' as const,
    plan_key: 'pro' as const, plan_source: 'stripe' as const, plan_name: 'Individual', limits: catalogue[1].limits,
    usage: { projects: 1, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 },
    created_at: '2026-08-22T09:00:00Z', updated_at: '2026-08-22T09:00:00Z',
  })))

  renderSignedInPricing()

  expect(await screen.findByLabelText('Organisation')).toHaveValue('org-2')
})

it('shows a stable error state after automatic retries and retries the catalogue on request', async () => {
  const request = vi.spyOn(api, 'publicPlans')
    .mockRejectedValueOnce(new Error('network unavailable'))
    .mockRejectedValueOnce(new Error('network unavailable'))
    .mockRejectedValueOnce(new Error('network unavailable'))
    .mockResolvedValueOnce(catalogue)
  vi.spyOn(api, 'publicCreditPacks').mockResolvedValue(creditPacks)
  renderPricing()

  expect(await screen.findByRole('alert')).toHaveTextContent('Pricing could not be loaded.')
  expect(request).toHaveBeenCalledTimes(3)
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

  expect(await screen.findByRole('heading', { name: 'Team' })).toBeVisible()
  await waitFor(() => expect(request).toHaveBeenCalledTimes(4))
})
