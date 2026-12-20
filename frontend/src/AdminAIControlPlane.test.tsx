import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AdminAIControlPlane } from './AdminAIControlPlane'
import { api, type AdminAIModel } from './api'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const model = (patch: Partial<AdminAIModel>): AdminAIModel => ({
  id: 'model-1', selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI',
  model_name: 'gpt-5.6-luna', name: 'GPT-5.6 Luna', short_name: 'GPT-5.6 Luna', is_default: false,
  status: 'discovered', is_available: true, supported_reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
  default_reasoning_effort: 'medium', capability_source: 'openai-registry-2026-08-23', blocking_reasons: [],
  has_active_pricing: true, last_seen_at: '2026-08-23T09:00:00Z', approved_at: null, approved_by_id: null,
  ...patch,
})

it('keeps discovered models blocked until exact pricing exists, then admits them individually', async () => {
  vi.spyOn(api, 'adminAIConfiguration').mockResolvedValue({
    configuration: {
      id: 'ai-platform-1', is_enabled: true, provider: 'openai', model_name: 'gpt-5.6-luna', support_model_name: 'gpt-5.6-luna',
      max_credit_budget: 25, allow_file_uploads: true, system_instructions: '', available_model_names: [], credential_configured: true,
      worker_secret_configured: true, environment_model: 'gpt-5.6-luna', updated_at: '2026-08-23T09:00:00Z',
    },
    runs: {}, workers: [], pending_proposals: 0,
    monitoring: {
      period_days: 7, run_count: 0, failure_count: 0, failure_rate: 0, average_latency_ms: 0,
      tokens: { input: 0, output: 0, cached_input: 0 }, credits_consumed: 0,
      recent_failures: [], organizations: [], provider_checks: [],
      cost_budget: { month_to_date_usd: '82.00', monthly_budget_usd: '100.00', projected_month_end_usd: '120.00', percent_used: 82, status: 'warning', drift_detected: true, drift_providers: ['openai'] },
    },
  })
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([{
    provider: 'openai', provider_name: 'OpenAI', is_active: true, is_default: true, default_model_name: '', support_model_name: '',
    credential_configured: true, last_test_status: 'healthy', last_tested_at: '2026-08-23T09:00:00Z', last_refresh_at: '2026-08-23T09:00:00Z', updated_at: '2026-08-23T09:00:00Z',
  }])
  const unpriced = model({ id: 'model-unpriced', selection_id: 'openai:gpt-5.6-terra', model_name: 'gpt-5.6-terra', name: 'GPT-5.6 Terra', short_name: 'GPT-5.6 Terra', has_active_pricing: false, blocking_reasons: ['active_exact_usd_pricing_required'] })
  const ready = model({ id: 'model-ready' })
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([unpriced, ready])
  vi.spyOn(api, 'adminAIOrchestrationOverrides').mockResolvedValue([])
  const approve = vi.spyOn(api, 'patchAdminAIModel').mockResolvedValue({ ...ready, status: 'approved' })
  const refresh = vi.spyOn(api, 'refreshAdminAIModels').mockResolvedValue({ provider: 'openai', discovered: 2, updated: 2, unavailable: 0 })

  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminAIControlPlane /></QueryClientProvider>)

  await screen.findAllByText('none · low · medium · high · xhigh · max')
  expect(screen.getByLabelText('Cost drift detected for openai')).toBeVisible()
  const catalogue = screen.getByLabelText('AI model catalogue')
  expect(within(catalogue).getAllByText('none · low · medium · high · xhigh · max')[0]).toBeVisible()
  expect(within(catalogue).getAllByText('openai-registry-2026-08-23')[0]).toBeVisible()
  const approveButtons = within(catalogue).getAllByRole('button', { name: 'Approve' })
  expect(approveButtons[0]).toBeDisabled()
  expect(within(catalogue).getByRole('link', { name: 'Add exact pricing row' })).toHaveAttribute('href', '#admin-data')
  fireEvent.click(approveButtons[1])
  await waitFor(() => expect(approve).toHaveBeenCalledWith('model-ready', 'approved'))

  const openAIForm = screen.getByRole('form', { name: 'OpenAI provider configuration' })
  fireEvent.click(within(openAIForm).getByRole('button', { name: 'Fetch latest models' }))
  await waitFor(() => expect(refresh).toHaveBeenCalledWith('openai'))
  expect(screen.queryByRole('combobox', { name: 'Reasoning' })).not.toBeInTheDocument()
})

it('filters the catalogue and progressively reveals matching approved and pending models', async () => {
  vi.spyOn(api, 'adminAIConfiguration').mockResolvedValue({
    configuration: {
      id: 'ai-platform-1', is_enabled: true, provider: 'openai', model_name: '', support_model_name: '',
      max_credit_budget: 25, allow_file_uploads: true, system_instructions: '', available_model_names: [], credential_configured: true,
      worker_secret_configured: true, environment_model: '', updated_at: '2026-08-23T09:00:00Z',
    },
    runs: {}, workers: [], pending_proposals: 0,
  })
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([])
  vi.spyOn(api, 'adminAIOrchestrationOverrides').mockResolvedValue([])
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([
    ...Array.from({ length: 7 }, (_, index) => model({
      id: `openai-${index}`,
      selection_id: `openai:gpt-${index}`,
      model_name: `gpt-${index}`,
      name: `GPT Model ${index}`,
      short_name: `GPT ${index}`,
      status: index % 2 ? 'approved' : 'discovered',
    })),
    model({ id: 'anthropic-pending', selection_id: 'anthropic:claude-pending', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-pending', name: 'Claude Pending', short_name: 'Claude Pending' }),
    model({ id: 'anthropic-disabled', selection_id: 'anthropic:claude-disabled', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-disabled', name: 'Claude Disabled', short_name: 'Claude Disabled', status: 'disabled' }),
  ])

  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminAIControlPlane /></QueryClientProvider>)

  const catalogue = screen.getByRole('region', { name: 'AI model catalogue' })
  expect(await within(catalogue).findByText('Showing 6 of 8 matching models')).toBeVisible()
  expect(within(catalogue).queryByText('Claude Disabled')).not.toBeInTheDocument()
  expect(within(catalogue).getByRole('button', { name: 'Show 2 more' })).toHaveAttribute('aria-expanded', 'false')

  fireEvent.click(within(catalogue).getByRole('button', { name: 'Show 2 more' }))
  expect(within(catalogue).getByText('Claude Pending')).toBeVisible()
  expect(within(catalogue).getByRole('button', { name: 'Show less' })).toHaveAttribute('aria-expanded', 'true')

  fireEvent.change(within(catalogue).getByRole('combobox', { name: 'Filter model provider' }), { target: { value: 'anthropic' } })
  expect(within(catalogue).getByText('Showing 1 of 1 matching models')).toBeVisible()
  expect(within(catalogue).queryByRole('button', { name: 'Show less' })).not.toBeInTheDocument()

  fireEvent.change(within(catalogue).getByRole('combobox', { name: 'Filter model admission status' }), { target: { value: 'all' } })
  expect(within(catalogue).getByText('Claude Disabled')).toBeVisible()

  fireEvent.change(within(catalogue).getByRole('searchbox', { name: 'Filter models' }), { target: { value: 'disabled' } })
  expect(within(catalogue).getByText('Showing 1 of 1 matching models')).toBeVisible()
  expect(within(catalogue).queryByText('Claude Pending')).not.toBeInTheDocument()
})

it('keeps specialist overrides off by default and saves one model-backed Depth per role', async () => {
  vi.spyOn(api, 'adminAIConfiguration').mockResolvedValue({
    configuration: {
      id: 'ai-platform-1', is_enabled: true, provider: 'openai', model_name: 'gpt-5.6-terra', support_model_name: 'gpt-5.6-luna',
      max_credit_budget: 25, allow_file_uploads: true, system_instructions: '', available_model_names: [], credential_configured: true,
      worker_secret_configured: true, environment_model: 'gpt-5.6-terra', updated_at: '2026-08-23T09:00:00Z',
    },
    runs: {}, workers: [], pending_proposals: 0,
  })
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([])
  const terra = model({
    id: 'terra', selection_id: 'openai:gpt-5.6-terra', model_name: 'gpt-5.6-terra', name: 'GPT-5.6 Terra', short_name: 'GPT-5.6 Terra', status: 'approved',
    supported_reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'], default_reasoning_effort: 'medium',
  })
  const claude = model({
    id: 'claude', selection_id: 'anthropic:claude-sonnet-4-5', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-sonnet-4-5', name: 'Claude Sonnet 4.5', short_name: 'Claude Sonnet 4.5', status: 'approved',
    supported_reasoning_efforts: ['low', 'high'], default_reasoning_effort: 'high',
  })
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([terra, claude])
  vi.spyOn(api, 'adminAIOrchestrationOverrides').mockResolvedValue([
    { role_key: 'intent_router', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'advisor', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'bpmn', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'org_chart', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'dbml', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'timeline', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'docs', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
    { role_key: 'generic_canvas', is_enabled: false, selection_id: '', provider: '', model_name: '', reasoning_effort: null, updated_at: null },
  ])
  const save = vi.spyOn(api, 'putAdminAIOrchestrationOverride').mockResolvedValue({
    role_key: 'bpmn', is_enabled: true, selection_id: claude.selection_id, provider: 'anthropic', model_name: claude.model_name, reasoning_effort: 'low', updated_at: '2026-08-23T10:00:00Z',
  })

  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminAIControlPlane /></QueryClientProvider>)

  const orchestration = await screen.findByRole('region', { name: 'AI orchestration model overrides' })
  await within(orchestration).findByRole('checkbox', { name: 'Use a dedicated model for BPMN' })
  expect(within(orchestration).getAllByText('Uses the Model and Depth selected in the chat.')).toHaveLength(8)
  const bpmnModel = within(orchestration).getByRole('combobox', { name: 'BPMN model' })
  const bpmnDepth = within(orchestration).getByRole('combobox', { name: 'BPMN Depth' })
  expect(bpmnModel).toBeDisabled()
  expect(bpmnDepth).toBeDisabled()

  fireEvent.click(within(orchestration).getByRole('checkbox', { name: 'Use a dedicated model for BPMN' }))
  fireEvent.change(bpmnModel, { target: { value: claude.selection_id } })
  expect(within(bpmnDepth).getAllByRole('option').map((option) => option.textContent)).toEqual(['low', 'high'])
  expect(bpmnDepth).toHaveValue('high')
  fireEvent.change(bpmnDepth, { target: { value: 'low' } })
  fireEvent.click(within(orchestration).getByRole('button', { name: 'Save BPMN' }))

  await waitFor(() => expect(save).toHaveBeenCalledWith('bpmn', {
    is_enabled: true, selection_id: 'anthropic:claude-sonnet-4-5', reasoning_effort: 'low',
  }))
})

it('preserves a provider draft across background refresh and clears the write-only key after saving', async () => {
  const provider = { provider: 'openai' as const, provider_name: 'OpenAI', is_active: true, is_default: true, default_model_name: 'gpt-5.6-luna', support_model_name: 'gpt-5.6-luna', credential_configured: true, last_test_status: 'healthy' as const, last_tested_at: null, last_refresh_at: null, updated_at: 'first' }
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([provider])
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([model({ status: 'approved' })])
  const save = vi.spyOn(api, 'upsertAdminAIProvider').mockResolvedValue(provider)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminAIControlPlane page="providers" /></QueryClientProvider>)
  const form = await screen.findByRole('form', { name: 'OpenAI provider configuration' })
  const key = within(form).getByLabelText('API key')
  fireEvent.change(key, { target: { value: 'fixture-write-only-key' } })
  queryClient.setQueryData(['admin-ai-providers'], [{ ...provider, updated_at: 'refreshed' }])
  await waitFor(() => expect(key).toHaveValue('fixture-write-only-key'))
  expect(form).toHaveAttribute('data-admin-dirty', 'true')
  fireEvent.submit(form)
  await waitFor(() => expect(save).toHaveBeenCalledWith('openai', expect.objectContaining({ api_key: 'fixture-write-only-key' })))
  await waitFor(() => expect(key).toHaveValue(''))
  expect(form).toHaveAttribute('data-admin-dirty', 'false')
})
