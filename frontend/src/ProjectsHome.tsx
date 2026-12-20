import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  api,
  type Organization,
  type MyApproval,
  type MyVersionReviewApproval,
  type PortfolioApproval,
  type PortfolioDeliveryItem,
  type PortfolioMilestone,
  type PortfolioProject,
  type PortfolioRisk,
  type ProjectSummary,
} from './api'
import type { GovernanceDestination } from './types'
import { CostructWordmark } from './CostructBrand'
import { FirstRunWelcome } from './FirstRunWelcome'
import { ProjectAccessDrawer } from './ProjectAccessDrawer'
import { SupportChatLauncher } from './SupportChatLauncher'
import { MyApprovalsQueue } from './MyApprovalsQueue'
import { useDialogs } from './dialogs/DialogProvider'
import {
  formatCompactDate,
  projectBarGeometry,
  stationFromHash,
  timelineWindow,
  type ProjectHealth,
  type ProjectsHomeStation,
} from './projectsHomeDomain'
import './ProjectsHome.css'
import './ProjectsEditorialHome.css'
import './LightThemeOverrides.css'

const BillingDialog = lazy(() => import('./BillingDialog').then((module) => ({ default: module.BillingDialog })))
const SubscriptionsDialog = lazy(() => import('./SubscriptionsDialog').then((module) => ({ default: module.SubscriptionsDialog })))
const OrganizationSettingsDialog = lazy(() => import('./OrganizationSettingsDialog').then((module) => ({ default: module.OrganizationSettingsDialog })))

export interface ProjectsHomeUser {
  id: string
  email: string
  display_name: string
  is_platform_admin: boolean
  email_verified: boolean
  first_run_welcome_status?: 'pending' | 'viewed' | 'dismissed'
  canvas_tour_status?: 'pending' | 'viewed' | 'dismissed'
}

interface ProjectsHomeProps {
  user: ProjectsHomeUser
  onCurrentUserChange?: (user: ProjectsHomeUser) => void
  onOpen: (projectId: string, boardId: string, destination?: GovernanceDestination) => void
  onAdmin: () => void
  onLogout: () => void
}

type IconName = 'grid' | 'folder' | 'calendar' | 'plus' | 'chevron' | 'menu' | 'close' | 'refresh' | 'user' | 'support' | 'settings' | 'shield' | 'logout' | 'pulse' | 'card'

function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  const common = { width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const, 'aria-hidden': true }
  if (name === 'grid') return <svg {...common}><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></svg>
  if (name === 'folder') return <svg {...common}><path d="M3 6.5h6l2 2h10v10.5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" /><path d="M7 12v5m4-3v3m4-6v6" /></svg>
  if (name === 'calendar') return <svg {...common}><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M8 3v4m8-4v4M3 10h18" /><path d="M8 14h.01M12 14h.01M16 14h.01M8 18h.01M12 18h.01" /></svg>
  if (name === 'plus') return <svg {...common}><path d="M12 5v14M5 12h14" /></svg>
  if (name === 'chevron') return <svg {...common}><path d="m9 18 6-6-6-6" /></svg>
  if (name === 'menu') return <svg {...common}><circle cx="12" cy="5" r="1" fill="currentColor" stroke="none" /><circle cx="12" cy="12" r="1" fill="currentColor" stroke="none" /><circle cx="12" cy="19" r="1" fill="currentColor" stroke="none" /></svg>
  if (name === 'close') return <svg {...common}><path d="m6 6 12 12M18 6 6 18" /></svg>
  if (name === 'refresh') return <svg {...common}><path d="M20 7v5h-5M4 17v-5h5" /><path d="M6.1 8.3A7 7 0 0 1 18.7 7L20 12M4 12l1.3 5A7 7 0 0 0 17.9 15.7" /></svg>
  if (name === 'user') return <svg {...common}><circle cx="12" cy="8" r="4" /><path d="M4.5 21a7.5 7.5 0 0 1 15 0" /></svg>
  if (name === 'support') return <svg {...common}><circle cx="12" cy="12" r="9" /><path d="M9.8 9a2.3 2.3 0 1 1 3.1 2.2c-.7.3-.9.8-.9 1.8M12 17h.01" /></svg>
  if (name === 'settings') return <svg {...common}><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-1.6v-.2h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1Z" /></svg>
  if (name === 'shield') return <svg {...common}><path d="M12 3 20 6v5c0 5-3.4 8.4-8 10-4.6-1.6-8-5-8-10V6z" /><path d="m9 12 2 2 4-4" /></svg>
  if (name === 'logout') return <svg {...common}><path d="M10 17l5-5-5-5M15 12H3" /><path d="M14 4h5a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-5" /></svg>
  if (name === 'card') return <svg {...common}><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M3 10h18M7 15h4" /></svg>
  return <svg {...common}><path d="M3 12h3l2-6 4 12 3-8 2 2h4" /></svg>
}

const STATIONS = {
  'mission-control': { eyebrow: 'Live programme', label: 'Portfolio overview', icon: 'grid' as IconName },
  projects: { eyebrow: 'All workspaces', label: 'Projects', icon: 'folder' as IconName },
  milestones: { eyebrow: 'Dates & gates', label: 'Milestones', icon: 'calendar' as IconName },
  approvals: { eyebrow: 'Your decision queue', label: 'My approvals', icon: 'shield' as IconName },
}

function EmptyPanel({ icon, title, children, action }: { icon: IconName; title: string; children: ReactNode; action?: ReactNode }) {
  return <div className="projects-home__empty">
    <span><Icon name={icon} size={25} /></span>
    <h3>{title}</h3>
    <p>{children}</p>
    {action}
  </div>
}

function PanelHeader({ station, generatedAt, refreshing, onRefresh, onClose }: { station: Exclude<ProjectsHomeStation, 'overview'>; generatedAt?: string; refreshing: boolean; onRefresh: () => void; onClose: () => void }) {
  const item = STATIONS[station]
  return <header className="projects-home__panel-header">
    <div className="projects-home__panel-identity">
      <span><Icon name={item.icon} size={20} /></span>
      <div><small>{item.eyebrow}</small><h1>{item.label}</h1></div>
    </div>
    <div className="projects-home__panel-actions">
      <span className="projects-home__synced"><i /> Synced {generatedAt ? formatCompactDate(generatedAt) : 'now'}</span>
      <button className="projects-home__icon-button" type="button" aria-label="Refresh portfolio data" disabled={refreshing} onClick={onRefresh}><Icon name="refresh" /></button>
      <button className="projects-home__close-button" type="button" aria-label="Back to project index" onClick={onClose}><Icon name="chevron" /><span>Back to project index</span><kbd>Esc</kbd></button>
    </div>
  </header>
}

function ProjectCards({ projects, organizationName, currentUserId, loading, error, opening, deleting, canCreate, onOpen, onMembers, onDelete, onCreate, onRetry }: { projects: ProjectSummary[]; organizationName: string; currentUserId: string; loading: boolean; error?: string; opening: string; deleting: string; canCreate: boolean; onOpen: (projectId: string) => void; onMembers: (project: ProjectSummary) => void; onDelete: (project: ProjectSummary) => void; onCreate: () => void; onRetry: () => void }) {
  if (loading) return <div className="projects-home__project-grid" aria-label="Loading projects">{[0, 1, 2].map((item) => <div className="projects-home__project-card is-loading" key={item}><i /><i /><i /></div>)}</div>
  if (error) return <EmptyPanel icon="pulse" title="Projects could not be loaded" action={<button type="button" className="projects-home__primary" onClick={onRetry}><Icon name="refresh" /> Try again</button>}>{error}</EmptyPanel>
  if (!projects.length) return <EmptyPanel icon="folder" title={canCreate ? 'Your first project starts here' : 'No projects are shared with you yet'} action={canCreate ? <button type="button" className="projects-home__primary" onClick={onCreate}><Icon name="plus" /> Create project</button> : undefined}>{canCreate ? 'Create a project, then add models and timeline dates to bring the portfolio view to life.' : 'Ask an organisation administrator to add you to a project workspace.'}</EmptyPanel>
  return <div className="projects-home__project-grid">{projects.map((project, index) => <article className="projects-home__project-card" key={project.id}>
    <span className="projects-home__project-number">{String(index + 1).padStart(2, '0')}</span>
    <span className="projects-home__project-status"><i /> Governed workspace</span>
    <div><small>{organizationName}</small><h3>{project.name}</h3><p>{project.description || 'Open the project workspace, connected models and visual timeline.'}</p></div>
    <footer><span>{project.project_role ? `${project.project_role} role` : 'Access administration only'}</span><span className="projects-home__card-actions"><button type="button" disabled={!project.can_open || opening === project.id} onClick={() => onOpen(project.id)}>{opening === project.id ? 'Opening…' : 'Open project'} <Icon name="chevron" size={16} /></button><button type="button" onClick={() => onMembers(project)}>Members · {project.member_count}</button>{project.owner_id === currentUserId && <button type="button" className="is-danger" aria-label={`Delete ${project.name}`} disabled={deleting === project.id} onClick={() => onDelete(project)}>{deleting === project.id ? 'Deleting…' : 'Delete project'}</button>}</span></footer>
  </article>)}</div>
}

function scheduleStatus(value: string) {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (character) => character.toUpperCase())
}

function ProjectSchedulePreview({ project, portfolioProject, items, unavailable }: { project: ProjectSummary; portfolioProject?: PortfolioProject; items: PortfolioDeliveryItem[]; unavailable: boolean }) {
  const previewItems = [...items]
    .sort((left, right) => new Date(left.start_date).getTime() - new Date(right.start_date).getTime())
    .slice(0, 3)
  const overallProgress = portfolioProject?.progress_percent

  return <div className="projects-index__preview" aria-label={`Schedule preview for ${project.name}`}>
    <header>
      <span>Schedule preview</span>
      <small>{unavailable ? 'Temporarily unavailable' : `${items.length} scheduled ${items.length === 1 ? 'item' : 'items'}`}</small>
    </header>
    {previewItems.length > 0 ? <div className="projects-index__preview-rows">
      {previewItems.map((item) => <div className="projects-index__preview-row" key={item.id}>
        <span>{item.item_type === 'milestone' ? 'Milestone' : scheduleStatus(item.status)}</span>
        {item.item_type === 'milestone'
          ? <i className="is-milestone" aria-hidden="true" />
          : <i role="progressbar" aria-label={`${item.title} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={item.progress_percent}><b style={{ width: `${item.progress_percent}%` }} /></i>}
        <em>{item.title}</em>
      </div>)}
    </div> : unavailable ? <p className="projects-index__preview-empty">Schedule preview is unavailable. The project itself is still ready to open.</p>
      : overallProgress !== null && overallProgress !== undefined ? <div className="projects-index__preview-row is-overall">
        <span>{scheduleStatus(portfolioProject?.health || 'unscheduled')}</span>
        <i role="progressbar" aria-label={`${project.name} overall progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={overallProgress}><b style={{ width: `${overallProgress}%` }} /></i>
        <em>{overallProgress}% overall</em>
      </div>
        : <p className="projects-index__preview-empty">No scheduled work to preview yet.</p>}
  </div>
}

function EditorialProjectIndex({ projects, portfolioProjects, deliveries, organizationName, currentUserId, loading, error, portfolioUnavailable, opening, deleting, canCreate, onOpen, onMembers, onDelete, onCreate, onRetry }: { projects: ProjectSummary[]; portfolioProjects: PortfolioProject[]; deliveries: PortfolioDeliveryItem[]; organizationName: string; currentUserId: string; loading: boolean; error?: string; portfolioUnavailable: boolean; opening: string; deleting: string; canCreate: boolean; onOpen: (projectId: string) => void; onMembers: (project: ProjectSummary) => void; onDelete: (project: ProjectSummary) => void; onCreate: () => void; onRetry: () => void }) {
  const portfolioByProject = new Map(portfolioProjects.map((project) => [project.id, project]))
  const deliveriesByProject = deliveries.reduce<Map<string, PortfolioDeliveryItem[]>>((byProject, item) => {
    const projectItems = byProject.get(item.project_id) || []
    projectItems.push(item)
    byProject.set(item.project_id, projectItems)
    return byProject
  }, new Map())

  return <section className="projects-index__work" aria-labelledby="projects-index-title">
    <div className="projects-index__work-heading">
      <h2 id="projects-index-title" tabIndex={-1}>Recent work</h2>
      <span>{loading ? 'Loading projects' : `${String(projects.length).padStart(2, '0')} ${projects.length === 1 ? 'project' : 'projects'}`}</span>
    </div>
    {loading && <div className="projects-index__list" aria-label="Loading projects">
      {[0, 1].map((item) => <div className="projects-index__project projects-home__project-card is-loading" key={item}><i /><span><i /><i /></span><div><i /><i /><i /></div></div>)}
    </div>}
    {!loading && error && <div className="projects-index__message" role="alert">
      <span><Icon name="pulse" size={24} /></span>
      <div><h3>Projects could not be loaded</h3><p>{error}</p></div>
      <button type="button" onClick={onRetry}><Icon name="refresh" size={16} /> Try again</button>
    </div>}
    {!loading && !error && projects.length === 0 && <div className="projects-index__message">
      <span><Icon name="folder" size={24} /></span>
      <div><h3>{canCreate ? 'Your first project starts here' : 'No projects are shared with you yet'}</h3><p>{canCreate ? 'Create a project to begin organising its models, plan and governed decisions.' : 'Ask an organisation administrator to add you to a project workspace.'}</p></div>
      {canCreate && <button type="button" onClick={onCreate}><Icon name="plus" size={16} /> Create project</button>}
    </div>}
    {!loading && !error && projects.length > 0 && <div className="projects-index__list">
      {projects.map((project, index) => <article className={`projects-index__project projects-home__project-card${project.can_open ? '' : ' is-access-only'}`} key={project.id}>
        <span className="projects-index__number">{String(index + 1).padStart(2, '0')}</span>
        <span className="projects-index__project-copy">
          <small>{organizationName}</small>
          <strong>{project.name}</strong>
          <em>{project.description || 'Project workspace'}</em>
          <span className="projects-index__role">Project role · {project.project_role || 'None'}</span>
          <span className="projects-index__project-actions"><button type="button" disabled={!project.can_open || opening === project.id} onClick={() => onOpen(project.id)}>{opening === project.id ? 'Opening…' : 'Open project'} <span aria-hidden="true">→</span></button><button type="button" onClick={() => onMembers(project)}>Members · {project.member_count}</button>{project.owner_id === currentUserId && <button type="button" className="is-danger" aria-label={`Delete ${project.name}`} disabled={deleting === project.id} onClick={() => onDelete(project)}>{deleting === project.id ? 'Deleting…' : 'Delete project'}</button>}</span>
        </span>
        {project.can_open ? <ProjectSchedulePreview project={project} portfolioProject={portfolioByProject.get(project.id)} items={deliveriesByProject.get(project.id) || []} unavailable={portfolioUnavailable} /> : <div className="projects-index__access-only"><strong>Access administration only</strong><p>You can inspect and manage this roster, but project content stays closed until you receive a project role.</p></div>}
      </article>)}
    </div>}
    {canCreate && !loading && <button type="button" className="projects-index__create-row" onClick={onCreate}>
      <span>{String(projects.length + 1).padStart(2, '0')}</span><strong>Create another project</strong><i><Icon name="plus" size={20} /></i>
    </button>}
  </section>
}

function ProjectsPanel({ projects, organization, organizations, organizationId, currentUserId, loading, error, opening, deleting, canCreate, onOrganizationChange, onOpen, onMembers, onDelete, onCreate, onRetry }: { projects: ProjectSummary[]; organization?: Organization; organizations: Organization[]; organizationId: string; currentUserId: string; loading: boolean; error?: string; opening: string; deleting: string; canCreate: boolean; onOrganizationChange: (id: string) => void; onOpen: (projectId: string) => void; onMembers: (project: ProjectSummary) => void; onDelete: (project: ProjectSummary) => void; onCreate: () => void; onRetry: () => void }) {
  const projectLimit = organization?.limits.projects
  return <div className="projects-home__panel-body projects-home__projects-panel">
    <div className="projects-home__section-title">
      <div><p>Workspace index</p><h2>Your projects</h2></div>
      <button type="button" className="projects-home__primary" disabled={!canCreate} title={canCreate ? undefined : 'Organisation members cannot create projects'} onClick={onCreate}><Icon name="plus" /> New project</button>
    </div>
    {organization && <div className="projects-home__organization-bar">
      <label>Organisation<select aria-label="Organisation" value={organizationId} onChange={(event) => onOrganizationChange(event.target.value)}>{organizations.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <div><span><small>Plan</small><strong>{organization.plan_name}</strong></span><span><small>Projects</small><strong>{organization.usage.projects}{projectLimit === null ? '' : ` / ${projectLimit}`}</strong></span><span><small>AI balance</small><strong>${Math.max(0, organization.usage.credit_balance_usd - organization.usage.credit_reserved_usd).toFixed(2)}</strong></span></div>
    </div>}
    <ProjectCards projects={projects} organizationName={organization?.name || 'Personal workspace'} currentUserId={currentUserId} loading={loading} error={error} opening={opening} deleting={deleting} canCreate={canCreate} onOpen={onOpen} onMembers={onMembers} onDelete={onDelete} onCreate={onCreate} onRetry={onRetry} />
  </div>
}

function ApprovalCards({ approvals, onOpen }: { approvals: PortfolioApproval[]; onOpen: (projectId: string) => void }) {
  return <section className="projects-home__approvals" aria-label="Pending approvals">
    <div className="projects-home__section-title"><div><p>Governed decisions</p><h2>Approval cards</h2></div><span className={`projects-home__count ${approvals.length ? 'is-alert' : ''}`}>{approvals.length} waiting</span></div>
    {approvals.length ? <div className="projects-home__approval-grid">{approvals.map((approval) => <button type="button" key={approval.id} onClick={() => onOpen(approval.project_id)}>
      <span><Icon name="shield" size={17} /> Approval needed</span><small>{approval.project_name}</small><h3>{approval.summary || 'Governed project change'}</h3><p>{approval.operation.replaceAll('_', ' ')}</p><footer><span>Requested by {approval.requested_by}</span><time>{formatCompactDate(approval.created_at)}</time><Icon name="chevron" /></footer>
    </button>)}</div> : <EmptyPanel icon="shield" title="No approvals are waiting">New governed proposals will appear here when they are ready for human review.</EmptyPanel>}
  </section>
}

function ApprovalsPanel({ approvals, error, onInspectVersion }: { approvals: MyApproval[]; error?: string; onInspectVersion: (approval: MyVersionReviewApproval) => void }) {
  return <div className="projects-home__panel-body">
    {error && <div className="projects-home__telemetry-error" role="status"><Icon name="pulse" /><span><strong>Approval data is reconnecting</strong><small>{error} Use refresh to try again.</small></span></div>}
    {!error && <div className="projects-home__section-title"><div><p>Your decision queue</p><h2>My approvals</h2></div><span className={`projects-home__count ${approvals.length ? 'is-alert' : ''}`}>{approvals.length} waiting</span></div>}
    {!error && <MyApprovalsQueue items={approvals} onInspectVersion={onInspectVersion} />}
  </div>
}

function DeliveryLedger({ items, filters, onOpen }: { items: PortfolioDeliveryItem[]; filters: { types: string[]; statuses: string[] }; onOpen: (projectId: string) => void }) {
  const [itemType, setItemType] = useState('all')
  const [status, setStatus] = useState('all')
  const visibleItems = items.filter((item) => (itemType === 'all' || item.item_type === itemType) && (status === 'all' || item.status === status))
  return <section className="projects-home__deliveries" aria-label="Scheduled delivery work">
    <div className="projects-home__toolbar">
      <div><p>Architecture delivery</p><h2>Scheduled deliverables &amp; tasks</h2></div>
      <div className="projects-home__delivery-filters">
        <label>Type<select value={itemType} onChange={(event) => setItemType(event.target.value)}><option value="all">All types</option>{filters.types.map((value) => <option value={value} key={value}>{value}</option>)}</select></label>
        <label>Status<select value={status} onChange={(event) => setStatus(event.target.value)}><option value="all">All statuses</option>{filters.statuses.map((value) => <option value={value} key={value}>{value.replaceAll('_', ' ')}</option>)}</select></label>
      </div>
    </div>
    {visibleItems.length ? <div className="projects-home__delivery-list">{visibleItems.map((item) => <button type="button" key={item.id} onClick={() => onOpen(item.project_id)}>
      <span className={`projects-home__delivery-kind kind-${item.item_type}`}>{item.item_type}</span>
      <span className="projects-home__delivery-copy"><small>{item.project_name}</small><strong>{item.title}</strong>{item.description && <em>{item.description}</em>}</span>
      <span className="projects-home__delivery-status">{item.status.replaceAll('_', ' ')}</span>
      <span className="projects-home__delivery-progress"><i><b style={{ width: `${item.progress_percent}%` }} /></i><strong>{item.progress_percent}%</strong></span>
      <time>{formatCompactDate(item.start_date)} — {formatCompactDate(item.finish_date)}</time>
      <Icon name="chevron" size={16} />
    </button>)}</div> : <EmptyPanel icon="folder" title="No scheduled delivery work in this view">Add tasks to a project timeline, or change the delivery filters.</EmptyPanel>}
  </section>
}

function MissionControlPanel({ projects, approvals, risks, deliveries, deliveryFilters, totals, generatedAt, error, onOpen }: { projects: PortfolioProject[]; approvals: PortfolioApproval[]; risks: PortfolioRisk[]; deliveries: PortfolioDeliveryItem[]; deliveryFilters: { types: string[]; statuses: string[] }; totals: { projects: number; average_progress: number; milestones: number; blocked: number; overdue: number; signoff_drift?: number; pending_approvals: number }; generatedAt?: string; error?: string; onOpen: (projectId: string, destination?: GovernanceDestination) => void }) {
  const [health, setHealth] = useState<'all' | ProjectHealth>('all')
  const [horizon, setHorizon] = useState<'ninety-days' | 'six-months' | 'fit'>('six-months')
  const visibleProjects = projects.filter((project) => health === 'all' || project.health === health)
  const range = timelineWindow(visibleProjects, horizon)
  const span = Math.max(1, range.end.getTime() - range.start.getTime())
  const today = Math.max(0, Math.min(100, ((Date.now() - range.start.getTime()) / span) * 100))
  return <div className="projects-home__panel-body projects-home__control-panel">
    {error && <div className="projects-home__telemetry-error" role="status"><Icon name="pulse" /><span><strong>Live portfolio telemetry is reconnecting</strong><small>{error} Use refresh to try again.</small></span></div>}
    <section className="projects-home__kpis" aria-label="Portfolio summary">
      <article><small>Active programs</small><strong>{totals.projects}</strong><span>portfolio total</span></article>
      <article><small>Mean completion</small><strong>{totals.average_progress}<sup>%</sup></strong><span>scheduled work</span></article>
      <article className="is-amber"><small>Milestones</small><strong>{totals.milestones}</strong><span>across timelines</span></article>
      <article className={totals.blocked + totals.overdue + (totals.signoff_drift || 0) ? 'is-red' : ''}><small>Needs attention</small><strong>{totals.blocked + totals.overdue + (totals.signoff_drift || 0)}</strong><span>{totals.blocked} blocked · {totals.overdue} overdue · {totals.signoff_drift || 0} sign-off drift</span></article>
      <article className={totals.pending_approvals ? 'is-blue' : ''}><small>Awaiting approval</small><strong>{totals.pending_approvals}</strong><span>governed proposals</span></article>
    </section>
    <ApprovalCards approvals={approvals} onOpen={onOpen} />
    <section className="projects-home__timeline-shell">
      <div className="projects-home__toolbar">
        <div><p>Portfolio trajectory</p><h2>Program timeline</h2></div>
        <div className="projects-home__toolbar-controls">
          <label>Health<select value={health} onChange={(event) => setHealth(event.target.value as typeof health)}><option value="all">All projects</option><option value="on_track">On track</option><option value="blocked">Blocked</option><option value="overdue">Overdue</option><option value="complete">Complete</option><option value="unscheduled">Unscheduled</option></select></label>
          <div className="projects-home__segmented" aria-label="Timeline horizon">{([['ninety-days', '90D'], ['six-months', '6M'], ['fit', 'FIT']] as const).map(([value, label]) => <button type="button" key={value} className={horizon === value ? 'active' : ''} aria-pressed={horizon === value} onClick={() => setHorizon(value)}>{label}</button>)}</div>
        </div>
      </div>
      <div className="projects-home__date-range">{formatCompactDate(range.start)} <span>—</span> {formatCompactDate(range.end)}</div>
      <div className="projects-home__timeline" role="table" aria-label="Project schedule overview">
        <div className="projects-home__timeline-head" role="row"><span role="columnheader">Project / health</span><div role="columnheader"><i>Start</i><i>Now</i><i>Finish</i></div><span role="columnheader">Progress</span></div>
        {visibleProjects.length ? visibleProjects.map((project) => {
          const bar = projectBarGeometry(project, range.start, range.end)
          return <button type="button" className="projects-home__timeline-row" key={project.id} onClick={() => onOpen(project.id)}>
            <span className="projects-home__timeline-name"><b>{project.name}</b><small><i className={`health-${project.health}`} />{project.health.replace('_', ' ')}</small></span>
            <span className="projects-home__track"><i className="projects-home__today" style={{ left: `${today}%` }} />{bar ? <b className={`health-${project.health}`} style={{ left: `${bar.left}%`, width: `${bar.width}%` }}><i style={{ width: `${project.progress_percent || 0}%` }} /></b> : <em>Not scheduled</em>}</span>
            <span className="projects-home__progress">{project.progress_percent === null ? '—' : `${project.progress_percent}%`}<Icon name="chevron" size={16} /></span>
          </button>
        }) : <EmptyPanel icon="pulse" title="No programmes in this view">Change the health filter or add dates to a project timeline.</EmptyPanel>}
      </div>
    </section>
    <DeliveryLedger items={deliveries} filters={deliveryFilters} onOpen={onOpen} />
    {risks.length > 0 && <section className="projects-home__risk-strip"><div><p>Attention queue</p><h2>Portfolio signals</h2></div><div>{risks.slice(0, 4).map((risk) => <button type="button" key={risk.id} onClick={() => onOpen(risk.project_id, risk.risk_kind === 'signoff_drift' ? { tab: 'signoffs' } : undefined)}><span>{risk.risk_kind.replaceAll('_', ' ')}</span><strong>{risk.title}</strong><small>{risk.project_name} · {formatCompactDate(risk.effective_date)}</small></button>)}</div></section>}
    <p className="projects-home__generated">Portfolio snapshot generated {generatedAt ? formatCompactDate(generatedAt) : 'just now'}.</p>
  </div>
}

function MilestonesPanel({ milestones, error, onOpen }: { milestones: PortfolioMilestone[]; error?: string; onOpen: (projectId: string) => void }) {
  return <div className="projects-home__panel-body">
    <div className="projects-home__section-title"><div><p>Critical path</p><h2>Milestone calendar</h2></div><span className="projects-home__count">{milestones.length} markers</span></div>
    {error ? <EmptyPanel icon="pulse" title="Milestones could not be loaded">{error} Use refresh to try again.</EmptyPanel> : milestones.length ? <div className="projects-home__milestones">{milestones.map((milestone) => <button type="button" key={milestone.id} onClick={() => onOpen(milestone.project_id)}><time>{formatCompactDate(milestone.effective_date)}</time><i /><span><small>{milestone.project_name}</small><strong>{milestone.title}</strong></span><em>{milestone.status.replace('_', ' ')}</em><Icon name="chevron" /></button>)}</div> : <EmptyPanel icon="calendar" title="No milestones are marked">Open a project timeline and mark its key tasks as milestones. Their dates and progress will appear here.</EmptyPanel>}
  </div>
}

export function ProjectsHome({ user, onCurrentUserChange = () => undefined, onOpen, onAdmin, onLogout }: ProjectsHomeProps) {
  const dialogs = useDialogs()
  const queryClient = useQueryClient()
  const projects = useQuery({ queryKey: ['projects'], queryFn: api.projects })
  const organizations = useQuery({ queryKey: ['organizations'], queryFn: api.organizations })
  const portfolio = useQuery({ queryKey: ['projects-portfolio'], queryFn: api.projectsPortfolio, retry: false })
  const myApprovals = useQuery({ queryKey: ['my-approvals'], queryFn: () => api.myApprovals(), retry: false })
  const [organizationId, setOrganizationId] = useState('')
  const [opening, setOpening] = useState('')
  const [deleting, setDeleting] = useState('')
  const [billingOrganization, setBillingOrganization] = useState<Organization>()
  const [subscriptionsOpen, setSubscriptionsOpen] = useState(() => new URLSearchParams(window.location.search).get('subscriptions') === '1')
  const [billingReturn, setBillingReturn] = useState<{ notice?: 'success' | 'cancelled'; sessionId?: string }>({})
  const [settingsOrganization, setSettingsOrganization] = useState<Organization>()
  const [accessProject, setAccessProject] = useState<ProjectSummary>()
  const [supportOpen, setSupportOpen] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [welcomeStatus, setWelcomeStatus] = useState(user.first_run_welcome_status || 'viewed')
  const [welcomeBusy, setWelcomeBusy] = useState(false)
  const [welcomeError, setWelcomeError] = useState('')
  const [station, setStation] = useState<ProjectsHomeStation>(() => stationFromHash(window.location.hash) || 'overview')
  const [panelStation, setPanelStation] = useState<Exclude<ProjectsHomeStation, 'overview'> | null>(() => {
    const initial = stationFromHash(window.location.hash)
    return initial && initial !== 'overview' ? initial : null
  })
  const panelRef = useRef<HTMLElement>(null)
  const pageRef = useRef<HTMLDivElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const returnFocusRef = useRef<Exclude<ProjectsHomeStation, 'overview'> | null>(null)
  const historyOwnerRef = useRef(`projects-home-${Date.now()}-${Math.random()}`)

  const selectedOrganization = organizations.data?.find((organization) => organization.id === organizationId)
    || organizations.data?.find((organization) => organization.role !== 'member')
    || organizations.data?.[0]
  const selectedOrganizationId = selectedOrganization?.id || ''
  const visibleProjects = useMemo(() => (projects.data || []).filter((project) => !selectedOrganization || project.organization_id === selectedOrganization.id), [projects.data, selectedOrganization])
  const visibleProjectIds = useMemo(() => new Set(visibleProjects.map((project) => project.id)), [visibleProjects])
  const portfolioProjects = (portfolio.data?.projects || []).filter((project) => visibleProjectIds.has(project.id))
  const milestones = (portfolio.data?.milestones || []).filter((milestone) => visibleProjectIds.has(milestone.project_id))
  const risks = (portfolio.data?.risks || []).filter((risk) => visibleProjectIds.has(risk.project_id))
  const approvals = (portfolio.data?.pending_approvals || []).filter((approval) => visibleProjectIds.has(approval.project_id))
  const actionableApprovals = (myApprovals.data?.items || []).filter((approval) => visibleProjectIds.has(approval.project.id))
  const deliveries = (portfolio.data?.delivery_items || []).filter((item) => visibleProjectIds.has(item.project_id))
  const deliveryFilters = {
    types: [...new Set(deliveries.map((item) => item.item_type))].sort(),
    statuses: [...new Set(deliveries.map((item) => item.status))].sort(),
  }
  const scheduledProgress = portfolioProjects.map((project) => project.progress_percent).filter((value): value is number => value !== null)
  const totals = {
    projects: visibleProjects.length,
    average_progress: scheduledProgress.length ? Math.round(scheduledProgress.reduce((sum, value) => sum + value, 0) / scheduledProgress.length) : 0,
    milestones: milestones.length,
    blocked: portfolioProjects.filter((project) => project.health === 'blocked').length,
    overdue: portfolioProjects.filter((project) => project.health === 'overdue').length,
    signoff_drift: risks.filter((risk) => risk.risk_kind === 'signoff_drift').length,
    pending_approvals: approvals.length,
  }
  const billingParameters = new URLSearchParams(window.location.search)
  const billingNotice = billingParameters.get('billing')
  const billingReturnOrganizationId = billingParameters.get('organization_id')
  const billingReturnSessionId = billingParameters.get('session_id') || ''

  const closeStation = useCallback(() => {
    if (station === 'overview') return
    returnFocusRef.current = station
    setPanelStation(null)
    if (window.history.state?.projectsHomeStation === station && window.history.state?.projectsHomeOwner === historyOwnerRef.current) {
      window.history.back()
      return
    }
    const url = new URL(window.location.href)
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}`)
    setStation('overview')
  }, [station])

  const refresh = useCallback(async () => {
    if (refreshing) return
    setRefreshing(true)
    try { await Promise.all([projects.refetch(), organizations.refetch(), portfolio.refetch(), myApprovals.refetch()]) } finally { setRefreshing(false) }
  }, [myApprovals, organizations, portfolio, projects, refreshing])

  useEffect(() => {
    if (!organizationId && selectedOrganization?.id) setOrganizationId(selectedOrganization.id)
  }, [organizationId, selectedOrganization?.id])

  useEffect(() => {
    const url = new URL(window.location.href)
    if (url.searchParams.get('subscriptions') !== '1') return
    url.searchParams.delete('subscriptions')
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  }, [])

  useEffect(() => {
    if (station !== 'overview' && supportOpen) setSupportOpen(false)
  }, [station, supportOpen])

  useEffect(() => {
    setWelcomeStatus(user.first_run_welcome_status || 'viewed')
  }, [user.first_run_welcome_status])

  useEffect(() => {
    if (billingNotice !== 'success' && billingNotice !== 'cancelled') return
    const target = organizations.data?.find((organization) => organization.id === billingReturnOrganizationId)
      || selectedOrganization
    if (!target || target.role === 'member') return
    setBillingOrganization(target)
    setBillingReturn({ notice: billingNotice, sessionId: billingReturnSessionId })
    const url = new URL(window.location.href)
    url.searchParams.delete('billing')
    url.searchParams.delete('organization_id')
    url.searchParams.delete('session_id')
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  }, [billingNotice, billingReturnOrganizationId, billingReturnSessionId, organizations.data, selectedOrganization])

  useEffect(() => {
    const syncHistory = () => {
      const next = stationFromHash(window.location.hash) || 'overview'
      setPanelStation(next === 'overview' ? null : next)
      setStation(next)
    }
    window.addEventListener('popstate', syncHistory)
    window.addEventListener('hashchange', syncHistory)
    return () => { window.removeEventListener('popstate', syncHistory); window.removeEventListener('hashchange', syncHistory) }
  }, [])

  useEffect(() => {
    setPanelStation(station === 'overview' ? null : station)
  }, [station])

  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (menuOpen) { setMenuOpen(false); return }
      if (station !== 'overview') {
        event.preventDefault()
        closeStation()
      }
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [closeStation, menuOpen, station])

  useEffect(() => {
    if (!menuOpen) return
    const close = (event: MouseEvent) => { if (menuRef.current && !menuRef.current.contains(event.target as Node)) setMenuOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [menuOpen])

  useEffect(() => {
    if (!panelStation) {
      if (station !== 'overview') return
      if (returnFocusRef.current) window.requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(`[data-station="${returnFocusRef.current}"]`)?.focus())
      return
    }
    window.requestAnimationFrame(() => panelRef.current?.querySelector<HTMLButtonElement>('.projects-home__close-button')?.focus())
  }, [panelStation, station])

  useEffect(() => {
    const page = pageRef.current
    if (!page) return
    if (station === 'overview') page.removeAttribute('inert')
    else page.setAttribute('inert', '')
    return () => page.removeAttribute('inert')
  }, [station])

  useEffect(() => {
    if (!panelStation || !panelRef.current) return
    const panel = panelRef.current
    const trapFocus = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return
      const controls = [...panel.querySelectorAll<HTMLElement>('button:not(:disabled), select:not(:disabled), [href], [tabindex]:not([tabindex="-1"])')]
        .filter((control) => !control.hasAttribute('hidden') && control.getAttribute('aria-hidden') !== 'true')
      if (!controls.length) return
      const first = controls[0]
      const last = controls[controls.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
    panel.addEventListener('keydown', trapFocus)
    return () => panel.removeEventListener('keydown', trapFocus)
  }, [panelStation])

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh()
    }, 60000)
    return () => window.clearInterval(timer)
  }, [refresh])

  const openStation = (next: Exclude<ProjectsHomeStation, 'overview'>) => {
    if (station !== 'overview') return
    returnFocusRef.current = next
    setPanelStation(next)
    window.history.pushState({ projectsHomeStation: next, projectsHomeOwner: historyOwnerRef.current }, '', `${window.location.pathname}${window.location.search}#${next}`)
    setStation(next)
  }

  const openProject = async (projectId: string, destination?: GovernanceDestination) => {
    setOpening(projectId)
    try {
      const boards = await api.boards(projectId)
      if (!boards[0]) throw new Error('This project does not have a board yet.')
      onOpen(projectId, boards[0].id, destination)
    } catch (error) {
      await dialogs.alert({ title: 'Unable to open project', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally { setOpening('') }
  }

  const createProject = async () => {
    const name = (await dialogs.prompt({ title: 'Create project', message: 'Start a new visual planning workspace.', label: 'Project name', placeholder: 'Project name', confirmLabel: 'Create project' }))?.trim()
    if (!name) return
    try {
      const project = await api.createProject({ name, description: '', organization_id: selectedOrganization?.id })
      const board = await api.createBoard({ project_id: project.id, name: `${name} board` })
      onOpen(project.id, board.id)
    } catch (error) {
      await dialogs.alert({ title: 'Project was not created', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const deleteProject = async (project: ProjectSummary) => {
    const enteredName = await dialogs.prompt({
      title: `Delete ${project.name}?`,
      message: `This removes the project and all of its boards, models and plans from co:struct. Type “${project.name}” to confirm.`,
      label: 'Project name',
      placeholder: project.name,
      confirmLabel: 'Delete project',
      cancelLabel: 'Keep project',
      tone: 'danger',
      required: true,
    })
    if (enteredName === null) return
    if (enteredName.trim() !== project.name) {
      await dialogs.alert({ title: 'Project was not deleted', message: 'The project name did not match. Nothing has changed.', tone: 'danger', confirmLabel: 'Close' })
      return
    }

    setDeleting(project.id)
    try {
      await api.deleteProject(project.id)
      queryClient.setQueryData<ProjectSummary[]>(['projects'], (current = []) => current.filter((item) => item.id !== project.id))
      if (accessProject?.id === project.id) setAccessProject(undefined)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['organizations'] }),
        queryClient.invalidateQueries({ queryKey: ['projects-portfolio'] }),
        queryClient.invalidateQueries({ queryKey: ['my-approvals'] }),
      ])
    } catch (error) {
      await dialogs.alert({ title: 'Project was not deleted', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      setDeleting('')
    }
  }

  const completeWelcome = async (status: 'viewed' | 'dismissed', next?: () => void) => {
    if (welcomeBusy) return
    setWelcomeBusy(true)
    setWelcomeError('')
    try {
      const updated = await api.updateOnboarding({ first_run_welcome_status: status })
      setWelcomeStatus(status)
      onCurrentUserChange(updated)
      next?.()
    } catch (error) {
      setWelcomeError((error as Error).message)
    } finally {
      setWelcomeBusy(false)
    }
  }

  const canCreate = Boolean(!organizations.isLoading && selectedOrganization && selectedOrganization.role !== 'member')
  const organizationName = selectedOrganization?.name || 'Personal workspace'
  const userInitials = user.display_name.trim().split(/\s+/).slice(0, 2).map((part) => part.slice(0, 1).toUpperCase()).join('') || 'U'
  const focusProjectIndex = () => {
    const heading = document.getElementById('projects-index-title')
    if (typeof heading?.scrollIntoView === 'function') heading.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
    heading?.focus({ preventScroll: true })
  }

  return <div className="projects-home projects-home--index" data-station={station}>
    <a className="projects-home__skip" href="#projects-home-content">Skip to projects</a>

    <div ref={pageRef} className="projects-index__page" aria-hidden={panelStation ? true : undefined}>
      <header className="projects-index__nav">
        <a href="/" className="projects-index__brand" aria-label="co:struct home"><CostructWordmark /></a>
        <nav className="projects-index__views" aria-label="Portfolio views">
          <button type="button" className="is-active" aria-label="Open Projects" aria-current="page" data-station="projects" onClick={focusProjectIndex}>Projects</button>
          <button type="button" aria-label="Open Milestones" data-station="milestones" onClick={() => openStation('milestones')}>Milestones</button>
          <button type="button" aria-label="Open My approvals" data-station="approvals" onClick={() => openStation('approvals')}>My approvals{actionableApprovals.length > 0 && <sup>{actionableApprovals.length}</sup>}</button>
        </nav>
        <div className="projects-index__account">
          <label className="projects-index__organization">
            <span>Organisation</span>
            <select aria-label="Organisation" value={selectedOrganizationId} disabled={organizations.isLoading || !organizations.data?.length} onChange={(event) => setOrganizationId(event.target.value)}>
              {!organizations.data?.length && <option value="">Personal workspace</option>}
              {(organizations.data || []).map((organization) => <option key={organization.id} value={organization.id}>{organization.name}</option>)}
            </select>
          </label>
          <button className="projects-index__plan" type="button" onClick={() => setSubscriptionsOpen(true)} aria-label={`Subscriptions and billing${selectedOrganization ? `, current organisation ${selectedOrganization.plan_name} plan` : ''}`}><Icon name="card" size={14} /><span>{selectedOrganization?.plan_name || 'Plans'}</span></button>
          <div ref={menuRef} className="projects-home__menu-wrap">
            <button className="projects-index__avatar" type="button" aria-label={menuOpen ? 'Close menu' : 'Open menu'} aria-expanded={menuOpen} onClick={() => setMenuOpen((open) => !open)}>{userInitials}</button>
            {menuOpen && <div className="projects-home__menu" role="menu">
              <header><span>{user.display_name}</span><small>{user.email}</small></header>
              <div className="projects-home__menu-actions">
                <button type="button" role="menuitem" disabled={refreshing} onClick={() => { setMenuOpen(false); void refresh() }}><Icon name="refresh" /> {refreshing ? 'Refreshing…' : 'Refresh projects'}</button>
                <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); setSupportOpen(true) }}><Icon name="support" /> Help &amp; support</button>
                <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); setSubscriptionsOpen(true) }}><Icon name="card" /> Subscriptions &amp; billing</button>
                {selectedOrganization && selectedOrganization.role !== 'member' && <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); setSettingsOrganization(selectedOrganization) }}><Icon name="settings" /> Organisation settings</button>}
                {user.is_platform_admin && <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); onAdmin() }}><Icon name="shield" /> Platform administration</button>}
                <button type="button" role="menuitem" onClick={onLogout}><Icon name="logout" /> Sign out</button>
              </div>
            </div>}
          </div>
        </div>
      </header>

      <main id="projects-home-content" className="projects-index__main">
        <header className="projects-index__hero">
          <div className="projects-index__title">
            <p>Portfolio / {organizationName}</p>
            <h1>Your<br />projects.</h1>
          </div>
          <div className="projects-index__intro">
            <p>One calm index for the models, plans and decisions that belong to your team.</p>
            <button type="button" className="projects-index__primary" disabled={!canCreate} title={canCreate ? undefined : 'Organisation members cannot create projects'} onClick={() => void createProject()}><Icon name="plus" size={18} /> New project</button>
          </div>
        </header>

        <EditorialProjectIndex
          projects={visibleProjects}
          portfolioProjects={portfolioProjects}
          deliveries={deliveries}
          organizationName={organizationName}
          currentUserId={user.id}
          loading={projects.isLoading || organizations.isLoading}
          error={projects.isError || organizations.isError ? 'The project index is temporarily unavailable. Your workspace data has not been changed.' : undefined}
          portfolioUnavailable={portfolio.isError}
          opening={opening}
          deleting={deleting}
          canCreate={canCreate}
          onOpen={(id) => void openProject(id)}
          onMembers={setAccessProject}
          onDelete={(project) => void deleteProject(project)}
          onCreate={() => void createProject()}
          onRetry={() => void refresh()}
        />
      </main>

      <footer className="projects-index__footer"><span>Model systems</span><span>Plan work</span><span>Govern change</span></footer>
    </div>

    {panelStation && <>
      <div className="projects-home__panel-backdrop" aria-hidden="true" onClick={closeStation} />
      <section ref={panelRef} className="projects-home__panel" role="dialog" aria-modal="true" aria-label={STATIONS[panelStation].label}>
        <PanelHeader station={panelStation} generatedAt={portfolio.data?.generated_at} refreshing={refreshing} onRefresh={() => void refresh()} onClose={closeStation} />
        {panelStation === 'projects' && <ProjectsPanel projects={visibleProjects} organization={selectedOrganization} organizations={organizations.data || []} organizationId={selectedOrganizationId} currentUserId={user.id} loading={projects.isLoading || organizations.isLoading} error={projects.isError || organizations.isError ? 'The project index is temporarily unavailable. Your workspace data has not been changed.' : undefined} opening={opening} deleting={deleting} canCreate={canCreate} onOrganizationChange={setOrganizationId} onOpen={(id) => void openProject(id)} onMembers={setAccessProject} onDelete={(project) => void deleteProject(project)} onCreate={() => void createProject()} onRetry={() => void refresh()} />}
        {panelStation === 'mission-control' && <MissionControlPanel projects={portfolioProjects} approvals={approvals} risks={risks} deliveries={deliveries} deliveryFilters={deliveryFilters} totals={totals} generatedAt={portfolio.data?.generated_at} error={portfolio.isError ? 'The latest project schedule summary is temporarily unavailable.' : undefined} onOpen={(id, destination) => void openProject(id, destination)} />}
        {panelStation === 'milestones' && <MilestonesPanel milestones={milestones} error={portfolio.isError ? 'The latest milestone summary is temporarily unavailable.' : undefined} onOpen={(id) => void openProject(id)} />}
        {panelStation === 'approvals' && <ApprovalsPanel approvals={actionableApprovals} error={myApprovals.isError ? 'The latest approval summary is temporarily unavailable.' : undefined} onInspectVersion={(approval) => void openProject(approval.project.id, { tab: 'versions', versionId: approval.version.id, approvalId: approval.id })} />}
      </section>
    </>}

    {subscriptionsOpen && <Suspense fallback={null}><SubscriptionsDialog organizations={organizations.data || []} onManage={(organization) => { setSubscriptionsOpen(false); setBillingReturn({}); setBillingOrganization(organization) }} onClose={() => setSubscriptionsOpen(false)} /></Suspense>}
    {billingOrganization && <Suspense fallback={null}><BillingDialog organization={billingOrganization} notice={billingReturn.notice} checkoutSessionId={billingReturn.sessionId} onClose={() => { setBillingOrganization(undefined); setBillingReturn({}) }} /></Suspense>}
    {settingsOrganization && <Suspense fallback={null}><OrganizationSettingsDialog organization={settingsOrganization} onUpdated={(updated) => { setSettingsOrganization(updated); queryClient.setQueryData<Organization[]>(['organizations'], (current = []) => current.map((item) => item.id === updated.id ? updated : item)) }} onBilling={() => { setSettingsOrganization(undefined); setBillingReturn({}); setBillingOrganization(settingsOrganization) }} onClose={() => setSettingsOrganization(undefined)} /></Suspense>}
    {accessProject && selectedOrganization && <ProjectAccessDrawer project={accessProject} currentUserId={user.id} organizationRole={selectedOrganization.role} onChanged={() => void projects.refetch()} onClose={() => setAccessProject(undefined)} />}
    <SupportChatLauncher organizationId={selectedOrganization?.id} surface="mission_control" hidden={station !== 'overview'} open={supportOpen} onOpenChange={setSupportOpen} />
    {welcomeStatus === 'pending' && <FirstRunWelcome
      displayName={user.display_name}
      createFirstProject={!projects.isLoading && !organizations.isLoading && visibleProjects.length === 0 && canCreate}
      busy={welcomeBusy}
      error={welcomeError}
      onStart={() => void completeWelcome('viewed', () => {
        if (!projects.isLoading && !organizations.isLoading && visibleProjects.length === 0 && canCreate) void createProject()
        else focusProjectIndex()
      })}
      onDismiss={() => void completeWelcome('dismissed')}
    />}
  </div>
}
