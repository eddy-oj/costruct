import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AdminConsole } from './AdminConsole'
import { api } from './api'

afterEach(() => {
  cleanup()
  window.history.replaceState({}, "", "/admin")
  vi.restoreAllMocks()
})

it('shows platform health and lets an administrator suspend another user', async () => {
  vi.spyOn(api, 'adminOverview').mockResolvedValue({
    counts: { users: 12, active_users: 11, organizations: 4, active_subscriptions: 3, failed_billing_events: 1, projects: 8, boards: 19, pending_proposals: 2, open_support_tickets: 0, open_data_rights_requests: 0 },
    recent_events: [],
  })
  vi.spyOn(api, 'adminOperationsHealth').mockResolvedValue({
    status: 'ready', environment: 'test',
    database: { status: 'available', latency_ms: 1.2, schema_revision: 'test-head' },
    components: { agent_worker: 'healthy', scheduler: 'healthy', realtime: 'healthy', email: 'not_configured', billing: 'not_configured' },
    queues: { agent_queued: 0, agent_active: 0, mcp_active: 0, billing_failed: 1, support_open: 0, privacy_open: 0 },
    workers: { online: 1, stale: 0, capacity: 2, active_jobs: 1, nodes: [{ worker_id: 'worker-1', kind: 'agent', status: 'online', capacity: 2, active_jobs: 1, provider: 'openai', model_name: 'gpt-5.6-luna', version: 'test', last_seen_at: '2026-08-20T10:00:00Z' }] },
  })
  vi.spyOn(api, 'adminAnalyticsSummary').mockResolvedValue({
    days: 30, total: 7,
    events: [{ event_name: 'page_view', surface: 'home', count: 7 }],
  })
  const managedUser = {
    id: 'user-2', email: 'member@example.com', display_name: 'Project Member', is_active: true,
    is_platform_admin: false, created_at: '2026-08-19T10:00:00Z', updated_at: '2026-08-19T10:00:00Z',
  }
  vi.spyOn(api, 'adminUsers').mockResolvedValue([managedUser])
  vi.spyOn(api, 'adminAccountUsers').mockResolvedValue({ items: [managedUser], total: 1, offset: 0, limit: 50 })
  const adminOrganization = {
    id: 'organization-1', name: 'Example workspace', role: 'platform_admin',
    owner: { display_name: 'Workspace Owner', email: 'owner@example.com' }, organization_members: 3,
    plan_key: 'pro', plan_source: 'stripe', plan_name: 'Pro',
    limits: { projects: 50, members_per_project: null, ai_credits: null },
    usage: { projects: 4, ai_credits_consumed: 0, ai_credits_reserved: 0, credit_balance_usd: 10, credit_reserved_usd: 0 },
    billing: { status: 'active', mode: 'test', cancel_at_period_end: false },
    created_at: '2026-08-01T09:00:00Z', updated_at: '2026-08-20T09:00:00Z',
  } as const
  vi.spyOn(api, 'adminOrganizations').mockResolvedValue([adminOrganization])
  vi.spyOn(api, 'adminAccountOrganizations').mockResolvedValue({ items: [adminOrganization], total: 1, offset: 0, limit: 50 })
  vi.spyOn(api, 'adminBillingWebhooks').mockResolvedValue([])
  vi.spyOn(api, 'adminSupportTickets').mockResolvedValue([])
  vi.spyOn(api, 'adminDataRightsRequests').mockResolvedValue([])
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([])
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([])
  const patchUser = vi.spyOn(api, 'patchAdminUser').mockResolvedValue({
    id: 'user-2', email: 'member@example.com', display_name: 'Project Member', is_active: false,
    is_platform_admin: false, created_at: '2026-08-19T10:00:00Z', updated_at: '2026-08-19T10:01:00Z',
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminConsole currentUserId="admin-1" onBack={vi.fn()} /></QueryClientProvider>)

  expect(await screen.findByText('12')).toBeVisible()
  expect(screen.queryByText('Billing webhook diagnostics')).not.toBeInTheDocument()
  expect(api.adminOperationsHealth).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Operations' }))
  expect(await screen.findByText('1 / 2 active')).toBeVisible()
  fireEvent.click(screen.getByRole('link', { name: 'Analytics' }))
  expect(await screen.findByText('7 events · last 30 days')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Service' }))
  expect(screen.getByText('Support routing and status')).toBeVisible()
  fireEvent.click(screen.getByRole('link', { name: 'Privacy requests' }))
  expect(screen.getByText('Data-rights requests')).toBeVisible()
  fireEvent.click(screen.getByRole('link', { name: 'Billing diagnostics' }))
  expect(screen.getByText('Billing webhook diagnostics')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Accounts' }))
  fireEvent.click(screen.getByRole('link', { name: 'Platform users' }))
  expect(await screen.findByText('Project Member')).toBeVisible()
  fireEvent.click(screen.getByLabelText('Actions for Project Member'))
  fireEvent.click(screen.getByRole('button', { name: 'Suspend user' }))
  await waitFor(() => expect(patchUser).toHaveBeenCalledWith('user-2', { is_active: false }))
})

it('opens the pending proposal records and active support queue from the overview', async () => {
  vi.spyOn(api, 'adminOverview').mockResolvedValue({
    counts: { users: 1, active_users: 1, organizations: 1, active_subscriptions: 0, failed_billing_events: 0, projects: 1, boards: 1, pending_proposals: 2, open_support_tickets: 1, open_data_rights_requests: 0 },
    recent_events: [],
  })
  vi.spyOn(api, 'adminOperationsHealth').mockRejectedValue(new Error('Not needed for this test'))
  vi.spyOn(api, 'adminAnalyticsSummary').mockResolvedValue({ days: 30, total: 0, events: [] })
  vi.spyOn(api, 'adminUsers').mockResolvedValue([])
  vi.spyOn(api, 'adminOrganizations').mockResolvedValue([])
  vi.spyOn(api, 'adminAccountOrganizations').mockResolvedValue({ items: [], total: 0, offset: 0, limit: 50 })
  vi.spyOn(api, 'adminBillingWebhooks').mockResolvedValue([])
  const support = vi.spyOn(api, 'adminSupportTickets').mockResolvedValue([])
  vi.spyOn(api, 'adminDataRightsRequests').mockResolvedValue([])
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([])
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([])
  vi.spyOn(api, 'adminDataObjects').mockResolvedValue([
    { key: 'users', label: 'Users', count: 1, columns: ['id'], mutations: null },
    { key: 'change-proposals', label: 'Governed proposals', count: 2, columns: ['id', 'status'], mutations: null },
  ])
  const rows = vi.spyOn(api, 'adminDataObjectRows').mockResolvedValue({
    key: 'users', label: 'Users', columns: ['id'], total: 0, offset: 0, limit: 50, rows: [], mutations: null,
  })
  const scrollIntoView = vi.fn()
  Element.prototype.scrollIntoView = scrollIntoView
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminConsole currentUserId="admin-1" onBack={vi.fn()} /></QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: 'Pending proposals: 2. View queue' }))
  await waitFor(() => expect(rows).toHaveBeenCalledWith('change-proposals', 'pending', 0))
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Data object type' })).toHaveValue('change-proposals'))
  expect(screen.getByRole('searchbox', { name: 'Search rows' })).toHaveValue('pending')

  fireEvent.click(screen.getByRole('link', { name: 'Overview' }))
  fireEvent.click(screen.getByRole('button', { name: 'Open support: 1. View queue' }))
  await waitFor(() => expect(support).toHaveBeenCalledWith('active'))
  expect(screen.getByRole('combobox', { name: 'Support ticket status' })).toHaveValue('active')
  expect(window.location.hash).toBe("#admin-service")
})

it('opens a support case with its history and lets the administrator reassign and reply', async () => {
  const ticket = {
    id: 'ticket-12345678', organization_id: 'organization-1', created_by_id: 'user-2', assigned_to_id: null,
    requester_email: 'requester@example.com', subject: 'Version review is blocked',
    description: 'The review panel stays loading after I assign an approver.', status: 'open' as const,
    priority: 'high' as const, resolved_at: null, created_at: '2026-08-20T09:00:00Z', updated_at: '2026-08-20T10:00:00Z',
    events: [
      { id: 'event-1', event_type: 'created' as const, actor_id: 'user-2', actor_name: 'Project Member', message: 'Support request created', data: {}, created_at: '2026-08-20T09:00:00Z' },
      { id: 'event-2', event_type: 'comment' as const, actor_id: 'user-2', actor_name: 'Project Member', message: 'The same issue happens in Chrome.', data: {}, created_at: '2026-08-20T10:00:00Z' },
    ],
  }
  vi.spyOn(api, 'adminOverview').mockResolvedValue({
    counts: { users: 2, active_users: 2, organizations: 1, active_subscriptions: 0, failed_billing_events: 0, projects: 1, boards: 1, pending_proposals: 0, open_support_tickets: 1, open_data_rights_requests: 0 },
    recent_events: [],
  })
  vi.spyOn(api, 'adminOperationsHealth').mockRejectedValue(new Error('Not needed for this test'))
  vi.spyOn(api, 'adminAnalyticsSummary').mockResolvedValue({ days: 30, total: 0, events: [] })
  vi.spyOn(api, 'adminUsers').mockResolvedValue([
    { id: 'admin-1', email: 'admin@example.com', display_name: 'Platform Admin', is_active: true, is_platform_admin: true, created_at: '2026-08-01T09:00:00Z', updated_at: '2026-08-01T09:00:00Z' },
    { id: 'admin-2', email: 'operator@example.com', display_name: 'Support Operator', is_active: true, is_platform_admin: true, created_at: '2026-08-02T09:00:00Z', updated_at: '2026-08-02T09:00:00Z' },
    { id: 'user-2', email: 'requester@example.com', display_name: 'Project Member', is_active: true, is_platform_admin: false, created_at: '2026-08-03T09:00:00Z', updated_at: '2026-08-03T09:00:00Z' },
  ])
  vi.spyOn(api, 'adminOrganizations').mockResolvedValue([])
  vi.spyOn(api, 'adminAccountOrganizations').mockResolvedValue({ items: [], total: 0, offset: 0, limit: 50 })
  vi.spyOn(api, 'adminBillingWebhooks').mockResolvedValue([])
  vi.spyOn(api, 'adminSupportTickets').mockResolvedValue([ticket])
  vi.spyOn(api, 'adminDataRightsRequests').mockResolvedValue([])
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([])
  vi.spyOn(api, 'adminAIModels').mockResolvedValue([])
  vi.spyOn(api, 'adminDataObjects').mockResolvedValue([])
  vi.spyOn(api, 'adminDataObjectRows').mockRejectedValue(new Error('Not needed for this test'))
  const reassign = vi.spyOn(api, 'patchAdminSupportTicket').mockImplementation(async (_ticketId, patch) => ({
    ...ticket,
    assigned_to_id: patch.assigned_to_id ?? null,
    updated_at: '2026-08-20T10:30:00Z',
    events: [...ticket.events, { id: 'event-assigned', event_type: 'assignment_changed', actor_id: 'admin-1', actor_name: 'Platform Admin', message: 'Support owner updated', data: { before: null, after: patch.assigned_to_id ?? null }, created_at: '2026-08-20T10:30:00Z' }],
  }))
  const reply = vi.spyOn(api, 'commentSupportTicket').mockResolvedValue({
    ...ticket,
    updated_at: '2026-08-20T11:00:00Z',
    events: [...ticket.events, { id: 'event-3', event_type: 'comment', actor_id: 'admin-1', actor_name: 'Platform Admin', message: 'I am checking the approval service now.', data: {}, created_at: '2026-08-20T11:00:00Z' }],
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminConsole currentUserId="admin-1" onBack={vi.fn()} /></QueryClientProvider>)

  fireEvent.click(screen.getByRole('button', { name: 'Service' }))
  const viewTicket = await screen.findByRole('button', { name: 'View ticket: Version review is blocked' })
  viewTicket.focus()
  fireEvent.click(viewTicket)
  const dialog = screen.getByRole('dialog', { name: 'Version review is blocked' })
  expect(within(dialog).getByText('The review panel stays loading after I assign an approver.')).toBeVisible()
  expect(within(dialog).getByText('The same issue happens in Chrome.')).toBeVisible()
  expect(within(dialog).getAllByText('Project Member')).toHaveLength(2)

  const owner = within(dialog).getByRole('combobox', { name: 'Ticket owner' })
  expect(await within(owner).findByRole('option', { name: 'Platform Admin (you) · admin@example.com' })).toBeInTheDocument()
  expect(within(owner).getByRole('option', { name: 'Support Operator · operator@example.com' })).toBeInTheDocument()
  expect(within(owner).getByRole('option', { name: 'Project Member · requester@example.com' })).toBeInTheDocument()
  fireEvent.change(owner, { target: { value: 'admin-2' } })
  await waitFor(() => expect(reassign).toHaveBeenCalledWith('ticket-12345678', { assigned_to_id: 'admin-2' }))
  await waitFor(() => expect(owner).toHaveValue('admin-2'))
  fireEvent.click(within(dialog).getByRole('button', { name: 'Assign to me' }))
  await waitFor(() => expect(owner).toHaveValue('admin-1'))
  expect(within(dialog).getByRole('button', { name: 'Unassign case' })).toBeEnabled()

  expect(within(dialog).getByRole('checkbox', { name: 'Email requester' })).toBeChecked()
  fireEvent.change(within(dialog).getByLabelText('Reply to requester'), { target: { value: 'I am checking the approval service now.' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Send update' }))
  await waitFor(() => expect(reply).toHaveBeenCalledWith('ticket-12345678', 'I am checking the approval service now.', true))
  expect(await within(dialog).findByText('I am checking the approval service now.')).toBeVisible()

  fireEvent.click(within(dialog).getByRole('checkbox', { name: 'Email requester' }))
  fireEvent.change(within(dialog).getByLabelText('Reply to requester'), { target: { value: 'A second in-app update.' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Send update' }))
  await waitFor(() => expect(reply).toHaveBeenLastCalledWith('ticket-12345678', 'A second in-app update.', false))

  fireEvent.keyDown(window, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Version review is blocked' })).not.toBeInTheDocument())
  expect(viewTicket).toHaveFocus()
})

it('lets a platform administrator configure an approved provider support model', async () => {
  vi.spyOn(api, 'adminOverview').mockResolvedValue({
    counts: { users: 1, active_users: 1, organizations: 0, active_subscriptions: 0, failed_billing_events: 0, projects: 0, boards: 0, pending_proposals: 0, open_support_tickets: 0, open_data_rights_requests: 0 },
    recent_events: [],
  })
  vi.spyOn(api, 'adminOperationsHealth').mockRejectedValue(new Error('Not needed for this test'))
  vi.spyOn(api, 'adminAnalyticsSummary').mockResolvedValue({ days: 30, total: 0, events: [] })
  vi.spyOn(api, 'adminUsers').mockResolvedValue([])
  vi.spyOn(api, 'adminOrganizations').mockResolvedValue([])
  vi.spyOn(api, 'adminAccountOrganizations').mockResolvedValue({ items: [], total: 0, offset: 0, limit: 50 })
  vi.spyOn(api, 'adminBillingWebhooks').mockResolvedValue([])
  vi.spyOn(api, 'adminSupportTickets').mockResolvedValue([])
  vi.spyOn(api, 'adminDataRightsRequests').mockResolvedValue([])
  const configuration = {
    id: 'ai-platform-1', is_enabled: true, provider: 'openai',
    model_name: 'gpt-5.6-terra', support_model_name: 'gpt-5.6-luna',
    available_model_names: ['gpt-5.6-luna', 'gpt-5.6-terra', 'gpt-5.6-sol'],
    reasoning_effort: 'low' as const, max_credit_budget: 250, allow_file_uploads: true,
    system_instructions: '', credential_configured: true, worker_secret_configured: true,
    environment_model: 'gpt-5.6-terra', updated_at: '2026-08-22T10:00:00Z',
  }
  vi.spyOn(api, 'adminAIConfiguration').mockResolvedValue({
    configuration, runs: {}, workers: [], pending_proposals: 0,
  })
  vi.spyOn(api, 'adminAIProviders').mockResolvedValue([{
    provider: 'openai', provider_name: 'OpenAI', is_active: true, is_default: true,
    default_model_name: 'gpt-5.6-terra', support_model_name: 'gpt-5.6-luna', credential_configured: true,
    last_test_status: 'healthy', last_tested_at: '2026-08-22T09:00:00Z', last_refresh_at: '2026-08-22T09:00:00Z', updated_at: '2026-08-22T10:00:00Z',
  }])
  vi.spyOn(api, 'adminAIModels').mockResolvedValue(['gpt-5.6-luna', 'gpt-5.6-terra'].map((modelName, index) => ({
    id: `model-${index}`, selection_id: `openai:${modelName}`, source: 'platform' as const, provider: 'openai', provider_name: 'OpenAI', model_name: modelName,
    name: modelName, short_name: modelName === 'gpt-5.6-luna' ? 'GPT-5.6-luna' : 'GPT-5.6-terra', is_default: index === 1,
    status: 'approved' as const, is_available: true, supported_reasoning_efforts: ['none', 'low', 'medium'], default_reasoning_effort: 'low', capability_source: 'openai-registry',
    blocking_reasons: [], has_active_pricing: true, last_seen_at: '2026-08-22T09:00:00Z', approved_at: '2026-08-22T09:00:00Z', approved_by_id: 'admin-1',
  })))
  const saveProvider = vi.spyOn(api, 'upsertAdminAIProvider').mockResolvedValue({
    provider: 'openai', provider_name: 'OpenAI', is_active: true, is_default: true,
    default_model_name: 'gpt-5.6-terra', support_model_name: 'gpt-5.6-terra', credential_configured: true,
    last_test_status: 'healthy', last_tested_at: '2026-08-22T09:00:00Z', last_refresh_at: '2026-08-22T09:00:00Z', updated_at: '2026-08-22T10:01:00Z',
  })

  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><AdminConsole currentUserId="admin-1" onBack={vi.fn()} /></QueryClientProvider>)

  fireEvent.click(screen.getByRole('button', { name: 'AI' }))
  await screen.findByRole('form', { name: 'OpenAI provider configuration' })
  fireEvent.click(screen.getByText('Configure OpenAI'))
  await waitFor(() => expect(within(screen.getByRole('form', { name: 'OpenAI provider configuration' })).getByRole('combobox', { name: 'Support model' })).toHaveValue('gpt-5.6-luna'))
  const openAIForm = screen.getByRole('form', { name: 'OpenAI provider configuration' })
  const supportModel = within(openAIForm).getByRole('combobox', { name: 'Support model' })
  expect(within(openAIForm).getByRole('combobox', { name: 'Default project model' })).toHaveValue('gpt-5.6-terra')
  fireEvent.change(supportModel, { target: { value: 'gpt-5.6-terra' } })
  fireEvent.click(within(openAIForm).getByRole('button', { name: 'Save provider' }))

  await waitFor(() => expect(saveProvider).toHaveBeenCalledWith('openai', expect.objectContaining({
    default_model_name: 'gpt-5.6-terra', support_model_name: 'gpt-5.6-terra', is_active: true, is_default: true,
  })))
})
