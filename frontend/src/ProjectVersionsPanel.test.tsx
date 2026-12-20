import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type ProjectGovernanceReadiness, type ProjectVersionDetail, type ProjectVersionSummary } from './api'
import { ProjectVersionsPanel } from './ProjectVersionsPanel'

const versions: ProjectVersionSummary[] = [
  {
    id: 'version-2', project_id: 'project-1', sequence: 2, label: 'Version 2', artifact_kind: 'diff',
    created_at: '2026-08-16T11:00:00Z', created_by: { id: 'user-1', display_name: 'Alex Planner', email: 'alex@example.com' },
    is_latest: true, storage_bytes: 180,
    release_status: 'unreleased', release_notes: '', released_at: null, released_by_id: null,
    goal_id: 'goal-12345678', provenance: { source: 'goal', kind: 'final', goal_id: 'goal-12345678', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low' },
  },
  {
    id: 'version-1', project_id: 'project-1', sequence: 1, label: 'Initial layout', artifact_kind: 'snapshot',
    created_at: '2026-08-16T10:00:00Z', created_by: { id: 'user-1', display_name: 'Alex Planner', email: 'alex@example.com' },
    is_latest: false, storage_bytes: 920,
    release_status: 'unreleased', release_notes: '', released_at: null, released_by_id: null,
  },
]

const readiness: ProjectGovernanceReadiness = {
  score: 62,
  status: 'controlled',
  checks: [
    { key: 'context', label: 'Contextual quality', status: 'partial', detail: 'The project brief needs a clearer outcome and scope.', points: 8, max_points: 15, finding_count: 1, in_plan_count: 0, drilldown_available: true },
    { key: 'baseline', label: 'Immutable baseline', status: 'ready', detail: 'Version 2 is the current immutable baseline.', points: 15, max_points: 15, finding_count: 0, in_plan_count: 0, drilldown_available: false },
  ],
  counts: { versions: 2, documents: 1, members: 3, reviews: 1, released_versions: 0, pending_proposals: 1, failed_runs: 1, bpmn_control_nodes: 1, bpmn_controls: 1, ready_bpmn_controls: 0, tasks: 1, ready_tasks: 0 },
  dossier: {
    versions: [{ id: 'version-2', sequence: 2, label: 'Version 2', release_status: 'unreleased', created_at: '2026-08-16T11:00:00Z' }],
    documents: [{ id: 'document-1', title: 'Project brief', updated_at: '2026-08-16T09:00:00Z' }],
    proposals: [{ id: 'proposal-1', summary: 'Add approval gate', operation: 'create_node', status: 'pending', created_at: '2026-08-16T10:00:00Z' }],
    runs: [{ id: 'run-1', title: 'Goal implementation', status: 'failed', created_at: '2026-08-16T10:30:00Z' }],
    controls: [{ id: 'control-1', node_id: 'node-1', control_id: 'CTRL-1', name: 'Owner approval', owner: '', status: 'draft', testing_status: 'not_tested', evidence_complete: false, missing_fields: ['owner'] }],
    tasks: [{ id: 'task-1', title: 'Confirm scope', status: 'not_started', evidence_complete: false, missing_fields: ['assignee'], has_custom_evidence: false }],
    context: { project_description_ready: false, meaningful_documents: 1 },
    audit: [{ id: 'audit-1', event_type: 'project.version.created', entity_type: 'project_version', source: 'user', created_at: '2026-08-16T11:00:00Z' }],
  },
}

beforeEach(() => {
  vi.spyOn(api, 'myApprovals').mockResolvedValue({ generated_at: '2026-08-16T12:00:00Z', counts: { total: 0, version_reviews: 0, change_proposals: 0 }, items: [] })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  delete (HTMLElement.prototype as { scrollIntoView?: typeof HTMLElement.prototype.scrollIntoView }).scrollIntoView
})

it('drills into a readiness check and adds grouped, owned work to a programme plan', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectGovernanceReadiness').mockResolvedValue(readiness)
  vi.spyOn(api, 'projectReadinessCheck').mockResolvedValue({
    check_key: 'context', total: 1, offset: 0, limit: 200,
    findings: [{
      id: 'context:document:document-1', check_key: 'context', status: 'open', title: 'Project brief',
      detail: 'This dossier document does not yet contain enough substantive evidence.', missing_fields: ['substantive content'],
      group: { id: 'context:documents', label: 'Supporting documents' }, source: { kind: 'document', id: 'document-1' },
      suggested_title: 'Complete evidence in Project brief', suggested_description: 'Add the missing outcome, scope, and constraints.',
      suggested_responsible_user_id: null, suggested_accountable_user_id: null, in_plan: false, linked_task_ids: [],
    }],
  })
  vi.spyOn(api, 'projectRemediationTargets').mockResolvedValue({ timelines: [{
    id: 'timeline-1', name: 'Transformation programme', revision: 3, range_start: '2026-09-01', range_end: '2026-12-31',
    lanes: [{ id: 'lane-1', label: 'Readiness remediation', sort_order: 0 }], placements: [],
  }] })
  const plan = vi.spyOn(api, 'projectReadinessRemediationPlan').mockImplementation(async (_projectId, payload) => ({
    dryRun: payload.dryRun, canApply: true, timelineId: 'timeline-1', timelineRevision: payload.dryRun ? 3 : 4,
    lane: { id: 'lane-1', label: 'Readiness remediation', willCreate: false }, warnings: [],
    items: payload.items.map((item) => ({ ...item, sourceKinds: ['document'], action: 'create' as const })),
    summary: { activities: 1, findings: 1 },
    ...(payload.dryRun ? {} : { createdTaskIds: ['task-1'], updatedTaskIds: [], timelineTaskIds: ['timeline-task-1'], placements: [] }),
  }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const users = [
    { id: 'membership-1', user_id: 'user-1', email: 'alex@example.com', display_name: 'Alex Planner', role: 'administrator' as const },
    { id: 'membership-2', user_id: 'user-2', email: 'riley@example.com', display_name: 'Riley Owner', role: 'editor' as const },
  ]
  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={500} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease={false} canRestore={false} currentUserId="user-1" projectUsers={users} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('tab', { name: /Dossier/ }))
  fireEvent.click(await screen.findByRole('button', { name: /Contextual quality/ }))
  expect(await screen.findByRole('heading', { name: 'Contextual quality' })).toBeVisible()
  expect(await screen.findByText('Supporting documents')).toBeVisible()
  expect(screen.getByText(/does not yet contain enough substantive evidence/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Add selected to plan' }))
  expect(await screen.findByRole('heading', { name: 'Review remediation work' })).toBeVisible()
  const responsibleFields = await screen.findAllByLabelText('Responsible')
  fireEvent.change(responsibleFields[0], { target: { value: 'user-2' } })
  fireEvent.change(screen.getAllByLabelText('Accountable')[0], { target: { value: 'user-1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Review plan impact' }))
  expect(await screen.findByText('Ready to add to Transformation programme')).toBeVisible()
  expect(plan).toHaveBeenCalledWith('project-1', expect.objectContaining({
    dryRun: true, timelineId: 'timeline-1', baseRevision: 3,
    items: [expect.objectContaining({ responsibleUserId: 'user-2', accountableUserId: 'user-1' })],
  }))
  fireEvent.click(screen.getByRole('button', { name: 'Add to programme plan' }))
  expect(await screen.findByRole('heading', { name: /1 activity is now in the programme plan/ })).toBeVisible()
  expect(plan).toHaveBeenLastCalledWith('project-1', expect.objectContaining({ dryRun: false }))
})

it('separates the live project dossier from version inspection and exposes every evidence source', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockResolvedValue({
    ...versions[0], summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  })
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValue([])
  vi.spyOn(api, 'projectGovernanceReadiness').mockResolvedValue(readiness)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={500} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease={false} canRestore={false} currentUserId="user-1" projectUsers={[]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  expect(await screen.findByRole('heading', { name: 'Version history' })).toBeVisible()
  fireEvent.click(screen.getByRole('tab', { name: /Dossier/ }))
  expect(await screen.findByRole('heading', { name: 'Project dossier' })).toBeVisible()
  expect(screen.getByRole('progressbar', { name: 'Agent readiness score' })).toHaveAttribute('aria-valuenow', '62')
  expect(screen.getByText('The project brief needs a clearer outcome and scope.')).toBeVisible()
  expect(screen.getByText('Automation runs')).toBeVisible()
  fireEvent.click(screen.getByText('Automation runs'))
  expect(screen.getByText('Goal implementation')).toBeVisible()
  expect(screen.getByText(/failed/)).toBeVisible()
  fireEvent.click(screen.getByText('Audit trail'))
  expect(screen.getByText('project · version · created')).toBeVisible()
})

it('lists saved versions, offers preview and rename actions, and keeps object changes collapsed', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockImplementation(async (_projectId, versionId) => ({
    ...versions.find((version) => version.id === versionId)!,
    summary: { added: 0, updated: 1, removed: 0, total: 1 },
    sections: [{
      section: 'canvas_nodes', label: 'Canvas elements', added: [], removed: [],
      updated: [{ id: 'node-1', label: versionId === 'version-1' ? 'Original element' : 'Design review', fields: ['x', 'style'] }],
    }],
  } satisfies ProjectVersionDetail))
  vi.spyOn(api, 'renameProjectVersion').mockImplementation(async (_projectId, versionId, label) => ({
    ...versions.find((version) => version.id === versionId)!, label,
    summary: { added: 0, updated: 1, removed: 0, total: 1 },
    sections: [],
  }))
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValue([])
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onView = vi.fn()

  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease={false} canRestore={false} currentUserId="user-1" projectUsers={[]} onView={onView} onRestore={vi.fn()} />
  </QueryClientProvider>)

  expect(await screen.findByText('Initial layout')).toBeVisible()
  expect(screen.getByText('Current')).toBeVisible()
  expect(screen.getByText('Goal')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: /Inspect V2/ }))
  expect(await screen.findByText('No sign-off')).toBeVisible()
  expect(screen.queryByRole('button', { name: /Review and approve/ })).not.toBeInTheDocument()
  expect(await screen.findByLabelText('Goal provenance')).toHaveTextContent('openai / gpt-5.6-luna · low reasoning')
  expect(await screen.findByRole('button', { name: 'View saved canvas' })).toBeVisible()
  expect(screen.getByText('Design review')).not.toBeVisible()
  fireEvent.click(screen.getByText('Inspect object changes'))
  expect(screen.getByText('Design review')).toBeVisible()
  expect(screen.getByText('x, style')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'View saved canvas' }))
  expect(onView).toHaveBeenCalledWith(expect.objectContaining({ id: 'version-2' }))

  fireEvent.click(screen.getByRole('button', { name: '← All versions' }))
  fireEvent.click(screen.getByRole('button', { name: /Inspect V1: Initial layout/ }))
  await waitFor(() => expect(api.projectVersion).toHaveBeenCalledWith('project-1', 'version-1'))
  expect(await screen.findByText('Original element')).not.toBeVisible()
  fireEvent.click(screen.getByText('Inspect object changes'))
  expect(screen.getByText('Original element')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Version name' }), { target: { value: 'Baseline' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save name' }))
  await waitFor(() => expect(api.renameProjectVersion).toHaveBeenCalledWith('project-1', 'version-1', 'Baseline'))
  expect(screen.queryByRole('button', { name: /restore/i })).not.toBeInTheDocument()
})

it('lets an assigned reviewer approve an immutable version', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockResolvedValue({
    ...versions[0], summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  })
  const pendingReview = {
    id: 'review-1', project_id: 'project-1', version_id: 'version-2',
    reviewer: { id: 'reviewer-1', display_name: 'Riley Reviewer', email: 'riley@example.com' },
    requested_by_id: 'user-1', is_lead: false, status: 'pending', comment: 'Check scope.',
    created_at: '2026-08-16T12:00:00Z', updated_at: '2026-08-16T12:00:00Z',
  } as const
  const approvedReview = {
    ...pendingReview, status: 'approved' as const, comment: '',
    created_at: '2026-08-16T12:00:00Z', updated_at: '2026-08-16T12:01:00Z',
  }
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValueOnce([pendingReview]).mockResolvedValue([approvedReview])
  const decide = vi.spyOn(api, 'decideProjectVersionReview').mockResolvedValue(approvedReview)
  const scrollIntoView = vi.fn()
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView })
  vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename={false} canManageReviews={false} canRelease={false} canRestore={false} currentUserId="reviewer-1" projectUsers={[]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: /Inspect V2/ }))
  expect(await screen.findByText('Awaiting your approval')).toBeVisible()
  const governance = screen.getByLabelText('Version governance')
  const decision = screen.getByLabelText('Your approval decision')
  expect(governance).toHaveClass('project-version-governance--awaiting-you')
  expect(decision).toHaveClass('project-version-review__decision--awaiting-you')

  fireEvent.click(screen.getByRole('button', { name: /Review and approve/ }))
  expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
  await waitFor(() => expect(decision).toHaveFocus())

  vi.mocked(window.matchMedia).mockReturnValue({ matches: true } as MediaQueryList)
  fireEvent.click(screen.getByRole('button', { name: /Review and approve/ }))
  expect(scrollIntoView).toHaveBeenLastCalledWith({ behavior: 'auto', block: 'start' })

  fireEvent.click(await screen.findByRole('button', { name: 'Approve version' }))
  await waitFor(() => expect(decide).toHaveBeenCalledWith('project-1', 'version-2', 'review-1', 'approved', ''))
  await waitFor(() => expect(screen.queryByText('Awaiting your approval')).not.toBeInTheDocument())
  expect(screen.queryByRole('button', { name: /Review and approve/ })).not.toBeInTheDocument()
  expect(governance).not.toHaveClass('project-version-governance--awaiting-you')
})

it('clears the personal approval emphasis after the reviewer requests changes', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockResolvedValue({
    ...versions[0], summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  })
  const pendingReview = {
    id: 'review-1', project_id: 'project-1', version_id: 'version-2',
    reviewer: { id: 'reviewer-1', display_name: 'Riley Reviewer', email: 'riley@example.com' },
    requested_by_id: 'user-1', is_lead: false, status: 'pending' as const, comment: '',
    created_at: '2026-08-16T12:00:00Z', updated_at: '2026-08-16T12:00:00Z',
  }
  const changesRequestedReview = {
    ...pendingReview, status: 'changes_requested' as const, comment: 'Clarify the delivery scope.',
  }
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValueOnce([pendingReview]).mockResolvedValue([changesRequestedReview])
  const decide = vi.spyOn(api, 'decideProjectVersionReview').mockResolvedValue(changesRequestedReview)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename={false} canManageReviews={false} canRelease={false} canRestore={false} currentUserId="reviewer-1" projectUsers={[]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: /Inspect V2/ }))
  expect(await screen.findByText('Awaiting your approval')).toBeVisible()
  fireEvent.change(screen.getByRole('textbox', { name: 'Requested changes' }), { target: { value: 'Clarify the delivery scope.' } })
  fireEvent.click(screen.getByRole('button', { name: 'Request changes' }))

  await waitFor(() => expect(decide).toHaveBeenCalledWith('project-1', 'version-2', 'review-1', 'changes_requested', 'Clarify the delivery scope.'))
  expect(await screen.findByText('changes requested')).toBeVisible()
  expect(screen.queryByText('Awaiting your approval')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Version governance')).not.toHaveClass('project-version-governance--awaiting-you')
})

it('lets a project administrator explicitly assign the Goal lead approver', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockResolvedValue({
    ...versions[0], summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  })
  const leadReview = {
    id: 'review-lead', project_id: 'project-1', version_id: 'version-2', goal_id: 'goal-12345678', is_lead: true,
    reviewer: { id: 'reviewer-1', display_name: 'Riley Reviewer', email: 'riley@example.com' },
    requested_by_id: 'user-1', status: 'pending' as const, comment: '',
    created_at: '2026-08-16T12:00:00Z', updated_at: '2026-08-16T12:00:00Z',
  }
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValueOnce([]).mockResolvedValue([leadReview])
  const requestReview = vi.spyOn(api, 'requestProjectVersionReview').mockResolvedValue(leadReview)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease={false} canRestore={false} currentUserId="user-1" projectUsers={[{ id: 'membership-1', user_id: 'reviewer-1', email: 'riley@example.com', display_name: 'Riley Reviewer', role: 'administrator' }]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: /Inspect V2/ }))
  fireEvent.click(await screen.findByRole('checkbox', { name: /Riley Reviewer/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Assign first selected reviewer as Goal lead approver' }))
  fireEvent.click(screen.getByRole('button', { name: 'Request 1 review' }))
  await waitFor(() => expect(requestReview).toHaveBeenCalledWith('project-1', 'version-2', 'reviewer-1', '', true))
  expect(await screen.findByText('Lead approver')).toBeVisible()
  expect(screen.queryByText('Awaiting your approval')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Review and approve/ })).not.toBeInTheDocument()
  expect(screen.getByLabelText('Version governance')).not.toHaveClass('project-version-governance--awaiting-you')
})

it('publishes only approved versions and preserves a withdrawn release in history', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockResolvedValue({
    ...versions[0], summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  })
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValue([{
    id: 'review-1', project_id: 'project-1', version_id: 'version-2',
    reviewer: { id: 'reviewer-1', display_name: 'Riley Reviewer', email: 'riley@example.com' },
    requested_by_id: 'user-1', is_lead: false, status: 'approved', comment: 'Scope verified.',
    created_at: '2026-08-16T12:00:00Z', updated_at: '2026-08-16T12:01:00Z',
  }])
  const released = {
    ...versions[0], release_status: 'released' as const, release_notes: 'Approved August scope.',
    released_at: '2026-08-16T12:05:00Z', released_by_id: 'user-1',
    summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  }
  const release = vi.spyOn(api, 'releaseProjectVersion').mockResolvedValue(released)
  const withdraw = vi.spyOn(api, 'withdrawProjectVersionRelease').mockResolvedValue({
    ...released, release_status: 'withdrawn',
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease canRestore currentUserId="user-1" projectUsers={[]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: /Inspect V2/ }))
  expect(await screen.findByText('1 review is approved. This version is ready to publish.')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Publish release' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Release notes' }), { target: { value: 'Approved August scope.' } })
  fireEvent.click(screen.getByRole('button', { name: 'Publish release' }))
  await waitFor(() => expect(release).toHaveBeenCalledWith('project-1', 'version-2', 'Approved August scope.'))
  expect(await screen.findByText('Published release')).toBeVisible()
  expect(screen.getByText('Approved August scope.')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Withdraw release' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Withdrawal reason' }), { target: { value: 'Superseded by an urgent correction.' } })
  fireEvent.click(screen.getByRole('button', { name: 'Withdraw release' }))
  await waitFor(() => expect(withdraw).toHaveBeenCalledWith('project-1', 'version-2', 'Superseded by an urgent correction.'))
  expect(await screen.findByText('Release withdrawn')).toBeVisible()
})

it('compares any two immutable project versions without creating another checkpoint', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  vi.spyOn(api, 'projectVersion').mockResolvedValue({
    ...versions[0], summary: { added: 0, updated: 1, removed: 0, total: 1 }, sections: [],
  })
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValue([])
  const compare = vi.spyOn(api, 'compareProjectVersions').mockResolvedValue({
    from_version: { id: 'version-1', sequence: 1, label: 'Initial layout' },
    to_version: { id: 'version-2', sequence: 2, label: 'Version 2' },
    summary: { added: 0, updated: 1, removed: 0, total: 1 },
    sections: [{
      section: 'canvas_nodes', label: 'Canvas elements', added: [], removed: [],
      updated: [{ id: 'node-1', label: 'Design review', fields: ['x'] }],
    }],
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease={false} canRestore={false} currentUserId="user-1" projectUsers={[]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: /Inspect V2/ }))
  const baseline = await screen.findByRole('combobox', { name: 'Compare from version' })
  expect(baseline).toHaveValue('')
  expect(compare).not.toHaveBeenCalled()
  fireEvent.change(baseline, { target: { value: 'version-1' } })
  await waitFor(() => expect(compare).toHaveBeenCalledWith('project-1', 'version-1', 'version-2'))
  expect(await screen.findByText('Initial layout', { selector: '.project-version-compare__pair small' })).toBeVisible()
  fireEvent.click(screen.getByText('Inspect comparison changes'))
  expect(screen.getByText('Design review')).toBeVisible()
  expect(screen.getByText('x')).toBeVisible()
})

it('opens My approvals and inspects an exact version outside the loaded history page', async () => {
  const exactVersion: ProjectVersionDetail = {
    ...versions[1], id: 'version-42', sequence: 42, label: 'External approval version', is_latest: false,
    summary: { added: 1, updated: 0, removed: 0, total: 1 }, sections: [],
  }
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  const projectVersion = vi.spyOn(api, 'projectVersion').mockResolvedValue(exactVersion)
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValue([])
  vi.mocked(api.myApprovals).mockResolvedValue({
    generated_at: '2026-08-28T12:00:00Z', counts: { total: 1, version_reviews: 1, change_proposals: 0 },
    items: [{
      kind: 'version_review', id: 'review-42', project: { id: 'project-1', name: 'Delivery', organization_id: 'org-1' },
      requested_by: { id: 'owner-1', display_name: 'Project Owner', email: 'owner@example.com' },
      created_at: '2026-08-28T12:00:00Z', updated_at: '2026-08-28T12:00:00Z',
      review: { id: 'review-42', project_id: 'project-1', version_id: exactVersion.id, goal_id: null, is_lead: false, status: 'pending', comment: '' },
      version: exactVersion,
    }],
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} target={{ tab: 'approvals' }} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease={false} canRestore={false} currentUserId="user-1" projectUsers={[]} onView={vi.fn()} onRestore={vi.fn()} />
  </QueryClientProvider>)

  const approvalsTab = await screen.findByRole('tab', { name: /My approvals 1/ })
  expect(approvalsTab).toHaveAttribute('aria-selected', 'true')
  fireEvent.click(await screen.findByRole('button', { name: 'Inspect version' }))
  await waitFor(() => expect(projectVersion).toHaveBeenCalledWith('project-1', 'version-42'))
  expect(await screen.findByRole('heading', { name: 'External approval version' })).toBeVisible()
})

it('requires an explicit confirmation before restoring a historical version', async () => {
  vi.spyOn(api, 'projectVersions').mockResolvedValue(versions)
  const restoredVersion = {
    ...versions[0], id: 'version-4', sequence: 4, label: 'Restored V1: Initial layout', is_latest: true,
    summary: { added: 0, updated: 1, removed: 0, total: 1 }, sections: [],
  }
  vi.spyOn(api, 'projectVersion').mockImplementation(async (_projectId, versionId) => ({
    ...(versionId === restoredVersion.id ? restoredVersion : versions.find((version) => version.id === versionId)!),
    summary: { added: 0, updated: 0, removed: 0, total: 0 }, sections: [],
  }))
  vi.spyOn(api, 'projectVersionReviews').mockResolvedValue([])
  const onRestore = vi.fn().mockResolvedValue({
    target_version_id: 'version-1', safety_version_id: 'version-3', board_ids: ['board-1'], restored_version: restoredVersion,
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}>
    <ProjectVersionsPanel projectId="project-1" open pinned={false} width={430} onClose={vi.fn()} onPinnedChange={vi.fn()} onWidthChange={vi.fn()} onWidthCommit={vi.fn()} canRename canManageReviews canRelease canRestore currentUserId="user-1" projectUsers={[]} onView={vi.fn()} onRestore={onRestore} />
  </QueryClientProvider>)

  fireEvent.click(await screen.findByRole('button', { name: /Inspect V1: Initial layout/ }))
  const restoreButton = await screen.findByRole('button', { name: 'Restore as current' })
  fireEvent.click(restoreButton)
  expect(screen.getByRole('alertdialog', { name: /Restore V1 as the current project/ })).toHaveFocus()
  expect(onRestore).not.toHaveBeenCalled()

  fireEvent.keyDown(window, { key: 'Escape' })
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  expect(restoreButton).toHaveFocus()

  fireEvent.click(restoreButton)
  fireEvent.click(screen.getByRole('button', { name: 'Restore V1' }))
  await waitFor(() => expect(onRestore).toHaveBeenCalledWith('version-1'))
})
