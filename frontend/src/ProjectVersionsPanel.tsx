import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type ProjectVersionRestoreResult, type ProjectVersionSummary, type ReadinessFinding, type ReadinessRemediationItemInput, type ReadinessRemediationResult } from './api'
import { PanePinButton, PaneResizeHandle } from './PaneResizeHandle'
import { MyApprovalsQueue } from './MyApprovalsQueue'
import { SignoffMatrix } from './SignoffMatrix'
import type { ProjectUser } from './types'
import type { GovernanceDestination } from './types'
import { versionGovernanceApi } from './versionGovernanceApi'

interface Props {
  projectId: string
  open: boolean
  pinned: boolean
  width: number
  onClose: () => void
  onPinnedChange: (pinned: boolean) => void
  onWidthChange: (width: number) => void
  onWidthCommit: (width: number) => void
  canRename: boolean
  canManageReviews: boolean
  canRelease: boolean
  canRestore: boolean
  currentUserId: string
  projectUsers: ProjectUser[]
  onView: (version: ProjectVersionSummary) => void
  onRestore: (versionId: string) => Promise<ProjectVersionRestoreResult>
  onOpenReadinessSource?: (finding: ReadinessFinding) => void
  onOpenProgrammePlan?: (result: ReadinessRemediationResult) => void
  target?: GovernanceDestination | null
}

const formatDate = (value: string) => new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'short',
}).format(new Date(value))

const fieldLabel = (value: string) => value.replaceAll('_', ' ')

type PanelTab = 'versions' | 'dossier' | 'approvals' | 'signoffs'
type VersionView = 'history' | 'detail'
type DossierView = 'summary' | 'check' | 'plan' | 'success'

const isoDate = (date: Date) => {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

const addCalendarDays = (value: string, days: number) => {
  const date = new Date(`${value}T12:00:00`)
  date.setDate(date.getDate() + days)
  return isoDate(date)
}

function ReadinessCheckDetail({ projectId, checkKey, checkLabel, onBack, onPlan, onOpenSource, canPlan }: {
  projectId: string
  checkKey: string
  checkLabel: string
  onBack: () => void
  onPlan: (findings: ReadinessFinding[], separate: boolean) => void
  onOpenSource?: (finding: ReadinessFinding) => void
  canPlan: boolean
}) {
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | 'open' | 'in_plan'>('all')
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [separate, setSeparate] = useState(false)
  const query = useQuery({
    queryKey: ['project-readiness-check', projectId, checkKey],
    queryFn: () => api.projectReadinessCheck(projectId, checkKey),
  })
  const findings = query.data?.findings || []
  useEffect(() => {
    setSelectedIds(new Set(findings.filter((finding) => !finding.in_plan).map((finding) => finding.id)))
  }, [query.dataUpdatedAt])
  const visible = findings.filter((finding) => {
    if (statusFilter !== 'all' && finding.status !== statusFilter) return false
    const haystack = `${finding.title} ${finding.detail} ${finding.group.label} ${finding.missing_fields.join(' ')}`.toLowerCase()
    return haystack.includes(search.trim().toLowerCase())
  })
  const groups = Array.from(new Set(visible.map((finding) => finding.group.id))).map((id) => ({
    id,
    label: visible.find((finding) => finding.group.id === id)?.group.label || 'Other findings',
    findings: visible.filter((finding) => finding.group.id === id),
  }))
  const selected = findings.filter((finding) => selectedIds.has(finding.id))
  const toggle = (id: string) => setSelectedIds((current) => {
    const next = new Set(current)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  })
  return <section className="project-readiness-detail" aria-labelledby="project-readiness-detail-title">
    <div className="project-version-detail__navigation"><button type="button" onClick={onBack}>← Readiness checks</button><span>{findings.length} findings</span></div>
    <header className="project-panel-intro"><div><span>Readiness evidence</span><h3 id="project-readiness-detail-title">{checkLabel}</h3></div><p>Review the exact evidence gaps, open their source, then select the work to add to a programme plan.</p></header>
    {query.isLoading && <div className="project-versions-panel__state">Locating readiness evidence…</div>}
    {query.isError && <div className="project-versions-panel__state project-versions-panel__state--error">The evidence could not be loaded. <button type="button" onClick={() => void query.refetch()}>Retry</button></div>}
    {!query.isLoading && !query.isError && <>
      <div className="project-readiness-detail__filters">
        <label><span>Find an issue</span><input type="search" value={search} placeholder="Search evidence…" onChange={(event) => setSearch(event.target.value)} /></label>
        <label><span>Status</span><select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as typeof statusFilter)}><option value="all">All findings</option><option value="open">Not planned</option><option value="in_plan">In plan</option></select></label>
      </div>
      {!visible.length && <div className="project-versions-panel__empty"><strong>No matching findings</strong><span>Clear the search or change the status filter.</span></div>}
      <div className="project-readiness-groups">{groups.map((group) => {
        const selectable = group.findings.filter((finding) => !finding.in_plan)
        const allSelected = selectable.length > 0 && selectable.every((finding) => selectedIds.has(finding.id))
        return <section key={group.id} className="project-readiness-group">
          <header><div><span>Evidence group</span><h4>{group.label}</h4></div><button type="button" disabled={!selectable.length} onClick={() => setSelectedIds((current) => {
            const next = new Set(current)
            selectable.forEach((finding) => allSelected ? next.delete(finding.id) : next.add(finding.id))
            return next
          })}>{allSelected ? 'Clear group' : 'Select group'}</button></header>
          {group.findings.map((finding) => <article key={finding.id} className={`project-readiness-finding${finding.in_plan ? ' project-readiness-finding--planned' : ''}`}>
            <label className="project-readiness-finding__select"><input type="checkbox" checked={selectedIds.has(finding.id)} disabled={finding.in_plan} onChange={() => toggle(finding.id)} /><span className="sr-only">Select {finding.title}</span></label>
            <div><header><strong>{finding.title}</strong><span>{finding.in_plan ? 'In plan' : `Missing ${finding.missing_fields.length}`}</span></header><p>{finding.detail}</p><small>{finding.missing_fields.map(fieldLabel).join(' · ')}</small></div>
            {onOpenSource && finding.source.board_id && <button className="project-readiness-finding__source" type="button" onClick={() => onOpenSource(finding)}>Open source</button>}
          </article>)}
        </section>
      })}</div>
      <footer className="project-readiness-detail__footer">
        <label><input type="checkbox" checked={separate} onChange={(event) => setSeparate(event.target.checked)} />Create one activity per finding</label>
        <div><span>{canPlan ? `${selected.length} selected` : 'Project edit access is required to add plan work.'}</span><button type="button" className="primary" disabled={!selected.length || !canPlan} onClick={() => onPlan(selected, separate)}>Add selected to plan</button></div>
      </footer>
    </>}
  </section>
}

function ReadinessPlanReview({ projectId, findings, separate, projectUsers, onBack, onSuccess }: {
  projectId: string
  findings: ReadinessFinding[]
  separate: boolean
  projectUsers: ProjectUser[]
  onBack: () => void
  onSuccess: (result: ReadinessRemediationResult) => void
}) {
  const targetsQuery = useQuery({ queryKey: ['project-remediation-targets', projectId], queryFn: () => api.projectRemediationTargets(projectId) })
  const [timelineId, setTimelineId] = useState('')
  const [laneId, setLaneId] = useState('')
  const [batchResponsible, setBatchResponsible] = useState('')
  const [batchAccountable, setBatchAccountable] = useState('')
  const [items, setItems] = useState<ReadinessRemediationItemInput[]>([])
  const [preview, setPreview] = useState<ReadinessRemediationResult | null>(null)
  const clientRequestId = useRef(crypto.randomUUID())
  const timelines = targetsQuery.data?.timelines || []
  const timeline = timelines.find((item) => item.id === timelineId)

  useEffect(() => {
    if (!timelineId && timelines.length) setTimelineId(timelines[0].id)
  }, [timelineId, timelines])
  useEffect(() => {
    if (!timeline) return
    const today = isoDate(new Date())
    const start = timeline.range_start && timeline.range_start > today ? timeline.range_start : today
    const grouped = separate
      ? findings.map((finding) => [finding])
      : Array.from(new Set(findings.map((finding) => finding.group.id))).map((groupId) => findings.filter((finding) => finding.group.id === groupId))
    setItems(grouped.map((group) => {
      const responsible = group.map((finding) => finding.suggested_responsible_user_id).filter(Boolean)
      const accountable = group.map((finding) => finding.suggested_accountable_user_id).filter(Boolean)
      const oneResponsible = responsible.length && responsible.every((id) => id === responsible[0]) ? responsible[0]! : ''
      const oneAccountable = accountable.length && accountable.every((id) => id === accountable[0]) ? accountable[0]! : ''
      return {
        findingIds: group.map((finding) => finding.id),
        title: group.length === 1 ? group[0].suggested_title : `Resolve readiness gaps — ${group[0].group.label}`,
        description: group.map((finding) => `${finding.title}: ${finding.suggested_description}`).join('\n\n'),
        responsibleUserId: oneResponsible,
        accountableUserId: oneAccountable,
        startDate: start,
        finishDate: addCalendarDays(start, 9),
      }
    }))
    setLaneId(timeline.lanes.find((lane) => lane.label.toLowerCase() === 'readiness remediation')?.id || '')
    setPreview(null)
  }, [findings, separate, timeline?.id])

  const payload = (dryRun: boolean) => ({ clientRequestId: clientRequestId.current, dryRun, timelineId, baseRevision: timeline!.revision, laneId: laneId || null, items })
  const mutation = useMutation({
    mutationFn: (dryRun: boolean) => api.projectReadinessRemediationPlan(projectId, payload(dryRun)),
    onSuccess: (result) => result.dryRun ? setPreview(result) : onSuccess(result),
  })
  const valid = Boolean(timeline && items.length && items.every((item) => item.title.trim() && item.responsibleUserId && item.accountableUserId && item.startDate && item.finishDate >= item.startDate))
  const updateItem = (index: number, patch: Partial<ReadinessRemediationItemInput>) => {
    setItems((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item))
    setPreview(null)
  }
  const userOptions = <>{projectUsers.map((member) => <option key={member.user_id} value={member.user_id}>{member.display_name}</option>)}</>
  return <section className="project-remediation-review" aria-labelledby="project-remediation-title">
    <div className="project-version-detail__navigation"><button type="button" onClick={onBack}>← Findings</button><span>{items.length} plan activities</span></div>
    <header className="project-panel-intro"><div><span>Programme plan</span><h3 id="project-remediation-title">Review remediation work</h3></div><p>Dates default to a parallel 10-calendar-day window. Confirm the plan, lane, Responsible, and Accountable before applying.</p></header>
    {targetsQuery.isLoading && <div className="project-versions-panel__state">Loading programme plans…</div>}
    {targetsQuery.isError && <div className="project-versions-panel__state project-versions-panel__state--error">Programme plans could not be loaded.</div>}
    {!targetsQuery.isLoading && !timelines.length && <div className="project-versions-panel__empty"><strong>No programme plan available</strong><span>Create a timeline in the project first, then return here to schedule the remediation work.</span></div>}
    {timeline && <>
      <section className="project-remediation-target">
        <label>Programme plan<select value={timelineId} onChange={(event) => { setTimelineId(event.target.value); setPreview(null) }}>{timelines.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>Lane<select value={laneId} onChange={(event) => { setLaneId(event.target.value); setPreview(null) }}><option value="">Readiness remediation (create if needed)</option>{timeline.lanes.map((lane) => <option key={lane.id} value={lane.id}>{lane.label}</option>)}</select></label>
      </section>
      <section className="project-remediation-batch" aria-label="Apply assignments to every activity">
        <strong>Set across all activities</strong>
        <label>Responsible<select value={batchResponsible} onChange={(event) => { const value = event.target.value; setBatchResponsible(value); if (value) setItems((current) => current.map((item) => ({ ...item, responsibleUserId: value }))); setPreview(null) }}><option value="">Choose a person</option>{userOptions}</select></label>
        <label>Accountable<select value={batchAccountable} onChange={(event) => { const value = event.target.value; setBatchAccountable(value); if (value) setItems((current) => current.map((item) => ({ ...item, accountableUserId: value }))); setPreview(null) }}><option value="">Choose a person</option>{userOptions}</select></label>
      </section>
      <div className="project-remediation-items">{items.map((item, index) => <article key={item.findingIds.join(':')}>
        <header><span>Activity {index + 1}</span><b>{item.findingIds.length} {item.findingIds.length === 1 ? 'finding' : 'findings'}</b></header>
        <label>Activity title<input value={item.title} maxLength={300} onChange={(event) => updateItem(index, { title: event.target.value })} /></label>
        <label>Description<textarea value={item.description} onChange={(event) => updateItem(index, { description: event.target.value })} /></label>
        <div className="project-remediation-items__raci"><label>Responsible<select value={item.responsibleUserId} onChange={(event) => updateItem(index, { responsibleUserId: event.target.value })}><option value="">Required</option>{userOptions}</select></label><label>Accountable<select value={item.accountableUserId} onChange={(event) => updateItem(index, { accountableUserId: event.target.value })}><option value="">Required</option>{userOptions}</select></label></div>
        <div className="project-remediation-items__dates"><label>Start<input type="date" value={item.startDate} onChange={(event) => updateItem(index, { startDate: event.target.value })} /></label><label>Finish<input type="date" min={item.startDate} value={item.finishDate} onChange={(event) => updateItem(index, { finishDate: event.target.value })} /></label></div>
        {timeline.lanes.length > 0 && <label>Activity lane<select value={item.laneId || ''} onChange={(event) => updateItem(index, { laneId: event.target.value || null })}><option value="">Use selected lane</option>{timeline.lanes.map((lane) => <option key={lane.id} value={lane.id}>{lane.label}</option>)}</select></label>}
      </article>)}</div>
      {preview && <section className="project-remediation-preview" aria-live="polite"><strong>Ready to add to {timeline.name}</strong><p>{preview.summary.activities} activities cover {preview.summary.findings} readiness findings. {preview.lane.willCreate ? 'A Readiness remediation lane will be created.' : `They will use ${preview.lane.label}.`}</p>{preview.warnings.map((warning) => <p key={warning}>⚠ {warning}</p>)}</section>}
      {mutation.isError && <p className="project-remediation-error" role="alert">{mutation.error instanceof Error ? mutation.error.message : 'The remediation plan could not be updated.'}</p>}
      <footer className="project-remediation-review__footer"><span>{valid ? 'Required ownership and dates are complete.' : 'Add Responsible and Accountable people to every activity.'}</span>{preview ? <button className="primary" type="button" disabled={!valid || mutation.isPending} onClick={() => mutation.mutate(false)}>{mutation.isPending ? 'Adding…' : 'Add to programme plan'}</button> : <button className="primary" type="button" disabled={!valid || mutation.isPending} onClick={() => mutation.mutate(true)}>{mutation.isPending ? 'Checking…' : 'Review plan impact'}</button>}</footer>
    </>}
  </section>
}

function DossierSection({ title, description, count, children }: { title: string; description: string; count: number; children: ReactNode }) {
  return <details className="project-dossier-section">
    <summary>
      <span><strong>{title}</strong><small>{description}</small></span>
      <b>{count}</b>
    </summary>
    <div>{children}</div>
  </details>
}

function DossierItem({ title, meta, tone = '' }: { title: string; meta: string; tone?: 'ready' | 'attention' | '' }) {
  return <article className={tone ? `project-dossier-item project-dossier-item--${tone}` : 'project-dossier-item'}>
    <strong>{title}</strong>
    <span>{meta}</span>
  </article>
}

export function ProjectVersionsPanel({ projectId, open, pinned, width, onClose, onPinnedChange, onWidthChange, onWidthCommit, canRename, canManageReviews, canRelease, canRestore, currentUserId, projectUsers, onView, onRestore, onOpenReadinessSource, onOpenProgrammePlan, target }: Props) {
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState<PanelTab>('versions')
  const [versionType, setVersionType] = useState('')
  const [versionSearchOpen, setVersionSearchOpen] = useState(false)
  const [versionSearch, setVersionSearch] = useState('')
  const [debouncedVersionSearch, setDebouncedVersionSearch] = useState('')
  const [versionView, setVersionView] = useState<VersionView>('history')
  const [dossierView, setDossierView] = useState<DossierView>('summary')
  const [selectedCheckKey, setSelectedCheckKey] = useState('')
  const [planFindings, setPlanFindings] = useState<ReadinessFinding[]>([])
  const [planSeparate, setPlanSeparate] = useState(false)
  const [remediationResult, setRemediationResult] = useState<ReadinessRemediationResult | null>(null)
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null)
  const [renaming, setRenaming] = useState(false)
  const [renameValue, setRenameValue] = useState('')
  const [reviewerIds, setReviewerIds] = useState<string[]>([])
  const [leadReviewer, setLeadReviewer] = useState(false)
  const [changesComment, setChangesComment] = useState('')
  const [confirmingRestore, setConfirmingRestore] = useState(false)
  const [compareVersionId, setCompareVersionId] = useState('')
  const [releaseAction, setReleaseAction] = useState<'release' | 'withdraw' | null>(null)
  const [releaseNotes, setReleaseNotes] = useState('')
  const [withdrawReason, setWithdrawReason] = useState('')
  const restoreDialogRef = useRef<HTMLDivElement>(null)
  const restoreButtonRef = useRef<HTMLButtonElement>(null)
  const governanceRef = useRef<HTMLElement>(null)
  const currentUserDecisionRef = useRef<HTMLDivElement>(null)
  const versionsQuery = useQuery({
    queryKey: ['project-versions', projectId],
    queryFn: () => api.projectVersions(projectId),
    enabled: open,
  })
  const readinessQuery = useQuery({
    queryKey: ['project-governance-readiness', projectId],
    queryFn: () => api.projectGovernanceReadiness(projectId),
    enabled: open,
  })
  const approvalsQuery = useQuery({
    queryKey: ['my-approvals', projectId],
    queryFn: () => api.myApprovals(projectId),
    enabled: open,
  })
  const versions = versionsQuery.data || []
  const indexedSubjectCount = new Set(versions.flatMap((version) => (version.changed_subjects || []).map((subject) => `${subject.type}:${subject.subject_id}`))).size
  const useServerVersionFilter = versions.length >= 200 || indexedSubjectCount > 200
  useEffect(() => { const timer = window.setTimeout(() => setDebouncedVersionSearch(versionSearch), 250); return () => window.clearTimeout(timer) }, [versionSearch])
  const filteredVersionsQuery = useInfiniteQuery({
    queryKey: ['project-versions-filtered', projectId, versionType, debouncedVersionSearch],
    initialPageParam: '',
    queryFn: ({ pageParam }) => versionGovernanceApi.searchVersions(projectId, { type: versionType, query: debouncedVersionSearch, cursor: String(pageParam || ''), limit: 50 }),
    getNextPageParam: (page) => page.next_cursor || undefined,
    enabled: open && useServerVersionFilter && Boolean(versionType || debouncedVersionSearch),
  })
  const visibleVersions = useServerVersionFilter && (versionType || debouncedVersionSearch)
    ? filteredVersionsQuery.data?.pages.flatMap((page) => page.items) || []
    : versions.filter((version) => {
      const subjects = version.changed_subjects || []
      if (versionType && !subjects.some((subject) => subject.type === versionType)) return false
      const needle = versionSearch.trim().toLocaleLowerCase()
      return !needle || [version.label, `v${version.sequence}`, version.created_by.display_name, version.created_by.email, ...subjects.flatMap((subject) => [subject.name, subject.type])].some((value) => value.toLocaleLowerCase().includes(needle))
    })
  const signoffOverviewQuery = useQuery({ queryKey: ['signoff-matrix', projectId, ''], queryFn: () => versionGovernanceApi.matrix(projectId), enabled: open })
  const driftedSubjects = new Set((signoffOverviewQuery.data?.items || []).filter((item) => item.drift).map((item) => `${item.type}:${item.subject_id}`))

  useEffect(() => {
    if (!open || !versions.length) return
    if (!selectedVersionId || (versionView === 'history' && !versions.some((version) => version.id === selectedVersionId))) {
      setSelectedVersionId(versions[0].id)
    }
  }, [open, selectedVersionId, versionView, versions])

  useEffect(() => {
    if (!open || !target) return
    setActiveTab(target.tab)
    if (target.versionId) {
      setSelectedVersionId(target.versionId)
      setVersionView('detail')
    } else if (target.tab === 'versions') setVersionView('history')
    else if (target.tab === 'dossier') setDossierView('summary')
  }, [open, target])

  const detailQuery = useQuery({
    queryKey: ['project-version', projectId, selectedVersionId],
    queryFn: () => api.projectVersion(projectId, selectedVersionId!),
    enabled: open && activeTab === 'versions' && versionView === 'detail' && Boolean(selectedVersionId),
  })
  const reviewsQuery = useQuery({
    queryKey: ['project-version-reviews', projectId, selectedVersionId],
    queryFn: () => api.projectVersionReviews(projectId, selectedVersionId!),
    enabled: open && activeTab === 'versions' && versionView === 'detail' && Boolean(selectedVersionId),
  })
  const comparisonQuery = useQuery({
    queryKey: ['project-version-comparison', projectId, compareVersionId, selectedVersionId],
    queryFn: () => api.compareProjectVersions(projectId, compareVersionId, selectedVersionId!),
    enabled: open && activeTab === 'versions' && versionView === 'detail' && Boolean(selectedVersionId && compareVersionId && compareVersionId !== selectedVersionId),
  })
  const renameMutation = useMutation({
    mutationFn: ({ versionId, label }: { versionId: string; label: string }) => api.renameProjectVersion(projectId, versionId, label),
    onSuccess: async (updated) => {
      queryClient.setQueryData(['project-version', projectId, updated.id], updated)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
      setRenaming(false)
    },
  })
  const requestReviewMutation = useMutation({
    mutationFn: ({ nextReviewerIds, isLead }: { nextReviewerIds: string[]; isLead: boolean }) => Promise.all(nextReviewerIds.map((reviewerId, index) => api.requestProjectVersionReview(projectId, selectedVersionId!, reviewerId, '', isLead && index === 0))),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-version-reviews', projectId, selectedVersionId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
      setReviewerIds([])
      setLeadReviewer(false)
    },
  })
  const decideReviewMutation = useMutation({
    mutationFn: ({ reviewId, status, comment }: { reviewId: string; status: 'approved' | 'changes_requested'; comment: string }) => api.decideProjectVersionReview(projectId, selectedVersionId!, reviewId, status, comment),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-version-reviews', projectId, selectedVersionId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
      setChangesComment('')
    },
  })
  const releaseMutation = useMutation({
    mutationFn: () => api.releaseProjectVersion(projectId, selectedVersionId!, releaseNotes.trim()),
    onSuccess: async (updated) => {
      queryClient.setQueryData(['project-version', projectId, updated.id], updated)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
      setReleaseAction(null)
    },
  })
  const withdrawReleaseMutation = useMutation({
    mutationFn: () => api.withdrawProjectVersionRelease(projectId, selectedVersionId!, withdrawReason.trim()),
    onSuccess: async (updated) => {
      queryClient.setQueryData(['project-version', projectId, updated.id], updated)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
      setReleaseAction(null)
      setWithdrawReason('')
    },
  })
  const restoreMutation = useMutation({
    mutationFn: (versionId: string) => onRestore(versionId),
    onSuccess: async (result) => {
      setConfirmingRestore(false)
      setSelectedVersionId(result.restored_version.id)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
    },
  })

  useEffect(() => {
    setRenaming(false)
    setConfirmingRestore(false)
    setCompareVersionId('')
    setReleaseAction(null)
    setReleaseNotes('')
    setWithdrawReason('')
    setLeadReviewer(false)
    renameMutation.reset()
    restoreMutation.reset()
    releaseMutation.reset()
    withdrawReleaseMutation.reset()
  }, [selectedVersionId])

  useEffect(() => {
    if (!confirmingRestore) return
    restoreDialogRef.current?.focus()
  }, [confirmingRestore])

  useEffect(() => {
    if (!open) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || document.querySelector('.project-version-preview')) return
      if (confirmingRestore) {
        setConfirmingRestore(false)
        restoreButtonRef.current?.focus()
        return
      }
      if (activeTab === 'versions' && versionView === 'detail') {
        setVersionView('history')
        return
      }
      if (activeTab === 'dossier' && dossierView !== 'summary') {
        setDossierView(dossierView === 'plan' ? 'check' : 'summary')
        return
      }
      onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [activeTab, confirmingRestore, dossierView, onClose, open, versionView])

  if (!open) return null
  const detail = detailQuery.data
  const reviews = reviewsQuery.data || []
  const currentUserPendingReview = detail?.release_status !== 'released'
    ? reviews.find((review) => review.reviewer.id === currentUserId && review.status === 'pending')
    : undefined
  const approvalBadge = !reviewsQuery.isLoading && !reviewsQuery.isError
    ? currentUserPendingReview
      ? 'Awaiting your approval'
      : !reviews.length
        ? 'No sign-off'
        : null
    : null
  const availableReviewers = projectUsers.filter((member) => !reviews.some((review) => review.reviewer.id === member.user_id))
  const releaseReady = reviews.length > 0 && reviews.every((review) => review.status === 'approved')
  const releasePolicy = reviewsQuery.isLoading
    ? 'Checking review evidence…'
    : reviewsQuery.isError
      ? 'Review evidence could not be checked.'
      : !reviews.length
        ? 'Request at least one review before publishing.'
        : releaseReady
          ? `${reviews.length} ${reviews.length === 1 ? 'review is' : 'reviews are'} approved. This version is ready to publish.`
          : 'Every assigned reviewer must approve before publishing.'

  const readiness = readinessQuery.data
  const readyChecks = readiness?.checks.filter((check) => check.status === 'ready').length || 0
  const readinessMessage = readiness?.status === 'ready'
    ? 'This project has the evidence and controls needed for governed agent work.'
    : readiness?.status === 'controlled'
      ? 'Core controls are in place. Resolve the remaining evidence gaps before broader delegation.'
      : 'Important context, ownership, or approval evidence is still missing.'
  const openCurrentUserDecision = () => {
    governanceRef.current?.scrollIntoView({
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      block: 'start',
    })
    window.requestAnimationFrame(() => currentUserDecisionRef.current?.focus({ preventScroll: true }))
  }

  return <aside id="project-versions-panel" className="project-versions-panel" aria-label="Project version history" style={{ width }}>
    <PaneResizeHandle edge="left" label="Versions pane" width={width} defaultWidth={500} minWidth={380} maxWidth={860} onResize={onWidthChange} onResizeEnd={onWidthCommit} />
    <header>
      <div><span>Project governance</span><h2>Versions &amp; dossier</h2></div>
      <div className="pane-header-actions"><PanePinButton pinned={pinned} label="Versions pane" onChange={onPinnedChange} /><button type="button" aria-label="Close version history" onClick={onClose}>×</button></div>
    </header>

    <nav className="project-versions-tabs" role="tablist" aria-label="Versions and dossier views">
      <button id="project-versions-tab" type="button" role="tab" aria-selected={activeTab === 'versions'} aria-controls="project-versions-view" onClick={() => setActiveTab('versions')}>
        <span>Versions</span><b>{versionsQuery.isLoading ? '…' : versions.length}</b>
      </button>
      <button id="project-dossier-tab" type="button" role="tab" aria-selected={activeTab === 'dossier'} aria-controls="project-dossier-view" onClick={() => setActiveTab('dossier')}>
        <span>Dossier</span><b>{readiness ? `${readiness.score}%` : '…'}</b>
      </button>
      <button id="project-approvals-tab" type="button" role="tab" aria-selected={activeTab === 'approvals'} aria-controls="project-approvals-view" onClick={() => setActiveTab('approvals')}>
        <span>My approvals</span><b>{approvalsQuery.isLoading ? '…' : approvalsQuery.data?.counts.total || 0}</b>
      </button>
      <button id="project-signoffs-tab" type="button" role="tab" aria-selected={activeTab === 'signoffs'} aria-controls="project-signoffs-view" onClick={() => setActiveTab('signoffs')}>
        <span>Sign-offs</span><b>{signoffOverviewQuery.isLoading ? '…' : signoffOverviewQuery.data?.counts.drift ? `⚑ ${signoffOverviewQuery.data.counts.drift}` : signoffOverviewQuery.data?.counts.total || 0}</b>
      </button>
    </nav>

    {activeTab === 'signoffs' && <div id="project-signoffs-view" role="tabpanel" aria-labelledby="project-signoffs-tab"><SignoffMatrix projectId={projectId} users={projectUsers} currentUserId={currentUserId} canManage={canManageReviews} /></div>}

    {activeTab === 'approvals' && <div id="project-approvals-view" className="project-approvals-view" role="tabpanel" aria-labelledby="project-approvals-tab">
      <header className="project-panel-intro"><div><span>Your decision queue</span><h3>My approvals</h3></div><p>Review assigned versions and governed changes that you are authorised to decide for this project.</p></header>
      {approvalsQuery.isLoading && <div className="project-versions-panel__state">Loading your approvals…</div>}
      {approvalsQuery.isError && <div className="project-versions-panel__state project-versions-panel__state--error">Your approvals could not be loaded. <button type="button" onClick={() => void approvalsQuery.refetch()}>Retry</button></div>}
      {approvalsQuery.data && <MyApprovalsQueue items={approvalsQuery.data.items} onInspectVersion={(approval) => {
        setSelectedVersionId(approval.version.id)
        setVersionView('detail')
        setActiveTab('versions')
      }} />}
    </div>}

    {activeTab === 'dossier' && dossierView === 'check' && selectedCheckKey && <ReadinessCheckDetail
      projectId={projectId}
      checkKey={selectedCheckKey}
      checkLabel={readiness?.checks.find((check) => check.key === selectedCheckKey)?.label || 'Readiness findings'}
      onBack={() => setDossierView('summary')}
      canPlan={canRename}
      onOpenSource={onOpenReadinessSource}
      onPlan={(findings, separate) => { setPlanFindings(findings); setPlanSeparate(separate); setDossierView('plan') }}
    />}

    {activeTab === 'dossier' && dossierView === 'plan' && <ReadinessPlanReview
      projectId={projectId}
      findings={planFindings}
      separate={planSeparate}
      projectUsers={projectUsers}
      onBack={() => setDossierView('check')}
      onSuccess={async (result) => {
        setRemediationResult(result)
        setDossierView('success')
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['project-readiness-check', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['project-remediation-targets', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['timeline-tasks', result.timelineId] }),
        ])
      }}
    />}

    {activeTab === 'dossier' && dossierView === 'success' && remediationResult && <section className="project-remediation-success" aria-labelledby="project-remediation-success-title">
      <div className="project-version-detail__navigation"><button type="button" onClick={() => setDossierView('summary')}>← Project dossier</button><span>In plan</span></div>
      <div className="project-remediation-success__mark" aria-hidden="true">✓</div>
      <span>Readiness remediation planned</span>
      <h3 id="project-remediation-success-title">{remediationResult.summary.activities} {remediationResult.summary.activities === 1 ? 'activity is' : 'activities are'} now in the programme plan</h3>
      <p>{remediationResult.summary.findings} readiness {remediationResult.summary.findings === 1 ? 'finding is' : 'findings are'} linked to accountable delivery work. The dossier remains live and will update as source evidence is completed.</p>
      <div><button type="button" onClick={() => { setDossierView('check'); setRemediationResult(null) }}>Review findings</button>{onOpenProgrammePlan && <button type="button" className="primary" onClick={() => onOpenProgrammePlan(remediationResult)}>Open programme plan</button>}</div>
    </section>}

    {activeTab === 'dossier' && dossierView === 'summary' && <div id="project-dossier-view" className="project-dossier-view" role="tabpanel" aria-labelledby="project-dossier-tab">
      <header className="project-panel-intro">
        <div><span>Live project evidence</span><h3>Project dossier</h3></div>
        <p>Review the current project’s context, controls, delivery evidence, governed changes, and audit history.</p>
      </header>
      {readinessQuery.isLoading && <div className="project-versions-panel__state">Calculating project readiness…</div>}
      {readinessQuery.isError && <div className="project-versions-panel__state project-versions-panel__state--error">The project dossier could not be loaded. <button type="button" onClick={() => void readinessQuery.refetch()}>Retry</button></div>}
      {readiness && <>
        <section className={`project-readiness-score project-readiness-score--${readiness.status}`} aria-label="Project agent readiness">
          <header>
            <div><span>Agent readiness</span><strong>{readiness.score}%</strong></div>
            <b>{readiness.status.replace('_', ' ')}</b>
          </header>
          <p>{readinessMessage}</p>
          <div className="project-readiness-score__bar" role="progressbar" aria-label="Agent readiness score" aria-valuemin={0} aria-valuemax={100} aria-valuenow={readiness.score}><i style={{ width: `${readiness.score}%` }} /></div>
          <dl>
            <div><dt>Versions</dt><dd>{readiness.counts.versions}</dd></div>
            <div><dt>Documents</dt><dd>{readiness.counts.documents}</dd></div>
            <div><dt>Reviews</dt><dd>{readiness.counts.reviews}</dd></div>
            <div><dt>Releases</dt><dd>{readiness.counts.released_versions}</dd></div>
          </dl>
        </section>

        <section className="project-readiness" aria-labelledby="project-readiness-checks-title">
          <header><div><span>Readiness checks</span><h3 id="project-readiness-checks-title">What needs attention</h3></div><b>{readyChecks}/{readiness.checks.length} ready</b></header>
          <div>{[...readiness.checks].sort((left, right) => Number(left.status === 'ready') - Number(right.status === 'ready')).map((check) => check.drilldown_available ? <button type="button" key={check.key} className={`project-readiness__check project-readiness__check--${check.status} project-readiness__check--action`} onClick={() => { setSelectedCheckKey(check.key); setDossierView('check') }}>
            <header><span>{check.status === 'ready' ? 'Ready' : check.status === 'partial' ? 'Needs work' : check.status === 'blocked' ? 'Blocked' : 'Missing'}</span><b>{check.points}/{check.max_points}</b></header>
            <strong>{check.label}</strong>
            <p>{check.detail}</p>
            <footer><span>{check.finding_count} {check.finding_count === 1 ? 'finding' : 'findings'}{check.in_plan_count ? ` · ${check.in_plan_count} in plan` : ''}</span><i aria-hidden="true">›</i></footer>
          </button> : <article key={check.key} className={`project-readiness__check project-readiness__check--${check.status}`}>
            <header><span>{check.status === 'ready' ? 'Ready' : check.status === 'partial' ? 'Needs work' : check.status === 'blocked' ? 'Blocked' : 'Missing'}</span><b>{check.points}/{check.max_points}</b></header><strong>{check.label}</strong><p>{check.detail}</p>
          </article>)}</div>
        </section>

        <section className="project-dossier" aria-labelledby="project-dossier-evidence-title">
          <header><span>System of record</span><h3 id="project-dossier-evidence-title">Dossier evidence</h3><p>Open a category to inspect the evidence currently attached to this live project.</p></header>
          <DossierSection title="Documents" description="Briefs and supporting evidence" count={readiness.dossier.documents.length}>
            {readiness.dossier.documents.map((document) => <DossierItem key={document.id} title={document.title} meta={`Updated ${formatDate(document.updated_at)}`} />)}
            {!readiness.dossier.documents.length && <p className="project-dossier__empty">No dossier documents yet.</p>}
          </DossierSection>
          <DossierSection title="BPMN controls" description="Control design and testing evidence" count={readiness.dossier.controls.length}>
            {readiness.dossier.controls.map((control) => <DossierItem key={`${control.node_id}:${control.id}`} title={control.name} tone={control.evidence_complete ? 'ready' : 'attention'} meta={`${control.evidence_complete ? 'Evidence complete' : `Missing ${control.missing_fields.join(', ')}`} · ${control.testing_status.replaceAll('_', ' ')}`} />)}
            {!readiness.dossier.controls.length && <p className="project-dossier__empty">No governed BPMN controls yet.</p>}
          </DossierSection>
          <DossierSection title="Delivery tasks" description="Ownership, schedule, and completion evidence" count={readiness.dossier.tasks.length}>
            {readiness.dossier.tasks.map((task) => <DossierItem key={task.id} title={task.title} tone={task.evidence_complete ? 'ready' : 'attention'} meta={`${task.evidence_complete ? 'Owned, described, and scheduled' : `Missing ${task.missing_fields.join(', ')}`}${task.has_custom_evidence ? ' · Custom evidence attached' : ''}`} />)}
            {!readiness.dossier.tasks.length && <p className="project-dossier__empty">No delivery task evidence yet.</p>}
          </DossierSection>
          <DossierSection title="Sign-off alignment" description="Required approval coverage across item versions" count={(readiness.dossier.signoffs || []).length}>
            {(readiness.dossier.signoffs || []).map((item) => <DossierItem key={`${item.type}:${item.subject_id}`} title={item.name} tone={item.status === 'aligned' ? 'ready' : 'attention'} meta={`V${item.latest_sequence} · ${item.status.replaceAll('_', ' ')} · ${item.approved}/${item.required} required signers`} />)}
            {!(readiness.dossier.signoffs || []).length && <p className="project-dossier__empty">No item-level signer policies yet.</p>}
          </DossierSection>
          <DossierSection title="Governed changes" description="AI and MCP proposals" count={readiness.dossier.proposals.length}>
            {readiness.dossier.proposals.map((proposal) => <DossierItem key={proposal.id} title={proposal.summary} tone={proposal.status === 'approved' || proposal.status === 'applied' ? 'ready' : proposal.status === 'pending' ? 'attention' : ''} meta={`${proposal.operation.replaceAll('_', ' ')} · ${proposal.status.replaceAll('_', ' ')}`} />)}
            {!readiness.dossier.proposals.length && <p className="project-dossier__empty">No governed change proposals yet.</p>}
          </DossierSection>
          <DossierSection title="Automation runs" description="Recent governed agent execution" count={readiness.dossier.runs.length}>
            {readiness.dossier.runs.map((run) => <DossierItem key={run.id} title={run.title} tone={run.status === 'completed' ? 'ready' : run.status === 'failed' ? 'attention' : ''} meta={`${run.status.replaceAll('_', ' ')} · ${formatDate(run.created_at)}`} />)}
            {!readiness.dossier.runs.length && <p className="project-dossier__empty">No governed automation runs yet.</p>}
          </DossierSection>
          <DossierSection title="Audit trail" description="Latest governed project events" count={readiness.dossier.audit.length}>
            {readiness.dossier.audit.map((event) => <DossierItem key={event.id} title={event.event_type.replaceAll('.', ' · ').replaceAll('_', ' ')} meta={`${event.source} · ${formatDate(event.created_at)}`} />)}
            {!readiness.dossier.audit.length && <p className="project-dossier__empty">No governed audit events yet.</p>}
          </DossierSection>
        </section>
      </>}
    </div>}

    {activeTab === 'versions' && versionView === 'history' && <div id="project-versions-view" className="project-versions-history" role="tabpanel" aria-labelledby="project-versions-tab">
      <header className="project-panel-intro">
        <div><span>Immutable checkpoints</span><h3>Version history</h3></div>
        <p>Select a version to inspect its changes, compare it with another checkpoint, open its saved canvas, or restore it as current.</p>
      </header>
      <div className="project-version-filters">
        <label>Type<select aria-label="Filter versions by type" value={versionType} onChange={(event) => setVersionType(event.target.value)}><option value="">All types</option><option value="project">Project</option><option value="board">Boards</option><option value="bpmn">BPMN</option><option value="database">Databases</option><option value="timeline">Timelines</option><option value="document">Documents</option><option value="activity">Activities</option><option value="other">Other items</option></select></label>
        <button type="button" aria-label="Search versions" aria-expanded={versionSearchOpen} onClick={() => { setVersionSearchOpen((value) => !value); if (versionSearchOpen) setVersionSearch('') }}>⌕</button>
        {versionSearchOpen && <input type="search" autoFocus aria-label="Search versions or items" value={versionSearch} onChange={(event) => setVersionSearch(event.target.value)} placeholder={versionType ? `Search ${versionType} versions` : 'Search versions or items'} />}
        {(versionType || versionSearch) && <button type="button" onClick={() => { setVersionType(''); setVersionSearch('') }}>Clear</button>}
      </div>
      {(versionType || versionSearch) && <p className="project-version-filter-count" role="status">{useServerVersionFilter ? filteredVersionsQuery.data?.pages[0]?.total ?? 0 : visibleVersions.length} matching version{(useServerVersionFilter ? filteredVersionsQuery.data?.pages[0]?.total : visibleVersions.length) === 1 ? '' : 's'}{useServerVersionFilter ? ' · server search' : ''}</p>}
      {versionsQuery.isLoading && <div className="project-versions-panel__state">Loading version history…</div>}
      {versionsQuery.isError && <div className="project-versions-panel__state project-versions-panel__state--error">Version history could not be loaded. <button type="button" onClick={() => void versionsQuery.refetch()}>Retry</button></div>}
      {!versionsQuery.isLoading && !versionsQuery.isError && !visibleVersions.length && <div className="project-versions-panel__empty"><strong>{versionType || versionSearch ? 'No matching versions' : 'No saved versions yet'}</strong><span>{versionType || versionSearch ? 'Clear or change the filters to see other checkpoints.' : 'Use Save version in the canvas header to create the first immutable checkpoint.'}</span></div>}
      {!!visibleVersions.length && <ol className="project-versions-panel__list" aria-label="Saved versions">
        {visibleVersions.map((version) => <li key={version.id}><button
          type="button"
          aria-current={selectedVersionId === version.id ? 'true' : undefined}
          aria-label={`Inspect V${version.sequence}: ${version.label}`}
          onClick={() => { setSelectedVersionId(version.id); setVersionView('detail') }}
        >
          <span className="project-version-card__sequence">V{version.sequence}</span>
          <span className="project-version-card__content">
            <strong>{version.label}</strong>
            <small>{version.created_by.display_name}</small>
            <small>{formatDate(version.created_at)}</small>
          </span>
          <span className="project-version-card__badges">
            {version.is_latest && <i>Current</i>}
            {version.release_status === 'released' && <i className="release">Released</i>}
            {version.release_status === 'withdrawn' && <i className="withdrawn">Withdrawn</i>}
            {version.goal_id && <i className="goal">Goal</i>}
            {(version.changed_subjects || []).some((subject) => driftedSubjects.has(`${subject.type}:${subject.subject_id}`)) && <i className="withdrawn" title="Required signers last approved different item versions">⚑ Sign-off drift</i>}
            {(version.changed_subjects || []).slice(0, 2).map((subject) => <i key={subject.id}>{subject.type}</i>)}
          </span>
          <span className="project-version-card__open" aria-hidden="true">Inspect <i>›</i></span>
        </button></li>)}
      </ol>}
      {filteredVersionsQuery.hasNextPage && <button type="button" className="project-version-load-more" disabled={filteredVersionsQuery.isFetchingNextPage} onClick={() => void filteredVersionsQuery.fetchNextPage()}>{filteredVersionsQuery.isFetchingNextPage ? 'Loading…' : 'Load more matching versions'}</button>}
    </div>}

    {activeTab === 'versions' && versionView === 'detail' && selectedVersionId && <section id="project-versions-view" className="project-version-detail" role="tabpanel" aria-labelledby="project-versions-tab">
      <div className="project-version-detail__navigation"><button type="button" onClick={() => setVersionView('history')}>← All versions</button><span>{versions.length} saved</span></div>
      <span className="sr-only" aria-live="polite">{detail ? `Inspecting version ${detail.sequence}: ${detail.label}` : ''}</span>
      {detailQuery.isLoading && <div className="project-versions-panel__state">Loading version details…</div>}
      {detailQuery.isError && <div className="project-versions-panel__state project-versions-panel__state--error">This version could not be opened. <button type="button" onClick={() => void detailQuery.refetch()}>Retry</button></div>}
      {detail && <>
        <header className="project-version-detail__header">
          <span className="project-version-detail__sequence">V{detail.sequence}</span>
          <div><span>Immutable project version</span><div className="project-version-detail__title"><h3>{detail.label}</h3>{approvalBadge && <strong className={`project-version-detail__approval-badge${currentUserPendingReview ? ' project-version-detail__approval-badge--action' : ''}`}>{approvalBadge}</strong>}</div><p>Saved by {detail.created_by.display_name} · {formatDate(detail.created_at)}</p></div>
          <span className={`project-version-detail__status project-version-detail__status--${detail.release_status}`}>{detail.is_latest ? 'Current' : detail.release_status === 'released' ? 'Released' : detail.release_status === 'withdrawn' ? 'Withdrawn' : 'Saved'}</span>
        </header>

        {currentUserPendingReview && <section className="project-version-approval-callout" aria-labelledby="project-version-approval-callout-title">
          <div><span>Decision required</span><strong id="project-version-approval-callout-title">This version is waiting for your approval</strong><p>Review the immutable checkpoint, then approve it or request changes.</p></div>
          <button type="button" onClick={openCurrentUserDecision}>Review and approve <span aria-hidden="true">↓</span></button>
        </section>}

        {renaming ? <form className="project-version-rename" onSubmit={(event) => {
          event.preventDefault()
          const label = renameValue.trim()
          if (label && label !== detail.label) renameMutation.mutate({ versionId: detail.id, label })
          else setRenaming(false)
        }}>
          <label>Version name<input aria-label="Version name" value={renameValue} maxLength={200} autoFocus onChange={(event) => setRenameValue(event.target.value)} /></label>
          <div><button type="button" onClick={() => setRenaming(false)}>Cancel</button><button className="primary" disabled={!renameValue.trim() || renameMutation.isPending}>{renameMutation.isPending ? 'Saving…' : 'Save name'}</button></div>
          {renameMutation.isError && <p role="alert">The version could not be renamed.</p>}
        </form> : <div className="project-version-actions">
          <button type="button" className="primary" onClick={() => onView(detail)}>View saved canvas</button>
          {canRename && detail.release_status !== 'released' && <button type="button" onClick={() => { setRenameValue(detail.label); setRenaming(true) }}>Rename</button>}
          {canRestore && !detail.is_latest && <button ref={restoreButtonRef} type="button" className="restore" onClick={() => setConfirmingRestore(true)}>Restore as current</button>}
        </div>}

        {confirmingRestore && <div ref={restoreDialogRef} tabIndex={-1} className="project-version-restore" role="alertdialog" aria-modal="true" aria-labelledby="project-version-restore-title" aria-describedby="project-version-restore-description">
          <strong id="project-version-restore-title">Restore V{detail.sequence} as the current project?</strong>
          <p id="project-version-restore-description">Costruct first saves today’s project as a safety checkpoint, then creates a new current version from V{detail.sequence}. No version history is deleted. Connections, memberships, credentials, and audit history are preserved.</p>
          <div><button type="button" disabled={restoreMutation.isPending} onClick={() => { setConfirmingRestore(false); restoreButtonRef.current?.focus() }}>Keep current project</button><button type="button" className="danger" disabled={restoreMutation.isPending} onClick={() => restoreMutation.mutate(detail.id)}>{restoreMutation.isPending ? 'Restoring…' : `Restore V${detail.sequence}`}</button></div>
          {restoreMutation.isError && <p role="alert">The project could not be restored. Nothing was changed and no version history was removed.</p>}
        </div>}

        {detail.goal_id && <section className="project-version-goal-provenance" aria-label="Goal provenance"><strong>Goal-generated version</strong><span>Goal {detail.goal_id.slice(0, 8)}{detail.provenance?.provider ? ` · ${detail.provenance.provider}` : ''}{detail.provenance?.model_name ? ` / ${detail.provenance.model_name}` : ''}{detail.provenance?.reasoning_effort ? ` · ${detail.provenance.reasoning_effort} reasoning` : ''}</span><small>This checkpoint can be compared, reviewed, opened, or restored like any other version.</small></section>}

        {!!detail.protected_content && (detail.protected_content.boards > 0 || detail.protected_content.items > 0) && <section className="project-version-protected" aria-label="Protected version content">
          <span aria-hidden="true">🔒</span><div><strong>Protected content</strong><p>{detail.protected_content.boards} protected {detail.protected_content.boards === 1 ? 'board' : 'boards'} and {detail.protected_content.items} protected {detail.protected_content.items === 1 ? 'item' : 'items'} are retained in this complete project version. Names and content are hidden because you do not have access.</p></div>
        </section>}

        <section className="project-version-change-overview" aria-labelledby="project-version-change-summary-title">
          <header><span>Checkpoint changes</span><h4 id="project-version-change-summary-title">What changed in V{detail.sequence}</h4><p>{detail.sequence > 1 ? `Compared with the preceding saved version, V${detail.sequence - 1}.` : 'This is the first saved version of the project.'}</p></header>
          <div className="project-version-summary" aria-label={`${detail.summary.total} changes`}>
            <span><strong>{detail.summary.added}</strong> added</span>
            <span><strong>{detail.summary.updated}</strong> changed</span>
            <span><strong>{detail.summary.removed}</strong> removed</span>
          </div>
          {detail.summary.total === 0 && <p className="project-version-detail__unchanged">No project content changed since the preceding saved version.</p>}
          {detail.summary.total > 0 && <details className="project-version-changes" key={detail.id}>
            <summary><span>Inspect object changes</span><small>{detail.summary.total} {detail.summary.total === 1 ? 'object' : 'objects'}</small></summary>
            <div>{detail.sections.map((section) => <section className="project-version-section" key={section.section}>
              <h4>{section.label}</h4>
              {section.added.map((item) => <div className="project-version-change project-version-change--added" key={`added-${item.id}`}><i>+</i><span>{item.label}<small>Added</small></span></div>)}
              {section.updated.map((item) => <div className="project-version-change project-version-change--updated" key={`updated-${item.id}`}><i>~</i><span>{item.label}<small>{item.fields.length ? item.fields.map(fieldLabel).join(', ') : 'Changed'}</small></span></div>)}
              {section.removed.map((item) => <div className="project-version-change project-version-change--removed" key={`removed-${item.id}`}><i>−</i><span>{item.label}<small>Removed</small></span></div>)}
            </section>)}</div>
          </details>}
        </section>

        {versions.length > 1 && <section className="project-version-compare" aria-label="Compare project versions">
          <header><div><span>Cross-version diff</span><h4>Compare with another version</h4><p>Choose a baseline when you need a cross-version comparison. It is loaded only after your selection.</p></div>
            <label>Baseline version<select aria-label="Compare from version" value={compareVersionId} onChange={(event) => setCompareVersionId(event.target.value)}>
              <option value="">Choose a baseline</option>
              {versions.filter((version) => version.id !== detail.id).map((version) => <option key={version.id} value={version.id}>V{version.sequence} · {version.label}</option>)}
            </select></label>
          </header>
          {!compareVersionId && <p>Choose a baseline to compare it with V{detail.sequence}.</p>}
          {comparisonQuery.isLoading && <p>Comparing immutable versions…</p>}
          {comparisonQuery.isError && <p role="alert">These versions could not be compared. Try another baseline.</p>}
          {comparisonQuery.data && <>
            <div className="project-version-compare__pair">
              <article><span>From</span><strong>V{comparisonQuery.data.from_version.sequence}</strong><small>{comparisonQuery.data.from_version.label}</small></article>
              <i aria-hidden="true">→</i>
              <article><span>To</span><strong>V{comparisonQuery.data.to_version.sequence}</strong><small>{comparisonQuery.data.to_version.label}</small></article>
            </div>
            <div className="project-version-summary" aria-label={`${comparisonQuery.data.summary.total} comparison changes`}>
              <span><strong>{comparisonQuery.data.summary.added}</strong> added</span>
              <span><strong>{comparisonQuery.data.summary.updated}</strong> changed</span>
              <span><strong>{comparisonQuery.data.summary.removed}</strong> removed</span>
            </div>
            {comparisonQuery.data.summary.total === 0 ? <p>The selected versions contain the same project content.</p> : <details className="project-version-changes">
              <summary><span>Inspect comparison changes</span><small>{comparisonQuery.data.summary.total} objects</small></summary>
              <div>{comparisonQuery.data.sections.map((section) => <section className="project-version-section" key={section.section}>
                <h4>{section.label}</h4>
                {section.added.map((item) => <div className="project-version-change project-version-change--added" key={`compare-added-${item.id}`}><i>+</i><span>{item.label}<small>Added</small></span></div>)}
                {section.updated.map((item) => <div className="project-version-change project-version-change--updated" key={`compare-updated-${item.id}`}><i>~</i><span>{item.label}<small>{item.fields.length ? item.fields.map(fieldLabel).join(', ') : 'Changed'}</small></span></div>)}
                {section.removed.map((item) => <div className="project-version-change project-version-change--removed" key={`compare-removed-${item.id}`}><i>−</i><span>{item.label}<small>Removed</small></span></div>)}
              </section>)}</div>
            </details>}
          </>}
        </section>}

        <section ref={governanceRef} className={`project-version-governance${currentUserPendingReview ? ' project-version-governance--awaiting-you' : ''}`} aria-label="Version governance">
          <header><span>Version workflow</span><h4>Review and approval</h4><p>Assign reviewers, record a decision, and retain the evidence with this immutable checkpoint.</p></header>
          {reviewsQuery.isLoading && <p>Loading reviews…</p>}
          {!reviewsQuery.isLoading && !reviews.length && <p>No review has been requested for this version.</p>}
          {reviews.map((review) => <article key={review.id} className={`project-version-review project-version-review--${review.status}`}>
            <div><strong>{review.reviewer.display_name}{review.is_lead && <b className="project-version-review__lead">Lead approver</b>}</strong><span>{review.status.replace('_', ' ')}</span></div>
            {review.comment && <p>{review.comment}</p>}
            {detail.release_status !== 'released' && review.reviewer.id === currentUserId && review.status === 'pending' && <div ref={currentUserDecisionRef} className="project-version-review__decision project-version-review__decision--awaiting-you" tabIndex={-1} aria-label="Your approval decision">
              <button type="button" disabled={decideReviewMutation.isPending} onClick={() => decideReviewMutation.mutate({ reviewId: review.id, status: 'approved', comment: '' })}>Approve version</button>
              <label>Requested changes<textarea aria-label="Requested changes" value={changesComment} maxLength={4000} onChange={(event) => setChangesComment(event.target.value)} /></label>
              <button type="button" disabled={!changesComment.trim() || decideReviewMutation.isPending} onClick={() => decideReviewMutation.mutate({ reviewId: review.id, status: 'changes_requested', comment: changesComment.trim() })}>Request changes</button>
            </div>}
          </article>)}
          {detail.release_status !== 'released' && canManageReviews && !!availableReviewers.length && <div className="project-version-review-request">
            <fieldset className="project-version-reviewer-picker"><legend>Reviewers</legend>{availableReviewers.map((member) => <label key={member.user_id}><input type="checkbox" checked={reviewerIds.includes(member.user_id)} onChange={(event) => setReviewerIds((current) => event.target.checked ? [...current, member.user_id] : current.filter((id) => id !== member.user_id))} />{member.display_name}<small>{member.role}</small></label>)}</fieldset>
            {detail.goal_id && detail.provenance?.kind === 'final' && <label className="project-version-review-request__lead"><input type="checkbox" aria-label="Assign first selected reviewer as Goal lead approver" checked={leadReviewer} onChange={(event) => setLeadReviewer(event.target.checked)} />First selected reviewer is Goal lead<small>Every selected reviewer must approve; the first selection also signs off the Goal result.</small></label>}
            <button type="button" disabled={!reviewerIds.length || requestReviewMutation.isPending} onClick={() => requestReviewMutation.mutate({ nextReviewerIds: reviewerIds, isLead: leadReviewer })}>{requestReviewMutation.isPending ? 'Requesting…' : `Request ${reviewerIds.length || ''} review${reviewerIds.length === 1 ? '' : 's'}`}</button>
          </div>}
          {(requestReviewMutation.isError || decideReviewMutation.isError || reviewsQuery.isError) && <p role="alert">Version governance could not be updated.</p>}
        </section>

        <section className={`project-version-release project-version-release--${detail.release_status}`} aria-label="Release status">
          <header><div><span>Release state</span><strong>{detail.release_status === 'released' ? 'Published release' : detail.release_status === 'withdrawn' ? 'Release withdrawn' : 'Not released'}</strong></div>{detail.released_at && <small>{formatDate(detail.released_at)}</small>}</header>
          {detail.release_notes && <p>{detail.release_notes}</p>}
          {detail.release_status !== 'released' && <p className="project-version-release__policy">{releasePolicy}</p>}
          {canRelease && !releaseAction && detail.release_status !== 'released' && <button type="button" disabled={!releaseReady || reviewsQuery.isLoading || reviewsQuery.isError} onClick={() => { setReleaseNotes(detail.release_notes); setReleaseAction('release') }}>Publish release</button>}
          {canRelease && !releaseAction && detail.release_status === 'released' && <button type="button" onClick={() => setReleaseAction('withdraw')}>Withdraw release</button>}
          {releaseAction === 'release' && <form onSubmit={(event) => { event.preventDefault(); if (releaseReady) releaseMutation.mutate() }}>
            <strong>Publish version {detail.sequence}?</strong>
            <p>The version content and its approved review evidence will be locked while it is published.</p>
            <label>Release notes<textarea aria-label="Release notes" value={releaseNotes} maxLength={8000} onChange={(event) => setReleaseNotes(event.target.value)} /></label>
            <div><button type="button" disabled={releaseMutation.isPending} onClick={() => setReleaseAction(null)}>Cancel</button><button className="primary" disabled={!releaseReady || releaseMutation.isPending}>{releaseMutation.isPending ? 'Publishing…' : 'Publish release'}</button></div>
            {releaseMutation.isError && <p role="alert">{releaseMutation.error instanceof Error ? releaseMutation.error.message : 'The release could not be published.'}</p>}
          </form>}
          {releaseAction === 'withdraw' && <form onSubmit={(event) => { event.preventDefault(); if (withdrawReason.trim()) withdrawReleaseMutation.mutate() }}>
            <strong>Withdraw this release?</strong>
            <p>The immutable version and its audit history remain available. Review evidence can then be changed.</p>
            <label>Reason<textarea aria-label="Withdrawal reason" required value={withdrawReason} maxLength={4000} onChange={(event) => setWithdrawReason(event.target.value)} /></label>
            <div><button type="button" disabled={withdrawReleaseMutation.isPending} onClick={() => setReleaseAction(null)}>Cancel</button><button className="danger" disabled={!withdrawReason.trim() || withdrawReleaseMutation.isPending}>{withdrawReleaseMutation.isPending ? 'Withdrawing…' : 'Withdraw release'}</button></div>
            {withdrawReleaseMutation.isError && <p role="alert">{withdrawReleaseMutation.error instanceof Error ? withdrawReleaseMutation.error.message : 'The release could not be withdrawn.'}</p>}
          </form>}
        </section>
      </>}
    </section>}
  </aside>
}
