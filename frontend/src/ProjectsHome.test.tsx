import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type BillingOverviewItem, type MyApproval, type Organization, type ProjectsPortfolio, type ProjectSummary, type ProjectVersionSummary } from './api'
import { DialogProvider } from './dialogs/DialogProvider'
import { ProjectsHome } from './ProjectsHome'

const organizations: Organization[] = [
  {
    id: 'org-alpha',
    name: 'Alpha Studio',
    role: 'administrator',
    plan_key: 'free',
    plan_source: 'system',
    plan_name: 'Free',
    limits: { projects: 1, members_per_project: 5, ai_credits: null },
    usage: { projects: 1, ai_credits_consumed: 25, ai_credits_reserved: 0, credit_balance_usd: 0, credit_reserved_usd: 0 },
    created_at: '2026-08-20T10:00:00.000Z',
    updated_at: '2026-08-20T10:00:00.000Z',
  },
  {
    id: 'org-beta',
    name: 'Beta Works',
    role: 'owner',
    plan_key: 'pro',
    plan_source: 'stripe',
    plan_name: 'Pro',
    limits: { projects: 50, members_per_project: null, ai_credits: null },
    usage: { projects: 1, ai_credits_consumed: 120, ai_credits_reserved: 10, credit_balance_usd: 10, credit_reserved_usd: 2 },
    created_at: '2026-08-20T10:00:00.000Z',
    updated_at: '2026-08-20T10:00:00.000Z',
  },
]

const projects: ProjectSummary[] = [
  { id: 'project-alpha', name: 'Alpha Project', description: 'Scoped to Alpha Studio', owner_id: 'user-1', organization_id: 'org-alpha', project_role: 'owner', member_count: 2, can_open: true, can_manage_access: true },
  { id: 'project-beta', name: 'Beta Project', description: 'Scoped to Beta Works', owner_id: 'user-1', organization_id: 'org-beta', project_role: 'owner', member_count: 1, can_open: true, can_manage_access: true },
]

const portfolio: ProjectsPortfolio = {
  generated_at: '2026-08-21T12:00:00.000Z',
  totals: { projects: 2, average_progress: 50, milestones: 0, blocked: 0, overdue: 0, pending_approvals: 0, delivery_items: 2 },
  projects: [
    { ...projects[0], progress_percent: 20, health: 'on_track', range_start: '2026-08-01T00:00:00.000Z', range_end: '2026-10-01T00:00:00.000Z' },
    { ...projects[1], progress_percent: 80, health: 'on_track', range_start: '2026-08-15T00:00:00.000Z', range_end: '2026-11-01T00:00:00.000Z' },
  ],
  milestones: [],
  risks: [],
  pending_approvals: [],
  delivery_items: [
    { id: 'delivery-alpha', task_id: 'task-alpha', project_id: 'project-alpha', project_name: 'Alpha Project', title: 'Confirm scope', description: '', item_type: 'task', status: 'in_progress', progress_percent: 40, start_date: '2026-08-01T00:00:00.000Z', finish_date: '2026-08-21T00:00:00.000Z' },
    { id: 'delivery-beta', task_id: 'task-beta', project_id: 'project-beta', project_name: 'Beta Project', title: 'Design review', description: '', item_type: 'milestone', status: 'not_started', progress_percent: 0, start_date: '2026-09-01T00:00:00.000Z', finish_date: '2026-09-01T00:00:00.000Z' },
  ],
  delivery_filters: { types: ['milestone', 'task'], statuses: ['in_progress', 'not_started'] },
}

const billingOverview: BillingOverviewItem[] = organizations.map((organization) => ({
  organization_id: organization.id,
  organization_name: organization.name,
  role: organization.role,
  plan_key: organization.plan_key,
  plan_source: organization.plan_source,
  status: organization.plan_key === 'free' ? 'free' : 'active',
  billing_cycle: organization.plan_key === 'free' ? null : 'monthly',
  cancel_at_period_end: false,
  current_period_end: null,
  credits: { balance_usd: organization.usage.credit_balance_usd, reserved_usd: organization.usage.credit_reserved_usd, available_usd: organization.usage.credit_balance_usd - organization.usage.credit_reserved_usd },
  can_manage: organization.role !== 'member',
  portal_available: organization.plan_key !== 'free',
}))

beforeEach(() => {
  window.history.replaceState({}, '', '/projects')
  vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }))
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    callback(0)
    return 1
  })
  vi.spyOn(api, 'projects').mockResolvedValue(projects)
  vi.spyOn(api, 'organizations').mockResolvedValue(organizations)
  vi.spyOn(api, 'myApprovals').mockResolvedValue({ generated_at: '2026-08-21T12:00:00.000Z', counts: { total: 0, version_reviews: 0, change_proposals: 0 }, items: [] })
  vi.spyOn(api, 'billingOverview').mockResolvedValue(billingOverview)
  vi.spyOn(api, 'projectsPortfolio').mockResolvedValue(portfolio)
  vi.spyOn(api, 'deleteProject').mockResolvedValue(undefined)
  vi.spyOn(api, 'projectUsers').mockResolvedValue([
    { id: null, user_id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', role: 'owner' },
    { id: 'membership-2', user_id: 'user-2', email: 'viewer@example.com', display_name: 'Project Viewer', role: 'viewer' },
  ])
  vi.spyOn(api, 'projectInvitations').mockResolvedValue([])
})

it('links the co:struct logo to the public home page', async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <DialogProvider>
        <ProjectsHome
          user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }}
          onOpen={vi.fn()}
          onAdmin={vi.fn()}
          onLogout={vi.fn()}
        />
      </DialogProvider>
    </QueryClientProvider>,
  )

  expect(await screen.findByRole('link', { name: 'co:struct home' })).toHaveAttribute('href', '/')
})

it('opens the all-organisation subscription centre from the visible plan control', async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <DialogProvider>
        <ProjectsHome
          user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }}
          onOpen={vi.fn()}
          onAdmin={vi.fn()}
          onLogout={vi.fn()}
        />
      </DialogProvider>
    </QueryClientProvider>,
  )

  const subscriptions = await screen.findByRole('button', { name: 'Subscriptions and billing, current organisation Free plan' })
  expect(subscriptions).toHaveTextContent('Free')
  fireEvent.click(subscriptions)

  expect(await screen.findByRole('dialog', { name: 'Subscriptions' })).toBeVisible()
  expect(await screen.findByRole('heading', { name: 'Alpha Studio' })).toBeVisible()
  expect(await screen.findByRole('heading', { name: 'Beta Works' })).toBeVisible()
})

afterEach(() => {
  cleanup()
  localStorage.clear()
  window.history.replaceState({}, '', '/projects')
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('shows the editorial project index, scopes by organisation and opens supporting views', async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { container } = render(
    <QueryClientProvider client={queryClient}>
      <DialogProvider>
        <ProjectsHome
          user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }}
          onOpen={vi.fn()}
          onAdmin={vi.fn()}
          onLogout={vi.fn()}
        />
      </DialogProvider>
    </QueryClientProvider>,
  )

  const projectsStation = await screen.findByRole('button', { name: 'Open Projects' })
  expect(await screen.findByRole('heading', { name: 'Your projects.' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Open support chat' })).toBeVisible()
  fireEvent.click(projectsStation)

  expect(window.location.hash).toBe('')
  expect(container.querySelector('.projects-home')).toHaveAttribute('data-station', 'overview')
  expect(await screen.findByText('Alpha Project')).toBeVisible()
  expect(screen.queryByText('Beta Project')).not.toBeInTheDocument()
  expect(screen.getByRole('progressbar', { name: 'Confirm scope progress' })).toHaveAttribute('aria-valuenow', '40')

  fireEvent.change(screen.getByRole('combobox', { name: 'Organisation' }), { target: { value: 'org-beta' } })
  expect(await screen.findByText('Beta Project')).toBeVisible()
  expect(screen.queryByText('Alpha Project')).not.toBeInTheDocument()

  const milestonesButton = screen.getByRole('button', { name: 'Open Milestones' })
  fireEvent.click(milestonesButton)
  expect(window.location.hash).toBe('#milestones')
  expect(await screen.findByRole('dialog', { name: 'Milestones' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Open support chat' })).not.toBeInTheDocument()

  window.history.replaceState({}, '', '/projects#milestones')
  fireEvent.click(screen.getByRole('button', { name: 'Back to project index' }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Milestones' })).not.toBeInTheDocument())
  expect(window.location.hash).toBe('')
  expect(milestonesButton).toHaveFocus()
  expect(screen.getByRole('button', { name: 'Open support chat' })).toBeVisible()
})

it('scopes My approvals to the selected organisation and opens the exact version destination', async () => {
  const approvalVersion: ProjectVersionSummary = {
    id: 'version-alpha', project_id: 'project-alpha', sequence: 7, label: 'Alpha release', artifact_kind: 'diff',
    created_at: '2026-08-21T10:00:00Z', created_by: { id: 'user-1', display_name: 'Ed B', email: 'ed@example.com' },
    is_latest: true, storage_bytes: 128, release_status: 'unreleased', release_notes: '', released_at: null,
    released_by_id: null, goal_id: null, provenance: null,
  }
  const approval = (project: ProjectSummary, version: ProjectVersionSummary): MyApproval => ({
    kind: 'version_review', id: `review-${project.id}`, project: { id: project.id, name: project.name, organization_id: project.organization_id },
    requested_by: { id: 'requester-1', display_name: 'Project Owner', email: 'owner@example.com' },
    created_at: '2026-08-21T11:00:00Z', updated_at: '2026-08-21T11:00:00Z',
    review: { id: `review-${project.id}`, project_id: project.id, version_id: version.id, goal_id: null, is_lead: false, status: 'pending', comment: '' },
    version,
  })
  vi.mocked(api.myApprovals).mockResolvedValue({
    generated_at: '2026-08-21T12:00:00Z', counts: { total: 2, version_reviews: 2, change_proposals: 0 },
    items: [approval(projects[0], approvalVersion), approval(projects[1], { ...approvalVersion, id: 'version-beta', project_id: 'project-beta', label: 'Beta release' })],
  })
  vi.spyOn(api, 'boards').mockResolvedValue([{ id: 'board-alpha' } as Awaited<ReturnType<typeof api.boards>>[number]])
  const onOpen = vi.fn()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><DialogProvider><ProjectsHome user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }} onOpen={onOpen} onAdmin={vi.fn()} onLogout={vi.fn()} /></DialogProvider></QueryClientProvider>)

  const approvalsButton = await screen.findByRole('button', { name: 'Open My approvals' })
  await waitFor(() => expect(approvalsButton).toHaveTextContent('1'))
  fireEvent.click(approvalsButton)
  expect(await screen.findByText((_content, element) => element?.tagName === 'STRONG' && element.textContent === 'V7 · Alpha release')).toBeVisible()
  expect(screen.queryByText((_content, element) => element?.textContent === 'V7 · Beta release')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Inspect version' }))
  await waitFor(() => expect(onOpen).toHaveBeenCalledWith('project-alpha', 'board-alpha', {
    tab: 'versions', versionId: 'version-alpha', approvalId: 'review-project-alpha',
  }))
})

it('separates opening project content from inspecting its member roster', async () => {
  vi.spyOn(api, 'projects').mockResolvedValue([{ ...projects[0], project_role: null, can_open: false, can_manage_access: true }])
  const addProjectUser = vi.spyOn(api, 'addProjectUser').mockResolvedValue({ id: 'membership-self', user_id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', role: 'administrator' })
  vi.mocked(api.projectUsers).mockResolvedValue([
    { id: null, user_id: 'owner-user', email: 'owner@example.com', display_name: 'Project Owner', role: 'owner' },
    { id: 'membership-2', user_id: 'user-2', email: 'viewer@example.com', display_name: 'Project Viewer', role: 'viewer' },
  ])
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><DialogProvider><ProjectsHome user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }} onOpen={vi.fn()} onAdmin={vi.fn()} onLogout={vi.fn()} /></DialogProvider></QueryClientProvider>)

  expect(await screen.findByText('Access administration only')).toBeVisible()
  expect(screen.getByRole('button', { name: /Open project/ })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Members · 2' }))
  expect(await screen.findByRole('dialog', { name: 'Alpha Project' })).toBeVisible()
  expect(screen.getByLabelText('Your access')).toHaveTextContent(/Organisation role\s*administrator/)
  expect(screen.getByLabelText('Your access')).toHaveTextContent(/Project role\s*No content access/)
  expect(screen.getByText('Cannot be changed')).toBeVisible()
  expect(screen.getByLabelText('Project Viewer project role')).toHaveValue('viewer')
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ed@example.com' } })
  fireEvent.change(screen.getAllByLabelText('Project role')[0], { target: { value: 'administrator' } })
  fireEvent.click(screen.getByRole('button', { name: 'Add or invite' }))
  await waitFor(() => expect(addProjectUser).toHaveBeenCalledWith('project-alpha', { email: 'ed@example.com', role: 'administrator' }))
  expect(await screen.findByText('Ed B')).toBeVisible()
})

it('lets only the project owner delete a project after typing its exact name', async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><DialogProvider><ProjectsHome user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }} onOpen={vi.fn()} onAdmin={vi.fn()} onLogout={vi.fn()} /></DialogProvider></QueryClientProvider>)

  const deleteButton = await screen.findByRole('button', { name: 'Delete Alpha Project' })
  fireEvent.click(deleteButton)
  expect(await screen.findByRole('heading', { name: 'Delete Alpha Project?' })).toBeVisible()
  fireEvent.change(screen.getByRole('textbox', { name: 'Project name' }), { target: { value: 'Alpha Project' } })
  fireEvent.click(screen.getByRole('button', { name: 'Delete project' }))

  await waitFor(() => expect(api.deleteProject).toHaveBeenCalledWith('project-alpha'))
  await waitFor(() => expect(screen.queryByText('Alpha Project')).not.toBeInTheDocument())
})

it('does not show project deletion to non-owners', async () => {
  vi.mocked(api.projects).mockResolvedValue([{ ...projects[0], owner_id: 'another-user', project_role: 'administrator' }])
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><DialogProvider><ProjectsHome user={{ id: 'user-1', email: 'ed@example.com', display_name: 'Ed B', is_platform_admin: false, email_verified: true }} onOpen={vi.fn()} onAdmin={vi.fn()} onLogout={vi.fn()} /></DialogProvider></QueryClientProvider>)

  expect(await screen.findByText('Alpha Project')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Delete Alpha Project' })).not.toBeInTheDocument()
})
