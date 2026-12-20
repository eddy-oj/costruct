import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type Organization, type OrganizationAIPolicy, type OrganizationAIProviderCatalogue, type OrganizationAIProviderConnection } from './api'
import { OrganizationAIProvidersDialog } from './OrganizationAIProvidersDialog'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const organization: Organization = {
  id: 'organization-1', name: 'Architecture team', role: 'owner', plan_key: 'pro', plan_source: 'manual', plan_name: 'Pro',
  limits: { projects: 50, members_per_project: null, ai_credits: null },
  usage: { projects: 1, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 },
  created_at: '2026-08-23T10:00:00Z', updated_at: '2026-08-23T10:00:00Z',
}

const policy: OrganizationAIPolicy = {
  is_enabled: true, allowed_modes: ['advisor', 'plan', 'agent', 'goal'],
  max_credit_budget: 25, allow_file_uploads: true,
  model_source_policy: 'platform_only' as const, default_model_selection_id: '',
}

const catalogue: OrganizationAIProviderCatalogue = {
  policy: {
    organization_byok_enabled: true,
    allowed_provider_types: ['openai', 'anthropic', 'google_gemini', 'azure_openai', 'custom_openai_compatible'],
    custom_ai_endpoints_enabled: true,
  },
  organization_policy: policy,
  available_provider_types: ['openai', 'anthropic', 'google_gemini', 'azure_openai', 'custom_openai_compatible'],
  connections: [],
}

const openAIConnection: OrganizationAIProviderConnection = {
  id: 'connection-1', organization_id: organization.id, provider: 'openai', provider_name: 'OpenAI', endpoint_url: '',
  is_active: false, credential_configured: true, last_test_status: 'untested', last_test_error: '', last_tested_at: null,
  models: [], created_at: organization.created_at, updated_at: organization.updated_at,
}

it('explains provider ownership and saves a write-only organisation key', async () => {
  vi.spyOn(api, 'organizationAIProviders').mockResolvedValue(catalogue)
  const put = vi.spyOn(api, 'putOrganizationAIProvider').mockResolvedValue(openAIConnection)
  const onPolicyUpdated = vi.fn()

  render(<OrganizationAIProvidersDialog organization={organization} aiPolicy={policy} onPolicyUpdated={onPolicyUpdated} onClose={vi.fn()} />)

  expect(await screen.findByRole('dialog', { name: 'AI provider connections' })).toBeVisible()
  expect(screen.getByText(/Project prompts, selected context, and permitted uploads are sent directly/)).toBeVisible()
  expect(screen.getByText(/paid Costruct plan is still required/i)).toBeInTheDocument()
  expect(screen.getAllByRole('tooltip').length).toBeGreaterThanOrEqual(6)
  expect(screen.getByRole('button', { name: 'About Billing source' })).toHaveAccessibleName('About Billing source')

  const openAICard = screen.getByText('OpenAI', { selector: 'strong' }).closest('article')
  expect(openAICard).not.toBeNull()
  const key = within(openAICard!).getByPlaceholderText('Paste API key')
  expect(key).toHaveAttribute('type', 'password')
  fireEvent.change(key, { target: { value: 'sk-write-only-test' } })
  fireEvent.click(within(openAICard!).getByRole('button', { name: 'Connect provider' }))

  await waitFor(() => expect(put).toHaveBeenCalledWith(organization.id, 'openai', {
    api_key: 'sk-write-only-test', endpoint_url: '', is_active: false,
  }))
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('OpenAI connection saved'))
  expect(onPolicyUpdated).toHaveBeenCalledWith(policy)
})

it('shows provider save failures without leaking the submitted credential', async () => {
  vi.spyOn(api, 'organizationAIProviders').mockResolvedValue(catalogue)
  vi.spyOn(api, 'putOrganizationAIProvider').mockRejectedValue(new Error('Connection test failed'))

  render(<OrganizationAIProvidersDialog organization={organization} aiPolicy={policy} onPolicyUpdated={vi.fn()} onClose={vi.fn()} />)
  const openAICard = (await screen.findByText('OpenAI', { selector: 'strong' })).closest('article')!
  fireEvent.change(within(openAICard).getByPlaceholderText('Paste API key'), { target: { value: 'never-render-this-secret' } })
  fireEvent.click(within(openAICard).getByRole('button', { name: 'Connect provider' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Connection test failed')
  expect(document.body).not.toHaveTextContent('never-render-this-secret')
})
