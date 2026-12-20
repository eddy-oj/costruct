import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AdminAIUsageDashboard } from './AdminAIUsageDashboard'
import { api, type AIUsageDashboard } from './api'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const dashboard = (patch: Partial<AIUsageDashboard> = {}): AIUsageDashboard => ({
  generated_at: '2026-08-25T12:00:00Z', timezone: 'UTC',
  range: { key: '30d', bucket: 'day', start: '2026-07-26T12:00:00Z', end: '2026-08-25T12:00:00Z', previous_start: '2026-06-26T12:00:00Z', previous_end: '2026-07-26T12:00:00Z' },
  account_view: 'platform', filters: { provider: '', model: '' },
  available_filters: { providers: ['openai'], models: ['gpt-5.6-luna'] },
  summary: { calls: 12, input_tokens: 12000, output_tokens: 3000, cached_input_tokens: 4000, billable_tokens: 11000, metered_cost_usd: '8.250000', effective_cost_per_million_tokens_usd: '750.000000' },
  previous: null,
  comparison: { calls_percent: 20, billable_tokens_percent: 10, metered_cost_percent: 25, effective_cost_percent: 5 },
  series: [{ bucket_start: '2026-08-24T00:00:00Z', provider: 'openai', calls: 12, input_tokens: 12000, output_tokens: 3000, cached_input_tokens: 4000, billable_tokens: 11000, metered_cost_usd: '8.250000' }],
  breakdowns: {
    models: [{ provider: 'openai', model: 'gpt-5.6-luna', calls: 12, billable_tokens: 11000, metered_cost_usd: '8.250000', cost_basis: 'metered' }],
    organizations: [{ id: 'org-1', name: 'Costruct Ltd', calls: 12, billable_tokens: 11000, metered_cost_usd: '8.250000' }],
  },
  budget: { monthly_budget_usd: '10.000000', month_to_date_usd: '8.250000', projected_month_end_usd: '11.200000', percent_used: 82.5, status: 'warning' },
  reconciliation: {
    applicable: true, reason: '', provider_reported_cost_usd: '9.000000', metered_covered_cost_usd: '8.250000', variance_usd: '0.750000', threshold_usd: '0.090000', drift: true,
    providers: [{ provider: 'openai', scope_id: 'proj_costruct', scope_warning: false, status: 'healthy', error: '', last_synced_at: '2026-08-25T02:00:00Z', covered_from: '2026-07-26T00:00:00Z', covered_through: '2026-08-24', provider_reported_cost_usd: '9.000000', metered_covered_cost_usd: '8.250000', variance_usd: '0.750000', threshold_usd: '0.090000', drift: true }],
    series: [{ bucket_start: '2026-08-24T00:00:00Z', provider: 'openai', reported_cost_usd: '9.000000' }],
  },
  settings: { variance_tolerance_usd: '0.010000', variance_tolerance_percent: '1.0000' },
  ...patch,
})

const setupMocks = () => {
  const usage = vi.spyOn(api, 'adminAIUsageDashboard').mockResolvedValue(dashboard())
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([{
    provider: 'openai', provider_name: 'OpenAI', is_active: true, is_default: true,
    default_model_name: 'gpt-5.6-luna', support_model_name: 'gpt-5.6-luna', credential_configured: true,
    last_test_status: 'healthy', last_tested_at: null, last_refresh_at: null, updated_at: '2026-08-25T00:00:00Z',
    cost_monitoring: { is_enabled: true, credential_configured: true, scope_id: 'proj_costruct', scope_warning: false, status: 'healthy', error: '', requested_at: null, started_at: null, completed_at: '2026-08-25T02:00:00Z', covered_through: '2026-08-24', backfill_start: '2026-07-26' },
  }])
  vi.spyOn(api, 'adminAIConfiguration').mockResolvedValue({
    configuration: { id: 'config-1', is_enabled: true, provider: 'openai', model_name: 'gpt-5.6-luna', support_model_name: 'gpt-5.6-luna', max_credit_budget: 25, allow_file_uploads: true, system_instructions: '', available_model_names: [], credential_configured: true, worker_secret_configured: true, environment_model: 'gpt-5.6-luna', monthly_ai_budget_usd: '10.00', ai_cost_variance_tolerance_usd: '0.01', ai_cost_variance_tolerance_percent: '1', updated_at: '2026-08-25T00:00:00Z' },
    runs: {}, workers: [], pending_proposals: 0,
  })
  return usage
}

it('shows metered spend, provider drift, budget health, charts and breakdowns across ranges', async () => {
  const usage = setupMocks()
  const onClose = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><AdminAIUsageDashboard onClose={onClose} /></QueryClientProvider>)

  const modal = await screen.findByRole('dialog', { name: 'Usage, cost and drift' })
  expect((await within(modal).findAllByText('$8.25'))[0]).toBeVisible()
  expect((await within(modal).findAllByText('$0.75'))[0]).toBeVisible()
  expect(within(modal).getByText('82.5% used · projected $11.20')).toBeVisible()
  expect(within(modal).getByRole('img', { name: /Interactive AI spend and token trend/ })).toBeVisible()
  expect(within(modal).getByText('gpt-5.6-luna · metered')).toBeVisible()
  expect(within(modal).getByText('Costruct Ltd')).toBeVisible()

  fireEvent.click(within(modal).getByRole('button', { name: '7 days' }))
  await waitFor(() => expect(usage).toHaveBeenCalledWith(expect.objectContaining({ range: '7d' })))
  fireEvent.change(within(modal).getByLabelText('Account'), { target: { value: 'organization' } })
  await waitFor(() => expect(usage).toHaveBeenCalledWith(expect.objectContaining({ accountView: 'organization' })))
  fireEvent.keyDown(window, { key: 'Escape' })
  expect(onClose).toHaveBeenCalled()
})

it('keeps the populated dashboard mounted while filters fetch new data', async () => {
  const usage = setupMocks()
  let resolveFiltered: ((value: AIUsageDashboard) => void) | undefined
  usage.mockImplementationOnce(() => Promise.resolve(dashboard())).mockImplementationOnce(() => new Promise((resolve) => { resolveFiltered = resolve }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><AdminAIUsageDashboard onClose={vi.fn()} /></QueryClientProvider>)

  const modal = await screen.findByRole('dialog', { name: 'Usage, cost and drift' })
  expect((await within(modal).findAllByText('$8.25'))[0]).toBeVisible()
  fireEvent.click(within(modal).getByRole('button', { name: '7 days' }))

  await waitFor(() => expect(usage).toHaveBeenCalledWith(expect.objectContaining({ range: '7d' })))
  expect(within(modal).getByRole('status', { name: 'Updating dashboard data…' })).toBeInTheDocument()
  expect((within(modal).getAllByText('$8.25'))[0]).toBeVisible()
  expect(within(modal).queryByText('Loading usage ledger…')).not.toBeInTheDocument()

  resolveFiltered?.(dashboard({ range: { ...dashboard().range, key: '7d' } }))
  await waitFor(() => expect(within(modal).queryByRole('status', { name: 'Updating dashboard data…' })).not.toBeInTheDocument())
})

it('saves budget tolerances, write-only provider cost access, and queues refresh', async () => {
  setupMocks()
  const saveConfig = vi.spyOn(api, 'patchAdminAIConfiguration').mockResolvedValue({} as never)
  const saveProvider = vi.spyOn(api, 'putAdminAICostMonitoring').mockResolvedValue({} as never)
  const refresh = vi.spyOn(api, 'refreshAdminAICostMonitoring').mockResolvedValue({ status: 'accepted', providers: [{ provider: 'openai', status: 'queued' }] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><AdminAIUsageDashboard onClose={vi.fn()} /></QueryClientProvider>)

  const modal = await screen.findByRole('dialog', { name: 'Usage, cost and drift' })
  fireEvent.click(within(modal).getByRole('button', { name: 'Monitoring settings' }))
  const settings = within(modal).getByLabelText('AI cost monitoring settings')
  fireEvent.change(within(settings).getByLabelText('Monthly budget (USD)'), { target: { value: '250' } })
  fireEvent.change(within(settings).getByLabelText('Variance tolerance (%)'), { target: { value: '2.5' } })
  fireEvent.click(within(settings).getByRole('button', { name: 'Save thresholds' }))
  await waitFor(() => expect(saveConfig).toHaveBeenCalledWith(expect.objectContaining({ monthly_ai_budget_usd: '250', ai_cost_variance_tolerance_percent: '2.5' })))

  const providerForm = within(settings).getByRole('form', { name: 'OpenAI cost monitoring' })
  fireEvent.change(within(providerForm).getByLabelText('Admin API key'), { target: { value: 'sk-admin-replacement' } })
  fireEvent.click(within(providerForm).getByRole('button', { name: 'Save cost access' }))
  await waitFor(() => expect(saveProvider).toHaveBeenCalledWith('openai', expect.objectContaining({ admin_api_key: 'sk-admin-replacement', scope_id: 'proj_costruct' })))

  fireEvent.click(within(providerForm).getByRole('button', { name: 'Remove cost key' }))
  await waitFor(() => expect(saveProvider).toHaveBeenCalledWith('openai', expect.objectContaining({ is_enabled: false, clear_admin_api_key: true })))

  fireEvent.click(within(modal).getByRole('button', { name: 'Refresh provider data' }))
  await waitFor(() => expect(refresh).toHaveBeenCalled())
})
