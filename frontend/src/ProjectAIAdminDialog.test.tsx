import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ProjectAIAdminDialog } from './ProjectAIAdminDialog'
import { api, type ProjectAIConfiguration } from './api'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('saves canonical modes and provider-qualified model policy, and narrows member Goal access', async () => {
  const configuration: ProjectAIConfiguration = {
    id: 'config-1', project_id: 'project-1', is_enabled: true, project_enabled: true, platform_enabled: true, organization_enabled: true,
    default_mode: 'plan', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], max_credit_budget: 25, project_max_credit_budget: 100,
    system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-luna', allow_file_uploads: true, updated_at: '2026-08-23T09:00:00Z',
    allowed_model_ids: ['openai:gpt-5.6-luna', 'anthropic:claude-sonnet-4-5'], allowed_skill_ids: [], context_policy: 'project_and_selection', write_policy: 'governed_review',
  }
  vi.spyOn(api, 'projectAIConfiguration').mockResolvedValue(configuration)
  vi.spyOn(api, 'customAISkills').mockResolvedValue([])
  vi.spyOn(api, 'agentRuns').mockResolvedValue([])
  vi.spyOn(api, 'changeProposals').mockResolvedValue([])
  vi.spyOn(api, 'aiSkills').mockResolvedValue([])
  vi.spyOn(api, 'aiModels').mockResolvedValue({
    available_models: [
      { selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-luna', name: 'GPT-5.6 Luna', short_name: 'GPT-5.6 Luna', is_default: true, supported_reasoning_efforts: ['low', 'medium'], default_reasoning_effort: 'low', capability_source: 'openai-registry' },
      { selection_id: 'anthropic:claude-sonnet-4-5', source: 'platform', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-sonnet-4-5', name: 'Claude Sonnet 4.5', short_name: 'Claude Sonnet 4.5', is_default: false, supported_reasoning_efforts: ['low', 'high'], default_reasoning_effort: 'high', capability_source: 'anthropic-models-api' },
      { selection_id: 'org:connection-1:model-1', source: 'organization', provider: 'custom_openai_compatible', provider_name: 'Acme AI', model_name: 'acme-reasoner', name: 'Acme Reasoner', short_name: 'Acme Reasoner', is_default: false, supported_reasoning_efforts: [], default_reasoning_effort: null, capability_source: 'connection_test' },
    ],
    default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low' },
    restriction: { restricted_to_platform_models: true },
  })
  vi.spyOn(api, 'projectUsers').mockResolvedValue([
    { id: 'membership-1', user_id: 'user-1', email: 'member@example.com', display_name: 'Project Member', role: 'editor', ai_access: 'allowed', goal_access: 'allowed', effective_ai_access: 'allowed', effective_goal_access: 'allowed', restriction_source: null },
    { id: 'membership-2', user_id: 'user-2', email: 'blocked@example.com', display_name: 'Organisation Blocked', role: 'editor', ai_access: 'allowed', goal_access: 'allowed', effective_ai_access: 'blocked', effective_goal_access: 'blocked', restriction_source: 'organization' },
  ])
  const savePolicy = vi.spyOn(api, 'patchProjectAIConfiguration').mockResolvedValue({ ...configuration, allowed_model_ids: ['openai:gpt-5.6-luna'] })
  const restrictMember = vi.spyOn(api, 'patchProjectUserAIAccess').mockResolvedValue({ id: 'membership-1', user_id: 'user-1', email: 'member@example.com', display_name: 'Project Member', role: 'editor', ai_access: 'allowed', goal_access: 'blocked', effective_ai_access: 'allowed', effective_goal_access: 'blocked', restriction_source: 'project' })

  render(<ProjectAIAdminDialog projectId="project-1" canManageProject onClose={vi.fn()} />)

  const mode = await screen.findByRole('combobox', { name: 'Default mode' })
  expect(Array.from((mode as HTMLSelectElement).options).map((option) => option.text)).toEqual(['Advisor', 'Plan', 'Agent', 'Goal'])
  expect(screen.getByLabelText('OpenAI · GPT-5.6 Luna')).toBeChecked()
  expect(screen.queryByText(/Costruct credit|Organisation key/)).not.toBeInTheDocument()
  expect(screen.getByText('· Custom endpoint')).toBeVisible()
  fireEvent.click(screen.getByLabelText('Anthropic · Claude Sonnet 4.5'))
  fireEvent.click(screen.getByRole('button', { name: 'Save project AI policy' }))
  await waitFor(() => expect(savePolicy).toHaveBeenCalledWith('project-1', expect.objectContaining({
    default_mode: 'plan', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], allowed_model_ids: ['openai:gpt-5.6-luna'], max_credit_budget: 100,
  })))

  expect(screen.getByLabelText('Organisation Blocked project Goal access')).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Project Member project Goal access'), { target: { value: 'blocked' } })
  await waitFor(() => expect(restrictMember).toHaveBeenCalledWith('project-1', 'membership-1', { ai_access: 'allowed', goal_access: 'blocked' }))
})
